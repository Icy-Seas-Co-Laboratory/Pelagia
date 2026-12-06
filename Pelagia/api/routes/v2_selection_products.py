"""Geometry products backed by immutable frozen selections."""
from __future__ import annotations
from typing import Literal
from uuid import UUID
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict
from starlette.background import BackgroundTask
from ...services.selection_products import selection_geometry_bundle, selection_geometry_summary
from ...storage.selection_exports import SelectionExportConflict, SelectionExportRepository
from ._common import as_response, get_repository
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


class SelectionGeometryExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID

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


@router.post("/selections/{selection_id}/geometry-exports", status_code=202)
def queue_geometry_export(
    request: Request, selection_id: UUID, body: SelectionGeometryExportRequest,
) -> dict:
    project, owner = selection_owner(request)
    auth = request.state.auth_context
    try:
        artifact, job, disposition = SelectionExportRepository(
            get_repository(request)
        ).submit_geometry(
            project_id=str(project),
            owner_user_id=None if owner is None else str(owner),
            selection_id=str(selection_id), request_id=str(body.request_id),
            requested_by_username=auth.username,
        )
    except KeyError as exc:
        raise HTTPException(404, "Resource unavailable in this project.") from exc
    except SelectionExportConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    visible_artifact = {
        key: artifact.get(key) for key in (
            "id", "project_id", "job_id", "status", "request", "estimate",
            "created_at", "started_at", "completed_at", "updated_at",
        )
    }
    return {
        "export": as_response(visible_artifact),
        "job": as_response(job),
        "disposition": disposition,
    }
