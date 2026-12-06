"""Project-scoped direct ROI dataset import and Oracle training export."""

from __future__ import annotations

from pathlib import Path
import sqlite3
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ...services.roi_interchange import RoiInterchangeError, preview_roi_source, preview_training_export
from ...storage.roi_interchange import RoiInterchangeConflict, RoiInterchangeRepository
from ..auth import require_project_read, require_project_write
from ._common import as_response, get_repository
from .ingestion import _resolve_allowed_import_path
from .v2_selections import selection_owner

router = APIRouter(prefix="/roi-interchange", tags=["v2 ROI interchange"])


class RoiImportPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_path: str = Field(min_length=1, max_length=4096)


class RoiImportRequest(RoiImportPreviewRequest):
    request_id: UUID
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    collection_name: str = Field(min_length=1, max_length=120)
    duplicate_policy: Literal["reuse", "reject"] = "reuse"
    mask_policy: Literal["preserve", "derive_missing"] = "preserve"
    mask_preset_revision_id: UUID | None = None

    @model_validator(mode="after")
    def validate_mask_policy(self):
        if (self.mask_policy == "derive_missing") != (self.mask_preset_revision_id is not None):
            raise ValueError("derive_missing requires one explicit mask_preset_revision_id; preserve forbids it.")
        return self


class RoiExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    task: Literal["classification", "mask_refinement"]
    name: str = Field(min_length=1, max_length=120)
    require_verified: bool = True


class RoiExportPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task: Literal["classification", "mask_refinement"]
    require_verified: bool = True


@router.post("/imports/preview")
def preview_import(request: Request, body: RoiImportPreviewRequest) -> dict:
    require_project_read(request)
    source = _resolve_allowed_import_path(request, body.source_path)
    try:
        return as_response(preview_roi_source(source))
    except (OSError, sqlite3.Error, RoiInterchangeError, ValueError) as exc:  # type: ignore[name-defined]
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/imports", status_code=202)
def submit_import(request: Request, body: RoiImportRequest) -> dict:
    auth = require_project_write(request)
    assert auth.project_id is not None
    source = _resolve_allowed_import_path(request, body.source_path)
    try:
        operation, job, disposition = RoiInterchangeRepository(get_repository(request)).submit_import(
            project_id=auth.project_id, request_id=str(body.request_id), source_path=str(source),
            expected_source_sha256=body.source_sha256,
            collection_name=body.collection_name, duplicate_policy=body.duplicate_policy,
            mask_policy=body.mask_policy,
            mask_preset_revision_id=None if body.mask_preset_revision_id is None else str(body.mask_preset_revision_id),
            requested_by_user_id=None if auth.user_id == "dev" else auth.user_id,
            requested_by_username=auth.username,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Selected mask preset is unavailable in this project.") from exc
    except RoiInterchangeConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"import": as_response(operation), "job": as_response(job), "disposition": disposition}


@router.get("/imports/{import_id}")
def get_import(request: Request, import_id: UUID) -> dict:
    auth = require_project_read(request); assert auth.project_id is not None
    operation = RoiInterchangeRepository(get_repository(request)).get_import(str(import_id), project_id=auth.project_id)
    if operation is None:
        raise HTTPException(status_code=404, detail="ROI import was not found in this project.")
    return {"import": as_response(operation)}


@router.post("/selections/{selection_id}/oracle-export-preview")
def preview_export(request: Request, selection_id: UUID, body: RoiExportPreviewRequest) -> dict:
    project, owner = selection_owner(request)
    try:
        return as_response(preview_training_export(
            get_repository(request), project_id=str(project),
            owner_user_id=None if owner is None else str(owner),
            selection_id=str(selection_id), task=body.task,
            require_verified=body.require_verified,
        ))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Frozen selection was not found in this project.") from exc


@router.post("/selections/{selection_id}/oracle-exports", status_code=202)
def submit_export(request: Request, selection_id: UUID, body: RoiExportRequest) -> dict:
    project, owner = selection_owner(request)
    auth = request.state.auth_context
    try:
        operation, job, disposition = RoiInterchangeRepository(get_repository(request)).submit_export(
            project_id=str(project), owner_user_id=None if owner is None else str(owner),
            selection_id=str(selection_id), request_id=str(body.request_id), task=body.task,
            name=body.name, require_verified=body.require_verified,
            requested_by_username=auth.username,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Frozen selection was not found in this project.") from exc
    except RoiInterchangeConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"export": as_response(operation), "job": as_response(job), "disposition": disposition}


@router.get("/exports/{export_id}")
def get_export(request: Request, export_id: UUID) -> dict:
    project, owner = selection_owner(request)
    operation = RoiInterchangeRepository(get_repository(request)).get_export(str(export_id), project_id=str(project), owner_user_id=None if owner is None else str(owner))
    if operation is None:
        raise HTTPException(status_code=404, detail="ROI export was not found in this project.")
    return {"export": as_response(operation)}


@router.get("/exports/{export_id}/download")
def download_export(request: Request, export_id: UUID):
    project, owner = selection_owner(request)
    operation = RoiInterchangeRepository(get_repository(request)).get_export(str(export_id), project_id=str(project), owner_user_id=None if owner is None else str(owner))
    if operation is None:
        raise HTTPException(status_code=404, detail="ROI export was not found in this project.")
    if operation["status"] != "completed" or not operation.get("artifact_path"):
        raise HTTPException(status_code=409, detail="ROI export is not ready for download.")
    path = Path(str(operation["artifact_path"]))
    if not path.is_file():
        raise HTTPException(status_code=410, detail="ROI export artifact is no longer available.")
    return FileResponse(path, media_type="application/vnd.sqlite3", filename=f"{operation['name']}.sqlite")
