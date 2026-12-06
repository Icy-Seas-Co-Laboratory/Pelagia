"""One-shot, credential-free child for Explorer in-memory recipes.

This module is invoked only by :mod:`explorer_processing_preview`.  It reads a
small control document from stdin and writes one bounded JSON response to
stdout.  It never opens Pelagia storage, creates application context, or writes
intermediates to disk.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

import cv2
import numpy as np

from .explorer_processing_preview import MAX_INPUT_BYTES, MAX_RESPONSE_BYTES
from ..processing.recipe_fingerprints import stage_operation_keys
from .source_explorer_preview import ResolvedExplorerSource, SourceExplorerPreviewService


@dataclass(slots=True)
class _RenderBudget:
    """Cumulative response budget, including base64 expansion."""

    remaining: int

    def reserve(self, size: int) -> bool:
        if size > self.remaining:
            return False
        self.remaining -= size
        return True


@dataclass(slots=True)
class _WorkerCache:
    """One bounded session's worker-owned scientific arrays.

    Only the latest coherent operation chain is retained.  The parent reports
    this ownership honestly: terminating this worker evicts every entry.
    """

    source_key: str | None = None
    source_image: np.ndarray | None = None
    source_view: dict[str, Any] | None = None
    source_array_hash: str | None = None
    correction_request_key: str | None = None
    correction_artifacts: Any = None
    correction_provenance: dict[str, Any] | None = None
    correction_scientific_key: str | None = None
    preprocessing_key: str | None = None
    segmentation_key: str | None = None
    refinement_key: str | None = None
    result: Any = None


def _correction_bytes(artifacts: Any) -> int:
    if artifacts is None:
        return 0
    background = getattr(artifacts, "background", None)
    profile = getattr(artifacts, "flatfield_profile", None)
    return int(
        background.nbytes if background is not None
        else profile.nbytes if profile is not None
        else 0
    )


def _cache_resident_bytes(cache: _WorkerCache) -> int:
    """Account for the deepest chain and its independently retained field."""
    if cache.result is not None:
        resident = int(cache.result.array_bytes)
    elif cache.source_image is not None:
        resident = int(cache.source_image.nbytes)
    else:
        resident = 0
    return resident + _correction_bytes(cache.correction_artifacts)


_STAGE_ORDER = {"source": 0, "preprocessing": 1, "segmentation": 2, "roi_refinement": 3}
_PRODUCT_STAGE = {
    "source": "source",
    "preprocessed": "preprocessing",
    "threshold_mask": "segmentation",
    "augmented_mask": "segmentation",
    "candidates": "segmentation",
    "segmentation_frame": "segmentation",
    "refined_mask": "roi_refinement",
    "refinements": "roi_refinement",
}

# Explorer retains decoded arrays only in its sandbox.  This explicit policy
# distinguishes those transient inputs from production's project codec policy,
# while allowing the same upstream-stage key construction and invalidation
# rules to be exercised by both paths.
_EXPLORER_MEMORY_STORAGE_POLICY = {
    "representation": "explorer_in_memory_decoded_array_v1",
}


def _operation_key(kind: str, value: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        value, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(
        f"pelagia-explorer-{kind}:v1\0".encode("ascii") + encoded
    ).hexdigest()


def _source_operation_key(source: ResolvedExplorerSource) -> str:
    return _operation_key(
        "source", SourceExplorerPreviewService.source_snapshot(source),
    )


def _png_data_url(
    array: np.ndarray, *, maximum_bytes: int, budget: _RenderBudget,
) -> str | None:
    """Encode an exact display representation, declining oversized arrays."""
    image = np.asarray(array)
    if image.dtype not in (np.dtype("uint8"), np.dtype("uint16")):
        return None
    encoded_ok, encoded = cv2.imencode(".png", image)
    if not encoded_ok:
        return None
    payload = encoded.tobytes()
    if len(payload) > maximum_bytes:
        return None
    value = "data:image/png;base64," + base64.b64encode(payload).decode("ascii")
    return value if budget.reserve(len(value.encode("ascii"))) else None


def _origin(preprocessing: Mapping[str, Any]) -> dict[str, int]:
    origin = preprocessing.get("origin_in_source_pixels")
    if isinstance(origin, Mapping):
        return {"x": int(origin["x"]), "y": int(origin["y"])}
    crop_bbox = preprocessing.get("crop_bbox")
    if isinstance(crop_bbox, (tuple, list)) and len(crop_bbox) >= 2:
        return {"x": int(crop_bbox[0]), "y": int(crop_bbox[1])}
    return {"x": 0, "y": 0}


def _array_hash(array: np.ndarray) -> str:
    """Hash the exact decoded array, not the potentially multi-frame file."""
    value = np.ascontiguousarray(array)
    header = json.dumps({"dtype": str(value.dtype), "shape": list(value.shape)}, sort_keys=True).encode()
    return hashlib.sha256(b"pelagia-explorer-source-array:v1\0" + header + value.tobytes()).hexdigest()


def _resolved_source(document: Mapping[str, Any]) -> ResolvedExplorerSource:
    return ResolvedExplorerSource(
        path=Path(str(document["path"])),
        asset=dict(document["asset"]),
        frame_index=int(document["frame_index"]),
    )


def _correction_artifact(
    document: Mapping[str, Any] | None,
    *,
    main_source: ResolvedExplorerSource,
    main_image: np.ndarray,
    main_revision: Mapping[str, Any],
    main_array_hash: str,
    maximum_bytes: int,
    cache: _WorkerCache | None,
) -> tuple[Any, dict[str, Any] | None, str | None, bool]:
    """Generate one explicit mean field/profile without retaining support frames."""
    from ..processing.frame_preprocess import as_grayscale_array
    from ..processing.ingest_background import (
        finalize_mean_background,
        finalize_mean_flatfield_profile,
    )
    from ..processing.memory_recipe import InMemoryCorrectionArtifacts, InMemoryRecipeError

    if document is None:
        if cache is not None:
            cache.correction_request_key = None
            cache.correction_artifacts = None
            cache.correction_provenance = None
            cache.correction_scientific_key = None
        return InMemoryCorrectionArtifacts(), None, None, False

    method = document.get("method")
    axis = document.get("flatfield_axis")
    selection = dict(document.get("selection") or {})
    if method not in {"mean_background", "flatfield_profile"}:
        raise InMemoryRecipeError("Invalid correction_input method.")
    if method == "flatfield_profile" and (isinstance(axis, bool) or axis not in {0, 1}):
        raise InMemoryRecipeError("flatfield_profile requires an explicit axis of 0 or 1.")
    if method == "mean_background" and axis is not None:
        raise InMemoryRecipeError("mean_background cannot use a flatfield axis.")
    supports = document.get("support_frames")
    if not isinstance(supports, list) or not supports:
        raise InMemoryRecipeError("Correction generation requires explicit support frames.")

    resolved: list[tuple[ResolvedExplorerSource, dict[str, Any], dict[str, Any]]] = []
    request_frames: list[dict[str, Any]] = []
    for index, item in enumerate(supports):
        if not isinstance(item, Mapping):
            raise InMemoryRecipeError(f"Correction support frame {index} is invalid.")
        support = _resolved_source(dict(item.get("source") or {}))
        expectations = dict(item.get("expectations") or {})
        revision = SourceExplorerPreviewService.source_snapshot(support)
        expected_revision = expectations.get("source_revision")
        if expected_revision is not None and expected_revision != revision:
            raise InMemoryRecipeError(
                f"Correction support frame {index} differs from its saved source revision. "
                "Explicitly refresh the correction binding."
            )
        resolved.append((support, expectations, revision))
        request_frames.append({
            "source_revision": revision,
            "expected_source_array_hash": expectations.get("source_array_hash"),
        })
    target_gray = as_grayscale_array(main_image)
    target_shape = tuple(int(value) for value in target_gray.shape)
    target_dtype = target_gray.dtype
    request_key = _operation_key("correction-request", {
        "method": method,
        "flatfield_axis": axis,
        "support_frames": request_frames,
        "selection": selection,
        "target_dtype": str(target_dtype),
        "target_shape": list(target_shape),
        "algorithm_version": "production_mean_field_v1",
    })
    if (
        cache is not None
        and cache.correction_request_key == request_key
        and cache.correction_artifacts is not None
        and cache.correction_provenance is not None
        and cache.correction_scientific_key is not None
    ):
        actual_frames = list(cache.correction_provenance.get("support_frames") or [])
        if len(actual_frames) != len(resolved):
            raise InMemoryRecipeError("Cached correction provenance is incomplete.")
        for index, (_, expectations, _) in enumerate(resolved):
            expected_hash = expectations.get("source_array_hash")
            if expected_hash is not None and expected_hash != actual_frames[index].get("source_array_hash"):
                raise InMemoryRecipeError(
                    f"Correction support frame {index} pixels differ from its saved binding."
                )
        return (
            cache.correction_artifacts,
            dict(cache.correction_provenance),
            cache.correction_scientific_key,
            True,
        )

    accumulator: np.ndarray | None = None
    source_value_count = 0
    actual_frames: list[dict[str, Any]] = []
    window_decoder = None
    if selection.get("mode") == "centered_window":
        window_neighbors = [
            support
            for support, _, revision in resolved
            if not (
                revision == main_revision
                and str(support.asset.get("id")) == str(main_source.asset.get("id"))
                and support.frame_index == main_source.frame_index
            )
        ]
        window_decoder = iter(SourceExplorerPreviewService.decode_many(window_neighbors))
    for index, (support, expectations, revision) in enumerate(resolved):
        same_as_main = (
            revision == main_revision
            and str(support.asset.get("id")) == str(main_source.asset.get("id"))
            and support.frame_index == main_source.frame_index
        )
        if same_as_main:
            decoded = main_image
            source_array_hash = main_array_hash
            frame_count = None
            resolved_index = support.frame_index
        else:
            if window_decoder is not None:
                decoded_index, decoded_value = next(window_decoder)
                if decoded_index != support.frame_index:
                    raise InMemoryRecipeError("Centered correction window decoded out of order.")
                decoded, resolved_index, frame_count = decoded_value
            else:
                decoded, resolved_index, frame_count = SourceExplorerPreviewService.decode(support)
            if SourceExplorerPreviewService.source_snapshot(support) != revision:
                raise InMemoryRecipeError(
                    f"Correction support frame {index} changed while it was decoded; retry it."
                )
            source_array_hash = _array_hash(decoded)
        expected_hash = expectations.get("source_array_hash")
        if expected_hash is not None and expected_hash != source_array_hash:
            raise InMemoryRecipeError(
                f"Correction support frame {index} pixels differ from its saved binding."
            )
        gray = as_grayscale_array(decoded)
        if gray.dtype != target_dtype:
            raise InMemoryRecipeError(
                "Correction support frames and the preview source must have the same decoded dtype."
            )
        if method == "mean_background":
            if tuple(gray.shape) != target_shape:
                raise InMemoryRecipeError(
                    "Mean-background support frames and the preview source must have identical geometry."
                )
            if accumulator is None:
                accumulator_dtype = (
                    np.uint64 if np.issubdtype(gray.dtype, np.unsignedinteger)
                    else np.int64 if np.issubdtype(gray.dtype, np.signedinteger)
                    else np.float64
                )
                accumulator_bytes = int(np.prod(target_shape, dtype=np.int64)) * np.dtype(accumulator_dtype).itemsize
                if int(main_image.nbytes) + int(target_gray.nbytes) + accumulator_bytes > maximum_bytes:
                    raise InMemoryRecipeError(
                        "Mean-background accumulation exceeds the Explorer in-memory array budget."
                    )
                accumulator = np.zeros(target_shape, dtype=accumulator_dtype)
            accumulator += gray
            source_value_count += 1
        else:
            profile_dimension = 1 - int(axis)
            if gray.ndim != 2 or gray.shape[profile_dimension] != target_shape[profile_dimension]:
                raise InMemoryRecipeError(
                    "Flatfield support profile length does not match the preview source axis."
                )
            if accumulator is None:
                accumulator_bytes = int(target_shape[profile_dimension]) * np.dtype(np.float64).itemsize
                if int(main_image.nbytes) + int(target_gray.nbytes) + accumulator_bytes > maximum_bytes:
                    raise InMemoryRecipeError(
                        "Flatfield-profile accumulation exceeds the Explorer in-memory array budget."
                    )
                accumulator = np.zeros(target_shape[profile_dimension], dtype=np.float64)
            accumulator += np.sum(gray, axis=int(axis), dtype=np.float64)
            source_value_count += int(gray.shape[int(axis)])
        active_bytes = (
            int(main_image.nbytes) + int(target_gray.nbytes) + int(decoded.nbytes)
            + int(gray.nbytes) + int(accumulator.nbytes)
        )
        if active_bytes > maximum_bytes:
            raise InMemoryRecipeError(
                "Correction generation exceeds the Explorer in-memory array budget."
            )
        actual_frames.append({
            "registered_asset_id": str(support.asset["id"]),
            "registered_checksum": str(support.asset["checksum"]),
            "frame_index": int(resolved_index),
            "frame_count": frame_count,
            "source_revision": revision,
            "source_array_hash": source_array_hash,
            "correction_array_hash": _array_hash(gray),
            "dtype": str(gray.dtype),
            "shape": list(gray.shape),
        })
    assert accumulator is not None
    if method == "mean_background":
        artifact = finalize_mean_background(
            accumulator,
            value_count=len(actual_frames),
            source_dtype=target_dtype,
        )
        artifacts = InMemoryCorrectionArtifacts(background=artifact)
        algorithm = {
            "name": "arithmetic_mean_background",
            "version": "production_mean_field_v1",
            "source_frame_count": len(actual_frames),
        }
    else:
        artifact = finalize_mean_flatfield_profile(
            accumulator,
            source_value_count=source_value_count,
        )
        artifacts = InMemoryCorrectionArtifacts(
            flatfield_profile=artifact,
            flatfield_axis=int(axis),
        )
        algorithm = {
            "name": "axis_arithmetic_mean_profile",
            "version": "production_mean_field_v1",
            "flatfield_axis": int(axis),
            "source_frame_count": len(actual_frames),
            "source_value_count": source_value_count,
        }
    if int(main_image.nbytes) + int(target_gray.nbytes) + int(accumulator.nbytes) + int(artifact.nbytes) > maximum_bytes:
        raise InMemoryRecipeError("Generated correction exceeds the Explorer in-memory array budget.")
    provenance = {
        "method": method,
        "flatfield_axis": int(axis) if axis is not None else None,
        "selection": selection,
        "algorithm": algorithm,
        "support_frames": actual_frames,
        "artifact": {
            "sha256": _array_hash(artifact),
            "dtype": str(artifact.dtype),
            "shape": list(artifact.shape),
        },
    }
    scientific_key = _operation_key("correction", provenance)
    if cache is not None:
        cache.correction_request_key = request_key
        cache.correction_artifacts = artifacts
        cache.correction_provenance = dict(provenance)
        cache.correction_scientific_key = scientific_key
    return artifacts, provenance, scientific_key, False


def _candidate_view(record: Any, *, budget: _RenderBudget, include_renditions: bool = True) -> dict[str, Any]:
    value: dict[str, Any] = {
        "candidate_id": _candidate_identifier(record),
        "roi_index": int(record.roi_index),
        "bbox": {
            "x": int(record.bbox_x), "y": int(record.bbox_y),
            "w": int(record.bbox_w), "h": int(record.bbox_h),
        },
        "crop_bbox": {
            "x": int(record.crop_bbox_x if record.crop_bbox_x is not None else record.bbox_x),
            "y": int(record.crop_bbox_y if record.crop_bbox_y is not None else record.bbox_y),
            "w": int(record.crop_bbox_w if record.crop_bbox_w is not None else record.bbox_w),
            "h": int(record.crop_bbox_h if record.crop_bbox_h is not None else record.bbox_h),
        },
        "area": float(record.area),
        "perimeter": float(record.perimeter),
        "coordinate_space": "processed_frame_pixels_with_source_origin",
    }
    if not include_renditions:
        return value
    roi = getattr(record, "transient_roi", None)
    mask = getattr(record, "transient_mask", None)
    # Candidate rendering is optional presentation data.  Measurements and
    # geometry remain present when an individual crop exceeds its budget.
    if roi is not None:
        encoded = _png_data_url(roi, maximum_bytes=1 * 1024 * 1024, budget=budget)
        if encoded is not None:
            value["roi_data_url"] = encoded
        else:
            value["roi_presentation_reason"] = "render_budget_or_dtype_unsupported"
    else:
        value["roi_presentation_reason"] = "transient_roi_unavailable"
    if mask is not None:
        encoded = _png_data_url(mask, maximum_bytes=1 * 1024 * 1024, budget=budget)
        if encoded is not None:
            value["mask_data_url"] = encoded
        else:
            value["mask_presentation_reason"] = "render_budget_or_dtype_unsupported"
    else:
        value["mask_presentation_reason"] = "transient_mask_unavailable"
    return value


def _bbox_view(bbox: tuple[int, int, int, int]) -> dict[str, int]:
    """Serialize the production xywh tuple without changing coordinate space."""
    return {"x": int(bbox[0]), "y": int(bbox[1]), "w": int(bbox[2]), "h": int(bbox[3])}


def _candidate_identifier(record: Any) -> str:
    """Use the production detection identity, never response-list position."""
    return str(record.id or f"{record.frame_id}:{int(record.roi_index)}")


def _aligned_candidate_mask(
    refinement: Any, *, refinement_crop_bbox: tuple[int, int, int, int],
) -> tuple[np.ndarray, tuple[int, int, int, int]]:
    """Align the actual candidate support into the final refinement crop."""
    candidate = (np.asarray(refinement.candidate_mask) > 0).astype(np.uint8) * 255
    refined = np.asarray(refinement.refined_mask)
    if candidate.ndim != 2 or refined.ndim != 2:
        raise ValueError("Candidate and refined masks must be two-dimensional.")
    final_x, final_y, final_w, final_h = (int(value) for value in refinement_crop_bbox)
    if refined.shape != (final_h, final_w):
        raise ValueError("Refinement mask shape does not match its final crop bounding box.")
    record = refinement.candidate_detection
    candidate_x = int(record.crop_bbox_x if record.crop_bbox_x is not None else record.bbox_x)
    candidate_y = int(record.crop_bbox_y if record.crop_bbox_y is not None else record.bbox_y)
    # Array dimensions are the actual support geometry. Persisted crop width and
    # height are not allowed to stretch or resample scientific mask pixels.
    candidate_bbox = (candidate_x, candidate_y, int(candidate.shape[1]), int(candidate.shape[0]))
    aligned = np.zeros(refined.shape, dtype=np.uint8)
    x0, y0 = max(candidate_x, final_x), max(candidate_y, final_y)
    x1 = min(candidate_x + candidate.shape[1], final_x + final_w)
    y1 = min(candidate_y + candidate.shape[0], final_y + final_h)
    if x1 > x0 and y1 > y0:
        aligned[y0 - final_y:y1 - final_y, x0 - final_x:x1 - final_x] = candidate[
            y0 - candidate_y:y1 - candidate_y, x0 - candidate_x:x1 - candidate_x
        ]
    if int(np.count_nonzero(aligned)) != int(np.count_nonzero(candidate)):
        raise ValueError("Final refinement crop does not contain the complete candidate support.")
    return np.ascontiguousarray(aligned), candidate_bbox


def _refinement_relationships(refinement: Any) -> dict[str, Any]:
    """Serialize only production-recorded lineage plus labeled component evidence."""
    metadata = dict(refinement.metadata or {})
    candidate_metadata = dict(refinement.candidate_detection.metadata or {})
    assessment = metadata.get("split_merge_assessment")
    assessment = dict(assessment) if isinstance(assessment, Mapping) else {}
    children = metadata.get("residual_discovery_children")
    child_ids = [
        str(item["candidate_detection_id"])
        for item in children if isinstance(item, Mapping) and item.get("candidate_detection_id")
    ] if isinstance(children, list) else []
    consumed = metadata.get("overlap_reconciliation_consumed")
    consumed_records = [dict(item) for item in consumed if isinstance(item, Mapping)] if isinstance(consumed, list) else []
    merged_ids = [
        str(item["candidate_detection_id"])
        for item in consumed_records if item.get("candidate_detection_id")
    ]
    parent_id = (
        metadata.get("split_from_candidate_detection_id")
        or candidate_metadata.get("split_from_candidate_detection_id")
    )
    value: dict[str, Any] = {
        "split_child_candidate_ids": child_ids,
        "merged_candidate_ids": merged_ids,
        "component_evidence_kind": "within_roi_component_counts_not_lineage",
        "candidate_component_count": assessment.get("candidate_component_count"),
        "refined_component_count": assessment.get("refined_component_count"),
        "overlap_reconciliation_action": metadata.get("overlap_reconciliation_action"),
    }
    if parent_id is not None:
        value["split_parent_candidate_id"] = str(parent_id)
    if parent_id is not None or child_ids:
        value["split_relationship_kind"] = "recorded_residual_discovery"
    if metadata.get("residual_generation") is not None:
        value["residual_generation"] = int(metadata["residual_generation"])
    if metadata.get("residual_component_index") is not None:
        value["residual_component_index"] = int(metadata["residual_component_index"])
    if consumed_records:
        value["merge_relationship_kind"] = "recorded_overlap_reconciliation_consumption"
        value["recorded_merge_evidence"] = consumed_records
    return value


def _refinement_view(refinement: Any, *, budget: _RenderBudget) -> dict[str, Any]:
    """Expose the actual in-memory refinement, using production measurements."""
    from ..processing.detection_refinement import refinement_measurements

    measurements = refinement_measurements(refinement)
    candidate_id = _candidate_identifier(refinement.candidate_detection)
    crop_bbox = tuple(int(item) for item in measurements["crop_bbox"])
    candidate_mask, candidate_crop_bbox = _aligned_candidate_mask(
        refinement, refinement_crop_bbox=crop_bbox,
    )
    refined_mask = (np.asarray(refinement.refined_mask) > 0)
    candidate_foreground = candidate_mask > 0
    retained = candidate_foreground & refined_mask
    added = (~candidate_foreground) & refined_mask
    removed = candidate_foreground & (~refined_mask)
    # OpenCV encodes four-channel input as BGRA. These byte values therefore
    # decode in browsers as exact opaque green (added) and red (removed).
    change_overlay = np.zeros((*refined_mask.shape, 4), dtype=np.uint8)
    change_overlay[added] = (0, 255, 0, 255)
    change_overlay[removed] = (0, 0, 255, 255)
    value: dict[str, Any] = {
        "candidate_id": candidate_id,
        "refinement_id": f"refinement:{candidate_id}",
        "roi_index": int(refinement.candidate_detection.roi_index),
        "bbox": _bbox_view(measurements["bbox"]),
        "crop_bbox": _bbox_view(crop_bbox),
        "candidate_crop_bbox": _bbox_view(candidate_crop_bbox),
        "method": str(refinement.method),
        "coordinate_space": "processed_frame_pixels_with_source_origin",
        "mask_change": {
            "baseline_kind": "primary_candidate_mask",
            "candidate_pixels": int(np.count_nonzero(candidate_foreground)),
            "refined_pixels": int(np.count_nonzero(refined_mask)),
            "added_pixels": int(np.count_nonzero(added)),
            "removed_pixels": int(np.count_nonzero(removed)),
            "unchanged_foreground_pixels": int(np.count_nonzero(retained)),
        },
        "relationships": _refinement_relationships(refinement),
        **{
            key: measurements[key]
            for key in (
                "area", "perimeter", "major_axis_length", "minor_axis_length",
                "min_gray_value", "mean_gray_value", "centroid_x", "centroid_y",
                "major_axis_center_x", "major_axis_center_y",
                "major_axis_orientation_degrees", "major_axis_direction_degrees",
            )
        },
    }
    # Preserve the primary scientific image before spending the shared response
    # budget on derived overlays and alternate mask views.
    roi = _png_data_url(refinement.roi, maximum_bytes=1 * 1024 * 1024, budget=budget)
    change = _png_data_url(change_overlay, maximum_bytes=1 * 1024 * 1024, budget=budget)
    candidate_render = _png_data_url(candidate_mask, maximum_bytes=1 * 1024 * 1024, budget=budget)
    mask = _png_data_url(refinement.refined_mask, maximum_bytes=1 * 1024 * 1024, budget=budget)
    if change is not None:
        value["change_overlay_data_url"] = change
    else:
        value["change_overlay_presentation_reason"] = "render_budget_or_dtype_unsupported"
    if candidate_render is not None:
        value["candidate_mask_data_url"] = candidate_render
    else:
        value["candidate_mask_presentation_reason"] = "render_budget_or_dtype_unsupported"
    if roi is not None:
        value["roi_data_url"] = roi
    else:
        value["roi_presentation_reason"] = "render_budget_or_dtype_unsupported"
    if mask is not None:
        value["mask_data_url"] = mask
    else:
        value["mask_presentation_reason"] = "render_budget_or_dtype_unsupported"
    return value


def _refinement_population(candidates: list[Any], refinements: list[Any]) -> dict[str, Any]:
    """Account for every original candidate without inventing lineage."""
    candidate_ids = [_candidate_identifier(item) for item in candidates]
    refined_ids = [_candidate_identifier(item.candidate_detection) for item in refinements]
    if len(set(candidate_ids)) != len(candidate_ids) or len(set(refined_ids)) != len(refined_ids):
        raise ValueError("Explorer refinement population contains duplicate candidate identities.")
    consumed_ids: list[str] = []
    synthetic_ids: list[str] = []
    for refinement in refinements:
        if bool((refinement.metadata or {}).get("synthetic_candidate")):
            synthetic_ids.append(_candidate_identifier(refinement.candidate_detection))
        consumed = (refinement.metadata or {}).get("overlap_reconciliation_consumed")
        if isinstance(consumed, list):
            for item in consumed:
                if isinstance(item, Mapping) and item.get("candidate_detection_id") is not None:
                    value = str(item["candidate_detection_id"])
                    if value not in consumed_ids:
                        consumed_ids.append(value)
    accounted = set(refined_ids) | set(consumed_ids)
    unresolved = [candidate_id for candidate_id in candidate_ids if candidate_id not in accounted]
    return {
        "candidate_count": len(candidate_ids),
        "returned_refinement_count": len(refinements),
        "synthetic_refinement_count": len(synthetic_ids),
        "recorded_consumed_candidate_count": len(consumed_ids),
        "unresolved_candidate_count": len(unresolved),
        "unresolved_candidate_ids": unresolved,
        "status": "complete" if not unresolved else "partial_unresolved",
    }


def _refined_composite(refinements: list[Any], *, shape: tuple[int, int], origin: Mapping[str, int]) -> np.ndarray:
    """Place actual refined masks into the processed frame without clipping.

    Frame expansion is not supported by the in-memory recipe.  A refinement
    outside this preview's processed-frame extent is therefore an invariant
    failure, rather than a reason to silently move or crop scientific output.
    """
    composite = np.zeros(shape, dtype=np.uint8)
    origin_x, origin_y = int(origin["x"]), int(origin["y"])
    for refinement in refinements:
        crop_bbox = refinement.crop_bbox
        if crop_bbox is None:
            raise ValueError("Refinement result did not include its crop bounding box.")
        x, y, width, height = (int(value) for value in crop_bbox)
        local_x, local_y = x - origin_x, y - origin_y
        mask = np.asarray(refinement.refined_mask)
        if mask.shape[:2] != (height, width):
            raise ValueError("Refinement mask shape does not match its crop bounding box.")
        if local_x < 0 or local_y < 0 or local_x + width > shape[1] or local_y + height > shape[0]:
            raise ValueError("Refinement crop lies outside the processed preview frame.")
        composite[local_y:local_y + height, local_x:local_x + width] = np.maximum(
            composite[local_y:local_y + height, local_x:local_x + width],
            (mask > 0).astype(np.uint8) * 255,
        )
    return composite


def _run(
    document: Mapping[str, Any], *, cache: _WorkerCache | None = None,
) -> dict[str, Any]:
    from ..processing.memory_recipe import (
        InMemoryRecipeError,
        execute_in_memory_recipe,
        memory_recipe_capabilities,
    )

    limits = dict(document.get("limits") or {})
    source_document = dict(document["source"])
    source = ResolvedExplorerSource(
        path=Path(str(source_document["path"])),
        asset=dict(source_document["asset"]),
        frame_index=int(source_document["frame_index"]),
    )
    settings = dict(document.get("settings") or {})
    correction_document = document.get("correction_input")
    if correction_document is not None and not isinstance(correction_document, Mapping):
        raise InMemoryRecipeError("correction_input must be an object.")
    execution = dict(document.get("execution") or {})
    target_product = execution.get("target_product")
    target_stage = execution.get("target_stage")
    render_max_edge = execution.get("render_max_edge")
    if render_max_edge is not None and (
        isinstance(render_max_edge, bool) or not isinstance(render_max_edge, int)
        or not 32 <= render_max_edge <= 1024
    ):
        raise InMemoryRecipeError("render_max_edge must be an integer from 32 through 1024.")
    if render_max_edge is not None and target_stage not in {None, "source"}:
        raise InMemoryRecipeError("render_max_edge is only valid for source display renditions.")
    if target_product is not None and target_product not in _PRODUCT_STAGE:
        raise InMemoryRecipeError(f"Unsupported target product {target_product!r}.")
    if target_stage is None:
        target_stage = _PRODUCT_STAGE.get(target_product)
    if target_stage is None:
        target_stage = (
            "roi_refinement" if "roi_refinement" in settings else
            "segmentation" if "segmentation" in settings else "preprocessing"
        )
    if target_stage not in _STAGE_ORDER:
        raise InMemoryRecipeError(f"Unsupported target stage {target_stage!r}.")
    if target_product is not None and (
        _STAGE_ORDER[_PRODUCT_STAGE[target_product]] > _STAGE_ORDER[target_stage]
    ):
        raise InMemoryRecipeError(
            f"Target product {target_product!r} requires stage "
            f"{_PRODUCT_STAGE[target_product]!r}."
        )

    capability = (
        memory_recipe_capabilities(
            settings,
            correction_artifacts_bound=correction_document is not None,
        )
        if settings else []
    )
    unsupported = [
        item for item in capability
        if not item.get("supported")
        and _STAGE_ORDER.get(str(item.get("stage")), 99) <= _STAGE_ORDER[target_stage]
    ]
    if unsupported:
        reasons = "; ".join(str(item.get("reason") or item["stage"]) for item in unsupported)
        raise InMemoryRecipeError(reasons)

    source_revision = SourceExplorerPreviewService.source_snapshot(source)
    expectations = dict(document.get("expectations") or {})
    expected_revision = expectations.get("source_revision")
    if expected_revision is not None and expected_revision != source_revision:
        raise InMemoryRecipeError(
            "The registered source revision differs from this experiment's saved input. "
            "Explicitly refresh the input binding before using changed source content."
        )
    source_key = _operation_key("source", source_revision)
    source_reused = bool(cache is not None and cache.source_key == source_key)
    if source_reused:
        assert cache is not None and cache.source_image is not None
        assert cache.source_view is not None and cache.source_array_hash is not None
        image = cache.source_image
        source_view = dict(cache.source_view)
        source_array_hash = cache.source_array_hash
    else:
        # The only filesystem operation in this child: its server-authorized
        # registered source adapter decodes one requested frame exactly once.
        image, index, count = SourceExplorerPreviewService.decode(source)
        source_view = SourceExplorerPreviewService.describe(
            source, image=image, frame_index=index, frame_count=count,
        )
        if _source_operation_key(source) != source_key:
            raise InMemoryRecipeError(
                "Registered source changed while its preview frame was being decoded; retry it."
            )
        source_array_hash = _array_hash(image)

    expected_hash = expectations.get("source_array_hash")
    if expected_hash is not None and expected_hash != source_array_hash:
        raise InMemoryRecipeError(
            "Decoded source pixels differ from this experiment's saved input. "
            "Explicitly refresh the input binding before using changed source content."
        )
    source_scientific_key = _operation_key("source-array", {
        "source_revision": source_revision,
        "decoded_array_hash": source_array_hash,
        "dtype": str(image.dtype),
        "shape": list(image.shape),
    })

    per_stage = int(limits["max_stage_bytes"])
    render_budget = _RenderBudget(int(limits["max_response_bytes"]) - 1 * 1024 * 1024)
    if target_stage == "source":
        display_image = image
        if render_max_edge is not None and max(image.shape[:2]) > render_max_edge:
            scale = render_max_edge / max(image.shape[:2])
            display_image = cv2.resize(
                image,
                (max(1, round(image.shape[1] * scale)), max(1, round(image.shape[0] * scale))),
                interpolation=cv2.INTER_AREA,
            )
        rendered = _png_data_url(display_image, maximum_bytes=per_stage, budget=render_budget)
        stage = {
            "id": "source", "label": "Source", "available": rendered is not None,
            "image_data_url": rendered, "width_px": int(display_image.shape[1]),
            "height_px": int(display_image.shape[0]), "coordinate_space": "source_pixels",
            "status": "current",
            "presentation_reason": None if rendered is not None else "render_budget_exceeded",
        }
        if cache is not None:
            cache.source_key = source_key
            cache.source_image = image
            cache.source_view = dict(source_view)
            cache.source_array_hash = source_array_hash
            if not source_reused:
                cache.preprocessing_key = cache.segmentation_key = cache.refinement_key = None
                cache.result = None
        return {
            "source": source_view,
            "preview": {
                "stages": [stage], "candidates": [], "refinements": [],
                "counts": {}, "timings_ms": {}, "array_bytes": int(image.nbytes),
                "effective_preprocessing": {},
                "coordinate_system": {
                    "source": "source_pixels",
                    "processed": "processed_frame_pixels_with_source_origin",
                    "origin_in_source_pixels": {"x": 0, "y": 0},
                },
                "status": "current", "status_reason": None,
                "layers": {
                    "candidates": {"status": "not_requested", "count": 0},
                    "refined": {"status": "not_requested", "count": 0},
                },
            },
            "capabilities": capability,
            "source_array_hash": source_array_hash,
            "source_revision": source_revision,
            "reuse": {
                "source": source_reused, "preprocessing": False,
                "segmentation": False, "roi_refinement": False,
                "operation_keys": {"source": source_scientific_key},
            },
            "resident_cache_bytes": (
                _cache_resident_bytes(cache) if cache is not None else int(image.nbytes)
            ),
        }

    if "preprocessing" not in settings:
        raise InMemoryRecipeError("Target processing stage requires preprocessing settings.")
    preprocessing_mode = settings["preprocessing"].get("correction_mode")
    if correction_document is not None and correction_document.get("method") != preprocessing_mode:
        raise InMemoryRecipeError(
            "correction_input method must match preprocessing correction_mode."
        )
    correction_artifacts, correction_provenance, correction_scientific_key, correction_reused = (
        _correction_artifact(
            correction_document,
            main_source=source,
            main_image=image,
            main_revision=source_revision,
            main_array_hash=source_array_hash,
            maximum_bytes=int(limits["max_array_bytes"]),
            cache=cache,
        )
    )
    recipe_budget = int(limits["max_array_bytes"]) - _correction_bytes(correction_artifacts)
    if recipe_budget < 1:
        raise InMemoryRecipeError(
            "Correction artifact leaves no in-memory budget for the Explorer recipe."
        )
    # Keep the Explorer-only source/correction cache keys above (they express
    # decoded-frame/session lifetime), but use the production stage-key chain
    # for scientific processing.  Thus a parameter edit invalidates exactly
    # its downstream sandbox arrays just as it does a durable recipe stage.
    stage_keys = stage_operation_keys(
        source_binding={
            "source_revision": source_revision,
            "decoded_array_sha256": source_array_hash,
            "dtype": np.dtype(image.dtype).str,
            "shape": list(image.shape),
            "scientific_metadata": {
                "source_foreground_polarity": source_view.get("source_foreground_polarity"),
                "source_scan_mode": source_view.get("source_scan_mode"),
                "line_scan_geometry": source_view.get("line_scan_geometry"),
            },
        },
        settings=settings,
        storage_policy=_EXPLORER_MEMORY_STORAGE_POLICY,
        correction_binding={"operation_key": correction_scientific_key},
    )
    preprocessing_key = stage_keys["preprocessing"]
    segmentation_key = None
    if _STAGE_ORDER[target_stage] >= _STAGE_ORDER["segmentation"]:
        if "segmentation" not in settings:
            raise InMemoryRecipeError("Target segmentation stage is not configured.")
        segmentation_key = stage_keys["segmentation"]
    refinement_key = None
    if target_stage == "roi_refinement":
        if "roi_refinement" not in settings:
            raise InMemoryRecipeError("Target refinement stage is not configured.")
        refinement_key = stage_keys["roi_refinement"]

    resident = cache.result if cache is not None else None
    preprocessing_reused = bool(
        resident is not None and cache.preprocessing_key == preprocessing_key
    )
    segmentation_reused = bool(
        resident is not None and segmentation_key is not None
        and cache.segmentation_key == segmentation_key
    )
    refinement_reused = bool(
        resident is not None and refinement_key is not None
        and cache.refinement_key == refinement_key
    )
    upstream_view_reused = bool(
        resident is not None and (
            (target_stage == "preprocessing" and preprocessing_reused)
            or (target_stage == "segmentation" and segmentation_reused)
        )
    )
    if refinement_reused or upstream_view_reused:
        # Rendering is read-only; returning the resident object is safe.
        result = resident
    else:
        result = execute_in_memory_recipe(
            image,
            settings,
            source_metadata=source_view,
            correction_artifacts=correction_artifacts,
            max_candidates=limits.get("max_candidates"),
            max_total_bytes=recipe_budget,
            target_stage=target_stage,
            reuse_preprocessing=resident if preprocessing_reused and not segmentation_reused else None,
            reuse_segmentation=resident if segmentation_reused else None,
        )
        if cache is not None:
            cache.result = result
            cache.preprocessing_key = preprocessing_key
            cache.segmentation_key = segmentation_key
            cache.refinement_key = refinement_key
            # Share the result's immutable source copy instead of retaining a
            # second decoded full-frame allocation.
            cache.source_image = result.source
    if cache is not None:
        cache.source_key = source_key
        cache.source_view = dict(source_view)
        cache.source_array_hash = source_array_hash

    origin = _origin(result.effective_preprocessing)
    stages: list[dict[str, Any]] = []
    stage_values: list[tuple[str, str, np.ndarray | None, str]] = [
        ("source", "Source", result.source, "source_pixels"),
        ("preprocessed", "Preprocessed", result.preprocessed, "processed_frame_pixels_with_source_origin"),
        ("threshold_mask", "Threshold mask", result.threshold_mask, "processed_frame_pixels_with_source_origin"),
        ("augmented_mask", "Augmented mask", result.augmented_mask, "processed_frame_pixels_with_source_origin"),
    ]
    if "roi_refinement" in result.stages_run:
        stage_values.append((
            "refined_mask", "Refined mask",
            _refined_composite(
                list(result.refinements), shape=result.preprocessed.shape[:2], origin=origin,
            ),
            "processed_frame_pixels_with_source_origin",
        ))
    for stage_id, label, array, coordinate_space in stage_values:
        if array is None:
            continue
        if _STAGE_ORDER[_PRODUCT_STAGE[stage_id]] > _STAGE_ORDER[target_stage]:
            continue
        if target_product == "segmentation_frame":
            if stage_id not in {"preprocessed", "threshold_mask", "augmented_mask"}:
                continue
        elif target_product is not None and stage_id != target_product:
            continue
        rendered = _png_data_url(array, maximum_bytes=per_stage, budget=render_budget)
        stage_completed_zero = (
            stage_id == "refined_mask" and len(result.refinements) == 0
        )
        stages.append({
            "id": stage_id, "label": label, "available": rendered is not None,
            "image_data_url": rendered, "width_px": int(array.shape[1]),
            "height_px": int(array.shape[0]), "coordinate_space": coordinate_space,
            "status": "completed_zero" if stage_completed_zero else "current",
            "presentation_reason": None if rendered is not None else "render_budget_exceeded",
        })
    candidates = (
        [
            _candidate_view(
                record, budget=render_budget,
                include_renditions=target_product not in {"segmentation_frame", "refinements"},
            )
            for record in result.candidates
        ]
        if (
            _STAGE_ORDER[target_stage] >= _STAGE_ORDER["segmentation"]
            and target_product in {None, "candidates", "segmentation_frame", "refinements"}
        ) else []
    )
    refinements = (
        [_refinement_view(refinement, budget=render_budget) for refinement in result.refinements]
        if target_stage == "roi_refinement" and target_product in {None, "refinements"} else []
    )
    population_count = (
        len(result.refinements) if target_stage == "roi_refinement"
        else len(result.candidates) if target_stage == "segmentation"
        else None
    )
    completed_zero = population_count == 0 if population_count is not None else False
    visible_counts = dict(result.stage_counts)
    visible_timings = dict(result.stage_durations_ms)
    if target_stage == "preprocessing":
        visible_counts = {}
        visible_timings = {
            key: value for key, value in visible_timings.items()
            if key == "preprocessing"
        }
    elif target_stage == "segmentation":
        visible_counts.pop("refined_detection_count", None)
        visible_timings.pop("roi_refinement", None)
    preview = {
        "stages": stages,
        "candidates": candidates,
        "refinements": refinements,
        "counts": visible_counts,
        "timings_ms": visible_timings,
        "array_bytes": int(result.array_bytes),
        "effective_preprocessing": result.effective_preprocessing,
        "coordinate_system": {
            "source": "source_pixels",
            "processed": "processed_frame_pixels_with_source_origin",
            "origin_in_source_pixels": origin,
        },
        "status": "completed_zero" if completed_zero else "current",
        "status_reason": (
            f"{target_stage} completed with zero scientific results."
            if completed_zero else None
        ),
        "layers": {
            "candidates": {
                "status": (
                    "not_requested" if _STAGE_ORDER[target_stage] < _STAGE_ORDER["segmentation"]
                    else "completed_zero" if len(result.candidates) == 0 else "current"
                ),
                "count": (
                    len(result.candidates)
                    if _STAGE_ORDER[target_stage] >= _STAGE_ORDER["segmentation"] else 0
                ),
            },
            "refined": {
                "status": (
                    "not_requested" if target_stage != "roi_refinement"
                    else "completed_zero" if len(result.refinements) == 0 else "current"
                ),
                "count": len(result.refinements) if target_stage == "roi_refinement" else 0,
            },
        },
    }
    if target_stage == "roi_refinement":
        preview["refinement_population"] = _refinement_population(
            list(result.candidates), list(result.refinements),
        )
    return {
        "source": source_view,
        "preview": preview,
        "capabilities": capability,
        "source_array_hash": source_array_hash,
        "source_revision": source_revision,
        "correction_input": correction_provenance,
        "reuse": {
            "source": source_reused,
            "correction": correction_reused,
            "preprocessing": preprocessing_reused,
            "segmentation": segmentation_reused,
            "roi_refinement": refinement_reused,
            "operation_keys": {
                key: value for key, value in {
                    "source": source_scientific_key,
                    "correction": correction_scientific_key,
                    "preprocessing": preprocessing_key,
                    "segmentation": segmentation_key, "roi_refinement": refinement_key,
                }.items() if value is not None
            },
        },
        "resident_cache_bytes": (
            _cache_resident_bytes(cache)
            if cache is not None
            else int(result.array_bytes) + _correction_bytes(correction_artifacts)
        ),
    }
def _response_for_payload(payload: bytes, *, cache: _WorkerCache | None) -> bytes:
    if len(payload) > MAX_INPUT_BYTES:
        response = {"ok": False, "error": "Explorer preview control message exceeded its 1 MiB budget."}
    else:
        try:
            document = json.loads(payload)
            if not isinstance(document, dict):
                raise ValueError("Explorer preview control message must be an object.")
            response = {"ok": True, "result": _run(document, cache=cache)}
        except Exception as exc:
            response = {"ok": False, "error": str(exc)}
    encoded = json.dumps(response, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(encoded) > MAX_RESPONSE_BYTES:
        encoded = json.dumps({
            "ok": False,
            "error": "Explorer preview response exceeded its 64 MiB transport budget.",
        }).encode("utf-8")
    return encoded


def main() -> int:
    # The parent uses an allowlist, and the worker further removes accidental
    # inherited environment values before importing scientific code.
    allowed = {key: value for key, value in os.environ.items() if key in {
        "PATH", "LANG", "LC_ALL", "LC_CTYPE", "SYSTEMROOT", "WINDIR",
        "OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS",
        "NUMEXPR_NUM_THREADS", "OPENCV_FOR_THREADS_NUM", "PYTHONNOUSERSITE",
        "PYTHONDONTWRITEBYTECODE",
    }}
    os.environ.clear()
    os.environ.update(allowed)
    if "--persistent" in sys.argv[1:]:
        cache = _WorkerCache()
        while True:
            payload = sys.stdin.buffer.readline(MAX_INPUT_BYTES + 2)
            if not payload:
                break
            if not payload.endswith(b"\n") and len(payload) > MAX_INPUT_BYTES:
                encoded = _response_for_payload(payload, cache=cache)
            else:
                encoded = _response_for_payload(payload.rstrip(b"\n"), cache=cache)
            sys.stdout.buffer.write(encoded + b"\n")
            sys.stdout.buffer.flush()
    else:
        payload = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        sys.stdout.buffer.write(_response_for_payload(payload, cache=None))
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised through the service
    raise SystemExit(main())
