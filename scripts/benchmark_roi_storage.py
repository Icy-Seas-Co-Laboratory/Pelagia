#!/usr/bin/env python3
"""Compare ROI payloads and heuristic_v2b padding on stored recipe checkpoints.

Select one successful job per asset in a preset revision, then sample frames
across each job. Read preprocessed images and candidate masks only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cv2
import imagecodecs
import numpy as np
import zstandard

from Pelagia.processing.array_records import ArrayBackedDetectionRecord
from Pelagia.processing.frame_codec import decode_array_payload, encode_array_payload
from Pelagia.processing.memory_recipe import _refine
from Pelagia.services.context import AppContext
from Pelagia.services.scientific_array_io import StoredArray, read_arrays


def select_frames(connection, schema, project_id, revision, count):
    rows = connection.execute(f"""
        WITH eligible AS (
            SELECT c.id, c.job_id, c.asset_id, c.frame_id, c.run_id, f.frame_index,
                   c.result_metadata->'settings'->'roi_refinement' AS settings,
                   c.result_metadata->'effective_preprocessing' AS preprocessing,
                   c.result_metadata->'counts'->>'recorded_detection_count' AS candidate_count,
                   c.result_metadata->'reused_from_checkpoint_id' AS reused,
                   c.completed_at
            FROM {schema}.processing_recipe_checkpoints c
            JOIN {schema}.processing_jobs j ON j.id=c.job_id AND j.project_id=c.project_id
            JOIN {schema}.frames f ON f.id=c.frame_id
            WHERE c.project_id=%s AND c.result_metadata->>'preset_revision_id'=%s
              AND j.status='succeeded'
        ), chosen AS (
            SELECT DISTINCT ON (asset_id) asset_id, job_id FROM (
                SELECT asset_id, job_id, count(*) AS frames, count(reused) AS reused,
                       min(completed_at) AS first_checkpoint
                FROM eligible GROUP BY 1,2
            ) coverage
            ORDER BY asset_id, frames DESC, reused, first_checkpoint, job_id
        ), sampled AS (
            SELECT e.*, ntile(%s) OVER (PARTITION BY e.asset_id ORDER BY frame_index,id) AS bucket
            FROM eligible e JOIN chosen USING (asset_id,job_id)
        )
        SELECT DISTINCT ON (asset_id,bucket) * FROM sampled
        ORDER BY asset_id,bucket,md5(frame_id::text),id
        """, (project_id, revision, count)).fetchall()
    if not rows:
        raise ValueError("No successful checkpoint population for this project and preset revision.")
    return rows


def frame_products(connection, product_source, project_id, checkpoint_id):
    rows = connection.execute(f"""
        SELECT product_key, descriptor, metadata
        FROM {product_source}
        WHERE project_id=%s AND checkpoint_id=%s
          AND (product_key='preprocessed' OR (product_key LIKE 'candidate/%%/mask'))
        ORDER BY product_key
        """, (project_id, checkpoint_id)).fetchall()
    return {row["product_key"]: row for row in rows}


def crop_seed(row, original, frame, checkpoint, padding):
    meta = row["metadata"]
    x, y, w, h = map(int, meta["bbox"])
    old_x, old_y, old_w, old_h = map(int, meta["crop_bbox"])
    if original.shape != (old_h, old_w) or original.dtype != np.uint8:
        raise ValueError("Unexpected stored mask shape or dtype.")
    if not (old_x <= x < x+w <= old_x+old_w and old_y <= y < y+h <= old_y+old_h):
        raise ValueError("Recorded object bounds exceed the stored mask crop.")
    seed = original[y-old_y:y-old_y+h, x-old_x:x-old_x+w]
    if (seed.shape != (h, w) or not np.any(seed)
            or np.count_nonzero(seed) != np.count_nonzero(original)
            or np.any((original != 0) & (original != 255))):
        raise ValueError("Stored seed must be binary and contained in its recorded object bounds.")
    frame_h, frame_w = frame.shape
    if not (0 <= x < x+w <= frame_w and 0 <= y < y+h <= frame_h):
        raise ValueError("Recorded seed bounds exceed the stored frame.")
    left, top = max(0, x-padding), max(0, y-padding)
    right, bottom = min(frame_w, x+w+padding), min(frame_h, y+h+padding)
    record = ArrayBackedDetectionRecord.from_row({
        "run_id": str(checkpoint["run_id"]), "frame_id": str(checkpoint["frame_id"]),
        "roi_index": meta["roi_index"], "bbox_x": x, "bbox_y": y, "bbox_w": w, "bbox_h": h,
        "crop_bbox_x": left, "crop_bbox_y": top, "crop_bbox_w": right-left,
        "crop_bbox_h": bottom-top, "metadata": meta["record_metadata"],
    })
    record.transient_roi = frame[top:bottom, left:right]
    record.transient_mask = np.zeros(record.transient_roi.shape, np.uint8)
    record.transient_mask[y-top:y-top+h, x-left:x-left+w] = seed
    return record


def decode(payload, array, encoding):
    return decode_array_payload(payload, {
        "array_encoding": encoding, "dtype": array.dtype.str, "shape": array.shape,
    })


def sweep_zstd(array, levels, order):
    # Isolate compression from byte preparation and make level order vary by ROI.
    raw = array.tobytes(order="C")
    offset = order % len(levels)
    results = {}
    for level in levels[offset:] + levels[:offset]:
        start = perf_counter()
        payload = zstandard.ZstdCompressor(level=level, threads=1).compress(raw)
        encode_us = (perf_counter() - start) * 1e6
        start = perf_counter()
        restored = zstandard.ZstdDecompressor().decompress(payload)
        decode_us = (perf_counter() - start) * 1e6
        if restored != raw:
            raise ValueError(f"Zstd level {level} did not round-trip.")
        results[str(level)] = {
            "bytes": len(payload), "encode_us": encode_us, "decode_us": decode_us,
        }
    return results


def codecs(image, mask, levels=(), order=0):
    start = perf_counter()
    jpg, _, _ = encode_array_payload(image, "jpg", quality=75)
    separate_mask, _, _ = encode_array_payload(mask, "zstd")
    jpeg_encode_us = (perf_counter() - start) * 1e6
    start = perf_counter()
    packed = np.stack((image, mask), axis=-1)
    joint, _, _ = encode_array_payload(packed, "zstd")
    joint_encode_us = (perf_counter() - start) * 1e6
    start = perf_counter()
    jpg_image = decode(jpg, image, "jpg")
    decoded_mask = decode(separate_mask, mask, "zstd")
    jpeg_decode_us = (perf_counter() - start) * 1e6
    start = perf_counter()
    decoded_packed = decode(joint, packed, "zstd")
    joint_decode_us = (perf_counter() - start) * 1e6
    if not np.array_equal(decoded_mask, mask):
        raise ValueError("Separate mask did not round-trip.")
    if not np.array_equal(decoded_packed, packed):
        raise ValueError("Combined payload did not round-trip.")
    abs_error = np.abs(jpg_image.astype(np.int16) - image)
    result = {
        "pixels": image.size, "foreground": int(np.count_nonzero(mask)),
        "jpeg_bytes": len(jpg), "mask_bytes": len(separate_mask), "joint_bytes": len(joint),
        "jpeg_abs_error": int(abs_error.sum()),
        "jpeg_fg_abs_error": int(abs_error[mask > 0].sum()),
        "jpeg_encode_us": jpeg_encode_us, "joint_encode_us": joint_encode_us,
        "jpeg_decode_us": jpeg_decode_us, "joint_decode_us": joint_decode_us,
    }
    if levels:
        result["joint_levels"] = sweep_zstd(packed, levels, order)
        result["mask_levels"] = sweep_zstd(mask, levels, order)
        if "2" in result["joint_levels"] and (
            result["joint_levels"]["2"]["bytes"] != len(joint)
            or result["mask_levels"]["2"]["bytes"] != len(separate_mask)
        ):
            raise ValueError("Level 2 differs from the baseline codec.")
    return result


def tight(result, frame):
    x, y, w, h = result.bbox
    crop_x, crop_y, _, _ = result.crop_bbox
    x0, y0 = x-crop_x, y-crop_y
    mask = result.refined_mask[y0:y0+h, x0:x0+w]
    if not np.any(mask) or np.count_nonzero(result.refined_mask) != np.count_nonzero(mask):
        raise ValueError("Tight crop lost refined foreground.")
    return frame[y:y+h, x:x+w], mask


def evaluate(row, frame, mask_rows, masks, levels):
    if frame.ndim != 2 or frame.dtype != np.uint8:
        raise ValueError("The benchmark requires uint8 grayscale preprocessed frame products.")
    origin = (row["preprocessing"] or {}).get("origin_in_source_pixels") or {}
    if (row["preprocessing"] or {}).get("crop_bbox") or any(origin.values()):
        raise ValueError("Cannot test frame expansion for a partial preprocessed frame.")
    if len(mask_rows) != int(row["candidate_count"]):
        raise ValueError(f"Checkpoint {row['id']} is missing stored candidate masks.")
    pairs = list(zip(mask_rows, masks, strict=True))
    batches = {}
    for padding in (25, 50):
        candidates = [crop_seed(product, mask, frame, row, padding) for product, mask in pairs]
        start = perf_counter()
        results = _refine(candidates, {**row["settings"], "method": "heuristic_v2b",
                                       "allow_frame_expansion": True}, frame, crop_active=False)
        elapsed = perf_counter() - start
        measurements = []
        for candidate, result in zip(candidates, results, strict=True):
            if candidate is not result.candidate_detection:
                raise ValueError("Unexpected candidate ordering after refinement.")
            x, y, w, h = result.crop_bbox
            image = frame[y:y+h, x:x+w]
            if not np.array_equal(image, result.roi):
                raise ValueError("Refined image differs from the stored full-frame crop.")
            tight_image, tight_mask = tight(result, frame)
            order = row["frame_index"] + candidate.roi_index
            measurements.append({
                "roi_index": candidate.roi_index,
                "expansions": result.metadata["refinement_expansion_count"],
                "edge_flag": result.metadata["refinement_boundary_expansion_required"],
                "candidate": codecs(candidate.transient_roi, candidate.transient_mask, levels, order),
                "refined_padded": codecs(image, result.refined_mask, levels, order),
                "refined_tight": codecs(tight_image, tight_mask, levels, order),
                "refined_bbox": result.bbox,
                "mask_hash": hashlib.sha256(tight_mask.tobytes()).hexdigest(),
                "threshold": result.metadata["heuristic_v2b_audit"]["selected_threshold"],
            })
        batches[str(padding)] = {"refine_seconds": elapsed, "rois": measurements}
    return batches


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--preset-revision", required=True)
    parser.add_argument("--frames-per-asset", type=int, default=10)
    parser.add_argument("--zstd-levels", nargs="+", type=int, choices=range(1, 23), default=[])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.frames_per_asset < 1 or args.output.exists():
        parser.error("Choose a positive frame count and an unused output path.")
    levels = tuple(dict.fromkeys(args.zstd_levels))
    cv2.setNumThreads(1)
    context = AppContext.from_config()
    try:
        repo = context.repository
        with repo.connect() as connection:
            connection.execute("SET TRANSACTION READ ONLY")
            connection.execute("SET LOCAL statement_timeout = '30s'")
            rows = select_frames(connection, repo.schema, args.project_id,
                                 args.preset_revision, args.frames_per_asset)
            routing_table = connection.execute(
                "SELECT to_regclass(%s) AS routing", (f"{repo.schema}.project_payload_stores",)
            ).fetchone()["routing"]
        # Older schemas used the shared hot store exclusively.
        store = context.hot_storage_for_project(args.project_id) if routing_table else context.hot_storage
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x") as out, repo.connect() as connection:
            connection.execute("SET TRANSACTION READ ONLY")
            connection.execute("SET LOCAL statement_timeout = '30s'")
            product_source = f"{repo.schema}.processing_recipe_logical_products"
            if connection.execute(
                "SELECT to_regclass(%s) AS source", (product_source,),
            ).fetchone()["source"] is None:
                product_source = f"{repo.schema}.processing_recipe_products"
            header = {
                "project_id": args.project_id, "preset_revision": args.preset_revision,
                "schema": repo.schema, "frames_per_asset": args.frames_per_asset,
                "planned_frame_count": len(rows), "jpeg_quality": 75,
                "zstd_level": 2, "opencv": cv2.__version__, "numpy": np.__version__,
                "zstd_sweep_levels": levels,
                "imagecodecs": imagecodecs.__version__, "zstandard": zstandard.__version__,
            }
            print(json.dumps(header), file=out)
            for index, row in enumerate(rows, start=1):
                products = frame_products(connection, product_source, args.project_id, row["id"])
                processed = products.pop("preprocessed")
                mask_rows = sorted(products.values(), key=lambda p: p["metadata"]["roi_index"])
                descriptors = [StoredArray.from_dict(p["descriptor"]) for p in (processed, *mask_rows)]
                frame, *masks = read_arrays(store, descriptors, trusted_metadata=True)
                result = evaluate(row, frame, mask_rows, masks, levels)
                provenance = {key: str(row[key]) for key in ("id", "job_id", "asset_id", "frame_id")}
                provenance.update(frame_index=row["frame_index"], source_encoding=descriptors[0].encoding,
                                  source_sha256=descriptors[0].sha256, options=row["settings"])
                print(json.dumps({"frame": provenance, "padding": result}), file=out, flush=True)
                if index == 1 or index % 10 == 0 or index == len(rows):
                    print(f"{index}/{len(rows)} frames complete", flush=True)
    finally:
        context.close()


if __name__ == "__main__":
    main()
