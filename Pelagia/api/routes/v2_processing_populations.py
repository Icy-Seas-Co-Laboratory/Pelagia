"""Scalable, frozen asset populations for v2 processing actions."""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from ...services.processing_populations import ProcessingPopulationService
from ..auth import require_project_read, require_project_write
from ._common import get_repository


router = APIRouter(prefix="/processing-populations", tags=["v2-processing-populations"])


class PopulationAssetQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    search: str | None = Field(default=None, max_length=256)
    kind: Literal["video", "image", "image_sequence", "interchange", "telemetry"] | None = None
    preferred_only: bool = False


class PopulationSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["explicit", "matching"]
    asset_ids: list[UUID] = Field(default_factory=list)
    query: PopulationAssetQuery | None = None
    include_ids: list[UUID] = Field(default_factory=list)
    exclude_ids: list[UUID] = Field(default_factory=list)


class RecipeStorageOverrides(BaseModel):
    model_config = ConfigDict(extra="forbid")
    frame_encoding: str | None = None
    frame_quality: int | None = Field(default=None, ge=0, le=100)
    small_roi_encoding: str | None = None
    large_roi_encoding: str | None = None
    large_roi_min_pixels: int | None = Field(default=None, ge=1)
    roi_quality: int | None = Field(default=None, ge=0, le=100)
    mask_encoding: str | None = None


class PopulationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation: Literal["prepare", "refine", "preset"]
    preset_revision_id: UUID | None = None
    storage_overrides: RecipeStorageOverrides | None = None
    selection: PopulationSelection
    policy: Literal["complete", "refresh", "reprocess", "experiment"] = "complete"


class SubmitPopulationRequest(PopulationRequest):
    request_id: UUID


def _payload(body: PopulationRequest) -> dict[str, Any]:
    value = body.model_dump(mode="json") if hasattr(body, "model_dump") else body.dict()
    value.pop("request_id", None)
    return value


@router.post("/preview")
def preview_population(
    request: Request,
    body: PopulationRequest,
    after_id: UUID | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=50),
) -> dict[str, Any]:
    auth = require_project_read(request)
    try:
        return ProcessingPopulationService(get_repository(request)).preview(
            project_id=auth.project_id, request=_payload(body),
            after_id=str(after_id) if after_id is not None else None, sample_limit=limit,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("", status_code=202)
def submit_population(request: Request, body: SubmitPopulationRequest) -> dict[str, Any]:
    auth = require_project_write(request)
    try:
        submission = ProcessingPopulationService(get_repository(request)).submit(
            project_id=auth.project_id, request_id=str(body.request_id), request=_payload(body),
            submitted_by_user_id=auth.user_id, submitted_by_username=auth.username,
        )
    except ValueError as exc:
        status = 409 if "request_id was already used" in str(exc) else 422
        raise HTTPException(status_code=status, detail=str(exc)) from exc
    return {"id": submission["id"], "status": submission["status"]}


@router.get("/{submission_id}")
def get_population(
    request: Request, submission_id: UUID,
    child_after: int = Query(default=0, ge=0),
    child_limit: int = Query(default=50, ge=1, le=100),
) -> dict[str, Any]:
    auth = require_project_read(request)
    result = ProcessingPopulationService(get_repository(request)).status(
        project_id=auth.project_id, submission_id=str(submission_id),
        child_after=child_after, child_limit=child_limit,
    )
    if result is None:
        raise HTTPException(status_code=404, detail="Processing population was not found.")
    # The v2 UI vocabulary distinguishes durable planning from active worker
    # execution. The underlying processing-submission row remains compatible.
    if result["status"] == "processing":
        result["status"] = "running"
    return result


@router.post("/{submission_id}/cancel")
def cancel_population(request: Request, submission_id: UUID) -> dict[str, Any]:
    auth = require_project_write(request)
    repository = get_repository(request)
    existing = repository.get_processing_submission(
        str(submission_id), project_id=auth.project_id,
    )
    if existing is None or existing.get("kind") != "versioned_population":
        raise HTTPException(status_code=404, detail="Processing population was not found.")
    row = repository.cancel_processing_submission(
        str(submission_id), project_id=auth.project_id,
        reason="Cancelled from the v2 Process workspace.",
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Processing population was not found.")
    return {"id": row["id"], "status": row["status"]}
