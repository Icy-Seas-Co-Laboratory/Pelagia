"""Project-scoped preparation of registered scientific imaging sources."""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from ...services.asset_preparation import AssetPreparationService, MAX_PREPARATION_ASSETS
from ..auth import require_project_write
from ._common import get_repository

router = APIRouter(prefix="/asset-preparations", tags=["v2"])


class PreparationPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    asset_ids: list[UUID] = Field(min_length=1, max_length=MAX_PREPARATION_ASSETS)


class PreparationSubmitRequest(PreparationPreviewRequest):
    request_id: UUID


class PreparationAsset(BaseModel):
    asset_id: UUID
    decision: Literal["queue", "in_progress", "reuse", "blocked"]
    stage: Literal["extraction", "segmentation", "refinement_ready"]
    frame_count: int = Field(ge=0)
    segmented_frame_count: int = Field(ge=0)
    candidate_count: int = Field(ge=0)
    job_id: UUID | None = None
    job_status: str | None = None
    reason: str | None = None
    source_scan_mode: Literal["area_scan", "line_scan"] | None = None
    line_scan_axis: Literal["x", "y"] | None = None
    source_foreground_polarity: Literal["dark", "bright"] | None = None
    correction_strategy: Literal["mean_background", "flatfield_profile"] | None = None
    warnings: list[str] = Field(default_factory=list)


class PreparationJob(BaseModel):
    id: UUID
    asset_id: UUID
    stage: str
    status: str
    progress: dict[str, Any]


class PreparationResponse(BaseModel):
    assets: list[PreparationAsset]
    jobs: list[PreparationJob]


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail="Resource unavailable in this project.")


@router.post("/preview", response_model=PreparationResponse)
def preview_preparation(request: Request, body: PreparationPreviewRequest) -> dict[str, Any]:
    auth = require_project_write(request)
    try:
        return AssetPreparationService(get_repository(request)).preview(
            project_id=auth.project_id, asset_ids=body.asset_ids,
        )
    except KeyError as exc:
        raise _not_found() from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("", response_model=PreparationResponse, status_code=202)
def submit_preparation(request: Request, body: PreparationSubmitRequest) -> dict[str, Any]:
    auth = require_project_write(request)
    try:
        return AssetPreparationService(get_repository(request)).submit(
            project_id=auth.project_id, request_id=body.request_id, asset_ids=body.asset_ids,
            submitted_by_user_id=auth.user_id, submitted_by_username=auth.username,
        )
    except KeyError as exc:
        raise _not_found() from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
