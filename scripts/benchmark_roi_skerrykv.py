#!/usr/bin/env python3
"""Measure Pelagia ROI write/read paths on fresh, isolated loopback SkerryKV stores."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import os
import secrets
import socket
from statistics import median, quantiles
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter, sleep

import benchmark_roi_storage as source

import cv2
import numpy as np

from Pelagia.processing.memory_recipe import _refine
from Pelagia.services.context import AppContext
from Pelagia.services.scientific_array_io import (
    ArrayEncoding, ProjectArrayStoragePolicy, StoredArray, read_array, read_arrays, write_arrays,
)
from Pelagia.storage.skerrykv import SkerryKVError, SkerryKVStore


class TimedStore(SkerryKVStore):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.requests = []

    def _put_batch(self, payloads, *, offset):
        start = perf_counter()
        result = super()._put_batch(payloads, offset=offset)
        self.requests.append(("batch PUT", len(payloads), perf_counter() - start))
        return result

    def _batch_get(self, batch, *, retain):
        start = perf_counter()
        yield from super()._batch_get(batch, retain=retain)
        self.requests.append(("batch GET", len(batch), perf_counter() - start))

    def _request(self, path, **kwargs):
        start = perf_counter()
        result = super()._request(path, **kwargs)
        if path.startswith("/v1/objects/"):
            self.requests.append(("object GET", 1, perf_counter() - start))
        return result


@contextmanager
def skerry(binary, directory):
    subprocess.run([binary, "init", "--path", str(directory)], check=True, capture_output=True)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    endpoint = f"http://127.0.0.1:{port}"
    token = secrets.token_hex(24)
    env = {**os.environ, "SKERRY_LISTEN": f"127.0.0.1:{port}",
           "SKERRY_ROOT": str(directory / "data"), "SKERRY_TOKEN": token}
    with (directory / "server.log").open("w+") as log:
        process = subprocess.Popen(
            [binary, "serve", "--config", str(directory / "config.toml")],
            env=env, stdout=log, stderr=subprocess.STDOUT,
        )
        store = TimedStore(endpoint, token=token, timeout_seconds=10)
        try:
            start = perf_counter()
            while True:
                try:
                    status = store.status(timeout_seconds=0.3)
                    if status.get("lifecycle") == "ready":
                        break
                except SkerryKVError:
                    pass
                if process.poll() is not None or perf_counter() - start > 15:
                    log.seek(0)
                    raise RuntimeError(f"Isolated SkerryKV did not start: {log.read()[-2000:]}")
                sleep(0.1)
            yield store
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


def load_crops(project, revision, frames_per_asset):
    context = AppContext.from_config()
    corpus = {}
    provenance = []
    try:
        repo = context.repository
        with repo.connect() as connection:
            connection.execute("SET TRANSACTION READ ONLY")
            connection.execute("SET LOCAL statement_timeout = '30s'")
            rows = source.select_frames(connection, repo.schema, project, revision, frames_per_asset)
            routing_table = connection.execute(
                "SELECT to_regclass(%s) AS routing", (f"{repo.schema}.project_payload_stores",)
            ).fetchone()["routing"]
        store = context.hot_storage_for_project(project) if routing_table else context.hot_storage
        with repo.connect() as connection:
            connection.execute("SET TRANSACTION READ ONLY")
            connection.execute("SET LOCAL statement_timeout = '30s'")
            for row in rows:
                origin = (row["preprocessing"] or {}).get("origin_in_source_pixels") or {}
                if (row["preprocessing"] or {}).get("crop_bbox") or any(origin.values()):
                    raise ValueError("ROI expansion requires full preprocessed frames.")
                products = source.frame_products(connection, repo.schema, project, row["id"])
                processed = products.pop("preprocessed")
                masks = sorted(products.values(), key=lambda p: p["metadata"]["roi_index"])
                if len(masks) != int(row["candidate_count"]):
                    raise ValueError(f"Incomplete seed products in checkpoint {row['id']}.")
                descriptors = [StoredArray.from_dict(p["descriptor"]) for p in (processed, *masks)]
                frame, *seeds = read_arrays(store, descriptors, trusted_metadata=True)
                if frame.ndim != 2 or frame.dtype != np.uint8:
                    raise ValueError("Expected a uint8 grayscale preprocessed frame.")
                provenance.append({"checkpoint_id": str(row["id"]), "frame_id": str(row["frame_id"]),
                                   "asset_id": str(row["asset_id"]), "frame_sha256": descriptors[0].sha256})
                for padding in (25, 50):
                    candidates = [source.crop_seed(p, seed, frame, row, padding)
                                  for p, seed in zip(masks, seeds, strict=True)]
                    refined = _refine(candidates, {**row["settings"], "method": "heuristic_v2b",
                                                   "allow_frame_expansion": True}, frame, crop_active=False)
                    cases = {
                        "candidate": [(c.transient_roi.copy(), c.transient_mask) for c in candidates],
                        "refined_padded": [(r.roi, r.refined_mask) for r in refined],
                        "refined_tight": [(image.copy(), mask.copy()) for image, mask in
                                          (source.tight(r, frame) for r in refined)],
                    }
                    for case, rois in cases.items():
                        if rois:
                            corpus.setdefault(f"{padding}/{case}", []).append(rois)
        return corpus, provenance
    finally:
        context.close()


def stats(values):
    return {
        "count": len(values), "total_ms": sum(values) * 1000,
        "median_ms": median(values) * 1000,
        "p95_ms": quantiles(values, n=100, method="inclusive")[94] * 1000 if len(values) > 1 else values[0] * 1000,
    }


def benchmark(store, frames, project, joint):
    jpeg, zstd = ArrayEncoding("jpg", 75), ArrayEncoding("zstd")
    roi = zstd if joint else jpeg
    policy = ProjectArrayStoragePolicy(project, jpeg, roi, roi, 1000, zstd, zstd)
    batches = []
    write_times = []
    write_io = []
    for frame in frames:
        start = perf_counter()
        if joint:
            arrays = ((np.stack(pair, axis=-1), "roi") for pair in frame)
        else:
            arrays = ((array, role) for image, mask in frame for array, role in ((image, "roi"), (mask, "mask")))
        store.requests.clear()
        batches.append(write_arrays(store, arrays, policy=policy))
        write_times.append(perf_counter() - start)
        write_io.append(sum(t for _, _, t in store.requests))
    descriptors = [d for frame in batches for d in frame]
    unique = {d.payload_ref: d.payload_byte_count for d in descriptors}

    # Read soon after writing, through the normal verified reader.
    read_times = []
    read_io = []
    individual_pairs = []
    for frame, refs in zip(frames, batches, strict=True):
        start = perf_counter()
        store.requests.clear()
        decoded = list(read_arrays(store, refs, trusted_metadata=True))
        read_times.append(perf_counter() - start)
        read_io.append(sum(t for _, _, t in store.requests))
        step = 1 if joint else 2
        for index, (image, mask) in enumerate(frame):
            offset = index * step
            if joint:
                equivalent = np.array_equal(decoded[offset][..., 0], image) and np.array_equal(decoded[offset][..., 1], mask)
            else:
                equivalent = decoded[offset].shape == image.shape and np.array_equal(decoded[offset + 1], mask)
            if not equivalent:
                raise ValueError("SkerryKV read failed the shape or pixel parity check.")
            individual_pairs.append(refs[offset:offset+step])

    # Sample standalone ROI reads across the same corpus with one GET per object.
    single_times = []
    single_io = []
    for refs in individual_pairs[::max(1, (len(individual_pairs) + 199) // 200)]:
        store.requests.clear()
        start = perf_counter()
        for descriptor in refs:
            read_array(store, descriptor, trusted_metadata=True)
        single_times.append(perf_counter() - start)
        single_io.append(sum(t for _, _, t in store.requests))
    return {
        "rois": len(individual_pairs), "objects": len(descriptors), "unique_objects": len(unique),
        "payload_bytes": sum(d.payload_byte_count for d in descriptors),
        "unique_payload_bytes": sum(unique.values()),
        "batch_write": stats(write_times), "batch_put_io": stats(write_io),
        "batch_read": stats(read_times), "batch_get_io": stats(read_io),
        "one_roi_read": stats(single_times), "one_roi_get_io": stats(single_io),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--preset-revision", required=True)
    parser.add_argument("--frames-per-asset", type=int, default=3)
    parser.add_argument("--skerry-bin", default="skerry")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.frames_per_asset < 1 or args.output.exists():
        parser.error("Choose a positive frame count and an unused output path.")
    cv2.setNumThreads(1)
    corpus, provenance = load_crops(args.project_id, args.preset_revision, args.frames_per_asset)
    print(f"Loaded {len(provenance)} paired frame fixtures", flush=True)
    report = {
        "project_id": args.project_id, "preset_revision": args.preset_revision,
        "skerry": subprocess.check_output([args.skerry_bin, "--version"], text=True).strip(),
        "frames": provenance, "results": {},
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x") as output:
        for index, (case, frames) in enumerate(corpus.items()):
            report["results"][case] = {}
            for joint in ((False, True) if index % 2 == 0 else (True, False)):
                label = "packed_zstd" if joint else "jpeg_and_mask"
                with TemporaryDirectory(prefix="pelagia-roi-skerry-") as directory:
                    with skerry(args.skerry_bin, Path(directory)) as store:
                        result = benchmark(store, frames, args.project_id, joint)
                print(f"{case} {label} complete ({result['rois']} ROIs)", flush=True)
                report["results"][case][label] = result
        print(json.dumps(report, indent=2), file=output)


if __name__ == "__main__":
    main()
