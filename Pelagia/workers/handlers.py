from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from functools import lru_cache
import hashlib
import io
import uuid
from typing import Any, NoReturn

import numpy as np
from oracle_data_contracts.inference_v2 import (
    V2InferenceRequest, V2ResponseOptions, encode_v2_inference_request,
)

from ..domain import AssetKind, DetectionRecord, FrameRecord, JobStatus, PipelineStage
from ..domain import normalize_collections
from ..processing import ingest as ingest_module
from ..processing.classification import (
    CLASSIFICATION_CROP_POLICY,
    refined_bbox_classification_crop,
)
from ..processing.detection_candidate import segment_frame
from ..processing.detection_recording import choose_roi_encoding
from ..processing.detection_refinement import (
    RoiRefinementOptions,
    identity_refine_detections,
    refine_detections,
    refined_storage_candidate_detection_id,
)
from ..processing.frame_correction import ensure_asset_background_windows
from ..processing.ingest_background import MeanFieldIngestAddon, SourceGroupedMeanFieldIngestAddon
from ..processing.frame_preprocess import preprocess_frame_for_segmentation
from ..processing.frame_codec import decode_array_payload
from ..processing.frame_store import frame_id_work_units, retrieve_frame, store_preprocessed_frames
from ..processing.heuristic_refinement import (
    HEURISTIC_EDGE_METHOD_NAME,
    HeuristicEdgeRefinementBackend,
    HeuristicEdgeRefinementParameters,
)
from ..processing.heuristic_refinement_v2 import (
    HEURISTIC_V2_METHOD_NAME, HeuristicV2RefinementBackend, HeuristicV2RefinementParameters,
)
from ..processing.heuristic_refinement_v2b import (
    HEURISTIC_V2B_METHOD_NAME, HeuristicV2bRefinementBackend,
)
from ..processing.heuristic_refinement_v3 import (
    HEURISTIC_V3_METHOD_NAME, HeuristicV3RefinementBackend, HeuristicV3RefinementParameters,
)
from ..processing.oracle_client import (
    ORACLE_PROTOCOL_MAX_ITEMS,
    OracleInferenceClient,
    OracleInferenceItem,
    OracleRoiRefinementBackend,
    OracleUnavailableError,
    resolved_oracle_max_items,
)
from ..processing.oracle_evidence import json_image_output, normalize_image_output, IMAGE_OUTPUT_VERSION
from ..processing.roi_continuity import (
    LineScanGeometry, RoiContinuityOptions,
)
from ..processing.segmentation_options import resolve_segmentation_options, segment_frame_kwargs
from ..processing.timing import collect_result_timings, measure_phase
from ..services.context import AppContext
from ..services.project_settings import resolve_project_storage_settings, validate_allowed_storage_encodings
from ..services import processing_queue as processing_queue_module
from ..services.roi_connection_assessment import assess_asset_roi_connections, assess_refined_roi_connections
from ..storage.postgres import RefinementPublicationLeaseLost
from ..services.job_commands import (
    ExtractFramesCommand,
    ClassificationCommand,
    FrameBackgroundCommand,
    FrameSelection,
    PreprocessFramesCommand,
    RoiRefinementCommand,
    RoiContinuityCommand,
    SegmentFramesCommand,
)
from .progress import JobControlInterrupt, JobLeaseLost, JobProgressReporter
from .registry import HandlerRegistry


EMBEDDING_STORAGE_BATCH_ITEMS = 250
EMBEDDING_STORAGE_BATCH_BYTES = 64 * 1024 * 1024


def _store_embedding_payloads(kvstore: Any, payloads: list[bytes]) -> list[str]:
    """Store embeddings in bounded SkerryKV batches, preserving payload order."""
    refs: list[str] = []
    pending: list[bytes] = []
    pending_bytes = 0

    def flush() -> None:
        nonlocal pending, pending_bytes
        if not pending:
            return
        put_many = getattr(kvstore, "put_many", None)
        batch_refs = list(put_many(pending)) if callable(put_many) else [
            kvstore.put_store(payload) for payload in pending
        ]
        if len(batch_refs) != len(pending):
            raise RuntimeError("Embedding storage returned an incorrect number of references.")
        refs.extend(str(ref) for ref in batch_refs)
        pending = []
        pending_bytes = 0

    for payload in payloads:
        if pending and (
            len(pending) >= EMBEDDING_STORAGE_BATCH_ITEMS
            or pending_bytes + len(payload) > EMBEDDING_STORAGE_BATCH_BYTES
        ):
            flush()
        pending.append(payload)
        pending_bytes += len(payload)
    flush()
    return refs


def _job_payload(job: dict[str, Any]) -> dict[str, Any]:
    payload = job.get("payload") or {}
    if not isinstance(payload, dict):
        raise ValueError("Job payload must be a JSON object.")
    return payload


def _job_identifier(job: dict[str, Any], key: str, payload: dict[str, Any]) -> str:
    value = job.get(key) or payload.get(key)
    if not value:
        raise ValueError(f"{job.get('stage', 'Worker')} job requires {key}.")
    return str(value)


def _payload_frame_ids(payload: dict[str, Any]) -> list[str]:
    frame_ids = payload.get("frame_ids")
    if frame_ids:
        return [str(frame_id) for frame_id in frame_ids]
    frame_id = payload.get("frame_id")
    if frame_id:
        return [str(frame_id)]
    return []


def _verified_source_checksum(
    source_path: Path,
    *,
    asset_kind: str,
    recursive: bool,
    checkpoint: Any | None = None,
) -> str:
    """Hash a preparation source incrementally before any frame publication."""
    digest = hashlib.sha256()
    completed = 0

    def consume(file_path: Path, *, relative_name: str | None = None) -> None:
        nonlocal completed
        if relative_name is not None:
            digest.update(relative_name.encode("utf-8"))
        with file_path.open("rb") as stream:
            while chunk := stream.read(4 * 1024 * 1024):
                digest.update(chunk)
                completed += len(chunk)
                if checkpoint is not None and completed % (64 * 1024 * 1024) < len(chunk):
                    checkpoint(completed)

    if source_path.is_file():
        consume(source_path)
    elif asset_kind == AssetKind.IMAGE_SEQUENCE.value and source_path.is_dir():
        for file_path in ingest_module.list_image_frame_files(source_path, recursive=recursive):
            consume(file_path, relative_name=str(file_path.relative_to(source_path)))
    else:
        raise ValueError(
            f"Preparation checksum verification does not support source {source_path!s}."
        )
    if checkpoint is not None:
        checkpoint(completed)
    return f"sha256:{digest.hexdigest()}"


def _job_project_id(job: dict[str, Any], context: AppContext) -> str | None:
    return None if job.get("project_id") is None else str(job.get("project_id"))


def _status_stage(stage: PipelineStage | str) -> str | None:
    value = stage.value if isinstance(stage, PipelineStage) else str(stage)
    if value in {
        PipelineStage.PREPROCESS_FRAMES.value,
        PipelineStage.SEGMENT.value,
        PipelineStage.ROI_REFINEMENT.value,
    }:
        return value
    return None


def _mark_frame_stage_status(
    context: AppContext,
    *,
    project_id: str | None,
    frame_ids: list[str],
    stage: PipelineStage | str,
    status: JobStatus | str,
    job_id: str | None = None,
    worker_id: str | None = None,
    lease_token: str | None = None,
) -> None:
    if not project_id or not frame_ids or context.repository is None:
        return
    stage_value = _status_stage(stage)
    if stage_value is None:
        return
    updater = getattr(context.repository, "upsert_frame_stage_status", None)
    if not callable(updater):
        return
    status_value = status.value if isinstance(status, JobStatus) else str(status)
    claim = {}
    if worker_id is not None or lease_token is not None:
        claim = {"worker_id": worker_id, "lease_token": lease_token}
    updater(
        project_id=project_id,
        frame_ids=frame_ids,
        stage=stage_value,
        status=status_value,
        job_id=job_id,
        **claim,
    )


def _ensure_frame_status_rows(
    context: AppContext,
    *,
    project_id: str | None,
    frame_ids: list[str],
    asset_id: str | None = None,
) -> None:
    if not project_id or context.repository is None:
        return
    ensure_rows = getattr(context.repository, "ensure_frame_status_rows", None)
    if callable(ensure_rows):
        ensure_rows(project_id=project_id, frame_ids=frame_ids, asset_id=asset_id)


def _refresh_frame_status_counts(
    context: AppContext,
    *,
    project_id: str | None,
    frame_ids: list[str],
    asset_id: str | None = None,
) -> None:
    if not project_id or context.repository is None:
        return
    refresh_counts = getattr(context.repository, "refresh_frame_status_counts", None)
    if callable(refresh_counts):
        refresh_counts(project_id=project_id, frame_ids=frame_ids, asset_id=asset_id)


def _touch_processing_status_snapshot(context: AppContext, *, project_id: str | None) -> None:
    if not project_id or context.repository is None:
        return
    touch_snapshot = getattr(context.repository, "touch_processing_status_snapshot", None)
    if callable(touch_snapshot):
        touch_snapshot(project_id=project_id)


def _raise_refinement_publication_claim_lost(
    progress: JobProgressReporter,
    exc: RefinementPublicationLeaseLost,
) -> NoReturn:
    """Acknowledge a winning pause request or stop stale refinement work."""
    progress.checkpoint()
    raise JobLeaseLost(str(exc)) from exc


def mark_job_frame_stage_failed(job: dict[str, Any], context: AppContext) -> None:
    try:
        payload = _job_payload(job)
        project_id = _job_project_id(job, context)
        if str(job.get("stage")) == PipelineStage.EXTRACT_FRAMES.value:
            asset_id = job.get("asset_id") or payload.get("asset_id")
            _ensure_frame_status_rows(
                context,
                project_id=project_id,
                frame_ids=[],
                asset_id=None if asset_id is None else str(asset_id),
            )
        _mark_frame_stage_status(
            context,
            project_id=project_id,
            frame_ids=_payload_frame_ids(payload),
            stage=str(job.get("stage")),
            status=JobStatus.FAILED,
            job_id=None if job.get("id") is None else str(job.get("id")),
        )
        _touch_processing_status_snapshot(context, project_id=project_id)
    except Exception:
        return


