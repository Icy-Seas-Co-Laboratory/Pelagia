"""Frozen scientific selection resources for v2 operations."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from ...storage.scientific_selections import ScientificSelectionConflict, ScientificSelectionRepository
from ...domain import PipelineStage
from ..auth import require_project_read
from ._common import get_repository
from ._v2_observation_scope import ObservationScope, validate_observation_scope

router = APIRouter(tags=["v2 selections"])


class FreezeObservationSelection(ObservationScope):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    observation_ids: list[UUID] | None = Field(default=None, max_length=10_000)
    exclude_ids: list[UUID] = Field(default_factory=list, max_length=10_000)


class FrozenObservationSelection(BaseModel):
    id: UUID
    request_id: UUID
    entity_type: str
    scope: dict[str, Any]
    requested_excluded_observation_ids: list[UUID]
    requested_exclusion_count: int
    selection_mode: str
    member_count: int
    provenance_snapshot: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class FrozenObservationSelectionItem(BaseModel):
    position: int
    observation_id: UUID
    generation_id: UUID
    annotation_id: UUID | None
    annotation_snapshot: dict[str, Any] | None
    review_id: UUID | None = None
    review_snapshot: dict[str, Any] | None = None
    tag_assertion_ids: list[UUID] = Field(default_factory=list)
    tag_assertion_snapshots: list[dict[str, Any]] = Field(default_factory=list)
    collection_membership_snapshot: list[dict[str, Any]] | None = None
    history_snapshot_version: str | None = None
    payload_snapshot: dict[str, Any] | None = None


class FrozenObservationSelectionItemPage(BaseModel):
    items: list[FrozenObservationSelectionItem]
    next_after_position: int | None


class FrozenObservationSelectionPage(BaseModel):
    selections: list[FrozenObservationSelection]
    next_after_id: UUID | None

class QueuedSelectionFreeze(BaseModel):
    id: UUID
    status: str
    job_id: UUID | None = None
    selection_id: UUID | None = None
    error: str | None = None
    created_at: datetime


def selection_owner(request: Request) -> tuple[UUID, UUID | None]:
    """Map the synthetic auth-disabled principal to its configured project only."""
    auth = require_project_read(request)
    return UUID(auth.project_id), None if auth.user_id == "dev" else UUID(auth.user_id)


def _freeze_timeout(error: BaseException) -> bool:
    """Recognize PostgreSQL's query-cancel code without importing its optional driver."""
    return getattr(error, "sqlstate", None) == "57014"


@router.post("/selections/observations", response_model=FrozenObservationSelection)
def freeze_observations(request: Request, body: FreezeObservationSelection) -> dict[str, Any]:
    project, owner = selection_owner(request)
    validate_observation_scope(request, body)
    scope = body.model_dump(mode="json", exclude={"request_id", "observation_ids", "exclude_ids"})
    if scope.get("population") == "production":
        scope.pop("population")  # Existing frozen requests keep their original idempotency intent.
    try:
        return ScientificSelectionRepository(get_repository(request)).freeze_observations(
            project_id=project, owner_user_id=owner, request_id=body.request_id, scope=scope,
            observation_ids=body.observation_ids, exclude_ids=body.exclude_ids,
        )
    except ScientificSelectionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        if _freeze_timeout(exc):
            raise HTTPException(
                status_code=503,
                detail="Selection exceeded the interactive freeze budget; narrow the scope and try again.",
            ) from exc
        raise

@router.post("/selections/observations/async", response_model=QueuedSelectionFreeze, status_code=202)
def queue_freeze_observations(request: Request, body: FreezeObservationSelection) -> dict[str, Any]:
    project, owner = selection_owner(request)
    validate_observation_scope(request, body)
    scope = body.model_dump(mode="json", exclude={"request_id"})
    repository = get_repository(request)
    selections = ScientificSelectionRepository(repository)
    try:
        freeze = selections.queue_freeze(project_id=project, owner_user_id=owner, request_id=body.request_id, request=scope)
        if freeze.get("job_id") is None:
            job = repository.create_job(PipelineStage.FEATURE_SPACE_ANALYSIS, project_id=str(project), payload={"selection_freeze_request_id": str(freeze["id"])}, summary="Freeze Review selection", idempotency_key=f"review-selection-freeze:{freeze['id']}")
            with repository.connect() as connection, connection.cursor() as cursor:
                cursor.execute(f"UPDATE {repository.schema}.scientific_selection_freeze_requests SET job_id=%s WHERE id=%s", (job["id"], freeze["id"])); connection.commit()
            freeze["job_id"] = job["id"]
        return freeze
    except ScientificSelectionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

