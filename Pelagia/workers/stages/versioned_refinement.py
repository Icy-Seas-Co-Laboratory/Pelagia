"""Execute an immutable generation of identity ROI refinements."""

from __future__ import annotations

from ...storage.blob_store import project_hot_store

from collections.abc import Mapping, Sequence
from math import prod
import re
from typing import Any

import numpy as np

from ...domain import DetectionRecord, PipelineStage
from ...processing.array_records import ArrayBackedDetectionRecord
from ...processing.roi_codec import roi_plane_dtype, roi_plane_index
from ...services.scientific_array_io import StoredArray, read_roi_pair
from ...processing.detection_refinement import RoiRefinementOptions, identity_refine_detections
from ...services.context import AppContext
from ...services.refinement_runs import VERSIONED_REFINEMENT_FROZEN_SETTINGS
from ...storage.postgres import RefinementPublicationLeaseLost
from ...storage.refinement_generations import (
    PreparedRefinementOutput,
    RefinementGenerationRepository,
)
from ..progress import JobLeaseLost, JobProgressReporter


# Generation outputs must not depend on a mutable project storage policy.
FROZEN_ROI_ENCODING = str(VERSIONED_REFINEMENT_FROZEN_SETTINGS["output"]["roi_encoding"])
FROZEN_MASK_ENCODING = str(VERSIONED_REFINEMENT_FROZEN_SETTINGS["output"]["mask_encoding"])
FROZEN_IDENTITY_OPTIONS = RoiRefinementOptions(
    **dict(VERSIONED_REFINEMENT_FROZEN_SETTINGS["identity_options"]),
)
FROZEN_REFERENCE_PATTERN = re.compile(r"^[0-9a-f]{64}$")
MAX_FROZEN_ARRAY_BYTES = 64 * 1024 * 1024
MAX_FROZEN_DECODED_BYTES = 64 * 1024 * 1024
MAX_FROZEN_BATCH_DECODED_BYTES = 16 * 1024 * 1024
MAX_FROZEN_BATCH_INPUTS = 128
_FROZEN_ARRAY_ENCODINGS = {
    "raw": "raw_ndarray_c_order",
    "zstd": "zstd_ndarray_c_order",
}


def _required_identifier(value: object, *, field: str) -> str:
    if value is None or not str(value).strip():
        raise ValueError(f"Versioned ROI refinement job requires {field}.")
    return str(value)


def _hot_store(context: AppContext, project_id: str) -> Any:
    repository_store = None if context.repository is None else project_hot_store(context.repository, project_id)
    store = repository_store or context.hot_storage
    if store is None:
        raise RuntimeError("Versioned ROI refinement requires configured hot object storage.")
    if not callable(getattr(store, "get_store", None)) or not callable(getattr(store, "put_store", None)):
        raise RuntimeError(
            "Versioned ROI refinement requires a content-addressed hot store with get_store and put_store."
        )
    return store


def _expected_array_bytes(record: Mapping[str, Any], *, field: str, candidate_id: str) -> tuple[int, str]:
    encoding = record.get(f"{field}_encoding")
    payload_format = record.get(f"{field}_format")
    dtype_value = record.get(f"{field}_dtype")
    shape_value = record.get(f"{field}_shape")
    plane = roi_plane_index(payload_format)
    packed = encoding == "zstd" and plane == (0 if field == "roi" else 1)
    if not packed and (encoding not in _FROZEN_ARRAY_ENCODINGS or payload_format != _FROZEN_ARRAY_ENCODINGS[encoding]):
        raise ValueError(
            f"Frozen {field} encoding must be typed raw or zstd for candidate {candidate_id}."
        )
    if not isinstance(shape_value, list) or len(shape_value) != 2:
        raise ValueError(f"Frozen {field} shape must be a two-dimensional declared shape for candidate {candidate_id}.")
    if any(isinstance(item, bool) or not isinstance(item, int) or item < 1 for item in shape_value):
        raise ValueError(f"Frozen {field} shape must contain positive integers for candidate {candidate_id}.")
    if not isinstance(dtype_value, str) or not dtype_value:
        raise ValueError(f"Frozen {field} dtype is missing for candidate {candidate_id}.")
    try:
        dtype = np.dtype(dtype_value)
    except TypeError as exc:
        raise ValueError(f"Frozen {field} dtype is invalid for candidate {candidate_id}.") from exc
    if dtype.kind not in {"b", "u", "i", "f"} or dtype.itemsize < 1:
        raise ValueError(f"Frozen {field} dtype is unsupported for candidate {candidate_id}.")
    expected = prod(shape_value) * dtype.itemsize
    physical_bytes = 2 * prod(shape_value) * roi_plane_dtype(payload_format, dtype).itemsize if packed else expected
    if physical_bytes > MAX_FROZEN_ARRAY_BYTES:
        raise ValueError(f"Frozen {field} exceeds the per-array decode limit for candidate {candidate_id}.")
    return expected, str(encoding)


