"""Durable preparation planning for immutable registered imaging sources."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence
from uuid import UUID

from ..domain import AssetKind, PipelineStage
from ..processing.ingest_analysis import is_bounded_source_identity
from ..processing.segmentation_options import flatten_segmentation_options, resolve_segmentation_options
from .context import AppContext
from .job_commands import ExtractFramesCommand
from .project_settings import resolve_project_storage_settings

MAX_PREPARATION_ASSETS = 16
PREPARATION_CANDIDATE_ENCODING = "zstd"
PREPARATION_CANDIDATE_POLICY_VERSION = "versioned_refinement_intermediate.v1"
_ACTIVE = ("queued", "leased", "working", "paused")
_SOURCE_KINDS = {
    AssetKind.VIDEO.value, AssetKind.IMAGE.value,
    AssetKind.IMAGE_SEQUENCE.value,
}


@dataclass(frozen=True, slots=True)
class PreparationPlan:
    asset_id: UUID
    decision: str
    stage: str
    frame_count: int
    segmented_frame_count: int
    candidate_count: int
    job: dict[str, Any] | None = None
    reason: str | None = None
    source_scan_mode: str | None = None
    line_scan_axis: str | None = None
    source_foreground_polarity: str | None = None
    correction_strategy: str | None = None
    warnings: tuple[str, ...] = ()

    def view(self) -> dict[str, Any]:
        return {
            "asset_id": self.asset_id, "decision": self.decision, "stage": self.stage,
            "frame_count": self.frame_count, "segmented_frame_count": self.segmented_frame_count,
            "candidate_count": self.candidate_count,
            "job_id": None if self.job is None else self.job["id"],
            "job_status": None if self.job is None else self.job["status"],
            "reason": self.reason,
            "source_scan_mode": self.source_scan_mode,
            "line_scan_axis": self.line_scan_axis,
            "source_foreground_polarity": self.source_foreground_polarity,
            "correction_strategy": self.correction_strategy,
            "warnings": list(self.warnings),
        }


class AssetPreparationService:
    """Queue full-frame extraction plus segmentation without replacing partial work."""

    def __init__(self, repository: Any) -> None:
        self.repository = repository

    @staticmethod
    def _ids(values: Sequence[UUID | str]) -> tuple[UUID, ...]:
        if not 1 <= len(values) <= MAX_PREPARATION_ASSETS:
            raise ValueError(f"asset_ids must contain between 1 and {MAX_PREPARATION_ASSETS} assets.")
        result = tuple(UUID(str(value)) for value in values)
        if len(result) != len(set(result)):
            raise ValueError("asset_ids must not contain duplicates.")
        return result

    def preview(self, *, project_id: UUID | str, asset_ids: Sequence[UUID | str]) -> dict[str, Any]:
        project, assets = UUID(str(project_id)), self._ids(asset_ids)
        with self.repository.connect() as connection:
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                    plans, jobs = self._plans(cursor, project, assets, lock=False)
                    if self._candidate_policy_error() is not None:
                        plans = [
                            PreparationPlan(
                                plan.asset_id, "blocked", plan.stage, plan.frame_count,
                                plan.segmented_frame_count, plan.candidate_count, plan.job,
                                self._candidate_policy_error(), plan.source_scan_mode,
                                plan.line_scan_axis, plan.source_foreground_polarity,
                                plan.correction_strategy, plan.warnings,
                            )
                            if plan.decision == "queue" else plan
                            for plan in plans
                        ]
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return self._response(plans, jobs)

    def submit(
        self, *, project_id: UUID | str, request_id: UUID | str,
        asset_ids: Sequence[UUID | str], submitted_by_user_id: str | None = None,
        submitted_by_username: str | None = None,
    ) -> dict[str, Any]:
        project, request, assets = UUID(str(project_id)), UUID(str(request_id)), self._ids(asset_ids)
        policy_error = self._candidate_policy_error()
        if policy_error is not None:
            raise ValueError(policy_error)
        storage = resolve_project_storage_settings(
            AppContext(config=self.repository.config, repository=self.repository), str(project)
        )
        with self.repository.connect() as connection:
            try:
                with connection.cursor() as cursor:
                    plans, jobs = self._plans(cursor, project, assets, lock=True)
                    blocked = [plan for plan in plans if plan.decision == "blocked"]
                    if blocked:
                        raise ValueError("; ".join(plan.reason or str(plan.asset_id) for plan in blocked))
                    queued: dict[UUID, dict[str, Any]] = {}
                    for plan in plans:
                        if plan.decision != "queue":
                            continue
                        asset = self._fetch_asset(cursor, project, plan.asset_id)
                        metadata = dict(asset.get("metadata") or {})
                        metadata.update({
                            "preparation_request_id": str(request),
                            "preparation_pipeline": "full_frame_extract_segment_v1",
                            "kvstore_encoding": storage.frame_encoding,
                            "kvstore_quality": storage.frame_quality,
                        })
                        processing = self.repository.config.processing
                        preprocessing = processing.preprocessing
                        flatfield = processing.flatfield
                        scan_mode = metadata["source_scan_mode"]
                        line_axis = (metadata.get("line_scan_geometry") or {}).get("scan_axis")
                        generate_backgrounds = scan_mode == "area_scan"
                        generate_flatfield_profiles = scan_mode == "line_scan"
                        flatfield_axis = (0 if line_axis == "y" else 1) if generate_flatfield_profiles else flatfield.flatfield_axis
                        segment_options = flatten_segmentation_options(
                            resolve_segmentation_options({}, processing)
                        )
                        configured_roi_policy = storage.roi_policy_payload()
                        configured_payload_retention = {
                            "store_roi_payload_min_area": processing.roi_recording.store_roi_payload_min_area,
                            "store_roi_payload_min_width": processing.roi_recording.store_roi_payload_min_width,
                            "store_roi_payload_min_height": processing.roi_recording.store_roi_payload_min_height,
                            "store_roi_payload_min_width_plus_height": (
                                processing.roi_recording.store_roi_payload_min_width_plus_height
                            ),
                            "always_store_mask": processing.roi_recording.always_store_mask,
                        }
                        segment_options.update(configured_roi_policy)
                        segment_options.update({
                            "roi_encoding": PREPARATION_CANDIDATE_ENCODING,
                            "mask_encoding": PREPARATION_CANDIDATE_ENCODING,
                            # Zero disables every minimum gate while remaining
                            # explicit through segmentation option resolution.
                            "store_roi_payload_min_area": 0,
                            "store_roi_payload_min_width": 0,
                            "store_roi_payload_min_height": 0,
                            "store_roi_payload_min_width_plus_height": 0,
                            "always_store_mask": True,
                            "candidate_intermediate_policy": {
                                "version": PREPARATION_CANDIDATE_POLICY_VERSION,
                                "role": "versioned_refinement_input",
                                "roi_encoding": PREPARATION_CANDIDATE_ENCODING,
                                "mask_encoding": PREPARATION_CANDIDATE_ENCODING,
                                "payload_retention": "all_candidates",
                                "configured_roi_policy": configured_roi_policy,
                                "configured_payload_retention": configured_payload_retention,
                            },
                        })
                        # Explicit values freeze the preparation's scientific
                        # source and full-frame intent. Segmentation records its
                        # complete resolved option document in the worker result.
                        payload = ExtractFramesCommand(
                            source_path=str(asset["path"]), kind=str(asset["kind"]),
                            recursive=False, n_tile=1, enqueue_segment=True,
                            adaptive_background_subtraction=preprocessing.adaptive_background_subtraction,
                            adaptive_background_period=preprocessing.adaptive_background_period,
                            apply_mask=preprocessing.apply_mask,
                            mask_path=preprocessing.mask_path,
                            generate_backgrounds=generate_backgrounds,
                            generate_flatfield_profiles=generate_flatfield_profiles,
                            flatfield_axis=flatfield_axis,
                            background_window_stride=preprocessing.background_window_stride,
                            background_window_width=preprocessing.background_window_width,
                            flatfield_window_stride=flatfield.background_window_stride,
                            flatfield_window_width=flatfield.background_window_width,
                            collections=tuple(asset.get("collections") or ()), metadata=metadata,
                            extra={
                                "expected_source_checksum": str(asset["checksum"]),
                                "preparation_pipeline": "full_frame_extract_segment_v1",
                                "segment_options": segment_options,
                            },
                        ).to_payload()
                        job = self.repository.create_job(
                            PipelineStage.EXTRACT_FRAMES, _connection=connection,
                            project_id=str(project), run_id=str(asset["run_id"]),
                            asset_id=str(plan.asset_id), payload=payload,
                            summary=f"prepare registered source {asset['filename']}",
                            submitted_by_user_id=submitted_by_user_id,
                            submitted_by_username=submitted_by_username,
                            idempotency_key=f"v2-asset-preparation:{request}:{plan.asset_id}",
                        )
                        queued[plan.asset_id] = job
                        jobs.append(job)
                    plans = [PreparationPlan(
                        plan.asset_id, plan.decision, plan.stage, plan.frame_count,
                        plan.segmented_frame_count, plan.candidate_count,
                        queued.get(plan.asset_id, plan.job), plan.reason,
                        plan.source_scan_mode, plan.line_scan_axis,
                        plan.source_foreground_polarity, plan.correction_strategy,
                        plan.warnings,
                    ) for plan in plans]
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return self._response(plans, jobs)

    def _candidate_policy_error(self) -> str | None:
        allowed = set(self.repository.config.image_data_storage.allowed_encodings)
        if PREPARATION_CANDIDATE_ENCODING in allowed:
            return None
        return (
            "Asset preparation requires lossless Zstandard ROI and mask intermediates for "
            "versioned refinement, but zstd is disabled by image_data_storage.allowed_encodings."
        )

    def refinement_readiness_error(
        self, cursor: Any, project_id: UUID, asset_id: UUID, *, lock: bool,
    ) -> str | None:
        """Return a blocker only for assets governed by a v2 preparation run."""
        cursor.execute(
            f"""SELECT EXISTS (
                SELECT 1 FROM {self.repository.schema}.processing_jobs
                WHERE project_id = %s AND asset_id = %s
                  AND stage = 'extract_frames'
                  AND (
                    idempotency_key LIKE 'v2-asset-preparation:%%'
                    OR payload->>'preparation_pipeline' = 'full_frame_extract_segment_v1'
                  )
            ) AS governed""",
            (project_id, asset_id),
        )
        governed = cursor.fetchone()
        if governed is None or not governed["governed"]:
            return None
        plans, _jobs = self._plans(cursor, project_id, (asset_id,), lock=lock)
        plan = plans[0]
        if plan.decision == "reuse":
            return None
        if plan.reason:
            return plan.reason
        if plan.decision == "in_progress":
            return (
                f"Asset {asset_id} preparation is still in progress at {plan.stage}; "
                "wait for the complete frame population before refinement."
            )
        return (
            f"Asset {asset_id} preparation is not refinement-ready at {plan.stage}; "
            "complete or recover preparation before refinement."
        )

    def _fetch_asset(self, cursor: Any, project: UUID, asset_id: UUID) -> dict[str, Any]:
        cursor.execute(
            f"SELECT * FROM {self.repository.schema}.raw_assets WHERE project_id = %s AND id = %s",
            (project, asset_id),
        )
        row = cursor.fetchone()
        if row is None:
            raise KeyError(str(asset_id))
        return row

    def _plans(
        self, cursor: Any, project: UUID, asset_ids: tuple[UUID, ...], *, lock: bool,
    ) -> tuple[list[PreparationPlan], list[dict[str, Any]]]:
        cursor.execute(
            f"SELECT * FROM {self.repository.schema}.raw_assets "
            "WHERE project_id = %s AND id = ANY(%s::uuid[]) ORDER BY id "
            + ("FOR UPDATE" if lock else ""),
            (project, list(asset_ids)),
        )
        assets = {UUID(str(row["id"])): row for row in cursor.fetchall()}
        missing = [asset_id for asset_id in asset_ids if asset_id not in assets]
        if missing:
            raise KeyError(str(missing[0]))
        cursor.execute(
            f"""SELECT frames.asset_id, COUNT(*)::bigint AS frame_count,
                COUNT(*) FILTER (WHERE status.candidate_detection_status = 'succeeded')::bigint AS segmented_frame_count,
                COALESCE(SUM(status.candidate_detection_count), 0)::bigint AS candidate_count
                FROM {self.repository.schema}.frames frames
                LEFT JOIN {self.repository.schema}.frame_processing_status status
                  ON status.project_id = %s AND status.frame_id = frames.id
                WHERE frames.asset_id = ANY(%s::uuid[]) GROUP BY frames.asset_id""",
            (project, list(asset_ids)),
        )
        counts = {UUID(str(row["asset_id"])): row for row in cursor.fetchall()}
        cursor.execute(
            f"""SELECT * FROM {self.repository.schema}.processing_jobs
                WHERE project_id = %s AND asset_id = ANY(%s::uuid[])
                  AND stage IN ('extract_frames', 'segment') AND status::text = ANY(%s::text[])
                ORDER BY created_at DESC, id DESC""",
            (project, list(asset_ids), list(_ACTIVE)),
        )
        jobs = cursor.fetchall()
        active: dict[UUID, dict[str, Any]] = {}
        for job in jobs:
            active.setdefault(UUID(str(job["asset_id"])), job)
        cursor.execute(
            f"""SELECT parent.* FROM {self.repository.schema}.processing_job_dispatches dispatch
                JOIN {self.repository.schema}.processing_jobs parent ON parent.id = dispatch.parent_job_id
                WHERE dispatch.project_id = %s AND parent.asset_id = ANY(%s::uuid[])
                  AND dispatch.status = 'pending' ORDER BY dispatch.created_at DESC""",
            (project, list(asset_ids)),
        )
        for job in cursor.fetchall():
            active.setdefault(UUID(str(job["asset_id"])), job)
            if all(str(item["id"]) != str(job["id"]) for item in jobs):
                jobs.append(job)

        cursor.execute(
            f"""SELECT DISTINCT ON (asset_id) asset_id, result
                FROM {self.repository.schema}.processing_jobs
                WHERE project_id = %s AND asset_id = ANY(%s::uuid[])
                  AND stage = 'extract_frames' AND status = 'succeeded'
                  AND (
                    idempotency_key LIKE 'v2-asset-preparation:%%'
                    OR payload->>'preparation_pipeline' = 'full_frame_extract_segment_v1'
                  )
                ORDER BY asset_id, finished_at DESC NULLS LAST, created_at DESC, id DESC""",
            (project, list(asset_ids)),
        )
        successful_warnings: dict[UUID, tuple[str, ...]] = {}
        for row in cursor.fetchall():
            result = row.get("result") if isinstance(row, dict) else None
            values = result.get("warnings") if isinstance(result, dict) else None
            successful_warnings[UUID(str(row["asset_id"]))] = tuple(
                str(value)[:1000] for value in (values or [])[:20] if value
            )

        cursor.execute(
            f"""SELECT DISTINCT ON (asset_id) asset_id, id
                FROM {self.repository.schema}.processing_jobs
                WHERE project_id = %s AND asset_id = ANY(%s::uuid[])
                  AND stage = 'extract_frames'
                  AND (
                    idempotency_key LIKE 'v2-asset-preparation:%%'
                    OR payload->>'preparation_pipeline' = 'full_frame_extract_segment_v1'
                  )
                ORDER BY asset_id, created_at DESC, id DESC""",
            (project, list(asset_ids)),
        )
        latest_preparation_roots = {
            UUID(str(row["asset_id"])): str(row["id"]) for row in cursor.fetchall()
        }

        cursor.execute(
            f"""SELECT * FROM {self.repository.schema}.processing_jobs
                WHERE project_id = %s AND asset_id = ANY(%s::uuid[])
                  AND stage IN ('extract_frames', 'segment')
                  AND status::text = ANY(%s::text[])
                  AND (
                    idempotency_key LIKE 'v2-asset-preparation:%%'
                    OR payload->>'preparation_pipeline' = 'full_frame_extract_segment_v1'
                  )
                ORDER BY created_at DESC, id DESC""",
            (project, list(asset_ids), ["failed", "dead_lettered", "cancelled"]),
        )
        terminal: dict[UUID, dict[str, Any]] = {}
        for job in cursor.fetchall():
            job_asset_id = UUID(str(job["asset_id"]))
            latest_root = latest_preparation_roots.get(job_asset_id)
            payload = job.get("payload") if isinstance(job.get("payload"), dict) else {}
            job_root = (
                str(job["id"])
                if str(job["stage"]) == PipelineStage.EXTRACT_FRAMES.value
                else str(payload.get("preparation_root_job_id") or "")
            )
            if latest_root is None or job_root == latest_root:
                terminal.setdefault(job_asset_id, job)
            if all(str(item["id"]) != str(job["id"]) for item in jobs):
                jobs.append(job)

        plans: list[PreparationPlan] = []
        for asset_id in asset_ids:
            asset, count, job = assets[asset_id], counts.get(asset_id) or {}, active.get(asset_id)
            terminal_job = terminal.get(asset_id)
            frame_count = int(count.get("frame_count") or 0)
            segmented = int(count.get("segmented_frame_count") or 0)
            candidates = int(count.get("candidate_count") or 0)
            source_error = self._source_error(asset)
            metadata = dict(asset.get("metadata") or {})
            scan_mode = metadata.get("source_scan_mode")
            geometry = metadata.get("line_scan_geometry")
            line_scan_axis = geometry.get("scan_axis") if isinstance(geometry, dict) else None
            polarity = metadata.get("source_foreground_polarity")
            facts = {
                "source_scan_mode": scan_mode,
                "line_scan_axis": line_scan_axis,
                "source_foreground_polarity": polarity,
                "correction_strategy": (
                    "mean_background" if scan_mode == "area_scan"
                    else "flatfield_profile" if scan_mode == "line_scan" else None
                ),
                "warnings": successful_warnings.get(asset_id, ()),
            }
            if str(asset["kind"]) not in _SOURCE_KINDS:
                source_error = f"Asset {asset_id} kind {asset['kind']!r} is not an imaging source."
            if terminal_job is not None:
                stage = "extraction" if str(terminal_job["stage"]) == PipelineStage.EXTRACT_FRAMES.value else "segmentation"
                status = str(terminal_job["status"])
                detail = str(terminal_job.get("error_message") or terminal_job.get("control_reason") or "").strip()
                reason = (
                    f"Preparation {stage} job {terminal_job['id']} is {status}; retry or resume that durable job."
                )
                if detail:
                    reason += f" {detail}"
                plans.append(PreparationPlan(
                    asset_id, "blocked", stage, frame_count, segmented, candidates,
                    terminal_job, reason, **facts,
                ))
            elif job is not None:
                stage = "extraction" if str(job["stage"]) == PipelineStage.EXTRACT_FRAMES.value else "segmentation"
                plans.append(PreparationPlan(asset_id, "in_progress", stage, frame_count, segmented, candidates, job, **facts))
            elif frame_count and segmented == frame_count:
                plans.append(PreparationPlan(asset_id, "reuse", "refinement_ready", frame_count, segmented, candidates, **facts))
            elif source_error:
                plans.append(PreparationPlan(asset_id, "blocked", "extraction" if not frame_count else "segmentation", frame_count, segmented, candidates, reason=source_error, **facts))
            elif not frame_count:
                plans.append(PreparationPlan(asset_id, "queue", "extraction", 0, 0, 0, **facts))
            else:
                plans.append(PreparationPlan(
                    asset_id, "blocked", "segmentation", frame_count, segmented, candidates,
                    reason=f"Asset {asset_id} has partial extraction or segmentation state; resume or retry its durable processing job.",
                    **facts,
                ))
        return plans, jobs

    @staticmethod
    def _source_error(asset: dict[str, Any]) -> str | None:
        metadata = dict(asset.get("metadata") or {})
        scan_mode, polarity = metadata.get("source_scan_mode"), metadata.get("source_foreground_polarity")
        missing: list[str] = []
        checksum = str(asset.get("checksum") or "")
        digest = checksum.removeprefix("sha256:")
        legacy_full_sha = checksum.startswith("sha256:") and len(digest) == 64 and all(
            character in "0123456789abcdef" for character in digest
        )
        if not is_bounded_source_identity(checksum) and not legacy_full_sha:
            missing.append("a verified source identity")
        if scan_mode not in {"area_scan", "line_scan"}:
            missing.append("source scan mode")
        if polarity not in {"dark", "bright"}:
            missing.append("foreground polarity")
        geometry = metadata.get("line_scan_geometry")
        if scan_mode == "line_scan" and (not isinstance(geometry, dict) or geometry.get("scan_axis") not in {"x", "y"}):
            missing.append("line-scan axis")
        return None if not missing else f"Asset {asset['id']} needs {' and '.join(missing)} before preparation."

    @staticmethod
    def _response(plans: list[PreparationPlan], jobs: list[dict[str, Any]]) -> dict[str, Any]:
        relevant_ids = {str(plan.job["id"]) for plan in plans if plan.job is not None}
        in_progress_assets = {
            str(plan.asset_id) for plan in plans if plan.decision == "in_progress"
        }
        relevant_ids.update(
            str(job["id"])
            for job in jobs
            if str(job.get("asset_id")) in in_progress_assets
            and str(job.get("status")) in _ACTIVE
        )
        unique = {str(job["id"]): job for job in jobs if str(job["id"]) in relevant_ids}
        return {
            "assets": [plan.view() for plan in plans],
            "jobs": [{
                "id": job["id"], "asset_id": job.get("asset_id"), "stage": job["stage"],
                "status": job["status"], "progress": dict(job.get("progress") or {}),
            } for job in unique.values()],
        }
