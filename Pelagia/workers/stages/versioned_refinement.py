"""Execute an immutable generation of identity ROI refinements."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from math import prod
import re
from typing import Any

import numpy as np

from ...domain import DetectionRecord, PipelineStage
from ...processing.detection_refinement import RoiRefinementOptions, identity_refine_detections
from ...services.context import AppContext
from ...services.refinement_runs import VERSIONED_REFINEMENT_FROZEN_SETTINGS
from ...storage.postgres import RefinementPublicationLeaseLost
from ...storage.refinement_generations import RefinementGenerationRepository
from ..progress import JobLeaseLost, JobProgressReporter


# Generation outputs must not depend on a mutable project storage policy.  The
# raw adapter preserves the decoded array bytes, shape, and dtype exactly.
FROZEN_ROI_ENCODING = str(VERSIONED_REFINEMENT_FROZEN_SETTINGS["output"]["roi_encoding"])
FROZEN_MASK_ENCODING = str(VERSIONED_REFINEMENT_FROZEN_SETTINGS["output"]["mask_encoding"])
FROZEN_IDENTITY_OPTIONS = RoiRefinementOptions(
    **dict(VERSIONED_REFINEMENT_FROZEN_SETTINGS["identity_options"]),
)
FROZEN_REFERENCE_PATTERN = re.compile(r"^[0-9a-f]{64}$")
MAX_FROZEN_ARRAY_BYTES = 64 * 1024 * 1024
MAX_FROZEN_DECODED_BYTES = 64 * 1024 * 1024
_FROZEN_ARRAY_ENCODINGS = {
    "raw": "raw_ndarray_c_order",
    "zstd": "zstd_ndarray_c_order",
}


def _required_identifier(value: object, *, field: str) -> str:
    if value is None or not str(value).strip():
        raise ValueError(f"Versioned ROI refinement job requires {field}.")
    return str(value)


def _hot_store(context: AppContext) -> Any:
    repository_store = None if context.repository is None else getattr(context.repository, "hot_store", None)
    store = repository_store or context.hot_storage
    if store is None:
        raise RuntimeError("Versioned ROI refinement requires configured hot object storage.")
    if not callable(getattr(store, "get_store", None)) or not callable(getattr(store, "put_store", None)):
        raise RuntimeError(
            "Versioned ROI refinement requires a content-addressed hot store with get_store and put_store."
        )
    return store


def _load_frozen_payload(store: Any, payload_ref: object, *, field: str, candidate_id: str) -> bytes | None:
    if payload_ref is None:
        return None
    reference = str(payload_ref)
    if not FROZEN_REFERENCE_PATTERN.fullmatch(reference):
        raise ValueError(f"Frozen {field} reference is not a SHA-256 content address for candidate {candidate_id}.")
    payload = bytes(store.get_store(reference))
    # Stores need not expose their hashing algorithm. Re-storing immutable
    # bytes is idempotent, and an identical returned key verifies that this
    # adapter addresses the retrieved content by the frozen reference.
    verified_reference = str(store.put_store(payload))
    if verified_reference != reference:
        raise RuntimeError(
            f"Frozen {field} reference verification failed for candidate {candidate_id}: "
            f"expected {reference!r}, store returned {verified_reference!r}."
        )
    return payload


def _expected_array_bytes(record: Mapping[str, Any], *, field: str, candidate_id: str) -> tuple[int, str]:
    encoding = record.get(f"{field}_encoding")
    payload_format = record.get(f"{field}_format")
    dtype_value = record.get(f"{field}_dtype")
    shape_value = record.get(f"{field}_shape")
    if encoding not in _FROZEN_ARRAY_ENCODINGS or payload_format != _FROZEN_ARRAY_ENCODINGS[encoding]:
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
    if expected > MAX_FROZEN_ARRAY_BYTES:
        raise ValueError(f"Frozen {field} exceeds the per-array decode limit for candidate {candidate_id}.")
    return expected, str(encoding)


def _verify_array_payload(
    payload: bytes | None,
    *,
    encoding: str,
    expected_bytes: int,
    field: str,
    candidate_id: str,
) -> None:
    if payload is None or len(payload) > MAX_FROZEN_ARRAY_BYTES:
        raise ValueError(f"Frozen {field} payload exceeds the storage limit for candidate {candidate_id}.")
    if encoding == "raw":
        actual_bytes = len(payload)
    else:
        try:
            import zstandard as zstd
        except ImportError as exc:
            raise RuntimeError("zstandard is required to verify frozen zstd ROI inputs.") from exc
        actual_bytes = zstd.frame_content_size(payload)
    if actual_bytes != expected_bytes:
        raise ValueError(
            f"Frozen {field} payload length does not match declared metadata for candidate {candidate_id}."
        )


def _detection_from_input(
    row: Mapping[str, Any],
    *,
    store: Any,
    decoded_bytes: int,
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
    if decoded_bytes + roi_bytes + mask_bytes > MAX_FROZEN_DECODED_BYTES:
        raise ValueError("Frozen ROI generation exceeds the decoded-byte limit.")
    record["roi_payload"] = _load_frozen_payload(
        store,
        roi_ref,
        field="ROI",
        candidate_id=candidate_id,
    )
    mask_ref = row.get("mask_payload_ref")
    if mask_ref is None:
        raise ValueError(f"Frozen mask reference is missing for candidate {candidate_id}.")
    record["mask_payload_ref"] = None if mask_ref is None else str(mask_ref)
    record["mask_payload"] = _load_frozen_payload(
        store,
        mask_ref,
        field="mask",
        candidate_id=candidate_id,
    )
    _verify_array_payload(
        record["roi_payload"], encoding=roi_encoding, expected_bytes=roi_bytes,
        field="ROI", candidate_id=candidate_id,
    )
    _verify_array_payload(
        record["mask_payload"], encoding=mask_encoding, expected_bytes=mask_bytes,
        field="mask", candidate_id=candidate_id,
    )
    return candidate_id, DetectionRecord.from_row(record), roi_bytes + mask_bytes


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
    progress.start("Loading frozen ROI generation inputs")
    store = _hot_store(context)
    inputs: list[tuple[str, DetectionRecord]] = []
    decoded_bytes = 0
    for index, row in enumerate(input_rows, start=1):
        progress.checkpoint()
        candidate_id, detection, input_bytes = _detection_from_input(
            row,
            store=store,
            decoded_bytes=decoded_bytes,
        )
        decoded_bytes += input_bytes
        inputs.append((candidate_id, detection))
        progress.update(index, current={"phase": "loading_inputs", "candidate_id": candidate_id})

    progress.checkpoint()
    refined = identity_refine_detections(
        (detection for _, detection in inputs),
        options=FROZEN_IDENTITY_OPTIONS,
    )
    if len(refined) != len(inputs):
        raise RuntimeError("Identity refinement did not return one result for every frozen input.")
    outputs: Sequence[tuple[str, DetectionRecord]] = tuple(
        (
            candidate_id,
            result.as_detection_record(
                encoding=FROZEN_ROI_ENCODING,
                mask_encoding=FROZEN_MASK_ENCODING,
            ),
        )
        for (candidate_id, _), result in zip(inputs, refined, strict=True)
    )
    progress.checkpoint()
    try:
        committed_ids = generation_repository.publish(
            generation_id=generation_id,
            project_id=project_id,
            job_id=job_id,
            outputs=outputs,
            **progress.claim_identity,
        )
    except RefinementPublicationLeaseLost as exc:
        _publication_lease_lost(progress, exc)
    progress.finish(
        completed=len(inputs),
        secondary={"generation_id": generation_id, "committed_count": len(committed_ids)},
        message="Published versioned ROI refinement generation",
    )
    return {
        "generation_id": generation_id,
        "input_count": len(inputs),
        "refined_count": len(outputs),
        "committed_ids": [str(value) for value in committed_ids],
        "roi_encoding": FROZEN_ROI_ENCODING,
        "mask_encoding": FROZEN_MASK_ENCODING,
    }