@collect_result_timings()
def extract_frames_handler(job: dict[str, Any], context: AppContext) -> dict[str, Any]:
    """Worker handler for extracting and storing frames from a registered asset."""
    if context.repository is None:
        raise RuntimeError("Extract frames handler requires a PostgresRepository.")

    command = ExtractFramesCommand.from_payload(_job_payload(job))
    payload = command.to_payload()
    project_id = _job_project_id(job, context)
    run_id = _job_identifier(job, "run_id", payload)
    asset_id = _job_identifier(job, "asset_id", payload)

    asset = context.repository.get_asset(asset_id, project_id=project_id)
    if asset is None:
        raise KeyError(f"Raw asset {asset_id!r} was not found.")

    source_path = payload.get("source_path") or asset.get("path")
    if not source_path:
        raise ValueError(f"Raw asset {asset_id!r} does not include a source path.")
    requested_n_tile = payload.get("n_tile")
    if requested_n_tile is not None:
        try:
            tiling_is_retired = int(requested_n_tile) != 1
        except (TypeError, ValueError):
            tiling_is_retired = True
        if tiling_is_retired:
            raise ValueError(
                "Stored extract-frames job requests n_tile="
                f"{requested_n_tile!r}; input-frame tiling has been retired and jobs must use n_tile=1."
            )

    expected_checksum = payload.get("expected_source_checksum")
    if expected_checksum is not None:
        source = Path(str(source_path))
        checksum_progress = JobProgressReporter(
            job,
            context,
            stage="verify_source_checksum",
            unit="bytes",
            total=int(asset.get("size_bytes") or 0),
            emit_every=64 * 1024 * 1024,
        )
        checksum_progress.start(f"Verifying registered source {source.name}")
        observed_checksum = _verified_source_checksum(
            source,
            asset_kind=str(asset.get("kind") or payload.get("kind") or "").lower(),
            recursive=bool(payload.get("recursive", False)),
            checkpoint=lambda completed: checksum_progress.update(
                completed,
                message=f"Verified {completed} source bytes",
            ),
        )
        if observed_checksum != str(expected_checksum):
            raise ValueError(
                "Registered source checksum changed before extraction: "
                f"expected {expected_checksum}, observed {observed_checksum}."
            )

    metadata = {**dict(asset.get("metadata") or {}), **dict(payload.get("metadata") or {})}
    collections = normalize_collections(payload.get("collections") or asset.get("collections"))
    metadata.setdefault("collections", collections)
    metadata.setdefault("worker_job_id", str(job.get("id")))
    metadata.setdefault("worker_stage", PipelineStage.EXTRACT_FRAMES.value)
    asset_kind = str(asset.get("kind") or payload.get("kind") or "").lower()
    preprocessing_defaults = context.config.processing.preprocessing
    flatfield_defaults = context.config.processing.flatfield
    generate_backgrounds = bool(
        payload.get("generate_backgrounds", preprocessing_defaults.background_correction)
    )
    generate_flatfield_profiles = bool(
        payload.get(
            "generate_flatfield_profiles",
            flatfield_defaults.flatfield_correction and not generate_backgrounds,
        )
    )
    background_addon = None
    if generate_backgrounds or generate_flatfield_profiles:
        addon_class = SourceGroupedMeanFieldIngestAddon if asset_kind == AssetKind.INTERCHANGE.value else MeanFieldIngestAddon
        background_addon = addon_class(
            context=context,
            project_id=project_id,
            window_stride=int(
                payload.get(
                    "background_window_stride",
                    preprocessing_defaults.background_window_stride,
                )
            ),
            window_width=int(
                payload.get(
                    "background_window_width",
                    preprocessing_defaults.background_window_width,
                )
            ),
            flatfield_window_stride=int(
                payload.get(
                    "flatfield_window_stride",
                    flatfield_defaults.background_window_stride,
                )
            ),
            flatfield_window_width=int(
                payload.get(
                    "flatfield_window_width",
                    flatfield_defaults.background_window_width,
                )
            ),
            encoding=str(payload.get("background_encoding", "zstd")),
            quality=payload.get("background_quality"),
            generate_backgrounds=generate_backgrounds,
            generate_flatfield_profiles=generate_flatfield_profiles,
            flatfield_axis=int(payload.get("flatfield_axis", flatfield_defaults.flatfield_axis)),
        )
    progress = JobProgressReporter(
        job,
        context,
        stage=PipelineStage.EXTRACT_FRAMES.value,
        unit="frames",
        total=0,
    )
    progress.start(f"Extracting frames from {Path(str(source_path)).name}")
    ingest_progress_state = {
        "source_frame_count": 0,
        "source_frames_read": 0,
        "stored_frame_count": 0,
        "stored_tile_count": 0,
    }

    def _progress_dict(values: dict[str, Any]) -> dict[str, Any]:
        return {key: value for key, value in values.items() if value is not None}

    def report_ingest_progress(update: dict[str, Any]) -> None:
        source_frame_count = int(update.get("source_frame_count") or 0)
        if source_frame_count > 0:
            ingest_progress_state["source_frame_count"] = max(
                int(ingest_progress_state["source_frame_count"]),
                source_frame_count,
            )
            progress.total = int(ingest_progress_state["source_frame_count"])

        source_frames_read = int(
            update.get("source_frames_read")
            or update.get("stored_frame_count")
            or update.get("stored_tile_count")
            or 0
        )
        ingest_progress_state["source_frames_read"] = max(
            int(ingest_progress_state["source_frames_read"]),
            source_frames_read,
        )
        ingest_progress_state["stored_frame_count"] = max(
            int(ingest_progress_state["stored_frame_count"]),
            int(update.get("stored_frame_count") or 0),
        )
        ingest_progress_state["stored_tile_count"] = max(
            int(ingest_progress_state["stored_tile_count"]),
            int(update.get("stored_tile_count") or 0),
        )

        event = str(update.get("event") or "ingesting")
        if event == "started":
            message = f"Starting extraction from {Path(str(source_path)).name}"
        elif event == "video_opened":
            message = f"Opened video {Path(str(source_path)).name}"
        elif event == "completed":
            message = f"Completed extraction from {Path(str(source_path)).name}"
        elif event == "failed":
            message = f"Extraction failed for {Path(str(source_path)).name}"
        else:
            message = f"Extracting frames from {Path(str(source_path)).name}"

        progress.update(
            source_frames_read,
            current=_progress_dict(
                {
                    "event": event,
                    "filename": update.get("filename"),
                    "frame_index": update.get("frame_index"),
                    "tile_number": update.get("tile_number"),
                    "source_frame_start": update.get("source_frame_start"),
                    "source_frame_end": update.get("source_frame_end"),
                    "partial_tile": update.get("partial_tile"),
                }
            ),
            secondary=_progress_dict(
                {
                    "stored_frame_count": update.get("stored_frame_count"),
                    "stored_tile_count": update.get("stored_tile_count"),
                    "n_tile": update.get("n_tile"),
                    "estimated_tile_count": update.get("estimated_tile_count"),
                    "fps": update.get("fps"),
                }
            ),
            message=message,
            force=event in {"started", "video_opened", "completed", "failed"},
        )

    source_is_folder = Path(str(source_path)).expanduser().is_dir()
    if asset_kind == AssetKind.INTERCHANGE.value:
        frame_rows = ingest_module.ingest_interchange_dataset(
            source_path,
            n_tile=1,
            context=context,
            run_id=run_id,
            asset_id=asset_id,
            metadata=metadata,
            progress_callback=report_ingest_progress,
            frame_stored_callback=None if background_addon is None else background_addon.consume,
            shard_uuid=payload.get("interchange_shard_uuid"),
            expected_dataset_uuid=payload.get("interchange_dataset_uuid"),
            expected_shard_start_index=payload.get("interchange_shard_start_index"),
            expected_shard_frame_count=payload.get("interchange_shard_frame_count"),
        )
    elif source_is_folder or asset_kind == "image_sequence":
        frame_rows = ingest_module.ingest_image_folder(
            source_path,
            recursive=bool(payload.get("recursive", False)),
            context=context,
            run_id=run_id,
            asset_id=asset_id,
            metadata=metadata,
            progress_callback=report_ingest_progress,
            frame_stored_callback=None if background_addon is None else background_addon.consume,
        )
    else:
        frame_rows = ingest_module.ingest_video_file(
            source_path,
            n_tile=1,
            context=context,
            run_id=run_id,
            asset_id=asset_id,
            metadata=metadata,
            adaptive_background_subtraction=bool(
                payload.get(
                    "adaptive_background_subtraction",
                    preprocessing_defaults.adaptive_background_subtraction,
                )
            ),
            adaptive_background_period=int(
                payload.get(
                    "adaptive_background_period",
                    preprocessing_defaults.adaptive_background_period,
                )
            ),
            apply_mask=bool(
                payload.get("apply_mask", preprocessing_defaults.apply_mask)
            ),
            mask_path=payload.get("mask_path", preprocessing_defaults.mask_path),
            progress_callback=report_ingest_progress,
            frame_stored_callback=None if background_addon is None else background_addon.consume,
        )

    # Publish newly inserted frames before optional field finalization so a late
    # encoding/KVStore failure cannot leave the queue projection stale.
    status_frame_ids = [str(row.get("id")) for row in frame_rows if row.get("id")]
    _ensure_frame_status_rows(
        context,
        project_id=project_id,
        frame_ids=status_frame_ids,
        asset_id=asset_id,
    )
    _touch_processing_status_snapshot(context, project_id=project_id)

    background_result = None
    if background_addon is not None:
        background_progress_completed = max(
            len(frame_rows),
            int(ingest_progress_state["source_frames_read"]),
        )
        progress.update(
            background_progress_completed,
            secondary={"field_generation": "started"},
            message=f"Finalizing ingestion fields for {len(frame_rows)} frames",
            force=True,
        )
        background_result = background_addon.finalize()
        progress.update(
            background_progress_completed,
            secondary={
                "field_generation": "completed",
                "background_window_count": background_result.get(
                    "background_window_count",
                    background_result["window_count"],
                ),
                "flatfield_window_count": background_result.get(
                    "flatfield_window_count",
                    background_result["window_count"],
                ),
                "flatfield_profiles_generated": background_result[
                    "flatfield_profiles_generated"
                ],
            },
            message=f"Generated {background_result['window_count']} aligned field windows",
            force=True,
        )

    result: dict[str, Any] = {
        "stage": PipelineStage.EXTRACT_FRAMES.value,
        "project_id": project_id,
        "run_id": run_id,
        "asset_id": asset_id,
        "source_path": str(source_path),
        "frame_count": len(frame_rows),
        "frame_ids": [row.get("id") for row in frame_rows],
    }
    if asset_kind == AssetKind.VIDEO.value:
        reported_source_frame_count = int(ingest_progress_state["source_frame_count"]) or None
        decoded_source_frame_count = int(ingest_progress_state["source_frames_read"]) or len(frame_rows)
        result.update({
            "reported_source_frame_count": reported_source_frame_count,
            "decoded_source_frame_count": decoded_source_frame_count,
            "warnings": [],
        })
        if (
            reported_source_frame_count is not None
            and decoded_source_frame_count != reported_source_frame_count
        ):
            result["warnings"].append(
                "Video container reported "
                f"{reported_source_frame_count} source frames, but decoding produced "
                f"{decoded_source_frame_count}; the decoded frame population was preserved."
            )
    if asset_kind == AssetKind.INTERCHANGE.value and payload.get("interchange_shard_uuid"):
        result["interchange_shard_uuid"] = payload["interchange_shard_uuid"]
    if background_result is not None and background_result["updated_frame_count"]:
        result["field_generation"] = background_result
        if background_result["backgrounds_generated"]:
            result["background_generation"] = background_result
    final_completed = max(
        len(frame_rows),
        int(ingest_progress_state["source_frames_read"]),
        int(ingest_progress_state["source_frame_count"]),
    )
    progress.total = final_completed
    progress.finish(
        completed=final_completed,
        secondary=_progress_dict(
            {
                "stored_frame_count": len(frame_rows),
                "stored_tile_count": (
                    int(ingest_progress_state["stored_tile_count"])
                    if ingest_progress_state["stored_tile_count"]
                    else None
                ),
                "source_frame_count": int(ingest_progress_state["source_frame_count"]) or final_completed,
            }
        ),
        message=f"Extracted {len(frame_rows)} frame{'s' if len(frame_rows) != 1 else ''}",
    )

    if payload.get("enqueue_segment"):
        worker_id = job.get("_worker_id")
        lease_token = job.get("_lease_token")
        enqueue_dispatch = getattr(context.repository, "enqueue_successor_dispatch", None)
        if not worker_id or not lease_token or not callable(enqueue_dispatch):
            raise RuntimeError(
                "Queued segmentation requires a leased worker and durable successor dispatch support."
            )
        roi_recording_defaults = context.config.processing.roi_recording
        frozen_segment_options = payload.get("segment_options")
        if frozen_segment_options is not None and not isinstance(frozen_segment_options, dict):
            raise ValueError("segment_options must be an object when supplied.")
        preparation_pipeline = payload.get("preparation_pipeline")
        if preparation_pipeline == "full_frame_extract_segment_v1":
            prepared_frames = [{
                "frame_id": str(row["id"]),
                "input_bytes": processing_queue_module.decoded_array_input_bytes(
                    row.get("payload_shape"), row.get("payload_dtype"),
                ),
            } for row in frame_rows]
            segment_batches = processing_queue_module.batch_processing_units_by_limit(
                prepared_frames,
                processing_queue_module.SEGMENT_FRAMES_PER_JOB,
                processing_queue_module.SEGMENT_INPUT_BYTES_PER_JOB,
            )
        else:
            segment_batches = [[{"frame_id": frame_id} for frame_id in result["frame_ids"]]]

        segment_dispatch_ids: list[str] = []
        segment_batch_sizes: list[int] = []
        for batch_index, batch in enumerate(segment_batches):
            batch_frame_ids = tuple(
                str(row["frame_id"]) if preparation_pipeline == "full_frame_extract_segment_v1"
                else row["frame_id"]
                for row in batch
            )
            batch_identity = hashlib.sha256(
                "\0".join(str(frame_id) for frame_id in batch_frame_ids).encode("utf-8")
            ).hexdigest()[:16]
            idempotency_key = (
                f"preparation-extract-segment:{job['id']}:{batch_index}:{batch_identity}"
                if preparation_pipeline == "full_frame_extract_segment_v1"
                else f"legacy-extract-segment:{job['id']}"
            )
            segment_dispatch = enqueue_dispatch(
                parent_job_id=str(job["id"]),
                worker_id=str(worker_id),
                lease_token=str(lease_token),
                stage=PipelineStage.SEGMENT,
                project_id=project_id,
                run_id=run_id,
                asset_id=asset_id,
                payload=SegmentFramesCommand(
                    selection=FrameSelection(frame_ids=batch_frame_ids),
                    options={
                        "padding": payload.get("padding", roi_recording_defaults.padding),
                        "roi_encoding": payload.get("roi_encoding"),
                        "small_roi_encoding": payload.get("small_roi_encoding", roi_recording_defaults.small_roi_encoding),
                        "large_roi_encoding": payload.get("large_roi_encoding", roi_recording_defaults.large_roi_encoding),
                        "large_roi_min_pixels": payload.get("large_roi_min_pixels", roi_recording_defaults.large_roi_min_pixels),
                        "roi_quality": payload.get("roi_quality", roi_recording_defaults.roi_quality),
                        "mask_encoding": payload.get("mask_encoding", roi_recording_defaults.mask_encoding),
                        **dict(frozen_segment_options or {}),
                        **({
                            "preparation_pipeline": preparation_pipeline,
                            "preparation_root_job_id": str(job["id"]),
                            "preparation_batch_index": batch_index,
                        } if preparation_pipeline == "full_frame_extract_segment_v1" else {}),
                        "collections": collections,
                    },
                ).to_payload(),
                depends_on=[str(job["id"])],
                summary=(
                    f"segment preparation batch {batch_index + 1}/{len(segment_batches)} "
                    f"for {len(batch_frame_ids)} extracted frames"
                    if preparation_pipeline == "full_frame_extract_segment_v1"
                    else f"segment queued for {len(frame_rows)} extracted frames"
                ),
                submitted_by_user_id=job.get("submitted_by_user_id"),
                submitted_by_username=job.get("submitted_by_username"),
                idempotency_key=idempotency_key,
            )
            if segment_dispatch is None:
                raise RuntimeError("Lease was lost before segmentation dispatch could be recorded.")
            segment_dispatch_ids.append(str(segment_dispatch["id"]))
            segment_batch_sizes.append(len(batch_frame_ids))
        if segment_dispatch_ids:
            result["segment_dispatch_id"] = segment_dispatch_ids[0]
        if preparation_pipeline == "full_frame_extract_segment_v1":
            result["segment_dispatch_ids"] = segment_dispatch_ids
            result["segment_batch_count"] = len(segment_dispatch_ids)
            result["segment_batch_sizes"] = segment_batch_sizes

    return result


