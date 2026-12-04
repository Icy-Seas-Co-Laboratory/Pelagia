"""Project-scoped immutable processing-preset revisions."""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from ...services.processing_presets import (
    PRESET_PIPELINE_VERSION,
    ProcessingPresetService,
    preset_option_capabilities,
)
from ...storage.processing_presets import ProcessingPresetConflict, ProcessingPresetRepository
from ..auth import require_project_read, require_project_write
from ._common import as_response, get_context, get_repository


router = APIRouter(tags=["v2-processing-presets"])


class PresetCompatibility(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scan_modes: list[Literal["area_scan", "line_scan"]] = Field(default_factory=list)
    foreground_polarities: list[Literal["dark", "bright"]] = Field(default_factory=list)


class PresetRevisionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pipeline_version: str = PRESET_PIPELINE_VERSION
    settings: dict[str, Any]
    compatibility: PresetCompatibility = Field(default_factory=PresetCompatibility)


class CreatePreset(PresetRevisionInput):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=4_000)

    @field_validator("name", mode="before")
    @classmethod
    def trim_name(cls, value):
        return value.strip() if isinstance(value, str) else value


class CreatePresetRevision(PresetRevisionInput):
    expected_current_revision_id: UUID


class ResolvePresetRevision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    asset_ids: list[UUID] = Field(default_factory=list)


class UpdatePreset(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=4_000)

    @field_validator("name", mode="before")
    @classmethod
    def trim_name(cls, value):
        return value.strip() if isinstance(value, str) else value


def _compatibility(body: PresetRevisionInput) -> dict[str, Any]:
    return (
        body.compatibility.model_dump()
        if hasattr(body.compatibility, "model_dump")
        else body.compatibility.dict()
    )


def _missing() -> HTTPException:
    return HTTPException(status_code=404, detail="Processing preset unavailable in this project.")


@router.get("/preset-options")
def get_preset_options(request: Request) -> dict[str, Any]:
    require_project_read(request)
    return as_response(preset_option_capabilities(get_context(request)))


@router.get("/presets")
def list_presets(request: Request, include_archived: bool = False) -> dict[str, Any]:
    auth = require_project_read(request)
    rows = ProcessingPresetRepository(get_repository(request)).list(
        project_id=auth.project_id, include_archived=include_archived,
    )
    return {"presets": as_response(rows)}


@router.post("/presets", status_code=201)
def create_preset(request: Request, body: CreatePreset) -> dict[str, Any]:
    auth = require_project_write(request)
    try:
        row = ProcessingPresetService(get_context(request)).create(
            project_id=auth.project_id, name=body.name, description=body.description,
            pipeline_version=body.pipeline_version, settings=body.settings,
            compatibility=_compatibility(body), actor_user_id=auth.user_id,
            actor_username=auth.username,
        )
    except ProcessingPresetConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return as_response(row)


@router.get("/presets/{preset_id}")
def get_preset(request: Request, preset_id: UUID) -> dict[str, Any]:
    auth = require_project_read(request)
    row = ProcessingPresetRepository(get_repository(request)).get(
        preset_id, project_id=auth.project_id,
    )
    if row is None:
        raise _missing()
    return as_response(row)


@router.patch("/presets/{preset_id}")
def update_preset(request: Request, preset_id: UUID, body: UpdatePreset) -> dict[str, Any]:
    auth = require_project_write(request)
    fields = body.model_fields_set if hasattr(body, "model_fields_set") else body.__fields_set__
    try:
        row = ProcessingPresetRepository(get_repository(request)).update_metadata(
            preset_id, project_id=auth.project_id, name=body.name,
            description=body.description, update_name="name" in fields,
            update_description="description" in fields,
        )
    except ProcessingPresetConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if row is None:
        raise _missing()
    return as_response(row)


@router.get("/presets/{preset_id}/revisions")
def list_preset_revisions(request: Request, preset_id: UUID) -> dict[str, Any]:
    auth = require_project_read(request)
    repository = ProcessingPresetRepository(get_repository(request))
    if repository.get(preset_id, project_id=auth.project_id) is None:
        raise _missing()
    return {"revisions": as_response(repository.list_revisions(
        preset_id, project_id=auth.project_id,
    ))}


@router.post("/presets/{preset_id}/revisions", status_code=201)
def create_preset_revision(
    request: Request, preset_id: UUID, body: CreatePresetRevision,
) -> dict[str, Any]:
    auth = require_project_write(request)
    try:
        revision = ProcessingPresetService(get_context(request)).add_revision(
            project_id=auth.project_id, preset_id=str(preset_id),
            expected_current_revision_id=str(body.expected_current_revision_id),
            pipeline_version=body.pipeline_version, settings=body.settings,
            compatibility=_compatibility(body), actor_user_id=auth.user_id,
            actor_username=auth.username,
        )
    except KeyError as exc:
        raise _missing() from exc
    except ProcessingPresetConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return as_response(revision)


@router.post("/preset-revisions/{revision_id}/resolve")
def resolve_preset_revision(
    request: Request, revision_id: UUID, body: ResolvePresetRevision,
) -> dict[str, Any]:
    auth = require_project_read(request)
    try:
        return as_response(ProcessingPresetService(get_context(request)).resolve(
            project_id=auth.project_id, revision_id=str(revision_id),
            asset_ids=[str(asset_id) for asset_id in body.asset_ids],
        ))
    except KeyError as exc:
        raise _missing() from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/presets/{preset_id}/archive")
def archive_preset(request: Request, preset_id: UUID) -> dict[str, Any]:
    auth = require_project_write(request)
    row = ProcessingPresetRepository(get_repository(request)).archive(
        preset_id, project_id=auth.project_id,
    )
    if row is None:
        raise _missing()
    return as_response(row)
