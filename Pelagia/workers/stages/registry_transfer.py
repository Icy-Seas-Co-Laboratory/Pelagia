from __future__ import annotations

from pathlib import Path
from typing import Any

from ...domain import PipelineStage
from ...services.context import AppContext
from ...services.registry_transfer import export_sqlite_workspace, load_sqlite_workspace
from ...services.registry_generation import generate_and_load_registry_dataset
from ..progress import JobCancellationRequested, JobProgressReporter


def _payload(job: dict[str, Any]) -> dict[str, Any]:
    value = job.get("payload") or {}
    if not isinstance(value, dict):
        raise ValueError("Registry transfer job payload must be an object")
    return value


def handle_load(job: dict[str, Any], context: AppContext) -> dict[str, Any]:
    if context.repository is None:
        raise RuntimeError("Registry load requires PostgreSQL")
    payload = _payload(job)
    if payload.get("operation") == "roi_interchange_import":
        return _handle_roi_interchange_import(job, context, payload)
    source = Path(str(payload["source_path"])).expanduser().resolve()
    reporter = JobProgressReporter(job, context, stage=PipelineStage.REGISTRY_LOAD.value, unit="phase", total=8, emit_every=1)
    reporter.start(f"Loading Registry dataset {source.name}")
    result = load_sqlite_workspace(
        context.repository, source, project_id=str(job["project_id"]),
        owner_username=str(payload["owner_username"]),
        progress_callback=lambda completed, phase: reporter.update(completed, current={"phase": phase}, message=phase),
    )
    reporter.finish(message=f"Loaded Registry dataset {source.name}")
    return {"operation": "registry_load", **result}


def handle_export(job: dict[str, Any], context: AppContext) -> dict[str, Any]:
    if context.repository is None:
        raise RuntimeError("Registry export requires PostgreSQL")
    payload = _payload(job)
    if payload.get("operation") == "roi_interchange_export":
        return _handle_roi_interchange_export(job, context, payload)
    destination = Path(str(payload["destination_path"])).expanduser().resolve()
    reporter = JobProgressReporter(job, context, stage=PipelineStage.REGISTRY_EXPORT.value, unit="phase", total=8, emit_every=1)
    reporter.start(f"Exporting Registry dataset to {destination.name}")
    result = export_sqlite_workspace(
        context.repository, str(payload["workspace_id"]), destination,
        project_id=str(job["project_id"]), owner_username=str(payload["owner_username"]),
        replace_source=bool(payload.get("replace_source")),
        operation_id=str(job["id"]),
        progress_callback=lambda completed, phase: reporter.update(completed, current={"phase": phase}, message=phase),
    )
    reporter.finish(message=f"Exported Registry dataset to {destination.name}")
    return {"operation": "registry_export", **result}


def handle_generate(job: dict[str, Any], context: AppContext) -> dict[str, Any]:
    if context.repository is None:
        raise RuntimeError("Registry dataset generation requires PostgreSQL")
    payload = _payload(job)
    destination = Path(str(payload["destination_path"])).expanduser().resolve()
    selected_count = max(1, int(payload.get("selected_count") or 1))
    reporter = JobProgressReporter(
        job, context, stage=PipelineStage.REGISTRY_GENERATE.value,
        unit="roi", total=selected_count, emit_every=1,
    )
    reporter.start(f"Generating Registry dataset {destination.name}")
    result = generate_and_load_registry_dataset(
        context.repository, destination,
        project_id=str(job["project_id"]), owner_username=str(payload["owner_username"]),
        name=str(payload["name"]), selection=dict(payload.get("selection") or {}),
        subsample_ratio=int(payload.get("subsample_ratio") or 1),
        dataset_id=str(payload["dataset_id"]), revision_id=str(payload["revision_id"]),
        progress_callback=lambda completed, total, message: reporter.update(
            completed, current={"phase": "write_dataset"}, message=message
        ),
    )
    reporter.finish(message=f"Generated and loaded Registry dataset {destination.name}")
    return {"operation": "registry_generate", **result}


def handle_workspace_transfer(job: dict[str, Any], context: AppContext) -> dict[str, Any]:
    from ...services.registry_workspace_transfer import execute_workspace_transfer

    if context.repository is None:
        raise RuntimeError("Registry workspace transfers require PostgreSQL")
    payload = _payload(job)
    reporter = JobProgressReporter(
        job, context, stage=PipelineStage.REGISTRY_WORKSPACE_TRANSFER.value,
        unit="roi", total=max(1, len(payload["item_ids"])), emit_every=1,
    )
    reporter.start("Preparing Registry workspace transfer")
    result = execute_workspace_transfer(
        context.repository, project_id=str(job["project_id"]),
        owner_username=str(payload["owner_username"]),
        source_workspace_id=str(payload["source_workspace_id"]),
        destination_workspace_id=str(payload["destination_workspace_id"]),
        item_ids=list(payload["item_ids"]), mode=payload["mode"],
        expected_preview_token=payload["expected_preview_token"],
        duplicate_policy=payload["duplicate_policy"], duplicate_actions=payload.get("duplicate_actions", {}),
        operation_id=str(job["id"]), actor=str(payload["owner_username"]),
        progress_callback=lambda completed, message: reporter.update(
            completed, current={"phase": "transfer"}, message=message,
        ),
    )
    reporter.finish(message="Registry workspace transfer completed")
    return {"operation": "registry_workspace_transfer", **result}