@collect_result_timings()
def preprocess_frames_handler(job: dict[str, Any], context: AppContext) -> dict[str, Any]:
    """Worker handler for creating and storing preprocessed frame payloads."""
    if context.repository is None:
        raise RuntimeError("Preprocess frames handler requires a PostgresRepository.")

    command = PreprocessFramesCommand.from_payload(_job_payload(job))
    payload = command.to_payload()
    project_id = _job_project_id(job, context)
    asset_id = job.get("asset_id") or payload.get("asset_id")
    frame_ids = _payload_frame_ids(payload)

    if not frame_ids:
        if not asset_id:
            raise ValueError("Preprocess job requires asset_id, frame_id, or frame_ids.")
        frames = context.repository.list_frames(
            str(asset_id),
            project_id=project_id,
            start_frame=payload.get("start_frame"),
            end_frame=payload.get("end_frame"),
            limit=payload.get("limit"),
        )
        frame_ids = [str(frame["id"]) for frame in frames]

    if not frame_ids:
        return {
            "stage": PipelineStage.PREPROCESS_FRAMES.value,
            "project_id": project_id,
            "run_id": job.get("run_id") or payload.get("run_id"),
            "asset_id": asset_id,
            "frame_count": 0,
            "frame_ids": [],
        }

    resolved_asset_id = None if asset_id is None else str(asset_id)
    resolved_run_id = None if job.get("run_id") is None else str(job["run_id"])
    resolved_asset_ids: set[str] = set()
    resolved_run_ids: set[str] = set()
    preprocessing_defaults = context.config.processing.preprocessing
    min_field_value = payload.get("min_field_value")
    max_field_value = payload.get("max_field_value")
    apply_mask = payload.get("apply_mask", preprocessing_defaults.apply_mask)
    crop_enabled = payload.get("crop_enabled", preprocessing_defaults.crop_enabled)
    crop_x = payload.get("crop_x", preprocessing_defaults.crop_x)
    crop_y = payload.get("crop_y", preprocessing_defaults.crop_y)
    crop_w = payload.get("crop_w", preprocessing_defaults.crop_w)
    crop_h = payload.get("crop_h", preprocessing_defaults.crop_h)
    encoding = payload.get("encoding")
    quality = payload.get("quality")
    stored_rows = []
    progress = JobProgressReporter(
        job,
        context,
        stage=PipelineStage.PREPROCESS_FRAMES.value,
        unit="frames",
        total=len(frame_ids),
    )
    progress.start(f"Preprocessing {len(frame_ids)} frame{'s' if len(frame_ids) != 1 else ''}")
    _mark_frame_stage_status(
        context,
        project_id=project_id,
        frame_ids=frame_ids,
        stage=PipelineStage.PREPROCESS_FRAMES,
        status=JobStatus.WORKING,
        job_id=None if job.get("id") is None else str(job.get("id")),
    )

    frame_records: dict[str, FrameRecord] = {}
    for work_frame_ids in frame_id_work_units(frame_ids):
        progress.checkpoint()
        with measure_phase("selection.frame_metadata_lookup"):
            work_records = context.repository.get_frame_records(
                work_frame_ids,
                project_id=project_id,
            )
        records_by_id = {str(record.id): record for record in work_records}
        missing_frame_ids = [frame_id for frame_id in work_frame_ids if frame_id not in records_by_id]
        if missing_frame_ids:
            raise KeyError(f"Frame {missing_frame_ids[0]!r} was not found.")
        frame_records.update(records_by_id)
        for frame_id in work_frame_ids:
            frame_record = records_by_id[frame_id]
            if resolved_asset_id is None:
                resolved_asset_id = frame_record.asset_id
            resolved_asset_ids.add(frame_record.asset_id)
            if resolved_run_id is None:
                resolved_run_id = frame_record.run_id
            if frame_record.run_id is not None:
                resolved_run_ids.add(frame_record.run_id)

    completed_count = 0
    for work_frame_ids in frame_id_work_units(frame_ids):
        progress.checkpoint()
        processed_frames = []
        for frame_id in work_frame_ids:
            frame = retrieve_frame(
                frame_id,
                context=context,
                payload_kind="original",
                frame_record=frame_records[frame_id],
            )
            processed = preprocess_frame_for_segmentation(
                frame,
                min_field_value=min_field_value,
                max_field_value=max_field_value,
                apply_mask=apply_mask,
                crop_enabled=crop_enabled,
                crop_x=crop_x,
                crop_y=crop_y,
                crop_w=crop_w,
                crop_h=crop_h,
                context=context,
            )
            processed_frames.append((frame_id, processed))
        # Publication is the batch commit boundary. Recheck controls after CPU
        # processing so a pause/cancel does not publish the next batch.
        progress.checkpoint()
        stored_rows.extend(
            store_preprocessed_frames(
                processed_frames,
                context=context,
                project_id=project_id,
                encoding=encoding,
                quality=None if quality is None else int(quality),
            )
        )
        completed_count += len(work_frame_ids)
        progress.update(
            completed_count,
            current={"frame_id": work_frame_ids[-1], "index": completed_count},
            message=f"Preprocessed {completed_count}/{len(frame_ids)} frames",
        )

    if not resolved_asset_ids:
        raise ValueError("Preprocess job could not resolve selected frames.")
    result_asset_id = resolved_asset_id if len(resolved_asset_ids) == 1 else None
    result_run_id = resolved_run_id if len(resolved_run_ids) <= 1 else None

    progress.finish(
        completed=len(stored_rows),
        secondary={"preprocessed_frames": len(stored_rows)},
        message=f"Preprocessed {len(stored_rows)} frame{'s' if len(stored_rows) != 1 else ''}",
    )
    result = {
        "stage": PipelineStage.PREPROCESS_FRAMES.value,
        "project_id": project_id,
        "run_id": result_run_id,
        "asset_id": result_asset_id,
        "run_ids": sorted(resolved_run_ids),
        "asset_ids": sorted(resolved_asset_ids),
        "frame_count": len(stored_rows),
        "frame_ids": frame_ids,
        "preprocessed_frame_ids": [str(row.get("id")) for row in stored_rows],
    }
    _mark_frame_stage_status(
        context,
        project_id=project_id,
        frame_ids=frame_ids,
        stage=PipelineStage.PREPROCESS_FRAMES,
        status=JobStatus.SUCCEEDED,
        job_id=None if job.get("id") is None else str(job.get("id")),
    )
    _touch_processing_status_snapshot(context, project_id=project_id)
    return result


