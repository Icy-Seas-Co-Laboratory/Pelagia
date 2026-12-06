"""Queue idempotent bulk Review operations over frozen selections."""

from __future__ import annotations
from datetime import datetime
from typing import Any, Literal
from uuid import UUID
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from ...domain import PipelineStage
from ...storage.selection_operations import (
    SelectionOperationConflict,
    SelectionOperationRepository,
)
from ..auth import require_project_read, require_project_write
from ._common import get_repository

router = APIRouter(tags=["v2 selection operations"])


class SelectionOperationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    selection_id: UUID
    kind: Literal["assign_label", "add_tags", "remove_tags", "set_review_status"]
    label_id: UUID | None = None
    concept_ids: list[UUID] = Field(default_factory=list, max_length=100)
    notes: str | None = Field(default=None, max_length=4_000)
    review_status: (
        Literal["verified", "rejected", "needs_review", "unreviewed"] | None
    ) = None


class SelectionOperation(BaseModel):
    id: UUID
    selection_id: UUID
    request_id: UUID
    kind: str
    status: str
    total_count: int
    processed_count: int
    applied_count: int
    conflict_count: int
    failed_count: int
    job_id: UUID | None = None
    created_at: datetime
    completed_at: datetime | None = None


class ResultPage(BaseModel):
    results: list[dict[str, Any]]
    next_after_position: int | None = None


class UndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID


class CancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID | None = None


def _actor_user_id(auth) -> str | None:
    try:
        return str(UUID(auth.user_id))
    except (TypeError, ValueError):
        return None


@router.post(
    "/selection-operations", response_model=SelectionOperation, status_code=202
)
def submit(request: Request, body: SelectionOperationRequest) -> dict[str, Any]:
    auth = require_project_write(request)
    if body.kind == "assign_label" and body.label_id is None:
        raise HTTPException(422, "assign_label requires label_id.")
    if body.kind != "assign_label" and not body.concept_ids:
        if body.kind != "set_review_status":
            raise HTTPException(422, "Tag operations require concept_ids.")
    if body.kind == "set_review_status" and body.review_status is None:
        raise HTTPException(422, "set_review_status requires review_status.")
    repository = get_repository(request)
    store = SelectionOperationRepository(repository)
    payload = body.model_dump(
        mode="json", exclude={"request_id", "selection_id", "kind"}, exclude_none=True
    )
    try:
        operation = store.submit(
            project_id=auth.project_id,
            selection_id=str(body.selection_id),
            request_id=str(body.request_id),
            kind=body.kind,
            request=payload,
            actor_user_id=_actor_user_id(auth),
            actor_username=auth.username,
        )
        if operation.get("job_id") is None:
            job = repository.create_job(
                PipelineStage.FEATURE_SPACE_ANALYSIS,
                project_id=auth.project_id,
                payload={
                    "selection_operation_id": str(operation["id"]),
                    "total_count": operation["total_count"],
                },
                summary="Review selection operation",
                submitted_by_user_id=_actor_user_id(auth),
                submitted_by_username=auth.username,
                idempotency_key=f"review-selection-operation:{operation['id']}",
            )
            operation = store.set_job(
                project_id=auth.project_id,
                operation_id=str(operation["id"]),
                job_id=str(job["id"]),
            )
        return operation
    except KeyError as exc:
        raise HTTPException(
            404, "Frozen selection unavailable in this project."
        ) from exc
    except SelectionOperationConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/selection-operations/{operation_id}", response_model=SelectionOperation)
def get_operation(request: Request, operation_id: UUID) -> dict[str, Any]:
    auth = require_project_read(request)
    row = SelectionOperationRepository(get_repository(request)).get_for_actor(
        project_id=auth.project_id,
        operation_id=str(operation_id),
        actor_user_id=_actor_user_id(auth),
    )
    if row is None:
        raise HTTPException(404, "Resource unavailable in this project.")
    return row


@router.post(
    "/selection-operations/{operation_id}/cancel", response_model=SelectionOperation
)
def cancel_operation(
    request: Request, operation_id: UUID, body: CancelRequest | None = None
) -> dict[str, Any]:
    auth = require_project_write(request)
    repository = get_repository(request)
    store = SelectionOperationRepository(repository)
    operation = store.cancel_for_actor(
        project_id=auth.project_id,
        operation_id=str(operation_id),
        actor_user_id=_actor_user_id(auth),
    )
    if operation is None:
        raise HTTPException(404, "Resource unavailable in this project.")
    if operation.get("status") == "cancelled" and operation.get("job_id"):
        repository.cancel_jobs(
            project_id=auth.project_id,
            job_ids=[str(operation["job_id"])],
            reason="Review selection operation cancelled",
        )
    return operation


@router.post(
    "/selection-operations/{operation_id}/undo",
    response_model=SelectionOperation,
    status_code=202,
)
def undo_operation(
    request: Request, operation_id: UUID, body: UndoRequest
) -> dict[str, Any]:
    auth = require_project_write(request)
    repository = get_repository(request)
    store = SelectionOperationRepository(repository)
    source = store.get_for_actor(
        project_id=auth.project_id,
        operation_id=str(operation_id),
        actor_user_id=_actor_user_id(auth),
    )
    if source is None:
        raise HTTPException(404, "Resource unavailable in this project.")
    if source["status"] != "completed":
        raise HTTPException(409, "Only a completed selection operation can be undone.")
    operation = store.submit(
        project_id=auth.project_id,
        selection_id=str(source["selection_id"]),
        request_id=str(body.request_id),
        kind="undo",
        request={"source_operation_id": str(source["id"])},
        source_operation_id=str(source["id"]),
        actor_user_id=_actor_user_id(auth),
        actor_username=auth.username,
    )
    if operation.get("job_id") is None:
        job = repository.create_job(
            PipelineStage.FEATURE_SPACE_ANALYSIS,
            project_id=auth.project_id,
            payload={
                "selection_operation_id": str(operation["id"]),
                "total_count": operation["total_count"],
            },
            summary="Undo Review selection operation",
            submitted_by_user_id=_actor_user_id(auth),
            submitted_by_username=auth.username,
            idempotency_key=f"review-selection-operation:{operation['id']}",
        )
        operation = store.set_job(
            project_id=auth.project_id,
            operation_id=str(operation["id"]),
            job_id=str(job["id"]),
        )
    return operation


@router.get("/selection-operations/{operation_id}/results", response_model=ResultPage)
def results(
    request: Request,
    operation_id: UUID,
    after_position: int | None = Query(default=None, ge=0),
    limit: int = Query(default=100, ge=1, le=250),
) -> dict[str, Any]:
    auth = require_project_read(request)
    rows = SelectionOperationRepository(get_repository(request)).list_results_for_actor(
        project_id=auth.project_id,
        operation_id=str(operation_id),
        actor_user_id=_actor_user_id(auth),
        after_position=after_position,
        limit=limit + 1,
    )
    if rows is None:
        raise HTTPException(404, "Resource unavailable in this project.")
    page = rows[:limit]
    return {
        "results": page,
        "next_after_position": page[-1]["position"] if len(rows) > limit else None,
    }
