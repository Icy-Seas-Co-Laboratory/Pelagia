"""Durable Review batch annotation stage, registered by the worker integration."""

from __future__ import annotations
from ...services.context import AppContext
from ...services.selection_operations import execute_selection_operation
from ..progress import JobProgressReporter


def handle(job: dict, context: AppContext) -> dict:
    if context.repository is None:
        raise RuntimeError("Selection operations require PostgreSQL")
    payload = dict(job.get("payload") or {})
    operation_id = str(payload["selection_operation_id"])
    reporter = JobProgressReporter(
        job,
        context,
        stage="feature_space_analysis",
        unit="observation",
        total=int(payload.get("total_count") or 0),
        emit_every=25,
    )
    reporter.start("Applying Review selection operation")
    result = execute_selection_operation(
        context.repository,
        project_id=str(job["project_id"]),
        operation_id=operation_id,
        checkpoint=reporter.checkpoint,
        progress=lambda completed: reporter.update(
            completed, message="Applying Review selection operation"
        ),
    )
    reporter.finish(message="Review selection operation complete")
    return {
        "operation": "selection_operation",
        "selection_operation_id": operation_id,
        "result": result,
    }
