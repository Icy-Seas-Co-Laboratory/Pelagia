"""Frozen scientific selection resources for v2 operations."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from ...storage.scientific_selections import ScientificSelectionConflict, ScientificSelectionRepository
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
    created_at: datetime


class FrozenObservationSelectionItem(BaseModel):
    position: int
    observation_id: UUID
    generation_id: UUID
    annotation_id: UUID | None
    annotation_snapshot: dict[str, Any] | None


class FrozenObservationSelectionItemPage(BaseModel):
    items: list[FrozenObservationSelectionItem]
    next_after_position: int | None


class FrozenObservationSelectionPage(BaseModel):
    selections: list[FrozenObservationSelection]
    next_after_id: UUID | None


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