@router.get("/selections/observations/async/{freeze_id}", response_model=QueuedSelectionFreeze)
def get_queued_freeze(request: Request, freeze_id: UUID) -> dict[str, Any]:
    project, owner = selection_owner(request)
    repository = get_repository(request)
    with repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute(f"SELECT * FROM {repository.schema}.scientific_selection_freeze_requests WHERE id=%s AND project_id=%s AND owner_user_id IS NOT DISTINCT FROM %s::uuid", (freeze_id, project, owner))
        row=cursor.fetchone()
    if row is None:
        raise HTTPException(404, "Resource unavailable in this project.")
    return row

@router.post("/selections/observations/async/{freeze_id}/cancel", response_model=QueuedSelectionFreeze)
def cancel_queued_freeze(request: Request, freeze_id: UUID) -> dict[str, Any]:
    # Freezing is a read operation, so its owner may be a viewer and must still
    # be able to cancel their own queued/running request.
    auth = require_project_read(request)
    project, owner = selection_owner(request)
    repository = get_repository(request)
    with repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"""UPDATE {repository.schema}.scientific_selection_freeze_requests
            SET status='cancelled', completed_at=now(),
                error=coalesce(error, 'Selection freeze cancelled by its owner.')
            WHERE id=%s AND project_id=%s
              AND owner_user_id IS NOT DISTINCT FROM %s::uuid
              AND status IN ('queued','running') RETURNING *""",
            (freeze_id, project, owner),
        )
        row=cursor.fetchone()
        if row is None:
            cursor.execute(f"SELECT * FROM {repository.schema}.scientific_selection_freeze_requests WHERE id=%s AND project_id=%s AND owner_user_id IS NOT DISTINCT FROM %s::uuid", (freeze_id, project, owner)); row=cursor.fetchone()
        elif (
            row.get("backend_pid") is not None
            and row.get("backend_started_at") is not None
            and row.get("backend_application_name")
        ):
            cursor.execute(
                """SELECT pg_cancel_backend(activity.pid) AS cancelled
                FROM pg_stat_activity activity
                WHERE activity.pid=%s AND activity.backend_start=%s
                  AND activity.application_name=%s""",
                (row["backend_pid"], row["backend_started_at"],
                 row["backend_application_name"]),
            )
        connection.commit()
    if row is None:
        raise HTTPException(404, "Resource unavailable in this project.")
    if row.get("job_id") and row["status"] == "cancelled":
        repository.cancel_jobs(project_id=auth.project_id, job_ids=[str(row["job_id"])], reason="Review selection freeze cancelled")
    return row


@router.get("/selections", response_model=FrozenObservationSelectionPage)
def list_selections(request: Request, after_id: UUID | None = None, limit: int = Query(default=50, ge=1, le=100)) -> dict[str, Any]:
    project, owner = selection_owner(request)
    rows = ScientificSelectionRepository(get_repository(request)).list(
        project_id=project, owner_user_id=owner, after_id=after_id, limit=limit + 1,
    )
    page = rows[:limit]
    return {"selections": page, "next_after_id": page[-1]["id"] if len(rows) > limit else None}


@router.get("/selections/{selection_id}", response_model=FrozenObservationSelection)
def get_selection(request: Request, selection_id: UUID) -> dict[str, Any]:
    project, owner = selection_owner(request)
    selection = ScientificSelectionRepository(get_repository(request)).get(selection_id, project_id=project, owner_user_id=owner)
    if selection is None:
        raise HTTPException(status_code=404, detail="Resource unavailable in this project.")
    return selection


@router.get("/selections/{selection_id}/items", response_model=FrozenObservationSelectionItemPage)
def selection_items(request: Request, selection_id: UUID, after_position: int | None = Query(default=None, ge=0), limit: int = Query(default=100, ge=1, le=250)) -> dict[str, Any]:
    project, owner = selection_owner(request)
    rows = ScientificSelectionRepository(get_repository(request)).list_items(selection_id, project_id=project, owner_user_id=owner, after_position=after_position, limit=limit + 1)
    if rows is None:
        raise HTTPException(status_code=404, detail="Resource unavailable in this project.")
    page = rows[:limit]
    return {"items": page, "next_after_position": page[-1]["position"] if len(rows) > limit else None}