def _detection_from_input(
    row: Mapping[str, Any],
    *,
    store: Any,
) -> tuple[str, DetectionRecord, int]:
    candidate_id = _required_identifier(row.get("candidate_id"), field="candidate_id")
    frame_id = _required_identifier(row.get("frame_id"), field="frame_id")
    serialized = row.get("record")
    if not isinstance(serialized, Mapping):
        raise ValueError(f"Frozen input record is missing for candidate {candidate_id}.")

    record = dict(serialized)
    record["id"] = candidate_id
    record["frame_id"] = frame_id
    roi_ref = row.get("roi_payload_ref")
    if roi_ref is None:
        raise ValueError(f"Frozen ROI reference is missing for candidate {candidate_id}.")
    record["roi_payload_ref"] = str(roi_ref)
    roi_bytes, roi_encoding = _expected_array_bytes(record, field="roi", candidate_id=candidate_id)
    mask_bytes, mask_encoding = _expected_array_bytes(record, field="mask", candidate_id=candidate_id)
    if roi_bytes + mask_bytes > MAX_FROZEN_DECODED_BYTES:
        raise ValueError(
            f"Frozen candidate {candidate_id} exceeds the per-input decoded-byte limit."
        )
    mask_ref = row.get("mask_payload_ref")
    if mask_ref is None:
        raise ValueError(f"Frozen mask reference is missing for candidate {candidate_id}.")
    descriptors = {}
    for field, reference, expected, encoding in (
        ("roi", str(roi_ref), roi_bytes, roi_encoding),
        ("mask", str(mask_ref), mask_bytes, mask_encoding),
    ):
        if not FROZEN_REFERENCE_PATTERN.fullmatch(reference):
            raise ValueError(f"Frozen {field} reference is not a SHA-256 content address for candidate {candidate_id}.")
        descriptors[field] = StoredArray(
            payload_ref=reference, encoding=encoding, format=record[f"{field}_format"],
            dtype=record[f"{field}_dtype"], shape=tuple(record[f"{field}_shape"]),
            byte_count=expected, sha256=reference,
        )
        record[f"{field}_payload"] = None
        record[f"{field}_payload_ref"] = reference
    detection = ArrayBackedDetectionRecord.from_row(record)
    detection.transient_roi, detection.transient_mask = read_roi_pair(
        store, descriptors["roi"], descriptors["mask"],
        max_decoded_bytes=MAX_FROZEN_ARRAY_BYTES, max_payload_bytes=MAX_FROZEN_ARRAY_BYTES,
    )
    return candidate_id, detection, roi_bytes + mask_bytes



def _input_decoded_bytes(row: Mapping[str, Any]) -> int:
    candidate_id = _required_identifier(row.get("candidate_id"), field="candidate_id")
    record = row.get("record")
    if not isinstance(record, Mapping):
        raise ValueError(f"Frozen input record is missing for candidate {candidate_id}.")
    roi_bytes, _ = _expected_array_bytes(record, field="roi", candidate_id=candidate_id)
    mask_bytes, _ = _expected_array_bytes(record, field="mask", candidate_id=candidate_id)
    total = roi_bytes + mask_bytes
    if total > MAX_FROZEN_DECODED_BYTES:
        raise ValueError(
            f"Frozen candidate {candidate_id} exceeds the per-input decoded-byte limit."
        )
    return total