@collect_result_timings()
def background_frames_handler(job: dict[str, Any], context: AppContext) -> dict[str, Any]:
    """Worker handler for generating and assigning mean background fields."""
    if context.repository is None:
        raise RuntimeError("Background frames handler requires a PostgresRepository.")

    command = FrameBackgroundCommand.from_payload(_job_payload(job))
    payload = command.to_payload()
    project_id = _job_project_id(job, context)
    asset_id = job.get("asset_id") or payload.get("asset_id")
    frame_ids = _payload_frame_ids(payload)

    if not frame_ids:
        if not asset_id:
            raise ValueError("Background job requires asset_id, frame_id, or frame_ids.")
        frames = context.repository.list_frames(
            str(asset_id),
            project_id=project_id,
            start_frame=payload.get("start_frame"),
            end_frame=payload.get("end_frame"),
            limit=payload.get("limit"),
        )
        frame_ids = [str(frame["id"]) for frame in frames]

    if not frame_ids:
        return {
            "stage": PipelineStage.BACKGROUND_FRAMES.value,
            "project_id": project_id,
            "run_id": job.get("run_id") or payload.get("run_id"),
            "asset_id": asset_id,
            "frame_count": 0,
            "frame_ids": [],
        }

    resolved_asset_id = None if asset_id is None else str(asset_id)
    resolved_run_id = None if job.get("run_id") is None else str(job["run_id"])
    progress = JobProgressReporter(
        job,
        context,
        stage=PipelineStage.BACKGROUND_FRAMES.value,
        unit="frames",
        total=len(frame_ids),
    )
    progress.start(f"Generating background from {len(frame_ids)} frame{'s' if len(frame_ids) != 1 else ''}")
    for frame_id in frame_ids:
        progress.checkpoint()
        with measure_phase("selection.frame_metadata_lookup"):
            frame_record = context.repository.get_frame_record(frame_id, project_id=project_id)
        if frame_record is None:
            raise KeyError(f"Frame {frame_id!r} was not found.")
        if resolved_asset_id is None:
            resolved_asset_id = frame_record.asset_id
        elif frame_record.asset_id != resolved_asset_id:
            raise ValueError("Background jobs may only process frames from one asset.")
        if resolved_run_id is None:
            resolved_run_id = frame_record.run_id

    background_kwargs = {
        "context": context,
        "payload_kind": str(payload.get("payload_kind", "original")),
        "encoding": str(payload.get("encoding", "zstd")),
    }
    if payload.get("quality") is not None:
        background_kwargs["quality"] = payload.get("quality")
    if payload.get("window_stride") is not None:
        background_kwargs["window_stride"] = payload.get("window_stride")
    if payload.get("window_width") is not None:
        background_kwargs["window_width"] = payload.get("window_width")
    progress.checkpoint()
    result = ensure_asset_background_windows(frame_ids, **background_kwargs)
    result.update(
        {
            "stage": PipelineStage.BACKGROUND_FRAMES.value,
            "project_id": project_id,
            "run_id": resolved_run_id,
            "asset_id": resolved_asset_id,
            "frame_count": len(frame_ids),
            "frame_ids": frame_ids,
        }
    )
    progress.finish(
        completed=len(frame_ids),
        message=f"Generated background from {len(frame_ids)} frame{'s' if len(frame_ids) != 1 else ''}",
    )
    return result


def _memory_recipe_units_handler(job: dict[str, Any], context: AppContext) -> dict[str, Any]:
    """Execute frozen frame work units through the existing leased job runtime."""
    from ..services.processing_recipe_io import execute_frame_recipe

    project_id = _job_project_id(job, context)
    units = _job_payload(job).get("memory_recipe_units")
    if not isinstance(units, list) or not units or any(not isinstance(unit, Mapping) for unit in units):
        raise ValueError("memory_recipe_units must be a nonempty list of frozen frame manifests.")
    progress = JobProgressReporter(
        job, context, stage=PipelineStage.SEGMENT.value, unit="frames", total=len(units),
    )
    progress.start(f"Processing {len(units)} frozen frame recipe work units")
    checkpoints = []
    frame_ids = []
    product_count = 0
    for index, manifest in enumerate(units, start=1):
        progress.checkpoint()
        try:
            saved = execute_frame_recipe(
                context, project_id, manifest, job, checkpoint=lambda _phase: progress.checkpoint(),
            )
        except RefinementPublicationLeaseLost as exc:
            _raise_refinement_publication_claim_lost(progress, exc)
        checkpoints.append(str(saved["id"]))
        frame_ids.append(str(manifest["frame_id"]))
        product_count += int(saved["product_count"])
        progress.update(index, current={"frame_id": frame_ids[-1]}, secondary={"products": product_count})
    progress.finish(completed=len(units), secondary={"products": product_count})
    return {
        "stage": PipelineStage.SEGMENT.value,
        "execution_contract": "pelagia-frame-recipe-io-v1",
        "project_id": project_id, "frame_count": len(units), "frame_ids": frame_ids,
        "checkpoint_ids": checkpoints, "product_count": product_count,
    }


@collect_result_timings()
def roi_detection_handler(job: dict[str, Any], context: AppContext) -> dict[str, Any]:
    """Worker handler for segmenting stored frames into ROI detections."""
    if context.repository is None:
        raise RuntimeError("ROI detection handler requires a PostgresRepository.")

    if "registered_preset_recipe" in _job_payload(job):
        from ..services.preset_recipe_execution import execute_registered_recipe
        try:
            return execute_registered_recipe(job, context)
        except RefinementPublicationLeaseLost as exc:
            progress = JobProgressReporter(job, context, stage=PipelineStage.SEGMENT.value, unit="frames", total=None)
            _raise_refinement_publication_claim_lost(progress, exc)

    if "memory_recipe_units" in _job_payload(job):
        return _memory_recipe_units_handler(job, context)

    command = SegmentFramesCommand.from_payload(_job_payload(job))
    payload = command.to_payload()
    project_id = _job_project_id(job, context)
    asset_id = job.get("asset_id") or payload.get("asset_id")
    frame_ids = _payload_frame_ids(payload)

    if not frame_ids:
        if not asset_id:
            raise ValueError("Segment job requires asset_id, frame_id, or frame_ids.")
        frames = context.repository.list_frames(
            str(asset_id),
            project_id=project_id,
            start_frame=payload.get("start_frame"),
            end_frame=payload.get("end_frame"),
            limit=payload.get("limit"),
        )
        frame_ids = [str(frame["id"]) for frame in frames]

    if not frame_ids:
        return {
            "stage": PipelineStage.SEGMENT.value,
            "project_id": project_id,
            "run_id": job.get("run_id") or payload.get("run_id"),
            "asset_id": asset_id,
            "frame_count": 0,
            "detection_count": 0,
            "frame_ids": [],
            "detection_ids": [],
        }

    detections = []
    frame_ids_by_run: dict[str, list[str]] = {}
    detections_by_run: dict[str, list[DetectionRecord]] = {}
    asset_ids: set[str] = set()
    run_ids: set[str] = set()
    segmentation_payload = dict(payload)
    storage = resolve_project_storage_settings(context, project_id)
    for key, value in storage.roi_policy_payload().items():
        if segmentation_payload.get(key) is None:
            segmentation_payload[key] = value
    resolved_options = resolve_segmentation_options(segmentation_payload, context.config.processing)
    recording_options = resolved_options["roi_recording"]
    candidate_intermediate_policy = payload.get("candidate_intermediate_policy")
    if candidate_intermediate_policy is not None and not isinstance(candidate_intermediate_policy, Mapping):
        raise ValueError("candidate_intermediate_policy must be an object when supplied.")
    validate_allowed_storage_encodings(
        context,
        *[
            value
            for value in (
                recording_options.get("roi_encoding"),
                recording_options["small_roi_encoding"],
                recording_options["large_roi_encoding"],
                recording_options["mask_encoding"],
            )
            if value is not None
        ],
    )
    frame_payload_kind = resolved_options["source"]["frame_payload_kind"]
    frame_kwargs = segment_frame_kwargs(resolved_options)
    progress = JobProgressReporter(
        job,
        context,
        stage=PipelineStage.SEGMENT.value,
        unit="frames",
        total=len(frame_ids),
    )
    progress.start(f"Segmenting {len(frame_ids)} frame{'s' if len(frame_ids) != 1 else ''}")
    _mark_frame_stage_status(
        context,
        project_id=project_id,
        frame_ids=frame_ids,
        stage=PipelineStage.SEGMENT,
        status=JobStatus.WORKING,
        job_id=None if job.get("id") is None else str(job.get("id")),
    )

    for index, frame_id in enumerate(frame_ids, start=1):
        progress.checkpoint()
        with measure_phase("selection.frame_metadata_lookup"):
            frame_record = context.repository.get_frame_record(frame_id, project_id=project_id)
        if frame_record is None:
            raise KeyError(f"Frame {frame_id!r} was not found.")
        if not frame_record.run_id:
            raise ValueError(f"Frame {frame_id!r} does not include a run_id.")
        resolved_frame_run_id = str(frame_record.run_id)
        asset_ids.add(str(frame_record.asset_id))
        run_ids.add(resolved_frame_run_id)
        frame_ids_by_run.setdefault(resolved_frame_run_id, []).append(frame_id)
        detections_by_run.setdefault(resolved_frame_run_id, [])

        try:
            frame = retrieve_frame(frame_id, context=context, payload_kind=frame_payload_kind)
        except TypeError as exc:
            if "payload_kind" not in str(exc):
                raise
            frame = retrieve_frame(frame_id, context=context)
        frame_detections = segment_frame(
            frame,
            frame_record=frame_record,
            **frame_kwargs,
            context=context,
        )
        if candidate_intermediate_policy is not None:
            frozen_policy = dict(candidate_intermediate_policy)
            for detection in frame_detections:
                detection.metadata = {
                    **dict(detection.metadata or {}),
                    "candidate_intermediate_policy": frozen_policy,
                }
        detections.extend(frame_detections)
        detections_by_run[resolved_frame_run_id].extend(frame_detections)
        progress.update(
            index,
            current={"frame_id": frame_id, "index": index},
            secondary={"detections_created": len(detections)},
            message=f"Segmented {index}/{len(frame_ids)} frames",
        )

    inserted = []
    for resolved_frame_run_id, run_frame_ids in frame_ids_by_run.items():
        progress.checkpoint()
        with measure_phase("segmentation.database_update"):
            inserted.extend(
                context.repository.replace_frame_detections(
                    resolved_frame_run_id,
                    run_frame_ids,
                    detections_by_run[resolved_frame_run_id],
                    project_id=project_id,
                    returning="ids",
                )
            )
    _mark_frame_stage_status(
        context,
        project_id=project_id,
        frame_ids=frame_ids,
        stage=PipelineStage.SEGMENT,
        status=JobStatus.SUCCEEDED,
        job_id=None if job.get("id") is None else str(job.get("id")),
    )
    _refresh_frame_status_counts(
        context,
        project_id=project_id,
        frame_ids=frame_ids,
        asset_id=next(iter(asset_ids)) if len(asset_ids) == 1 else None,
    )
    _touch_processing_status_snapshot(context, project_id=project_id)
    progress.finish(
        completed=len(frame_ids),
        secondary={"detections_created": len(inserted)},
        message=f"Segmented {len(frame_ids)} frame{'s' if len(frame_ids) != 1 else ''}; {len(inserted)} detections",
    )
    return {
        "stage": PipelineStage.SEGMENT.value,
        "project_id": project_id,
        "run_id": next(iter(run_ids)) if len(run_ids) == 1 else None,
        "asset_id": next(iter(asset_ids)) if len(asset_ids) == 1 else None,
        "run_ids": sorted(run_ids),
        "asset_ids": sorted(asset_ids),
        "frame_count": len(frame_ids),
        "detection_count": len(inserted),
        "frame_ids": frame_ids,
        "detection_ids": [row.get("id") for row in inserted],
        "resolved_options": resolved_options,
        "candidate_intermediate_policy": (
            None if candidate_intermediate_policy is None else dict(candidate_intermediate_policy)
        ),
    }