def _handle_roi_interchange_import(
    job: dict[str, Any], context: AppContext, payload: dict[str, Any],
) -> dict[str, Any]:
    from ...services.roi_interchange import import_roi_dataset, preview_roi_source

    if context.repository is None:
        raise RuntimeError("ROI interchange import requires PostgreSQL")
    source = Path(str(payload["source_path"])).resolve()
    try:
        # Preflight is part of the durable operation.  Keeping it inside the
        # failure fence prevents a missing or invalid admitted source from
        # leaving the operation indefinitely queued after its job has failed.
        preview = preview_roi_source(source)
        total = max(1, int(preview["item_count"]))
        reporter = JobProgressReporter(
            job, context, stage=PipelineStage.REGISTRY_LOAD.value,
            unit="roi", total=total, emit_every=1,
        )
        reporter.start(f"Importing ROI dataset {source.name}")
        result = import_roi_dataset(
            context.repository, source, project_id=str(job["project_id"]),
            import_id=str(payload["import_id"]), collection_name=str(payload["collection_name"]),
            actor_user_id=job.get("submitted_by_user_id"),
            actor_username=str(job.get("submitted_by_username") or "archive"),
            duplicate_policy=str(payload.get("duplicate_policy") or "reuse"),
            expected_source_sha256=str(payload["expected_source_sha256"]),
            mask_policy=str(payload.get("mask_policy") or "preserve"),
            mask_preset_revision_id=payload.get("mask_preset_revision_id"),
            worker_id=job.get("_worker_id"), lease_token=None if job.get("_lease_token") is None else str(job.get("_lease_token")),
            checkpoint=reporter.checkpoint,
            progress_callback=lambda completed, count, message: reporter.update(
                completed, current={"phase": "import", "source": source.name},
                secondary={"roi_completed": completed, "roi_total": count}, message=message,
            ),
        )
    except Exception as exc:
        with context.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""UPDATE {context.repository.schema}.roi_interchange_imports operation
                SET status=CASE WHEN %s THEN 'cancelled' ELSE 'failed' END,
                    error=%s,completed_at=now() WHERE id=%s AND project_id=%s
                    AND operation.status <> 'completed' AND operation.job_id=%s
                    AND (%s::text IS NULL OR EXISTS (
                      SELECT 1 FROM {context.repository.schema}.processing_jobs job
                      WHERE job.id=operation.job_id AND job.project_id=operation.project_id
                        AND job.worker_id=%s AND job.lease_token=%s::uuid
                        AND job.status IN ('leased','working')))""",
                (isinstance(exc, JobCancellationRequested), str(exc)[:4000],
                 payload["import_id"], job["project_id"],job["id"],job.get("_worker_id"),
                 job.get("_worker_id"),job.get("_lease_token")),
            )
            connection.commit()
        raise
    reporter.finish(message=f"Imported {result['imported_count']:,} ROI observations")
    return {"operation": "roi_interchange_import", **result}


def _handle_roi_interchange_export(
    job: dict[str, Any], context: AppContext, payload: dict[str, Any],
) -> dict[str, Any]:
    from ...services.roi_interchange import export_training_dataset

    if context.repository is None:
        raise RuntimeError("ROI interchange export requires PostgreSQL")
    export_id = str(payload["export_id"])
    with context.repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"""SELECT operation.*,selection.member_count FROM {context.repository.schema}.roi_interchange_exports operation
            JOIN {context.repository.schema}.scientific_selections selection
              ON selection.id=operation.selection_id AND selection.project_id=operation.project_id
            WHERE operation.id=%s AND operation.project_id=%s""",
            (export_id, job["project_id"]),
        )
        operation = cursor.fetchone()
    if operation is None:
        raise KeyError(export_id)
    total = max(1, int(operation["member_count"]))
    reporter = JobProgressReporter(
        job, context, stage=PipelineStage.REGISTRY_EXPORT.value,
        unit="roi", total=total, emit_every=1,
    )
    reporter.start("Exporting Oracle training dataset")
    root = Path(context.config.artifacts.local_root).expanduser().resolve(strict=False)
    destination = root / "roi-training" / str(job["project_id"]) / f"{export_id}.sqlite"
    try:
        result = export_training_dataset(
            context.repository, destination, project_id=str(job["project_id"]),
            export_id=export_id, selection_id=str(operation["selection_id"]),
            task=str(operation["task"]), name=str(operation["name"]),
            require_verified=bool(operation["require_verified"]),
            worker_id=job.get("_worker_id"), lease_token=None if job.get("_lease_token") is None else str(job.get("_lease_token")),
            checkpoint=reporter.checkpoint,
            progress_callback=lambda completed, count, message: reporter.update(
                completed, current={"phase": "export", "task": operation["task"]},
                secondary={"roi_completed": completed, "roi_total": count}, message=message,
            ),
        )
    except Exception as exc:
        with context.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""UPDATE {context.repository.schema}.roi_interchange_exports operation
                SET status=CASE WHEN %s THEN 'cancelled' ELSE 'failed' END,
                    error=%s,completed_at=now() WHERE id=%s AND project_id=%s
                    AND operation.status <> 'completed' AND operation.job_id=%s
                    AND (%s::text IS NULL OR EXISTS (
                      SELECT 1 FROM {context.repository.schema}.processing_jobs job
                      WHERE job.id=operation.job_id AND job.project_id=operation.project_id
                        AND job.worker_id=%s AND job.lease_token=%s::uuid
                        AND job.status IN ('leased','working')))""",
                (isinstance(exc, JobCancellationRequested), str(exc)[:4000],
                 export_id, job["project_id"],job["id"],job.get("_worker_id"),
                 job.get("_worker_id"),job.get("_lease_token")),
            )
            connection.commit()
        raise
    reporter.finish(message=f"Exported {result['item_count']:,} ROI observations")
    return {"operation": "roi_interchange_export", **result}