def _prepare_batch(
    rows: Sequence[Mapping[str, Any]],
    *,
    store: Any,
    generation_repository: RefinementGenerationRepository,
    project_id: str,
    progress: JobProgressReporter,
    packed_roi: bool,
) -> list[PreparedRefinementOutput]:
    """Refine and payload-address one batch without retaining its array bytes."""
    inputs: list[tuple[str, DetectionRecord]] = []
    for row in rows:
        progress.checkpoint()
        candidate_id, detection, _input_bytes = _detection_from_input(row, store=store)
        inputs.append((candidate_id, detection))

    refined = identity_refine_detections(
        (detection for _, detection in inputs),
        options=FROZEN_IDENTITY_OPTIONS,
    )
    if len(refined) != len(inputs):
        raise RuntimeError("Identity refinement did not return one result for every frozen input.")
    outputs = tuple(
        (
            candidate_id,
            result.as_detection_record(
                encoding=FROZEN_ROI_ENCODING if packed_roi else "raw",
                mask_encoding=FROZEN_MASK_ENCODING if packed_roi else "raw",
                packed_roi=packed_roi,
            ),
        )
        for (candidate_id, _), result in zip(inputs, refined, strict=True)
    )
    progress.checkpoint()
    return generation_repository.prepare_outputs(outputs, project_id=project_id)


def _publication_lease_lost(progress: JobProgressReporter, exc: RefinementPublicationLeaseLost) -> None:
    """Honor a winning job-control request before rejecting stale output."""
    progress.checkpoint()
    raise JobLeaseLost(str(exc)) from exc


def handle(job: dict[str, Any], context: AppContext) -> dict[str, Any]:
    """Refine the generation's snapshotted candidates without legacy side effects."""
    if context.repository is None:
        raise RuntimeError("Versioned ROI refinement requires a repository.")
    payload = job.get("payload") or {}
    if not isinstance(payload, Mapping):
        raise ValueError("Versioned ROI refinement job payload must be an object.")
    generation_id = _required_identifier(payload.get("generation_id"), field="generation_id")
    packed_roi = payload.get("packed_roi", False)
    if not isinstance(packed_roi, bool):
        raise ValueError("Frozen ROI storage mode must be a boolean.")
    project_id = _required_identifier(job.get("project_id"), field="project_id")
    job_id = _required_identifier(job.get("id"), field="job_id")
    generation_repository = RefinementGenerationRepository(context.repository)
    input_rows = generation_repository.get_input_rows(
        generation_id,
        project_id=project_id,
        job_id=job_id,
    )
    progress = JobProgressReporter(
        job,
        context,
        stage=PipelineStage.VERSIONED_ROI_REFINEMENT.value,
        unit="rois",
        total=len(input_rows),
        total_known=True,
    )
    progress.start("Processing frozen ROI generation inputs in bounded batches")
    store = _hot_store(context, project_id)
    prepared_outputs: list[PreparedRefinementOutput] = []
    batch: list[Mapping[str, Any]] = []
    batch_decoded_bytes = 0

    def flush_batch() -> None:
        nonlocal batch, batch_decoded_bytes
        if not batch:
            return
        prepared_outputs.extend(_prepare_batch(
            batch,
            store=store,
            generation_repository=generation_repository,
            project_id=project_id,
            progress=progress,
            packed_roi=packed_roi,
        ))
        progress.update(
            len(prepared_outputs),
            current={"phase": "staging_outputs", "batch_size": len(batch)},
        )
        batch = []
        batch_decoded_bytes = 0

    for row in input_rows:
        input_bytes = _input_decoded_bytes(row)
        if batch and (
            len(batch) >= MAX_FROZEN_BATCH_INPUTS
            or batch_decoded_bytes + input_bytes > MAX_FROZEN_BATCH_DECODED_BYTES
        ):
            flush_batch()
        batch.append(row)
        batch_decoded_bytes += input_bytes
        if batch_decoded_bytes >= MAX_FROZEN_BATCH_DECODED_BYTES:
            flush_batch()
    flush_batch()

    progress.checkpoint()
    try:
        committed_ids = generation_repository.publish_prepared(
            generation_id=generation_id,
            project_id=project_id,
            job_id=job_id,
            outputs=prepared_outputs,
            **progress.claim_identity,
        )
    except RefinementPublicationLeaseLost as exc:
        _publication_lease_lost(progress, exc)
    progress.finish(
        completed=len(input_rows),
        secondary={"generation_id": generation_id, "committed_count": len(committed_ids)},
        message="Published versioned ROI refinement generation",
    )
    return {
        "generation_id": generation_id,
        "input_count": len(input_rows),
        "refined_count": len(prepared_outputs),
        "committed_ids": [str(value) for value in committed_ids],
        "roi_encoding": FROZEN_ROI_ENCODING if packed_roi else "raw",
        "mask_encoding": FROZEN_MASK_ENCODING if packed_roi else "raw",
    }
