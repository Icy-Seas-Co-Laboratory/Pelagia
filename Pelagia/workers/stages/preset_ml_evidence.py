"""Worker entrypoint for independently leased preset ML evidence."""

from __future__ import annotations

import json
from typing import Any

from ...observability import get_core_logger
from ...services.context import AppContext
from ...services.preset_ml_dispatch import PresetMlEvidenceDispatchService
from ...storage.preset_ml_handoffs import PresetMlHandoffLeaseLost
from ..progress import JobLeaseLost, JobProgressReporter


def handle(job: dict[str, Any], context: AppContext) -> dict[str, Any]:
    """Consume one fair bounded slice of a project's Oracle evidence queue."""
    payload = dict(job.get("payload") or {})
    worker_id = str(job.get("_worker_id") or "")
    lease_token = str(job.get("_lease_token") or "")
    if not worker_id or not lease_token:
        raise RuntimeError("Preset ML evidence requires an active consumer job lease.")
    reporter = JobProgressReporter(
        job, context, stage="classify", unit="checkpoint", total=0, emit_every=1,
        control_poll_interval_s=1.0,
    )
    reporter.start("Processing queued ML evidence")
    service = PresetMlEvidenceDispatchService(context)
    try:
        try:
            result = service.execute(
                project_id=str(job["project_id"]), consumer_job_id=str(job["id"]), payload=payload,
                worker_id=worker_id, lease_token=lease_token, checkpoint=reporter.checkpoint,
            )
        except PresetMlHandoffLeaseLost as exc:
            raise JobLeaseLost(str(exc)) from exc
    finally:
        service.close()
    if result.get("committed_rois"):
        get_core_logger("worker").info("ML claim timings %s", json.dumps({
            "project_id": str(job["project_id"]),
            "committed_rois": result["committed_rois"],
            "timings": result["pipeline_timings"],
        }, separators=(",", ":")))
    completion = dict(result.get("completion") or {})
    closed = bool(completion.get("producer_closed_at"))
    if closed:
        reporter.total = int(completion.get("expected_checkpoint_count") or 0)
        reporter._explicit_total_known = True
    reporter.update(int(completion.get("completed_checkpoint_count") or 0), current={
        "phase": "ml_evidence", "state": result["status"],
    }, secondary={
        "completed_checkpoints": int(completion.get("completed_checkpoint_count") or 0),
        "published_checkpoints": int(completion.get("checkpoint_count") or 0),
    }, message={
        "complete": "ML evidence complete",
        "waiting_for_producer": "Waiting for published ROI checkpoints",
        "pending": "More ML evidence remains queued",
    }.get(str(result["status"]), "Processing ML evidence"), force=True)
    return result