def _roi_refinement_options_from_payload(payload: dict[str, Any], context: AppContext) -> RoiRefinementOptions:
    defaults = context.config.processing.roi_refinement
    return RoiRefinementOptions(
        max_iterations=int(payload.get("max_iterations", defaults.max_iterations)),
        expansion_pixels=payload.get("expansion_pixels", defaults.expansion_pixels),
        edge_touch_margin=int(payload.get("edge_touch_margin", defaults.edge_touch_margin)),
        encoding=_resolved_roi_refinement_encoding(payload.get("encoding", defaults.encoding)),
        overlap_reconciliation_enabled=bool(
            payload.get(
                "overlap_reconciliation_enabled",
                defaults.overlap_reconciliation_enabled,
            )
        ),
        overlap_iou_threshold=float(
            payload.get("overlap_iou_threshold", defaults.overlap_iou_threshold)
        ),
        overlap_containment_threshold=float(
            payload.get(
                "overlap_containment_threshold",
                defaults.overlap_containment_threshold,
            )
        ),
        residual_discovery_enabled=bool(
            payload.get(
                "residual_discovery_enabled",
                defaults.residual_discovery_enabled,
            )
        ),
        residual_max_iterations=int(
            payload.get("residual_max_iterations", defaults.residual_max_iterations)
        ),
        residual_roi_assembly_method=payload.get(
            "residual_roi_assembly_method",
            defaults.residual_roi_assembly_method,
        ),
        residual_roi_assembly_connectivity=int(
            payload.get(
                "residual_roi_assembly_connectivity",
                defaults.residual_roi_assembly_connectivity,
            )
        ),
        residual_min_area=payload.get("residual_min_area", defaults.residual_min_area),
        residual_min_width=payload.get("residual_min_width", defaults.residual_min_width),
        residual_min_height=payload.get("residual_min_height", defaults.residual_min_height),
        residual_min_width_plus_height=payload.get(
            "residual_min_width_plus_height",
            defaults.residual_min_width_plus_height,
        ),
        residual_padding=payload.get("residual_padding", defaults.residual_padding),
    )


def _resolved_roi_refinement_encoding(value: Any) -> str | None:
    if value is None:
        return None
    normalized = str(value).strip().lower()
    return None if normalized in {"", "auto", "default", "none", "null"} else normalized


