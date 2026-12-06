"""Read effective project configuration without granting management access."""
from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from ...services.project_settings import (
    invalidate_project_settings,
    merge_project_settings,
    postprocessing_settings_payload,
    resolve_project_postprocessing_settings,
    resolve_project_storage_settings,
)
from ..auth import require_project_manager, require_project_read
from ._common import get_context, get_repository

router = APIRouter(tags=["v2 project settings"])


class ProjectStorageConfiguration(BaseModel):
    project_id: UUID
    configured: dict[str, Any]
    effective: dict[str, Any]


class ProjectPostprocessingConfiguration(BaseModel):
    project_id: UUID
    configured: dict[str, int]
    effective: dict[str, int]


class UpdateProjectPostprocessingConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pca_sample_count: int | None = Field(
        default=None, ge=33, le=1_000_000, strict=True,
    )
    neighbors: int | None = Field(default=None, ge=1, le=1_024, strict=True)
    seed: int | None = Field(default=None, ge=0, le=2_147_483_647, strict=True)


@router.get("/project-settings/storage", response_model=ProjectStorageConfiguration)
def storage_configuration(request: Request) -> dict[str, Any]:
    auth = require_project_read(request)
    project = get_repository(request).get_project(auth.project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Selected project is unavailable.")
    storage = (project.get("settings") or {}).get("storage", {})
    fields = {
        "frame": ("encoding", "quality"),
        "roi": ("small_encoding", "large_encoding", "large_min_pixels", "quality", "mask_encoding"),
    }
    configured = {}
    for section, names in fields.items():
        values = storage.get(section) if isinstance(storage, dict) else None
        if isinstance(values, dict):
            public = {name: values[name] for name in names if name in values}
            if public:
                configured[section] = public
    # The authorization context is the only project selector. Existing v1
    # management routes retain their stricter read and write permissions.
    return {
        "project_id": auth.project_id,
        "configured": configured,
        "effective": resolve_project_storage_settings(get_context(request), auth.project_id).as_dict(),
    }


def _postprocessing_configuration(request: Request, project: dict[str, Any]) -> dict[str, Any]:
    configured = (project.get("settings") or {}).get("postprocessing", {})
    public = {
        name: configured[name]
        for name in ("pca_sample_count", "neighbors", "seed")
        if isinstance(configured, dict) and name in configured
    }
    return {
        "project_id": project["id"],
        "configured": public,
        "effective": resolve_project_postprocessing_settings(
            get_context(request), str(project["id"]),
        ).as_dict(),
    }


@router.get("/project-settings/postprocessing", response_model=ProjectPostprocessingConfiguration)
def postprocessing_configuration(request: Request) -> dict[str, Any]:
    auth = require_project_read(request)
    project = get_repository(request).get_project(auth.project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Selected project is unavailable.")
    return _postprocessing_configuration(request, project)


@router.patch("/project-settings/postprocessing", response_model=ProjectPostprocessingConfiguration)
def update_postprocessing_configuration(
    request: Request, body: UpdateProjectPostprocessingConfiguration,
) -> dict[str, Any]:
    auth = require_project_manager(request)
    repository = get_repository(request)
    project = repository.get_project(auth.project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Selected project is unavailable.")
    try:
        patch = postprocessing_settings_payload(**body.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not patch:
        raise HTTPException(status_code=422, detail="Provide at least one postprocessing setting.")
    settings = merge_project_settings(project.get("settings"), patch)
    updated = repository.update_project(auth.project_id, settings=settings)
    if updated is None:
        raise HTTPException(status_code=404, detail="Selected project is unavailable.")
    invalidate_project_settings(get_context(request), auth.project_id)
    return _postprocessing_configuration(request, updated)
