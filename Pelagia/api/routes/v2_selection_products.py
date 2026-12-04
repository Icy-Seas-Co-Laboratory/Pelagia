"""Geometry products backed by immutable frozen selections."""
from __future__ import annotations
from typing import Literal
from uuid import UUID
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask
from ...services.selection_products import selection_geometry_bundle, selection_geometry_summary
from ._common import get_repository
from .v2_selections import selection_owner

router = APIRouter(tags=["v2 selection products"])

class AreaBin(BaseModel):
    lower_inclusive: int
    upper_exclusive: int | None
    count: int

class FrozenSelectionGeometrySummary(BaseModel):
    selection_id: UUID
    area_units: Literal["px2"]
    observation_count: int
    generation_count: int
    missing_area_count: int
    area_bins: list[AreaBin]

@router.get("/selections/{selection_id}/geometry-summary", response_model=FrozenSelectionGeometrySummary)
def geometry_summary(request: Request, selection_id: UUID) -> dict:
    project, owner = selection_owner(request)
    try:
        return selection_geometry_summary(get_repository(request), project_id=project, owner_user_id=owner, selection_id=selection_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Resource unavailable in this project.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

@router.get("/selections/{selection_id}/geometry-export", response_class=StreamingResponse, responses={200: {"content": {"application/zip": {}}}})
def geometry_export(request: Request, selection_id: UUID) -> StreamingResponse:
    project, owner = selection_owner(request)
    try:
        export_id, content, digest = selection_geometry_bundle(get_repository(request), project_id=project, owner_user_id=owner, selection_id=selection_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Resource unavailable in this project.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    size = content.seek(0, 2)
    content.seek(0)
    def stream():
        try:
            while chunk := content.read(1024 * 1024):
                yield chunk
        finally:
            content.close()
    return StreamingResponse(stream(), media_type="application/zip", background=BackgroundTask(content.close), headers={"Cache-Control": "no-store", "Content-Length": str(size), "Content-Disposition": f'attachment; filename="{export_id}.zip"', "X-Pelagia-Artifact-Sha256": digest})