@collect_result_timings(unit_count_key="detection_count")
def roi_refinement_handler(job: dict[str, Any], context: AppContext) -> dict[str, Any]:
    """Worker handler for refining candidate ROI masks into detections_refined rows."""
    if context.repository is None:
        raise RuntimeError("ROI refinement handler requires a PostgresRepository.")

    command = RoiRefinementCommand.from_payload(_job_payload(job))
    payload = command.to_payload()
    project_id = _job_project_id(job, context)
    detection_ids = [str(detection_id) for detection_id in payload.get("detection_ids", []) if detection_id]
    if not detection_ids:
        raise ValueError("ROI refinement job requires detection_ids.")

    progress = JobProgressReporter(
        job,
        context,
        stage=PipelineStage.ROI_REFINEMENT.value,
        unit="rois",
        total=len(detection_ids),
    )
    progress.start(f"Refining {len(detection_ids)} ROI{'s' if len(detection_ids) != 1 else ''}")

    with measure_phase("selection.detection_metadata_lookup"):
        candidate_rows = context.repository.get_detections(detection_ids, project_id=project_id)
    loaded_ids = {str(row["id"]) for row in candidate_rows}
    missing_ids = list(dict.fromkeys(detection_id for detection_id in detection_ids if detection_id not in loaded_ids))
    if missing_ids:
        raise KeyError(f"Detection(s) not found: {', '.join(missing_ids)}")
    skipped_count = sum(row.get("roi_payload") is None for row in candidate_rows)
    candidate_rows = [row for row in candidate_rows if row.get("roi_payload") is not None]
    if not candidate_rows:
        progress.finish(completed=0, skipped=skipped_count, message="Skipped candidates without stored ROI crops")
        return {"stage": PipelineStage.ROI_REFINEMENT.value, "project_id": project_id,
                "detection_count": 0, "refined_count": 0, "stored_count": 0,
                "skipped_count": skipped_count, "detection_ids": detection_ids}
    candidate_frame_ids = sorted({str(row["frame_id"]) for row in candidate_rows if row.get("frame_id")})
    try:
        _mark_frame_stage_status(
            context,
            project_id=project_id,
            frame_ids=candidate_frame_ids,
            stage=PipelineStage.ROI_REFINEMENT,
            status=JobStatus.WORKING,
            job_id=None if job.get("id") is None else str(job.get("id")),
            **progress.claim_identity,
        )
    except RefinementPublicationLeaseLost as exc:
        _raise_refinement_publication_claim_lost(progress, exc)
    progress.update(
        0,
        current={"loaded_candidates": len(candidate_rows)},
        secondary={"loaded_candidates": len(candidate_rows)},
        message=f"Loaded {len(candidate_rows)} ROI candidate{'s' if len(candidate_rows) != 1 else ''}",
        force=True,
    )

    defaults = context.config.processing.roi_refinement
    requested_method = str(payload.get("method") or defaults.default_method).strip().lower()
    if requested_method not in {"oracle", "identity", HEURISTIC_EDGE_METHOD_NAME, HEURISTIC_V2_METHOD_NAME, HEURISTIC_V2B_METHOD_NAME, HEURISTIC_V3_METHOD_NAME}:
        raise ValueError(f"Unsupported ROI refinement method: {requested_method!r}.")
    backend = None
    method = "identity"
    if requested_method == "oracle":
        model_ref = payload.get("model_ref") or context.config.oracle.default_mask_model
        if not model_ref:
            raise ValueError("ROI refinement requires a sealed Oracle artifact ID")
        with measure_phase("refinement.model_resolution"):
            backend = context.oracle or OracleRoiRefinementBackend(
                OracleInferenceClient(context.config.oracle),
                model_ref,
                fingerprint=payload.get("model_fingerprint"),
            )
        method = backend.method_name
    elif requested_method == HEURISTIC_EDGE_METHOD_NAME:
        backend = HeuristicEdgeRefinementBackend(
            HeuristicEdgeRefinementParameters(
                gradient_percentile=float(
                    payload.get(
                        "heuristic_gradient_percentile",
                        defaults.heuristic_gradient_percentile,
                    )
                ),
                axis_exclusion_degrees=float(
                    payload.get(
                        "heuristic_axis_exclusion_degrees",
                        defaults.heuristic_axis_exclusion_degrees,
                    )
                ),
                max_growth_pixels=int(
                    payload.get(
                        "heuristic_max_growth_pixels",
                        defaults.heuristic_max_growth_pixels,
                    )
                ),
            )
        )
        method = backend.method_name
    elif requested_method in {HEURISTIC_V2_METHOD_NAME, HEURISTIC_V2B_METHOD_NAME}:
        parameters = HeuristicV2RefinementParameters(
            max_growth_pixels=int(payload.get("v2_max_growth_pixels", defaults.v2_max_growth_pixels)),
            threshold_step=float(payload.get("v2_threshold_step", defaults.v2_threshold_step)),
            minimum_foreground_intensity=payload.get("v2_minimum_foreground_intensity", defaults.v2_minimum_foreground_intensity),
            minimum_boundary_coverage=float(payload.get("v2_minimum_boundary_coverage", defaults.v2_minimum_boundary_coverage)),
            stable_area_growth_ratio=float(payload.get("v2_stable_area_growth_ratio", defaults.v2_stable_area_growth_ratio)),
        )
        backend = (
            HeuristicV2RefinementBackend(parameters)
            if requested_method == HEURISTIC_V2_METHOD_NAME
            else HeuristicV2bRefinementBackend(parameters)
        )
        method = backend.method_name
    elif requested_method == HEURISTIC_V3_METHOD_NAME:
        backend = HeuristicV3RefinementBackend(HeuristicV3RefinementParameters(
            max_growth_pixels=int(payload.get("v3_max_growth_pixels", defaults.v3_max_growth_pixels)),
            foreground_fraction=float(payload.get("v3_foreground_fraction", defaults.v3_foreground_fraction)),
            intensity_weight=float(payload.get("v3_intensity_weight", defaults.v3_intensity_weight)),
            boundary_weight=float(payload.get("v3_boundary_weight", defaults.v3_boundary_weight)),
            growth_penalty=float(payload.get("v3_growth_penalty", defaults.v3_growth_penalty)),
            gradient_sigma=payload.get("v3_gradient_sigma", defaults.v3_gradient_sigma),
            max_graph_pixels=int(payload.get("v3_max_graph_pixels", defaults.v3_max_graph_pixels)),
        ))
        method = backend.method_name
    with measure_phase("refinement.options_resolution"):
        options = _roi_refinement_options_from_payload(payload, context)
        storage = resolve_project_storage_settings(context, project_id)
        if options.encoding is not None:
            validate_allowed_storage_encodings(context, options.encoding)
    allow_frame_expansion = bool(payload.get("allow_frame_expansion", True))
    expansion_payload_kind = str(payload.get("expansion_frame_payload_kind", "preprocessed"))
    if requested_method in {HEURISTIC_V2_METHOD_NAME, HEURISTIC_V2B_METHOD_NAME, HEURISTIC_V3_METHOD_NAME} and expansion_payload_kind != "preprocessed":
        raise ValueError(f"{requested_method} requires preprocessed frame intensities for crop expansion.")
    frame_loader = None
    if allow_frame_expansion:
        # Keep only a small working set when expansion revisits source frames.
        @lru_cache(maxsize=2)
        def frame_loader(frame_id: str):
            return retrieve_frame(
                str(frame_id), context=context, payload_kind=expansion_payload_kind,
            ).read()

    with measure_phase("refinement.record_construction"):
        detection_records = [DetectionRecord.from_row(row) for row in candidate_rows]
        all_candidate_seeds = None
        if requested_method in {
            HEURISTIC_EDGE_METHOD_NAME,
            HEURISTIC_V2_METHOD_NAME,
            HEURISTIC_V2B_METHOD_NAME,
            HEURISTIC_V3_METHOD_NAME,
        }:
            all_candidate_seeds = [
                DetectionRecord.from_row(row)
                for row in context.repository.get_frame_candidate_seed_records(
                    candidate_frame_ids,
                    project_id=project_id,
                    run_ids=sorted({record.run_id for record in detection_records}),
                )
            ]
    progress.checkpoint()
    results = (
        identity_refine_detections(detection_records, frame_loader=frame_loader, options=options)
        if requested_method == "identity"
        else refine_detections(
            detection_records,
            backend=backend,
            frame_loader=frame_loader,
            options=options,
            method=method,
            all_candidate_seeds=all_candidate_seeds,
        )
    )
    refined_records = [
        result.as_detection_record(
            encoding=choose_roi_encoding(
                result.roi,
                encoding=options.encoding,
                small_roi_encoding=storage.small_roi_encoding,
                large_roi_encoding=storage.large_roi_encoding,
                large_roi_min_pixels=storage.large_roi_min_pixels,
            ),
            quality=storage.roi_quality,
            mask_encoding=storage.mask_encoding,
        )
        for result in results
    ]
    # Refinement may be a single model batch; pause/cancel again immediately
    # before its durable publication boundary.
    progress.checkpoint()
    publication_claim = progress.claim_identity
    try:
        with measure_phase("refinement.database_update"):
            stored = context.repository.upsert_refined_detections(
                [
                    (refined_storage_candidate_detection_id(result), refined)
                    for result, refined in zip(results, refined_records)
                ],
                job_id=job.get("id"),
                project_id=project_id,
                **publication_claim,
            )
    except RefinementPublicationLeaseLost as exc:
        # A pause request is acknowledged here when it won the publication
        # lock. Any other failed claim, including an expired/reclaimed lease,
        # must not continue into post-publication status updates.
        _raise_refinement_publication_claim_lost(progress, exc)
    run_ids = sorted({record.run_id for record in detection_records})
    frame_ids = sorted({record.frame_id for record in detection_records})
    try:
        with measure_phase("refinement.connection_assessment"):
            connection_assessment = assess_refined_roi_connections(
                repository=context.repository,
                project_id=project_id,
                asset_ids={str(row["asset_id"]) for row in candidate_rows if row.get("asset_id")},
                defaults=context.config.processing.roi_continuity,
                run_id=run_ids[0] if len(run_ids) == 1 else None,
                job_id=None if job.get("id") is None else str(job.get("id")),
                **publication_claim,
            )
        _mark_frame_stage_status(
            context,
            project_id=project_id,
            frame_ids=frame_ids,
            stage=PipelineStage.ROI_REFINEMENT,
            status=JobStatus.SUCCEEDED,
            job_id=None if job.get("id") is None else str(job.get("id")),
            **publication_claim,
        )
    except RefinementPublicationLeaseLost as exc:
        _raise_refinement_publication_claim_lost(progress, exc)
    _refresh_frame_status_counts(
        context,
        project_id=project_id,
        frame_ids=frame_ids,
    )
    _touch_processing_status_snapshot(context, project_id=project_id)
    progress.finish(
        completed=len(detection_records),
        skipped=skipped_count,
        secondary={
            "refined_created": len(refined_records),
            "stored_count": len(stored),
            "synthetic_refined_count": sum(
                1 for result in results if result.candidate_detection.metadata.get("synthetic_candidate")
            ),
        },
        message=f"Refined {len(refined_records)} ROI{'s' if len(refined_records) != 1 else ''}",
    )
    return {
        "stage": PipelineStage.ROI_REFINEMENT.value,
        "project_id": project_id,
        "run_id": job.get("run_id") or payload.get("run_id") or (run_ids[0] if len(run_ids) == 1 else None),
        "asset_id": job.get("asset_id") or payload.get("asset_id"),
        "detection_count": len(detection_records),
        "skipped_count": skipped_count,
        "refined_count": len(refined_records),
        "stored_count": len(stored),
        "connection_assessment": connection_assessment,
        "synthetic_refined_count": sum(
            1 for result in results if result.candidate_detection.metadata.get("synthetic_candidate")
        ),
        "detection_ids": detection_ids,
        "refined_detection_ids": [row.get("id") for row in stored],
        "frame_ids": frame_ids,
        "inference_backend": (
            "none" if requested_method == "identity"
            else "pelagia_builtin" if requested_method in {HEURISTIC_EDGE_METHOD_NAME, HEURISTIC_V2_METHOD_NAME, HEURISTIC_V2B_METHOD_NAME, HEURISTIC_V3_METHOD_NAME}
            else "oracle_builder"
        ),
        "model_ref": (
            None if requested_method in {"identity", HEURISTIC_EDGE_METHOD_NAME, HEURISTIC_V2_METHOD_NAME, HEURISTIC_V2B_METHOD_NAME, HEURISTIC_V3_METHOD_NAME}
            else payload.get("model_ref") or context.config.oracle.default_mask_model
        ),
        "method": requested_method,
        "refinement_method": method,
        "resolved_options": {
            "max_iterations": options.max_iterations,
            "expansion_pixels": options.expansion_pixels,
            "edge_touch_margin": options.edge_touch_margin,
            "encoding": options.encoding,
            "overlap_reconciliation_enabled": options.overlap_reconciliation_enabled,
            "overlap_iou_threshold": options.overlap_iou_threshold,
            "overlap_containment_threshold": options.overlap_containment_threshold,
            "residual_discovery_enabled": options.residual_discovery_enabled,
            "residual_max_iterations": options.residual_max_iterations,
            "residual_roi_assembly_method": options.residual_roi_assembly_method,
            "residual_roi_assembly_connectivity": options.residual_roi_assembly_connectivity,
            "residual_min_area": options.residual_min_area,
            "residual_min_width": options.residual_min_width,
            "residual_min_height": options.residual_min_height,
            "residual_min_width_plus_height": options.residual_min_width_plus_height,
            "residual_padding": options.residual_padding,
            "allow_frame_expansion": allow_frame_expansion,
            "expansion_frame_payload_kind": expansion_payload_kind,
        },
    }


@collect_result_timings(unit_count_key="segment_count")
def roi_continuity_handler(job: dict[str, Any], context: AppContext) -> dict[str, Any]:
    """Persist an audited logical assembly of adjacent line-scan ROI segments."""
    if context.repository is None:
        raise RuntimeError("ROI continuity handler requires a PostgresRepository.")
    payload = RoiContinuityCommand.from_payload(_job_payload(job)).to_payload()
    project_id = _job_project_id(job, context)
    if project_id is None:
        raise ValueError("ROI continuity requires a project_id.")
    defaults = context.config.processing.roi_continuity
    if not defaults.enabled:
        raise ValueError("ROI continuity is disabled by configuration.")
    asset_id = str(payload["asset_id"])
    asset = context.repository.get_asset(asset_id, project_id=project_id)
    metadata = dict((asset or {}).get("metadata") or {})
    declared = bool(metadata.get("line_scan") or metadata.get("line_scan_geometry"))
    if defaults.require_line_scan_metadata and not declared:
        raise ValueError("ROI continuity requires asset metadata declaring line_scan geometry.")
    geometry_metadata = metadata.get("line_scan_geometry") or metadata.get("line_scan")
    asset_axis = (
        geometry_metadata.get("scan_axis", geometry_metadata.get("axis", defaults.scan_axis))
        if isinstance(geometry_metadata, dict)
        else defaults.scan_axis
    )
    geometry = LineScanGeometry(
        declared=declared or not defaults.require_line_scan_metadata,
        scan_axis=str(payload.get("scan_axis", asset_axis)),
    )
    options = RoiContinuityOptions(
        min_link_score=float(payload.get("min_link_score", defaults.min_link_score)),
    )
    assessed = assess_asset_roi_connections(
        repository=context.repository,
        project_id=project_id,
        asset_id=asset_id,
        geometry=geometry,
        options=options,
        line_scan_declared=declared,
        run_id=job.get("run_id"),
        job_id=job.get("id"),
    )
    return {"stage": PipelineStage.ROI_CONTINUITY.value, "project_id": project_id, **assessed}


def _classification_target_snapshot(repository, *, project_id: str, command: ClassificationCommand) -> list[str]:
    """Capture the project-scoped target population before evidence writes change it."""
    selected: list[str] = []
    after_created_at = None
    after_id = None
    while True:
        rows = repository.list_classification_targets(
            project_id=project_id, model_ref=command.model_ref,
            evidence_kind=command.evidence_kind, roi_ids=command.roi_ids,
            selection=command.selection.to_payload(), limit=1000,
            after_created_at=after_created_at, after_id=after_id,
        )
        if not rows:
            break
        selected.extend(str(row["id"]) for row in rows)
        after_created_at, after_id = rows[-1]["created_at"], str(rows[-1]["id"])
        if len(rows) < 1000:
            break
    return selected


def _classification_target_inputs(repository, *, project_id: str, command: ClassificationCommand,
                                  roi_ids: list[str], capabilities: dict[str, Any]) -> list[tuple[dict[str, Any], OracleInferenceItem]]:
    from ..services.oracle_feature_inputs import resolve_model_features

    rows = repository.list_classification_targets(
        project_id=project_id, model_ref=command.model_ref,
        evidence_kind=command.evidence_kind, roi_ids=roi_ids,
        selection={"evidence_state": "all"}, limit=len(roi_ids),
    )
    indexed = {str(row["id"]): row for row in rows}
    if set(indexed) != set(roi_ids):
        raise RuntimeError("A selected refined ROI is no longer available in this project")
    prepared = []
    features_by_frame = {}
    required = capabilities.get("required_inputs") or []
    accepts_mask = "refined_mask" in [*required, *(capabilities.get("optional_inputs") or [])]
    for roi_id in roi_ids:
        row = indexed[roi_id]
        with measure_phase("classification.roi_decode"):
            image = decode_array_payload(
                row["roi_payload"],
                {"kvstore_encoding": row.get("roi_encoding"), "kvstore_format": row.get("roi_format"),
                 "dtype": row.get("roi_dtype"), "shape": row.get("roi_shape")},
            )
        with measure_phase("classification.roi_crop"):
            mask = None
            if accepts_mask:
                if row.get("mask_payload") is not None:
                    mask = decode_array_payload(
                        row["mask_payload"],
                        {"kvstore_encoding": row.get("mask_encoding"), "kvstore_format": row.get("mask_format"),
                         "dtype": row.get("mask_dtype"), "shape": row.get("mask_shape")},
                    )
                elif "refined_mask" in required:
                    raise ValueError(f"Selected artifact requires the refined mask for ROI {roi_id}.")
            crop = refined_bbox_classification_crop(image, row, refined_mask=mask)
        frame_id = str(row.get("frame_id") or "")
        if frame_id not in features_by_frame:
            features_by_frame[frame_id] = resolve_model_features(
                repository, project_id, capabilities,
                lambda: repository.get_frame(frame_id, project_id=project_id) if frame_id else None,
            )
        features = features_by_frame[frame_id]
        prepared.append((row, OracleInferenceItem(
            resource_type="refined_detection", resource_id=roi_id,
            inputs=crop.inputs,
            metadata={"project_id": project_id, "classification_input": crop.metadata | features,
                      **features},
        )))
    return prepared


@collect_result_timings(unit_count_key="detection_count")
def classification_handler(job: dict[str, Any], context: AppContext) -> dict[str, Any]:
    """Persist correlated V2 image evidence without creating human annotations."""
    if _job_payload(job).get("kind") == "preset_ml_evidence":
        from .stages.preset_ml_evidence import handle

        return handle(job, context)
    if context.repository is None:
        raise RuntimeError("Classification handler requires a PostgresRepository.")
    command = ClassificationCommand.from_payload(_job_payload(job))
    project_id = _job_project_id(job, context)
    if project_id is None:
        raise ValueError("Classification jobs require project_id.")
    client = context.oracle
    owns_client = not callable(getattr(client, "predict_batch", None))
    if owns_client:
        client = OracleInferenceClient(context.config.oracle)
    inference_run = None
    progress = None
    completed = 0
    batch_number = 0
    batch_count = 0
    oracle_execution_ms = 0.0
    oracle_execution_count = 0
    try:
        detail = client.get_model(command.model_ref)
        capabilities = detail.get("capabilities") or {}
        fingerprint = str(detail.get("fingerprint_sha256") or "")
        if command.model_fingerprint and command.model_fingerprint != fingerprint:
            raise RuntimeError("Oracle model fingerprint changed after the job was queued")
        if len(fingerprint) != 64 or capabilities.get("model_task") != command.evidence_kind or capabilities.get("request_task") != "classification":
            raise RuntimeError("Selected Oracle artifact is incompatible with this evidence job")
        if capabilities.get("output_schema_name") != "oracle_builder.inference.v2.image_output" or capabilities.get("output_schema_version") != IMAGE_OUTPUT_VERSION:
            raise RuntimeError("Selected Oracle artifact has an unsupported image output schema")
        warm = client.warm_model(command.model_ref, fingerprint)
        with measure_phase("classification.target_database_read"):
            selected_ids = _classification_target_snapshot(context.repository, project_id=project_id, command=command)
        effective_max_items = (
            client.effective_max_items(command.model_ref, fingerprint)
            if callable(getattr(client, "effective_max_items", None))
            else resolved_oracle_max_items(
                warm,
                configured_limit=int(context.config.oracle.max_items_per_request),
            )
        )
        requested_batch_size = min(
            context.config.oracle.max_items_per_request,
            ORACLE_PROTOCOL_MAX_ITEMS,
            effective_max_items,
        )
        inference_run = context.repository.create_classification_inference_run(
            project_id=project_id, job_id=None if job.get("id") is None else str(job["id"]),
            model_selector=command.model_ref, evidence_kind=command.evidence_kind,
            artifact_id=command.model_ref, artifact_fingerprint=fingerprint,
            output_schema_version=IMAGE_OUTPUT_VERSION,
            parameters={"roi_ids": list(command.roi_ids), "selection": command.selection.to_payload(),
                        "selected_roi_ids": selected_ids, "target_count": len(selected_ids),
                        "batch_size": requested_batch_size, "evidence_kind": command.evidence_kind,
                        "input_crop_policy": CLASSIFICATION_CROP_POLICY},
        )
        parameters = inference_run.get("parameters") or {}
        if isinstance(parameters, str):
            import json
            parameters = json.loads(parameters)
        target_ids = list(parameters.get("selected_roi_ids") or selected_ids)
        target_count = len(target_ids)
        batch_size = int(parameters.get("batch_size") or requested_batch_size)
        if batch_size < 1 or batch_size > ORACLE_PROTOCOL_MAX_ITEMS:
            raise RuntimeError("Stored Oracle batch size is invalid")
        progress = JobProgressReporter(job, context, stage=PipelineStage.CLASSIFY.value,
                                       unit="rois", total=target_count)
        progress.start(f"Preparing {target_count} refined ROIs for Oracle inference")
        prior_batches = context.repository.list_classification_inference_batches(
            project_id=project_id, inference_run_id=str(inference_run["id"]),
        )
        completed_prefix = 0
        for prior_index, batch in enumerate(prior_batches):
            ids = {str(item["refined_detection_id"]) for item in batch["items"]}
            expected_slice = set(target_ids[completed_prefix:completed_prefix + len(ids)])
            if ids != expected_slice or int(batch["batch_index"]) != prior_index:
                raise RuntimeError("Stored Oracle batch ledger differs from the selected ROI snapshot")
            completed_prefix += len(ids)
        if completed_prefix > target_count:
            raise RuntimeError("Stored Oracle batch ledger exceeds the selected ROI snapshot")
        batches = list(prior_batches)
        for start in range(completed_prefix, target_count, batch_size):
            batches.append({"batch_index": len(batches), "request_id": None,
                            "items": [{"refined_detection_id": roi_id} for roi_id in target_ids[start:start + batch_size]]})
        batch_count = len(batches)
        evidence_context = None
        embedding_context = None
        clustering_context = None
        output_fields = list(capabilities.get("default_outputs") or [])
        batch_index = 0
        while batch_index < len(batches):
            batch = batches[batch_index]
            batch_number = batch_index + 1
            progress.checkpoint()
            if batch["items"] and all(
                item.get("status") == "succeeded" for item in batch["items"]
            ):
                completed += len(batch["items"])
                progress.update(
                    completed,
                    current={"phase": "resuming", "batch": batch_number,
                             "batch_count": batch_count},
                    message=f"Recovered completed batch {batch_number} of {batch_count}",
                    reset_rate=True,
                )
                batch_index += 1
                continue
            roi_ids = [str(item["refined_detection_id"]) for item in batch["items"]]
            progress.update(completed, current={"phase": "loading_inputs", "batch": batch_number,
                                                "batch_count": batch_count},
                            message=f"Loading ROI inputs for batch {batch_number} of {batch_count}", force=True)
            with measure_phase("classification.target_database_read"):
                pairs = _classification_target_inputs(context.repository, project_id=project_id,
                                                      command=command, roi_ids=roi_ids, capabilities=capabilities)
            request_id = str(batch.get("request_id") or uuid.uuid5(
                uuid.NAMESPACE_URL, f"pelagia:oracle:{inference_run['id']}:{batch_number - 1}"))
            items = []
            for row, item in pairs:
                item_id = next((str(old["item_id"]) for old in batch["items"]
                                if str(old["refined_detection_id"]) == str(row["id"]) and old.get("item_id")), None)
                item_id = item_id or str(uuid.uuid5(uuid.NAMESPACE_URL,
                                                    f"pelagia:oracle:{inference_run['id']}:{row['id']}"))
                items.append(OracleInferenceItem(item.resource_type, item.resource_id,
                                                 item.inputs, item.metadata, item_id=item_id))
            prepared = client.prepare_items(items, request_id=request_id)
            # Split unreserved work by the actual encoded frame size. NPZ
            # compression varies with image content, so pixel counts alone
            # cannot enforce Oracle's 32 MiB public request limit.
            frame_limit = min(context.config.oracle.max_payload_bytes, 32 * 1024 * 1024)
            frame_options = V2ResponseOptions(
                outputs=frozenset(output_fields),
                max_output_bytes=context.config.oracle.max_output_bytes_per_item,
            )
            def fits_frame(candidate_count: int) -> bool:
                encoded = encode_v2_inference_request(V2InferenceRequest(
                    request_id, "classification", prepared[:candidate_count], frame_options,
                ))
                return len(encoded) <= frame_limit

            if fits_frame(len(prepared)):
                fitting = len(prepared)
            else:
                lower, upper = 0, len(prepared)
                while lower + 1 < upper:
                    middle = (lower + upper) // 2
                    if fits_frame(middle):
                        lower = middle
                    else:
                        upper = middle
                fitting = lower
            if fitting == 0:
                raise RuntimeError("One ROI exceeds Oracle Builder's configured V2 frame limit")
            if fitting < len(prepared):
                if batch.get("request_id"):
                    raise RuntimeError("A reserved Oracle batch exceeds the current V2 frame limit")
                remainder = batch["items"][fitting:]
                batch["items"] = batch["items"][:fitting]
                batches.insert(batch_index + 1, {
                    "batch_index": batch_index + 1, "request_id": None,
                    "items": remainder,
                })
                for later_index in range(batch_index + 2, len(batches)):
                    batches[later_index]["batch_index"] = later_index
                pairs, items, prepared = pairs[:fitting], items[:fitting], prepared[:fitting]
                batch_count = len(batches)
            prepared_by_id = {str(row["id"]): value for (row, _), value in zip(pairs, prepared, strict=True)}
            ledger_items = [{"refined_detection_id": str(row["id"]), "item_id": value.item_id,
                             "input_sha256": value.input_sha256}
                            for (row, _), value in zip(pairs, prepared, strict=True)]
            context.repository.reserve_classification_inference_batch(
                project_id=project_id, inference_run_id=str(inference_run["id"]),
                request_id=request_id, batch_index=batch_number - 1, items=ledger_items,
            )
            already_succeeded = {
                str(item["item_id"])
                for item in batch["items"]
                if item.get("status") == "succeeded" and item.get("item_id")
            }
            unresolved = {value.item_id for value in prepared} - already_succeeded
            for attempt in range(max(1, context.config.oracle.retry_attempts + 1)):
                progress.update(completed, current={"phase": "oracle_inference", "batch": batch_number,
                                                    "batch_count": batch_count, "attempt": attempt + 1},
                                message=f"Oracle inference batch {batch_number} of {batch_count}", force=True)
                responses = client.predict_batch(command.model_ref, items, fingerprint=fingerprint,
                                                 task="classification", outputs=output_fields,
                                                 request_id=request_id)
                outcomes = []
                class_records = []
                embedding_records = []
                cluster_records = []
                embedding_payload_records: list[tuple[list[dict[str, Any]], bytes]] = []
                for (target, submitted_input), response in zip(pairs, responses, strict=True):
                    row = response.result
                    item_id = str(row["item_id"])
                    prepared_item = prepared_by_id[str(target["id"])]
                    if row.get("input_sha256") != prepared_item.input_sha256:
                        raise RuntimeError("Oracle returned a different ROI input hash")
                    status = "succeeded" if row.get("status") == "ok" else "failed"
                    if item_id not in unresolved:
                        continue
                    outcomes.append({"item_id": item_id, "refined_detection_id": str(target["id"]),
                                     "input_sha256": prepared_item.input_sha256, "status": status,
                                     "detail": row.get("error") or {}})
                    if status != "succeeded":
                        continue
                    output_v2 = dict(row.get("output") or {})
                    output = normalize_image_output(output_v2, expected_task=command.evidence_kind)
                    model = dict(row.get("model") or {})
                    if model.get("artifact_id") != command.model_ref or model.get("artifact_fingerprint") != fingerprint:
                        raise RuntimeError("Oracle result model differs from the pinned artifact")
                    execution = row.get("execution") or {}
                    duration_ms = row.get("duration_ms") or execution.get("duration_ms")
                    if isinstance(duration_ms, (int, float)):
                        oracle_execution_ms += float(duration_ms)
                        oracle_execution_count += 1
                    if command.evidence_kind == "classification" and evidence_context is None:
                        with measure_phase("classification.evidence_context_database_write"):
                            evidence_context = context.repository.prepare_classification_evidence_context(
                                project_id=project_id, inference_run_id=str(inference_run["id"]),
                                model=model, probabilities=list(output["probabilities"]),
                            )
                    elif command.evidence_kind == "embedding" and embedding_context is None:
                        embedding_context = context.repository.prepare_embedding_evidence_context(
                            project_id=project_id, inference_run_id=str(inference_run["id"]), model=model,
                        )
                    elif command.evidence_kind == "clustering" and clustering_context is None:
                        clustering_context = context.repository.prepare_clustering_evidence_context(
                            project_id=project_id, inference_run_id=str(inference_run["id"]), model=model,
                        )
                    embedding = output.pop("embedding", None)
                    embedding_ref = embedding_dtype = embedding_sha256 = None
                    embedding_shape = None
                    if isinstance(embedding, np.ndarray):
                        with measure_phase("classification.embedding_serialize"):
                            buffer = io.BytesIO()
                            np.save(buffer, embedding, allow_pickle=False)
                            payload = buffer.getvalue()
                            embedding_sha256 = hashlib.sha256(payload).hexdigest()
                            embedding_dtype = str(embedding.dtype)
                            embedding_shape = list(embedding.shape)
                    if command.evidence_kind in {"embedding", "clustering"} and not isinstance(embedding, np.ndarray):
                        raise RuntimeError("The project embedding store is unavailable")
                    output_packet = dict(output_v2)
                    if isinstance(output_packet.get("embedding"), dict):
                        output_packet["embedding"] = {key: value for key, value in output_packet["embedding"].items()
                                                      if key != "values"}
                        output_packet["embedding"].update({"payload_ref": embedding_ref,
                                                           "sha256": embedding_sha256})
                    output_packet = json_image_output(output_packet)
                    oracle_result = {
                        "request_id": request_id, "item_id": item_id,
                        "result_id": row.get("result_id"), "result_set_id": row.get("result_set_id"),
                        "input_sha256": prepared_item.input_sha256, "model_fingerprint": fingerprint,
                        "output_schema_name": output_v2.get("schema_name"),
                        "output_schema_version": output_v2.get("schema_version"),
                        "execution": execution, "duration_ms": duration_ms,
                        "output_packet": output_packet,
                        "pelagia_classification_input": submitted_input.metadata["classification_input"],
                    }
                    record = {"refined_detection_id": str(target["id"]), "output": output,
                              "oracle_result": oracle_result, "embedding_payload_ref": embedding_ref,
                              "embedding_dtype": embedding_dtype, "embedding_shape": embedding_shape,
                              "embedding_sha256": embedding_sha256}
                    persisted_records: list[dict[str, Any]] = []
                    if command.evidence_kind == "classification":
                        class_records.append(record)
                        persisted_records.append(record)
                        if output.get("clustering_evidence") is not None:
                            if clustering_context is None:
                                clustering_context = context.repository.prepare_clustering_evidence_context(
                                    project_id=project_id, inference_run_id=str(inference_run["id"]), model=model)
                            cluster_record = {**record, "evidence_packet": output["clustering_evidence"]}
                            cluster_records.append(cluster_record)
                            persisted_records.append(cluster_record)
                    elif command.evidence_kind == "embedding":
                        embedding_record = {**record, "embedding_normalized": output["embedding_normalized"]}
                        embedding_records.append(embedding_record)
                        persisted_records.append(embedding_record)
                    else:
                        cluster_record = {**record, "evidence_packet": output["clustering_evidence"]}
                        cluster_records.append(cluster_record)
                        persisted_records.append(cluster_record)
                    if isinstance(embedding, np.ndarray):
                        embedding_payload_records.append((persisted_records, payload))
                    unresolved.remove(item_id)
                if embedding_payload_records:
                    kvstore = context.kvstore_for_project(project_id)
                    if kvstore is not None:
                        with measure_phase("classification.embedding_store"):
                            refs = _store_embedding_payloads(
                            kvstore, [payload for _, payload in embedding_payload_records]
                            )
                        for (persisted_records, _), embedding_ref in zip(
                            embedding_payload_records, refs, strict=True
                        ):
                            for persisted_record in persisted_records:
                                persisted_record["embedding_payload_ref"] = embedding_ref
                                output_packet = persisted_record["oracle_result"]["output_packet"]
                                if isinstance(output_packet.get("embedding"), dict):
                                    output_packet["embedding"]["payload_ref"] = embedding_ref
                    if command.evidence_kind in {"embedding", "clustering"} and kvstore is None:
                        raise RuntimeError("The project embedding store is unavailable")
                with measure_phase("classification.evidence_database_batch_write"):
                    context.repository.finalize_classification_inference_batch(
                        project_id=project_id,
                        inference_run_id=str(inference_run["id"]),
                        request_id=request_id,
                        evidence_kind=command.evidence_kind,
                        results=outcomes,
                        classification_context=evidence_context,
                        classification_records=class_records,
                        embedding_context=embedding_context,
                        embedding_records=embedding_records,
                        clustering_context=clustering_context,
                        clustering_records=cluster_records,
                    )
                if not unresolved:
                    break
            if unresolved:
                raise RuntimeError(f"Oracle Builder failed {len(unresolved)} ROI items in batch {batch_number}")
            completed += len(pairs)
            progress.update(completed, current={"phase": "saving_evidence", "batch": batch_number,
                                                "batch_count": batch_count},
                            message=f"Saved evidence for {completed} of {target_count} refined ROIs")
            batch_index += 1
        progress.checkpoint()
        completed_run = context.repository.complete_classification_inference_run(
            str(inference_run["id"]), status="complete",
            metadata={"completed_count": completed, "input_crop_policy": CLASSIFICATION_CROP_POLICY,
                      "oracle_execution_ms": round(oracle_execution_ms, 3),
                      "oracle_execution_count": oracle_execution_count},
            worker_id=job.get("_worker_id"), lease_token=job.get("_lease_token"),
        )
        if completed_run is None and job.get("_lease_token"):
            raise JobLeaseLost("The classification run lease was lost before terminal publication.")
        progress.finish(completed=completed, secondary={"phase": "complete", "batch_count": batch_count},
                        message=f"Oracle {command.evidence_kind} complete: {completed} refined ROIs")
        return {"stage": PipelineStage.CLASSIFY.value, "project_id": project_id,
                "inference_run_id": str(inference_run["id"]), "model_ref": command.model_ref,
                "model_fingerprint": fingerprint, "evidence_kind": command.evidence_kind,
                "selection": command.selection.to_payload(), "input_crop_policy": CLASSIFICATION_CROP_POLICY,
                "detection_count": completed, "oracle_execution_ms": round(oracle_execution_ms, 3),
                "oracle_execution_count": oracle_execution_count,
                "oracle_average_execution_ms": (round(oracle_execution_ms / oracle_execution_count, 3)
                                                if oracle_execution_count else None)}
    except JobControlInterrupt:
        raise
    except OracleUnavailableError:
        # Dependency outages are nonterminal. The worker releases its fenced
        # claim into a durable dependency hold without marking this scientific
        # inference run failed.
        raise
    except Exception as exc:
        if progress is not None:
            progress.update(completed, current={"phase": "failed", "batch": batch_number,
                                                "batch_count": batch_count},
                            message=f"Oracle evidence failed after {completed} ROIs: {exc}", force=True)
        if inference_run is not None:
            failed_run = context.repository.complete_classification_inference_run(
                str(inference_run["id"]), status="failed",
                metadata={"completed_count": completed, "error": str(exc)},
                worker_id=job.get("_worker_id"), lease_token=job.get("_lease_token"),
            )
            if failed_run is None and job.get("_lease_token"):
                raise JobLeaseLost(
                    "The classification run lease was lost before failure publication."
                ) from exc
        raise
    finally:
        if owns_client:
            client.close()


def default_handler_registry() -> HandlerRegistry:
    """Build the default worker stage registry (legacy import location)."""
    from .registry import default_handler_registry as build_registry

    return build_registry()
