"""Durable Explorer experiment definitions; no preview products are persisted here."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from ...services.explorer_experiments import ExplorerExperimentService
from ...storage.explorer_experiments import ExplorerExperimentConflict, ExplorerExperimentRepository
from ..auth import require_project_read, require_project_write
from ._common import as_response, get_context, get_repository


router = APIRouter(prefix="/explorer", tags=["v2-explorer-experiments"])


class CreateExplorerExperiment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    request_id: str | None = Field(default=None, min_length=1, max_length=128)
    definition: dict[str, Any]

    @field_validator("name", mode="before")
    @classmethod
    def trim_name(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value

    @field_validator("request_id", mode="before")
    @classmethod
    def trim_create_request_id(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value


class CreateExplorerExperimentRevision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_current_revision_id: UUID
    request_id: str = Field(min_length=1, max_length=128)
    definition: dict[str, Any]

    @field_validator("request_id", mode="before")
    @classmethod
    def trim_request_id(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value


class ExplorerInputReferenceResponse(BaseModel):
    registered_asset_id: UUID
    frame_index: int = Field(ge=0)
    source_checksum: str
    source_revision: dict[str, Any] | None = None
    source_array_hash: str | None = None


class ExplorerConfigurationResponse(BaseModel):
    id: str
    name: str
    settings: dict[str, Any]
    compatibility: dict[str, list[str]]
    base_preset_revision_id: UUID | None = None
    correction_input: dict[str, Any] | None = None
    locked: bool
    is_baseline: bool


class ExplorerManualSampleResponse(BaseModel):
    method: str
    inputs: list[ExplorerInputReferenceResponse]


class ExplorerExperimentDefinitionResponse(BaseModel):
    configurations: list[ExplorerConfigurationResponse]
    active_configuration_id: str
    focused_input: ExplorerInputReferenceResponse | None = None
    sample: ExplorerManualSampleResponse
    notes: str | None = None
    view_state: dict[str, Any]


class ExplorerExperimentRevisionResponse(BaseModel):
    id: UUID
    experiment_id: UUID
    project_id: UUID
    revision_number: int = Field(ge=1)
    definition: ExplorerExperimentDefinitionResponse
    definition_hash: str
    request_id: str | None = None
    created_by_user_id: str | None = None
    created_by_username: str
    created_at: datetime
    experiment_name: str | None = None
    experiment_notes: str | None = None


class ExplorerExperimentResponse(BaseModel):
    id: UUID
    project_id: UUID
    name: str
    notes: str | None = None
    current_revision_id: UUID
    created_by_user_id: str | None = None
    created_by_username: str
    created_at: datetime
    updated_at: datetime
    current_revision: ExplorerExperimentRevisionResponse


class ExplorerExperimentSummaryResponse(BaseModel):
    id: UUID
    project_id: UUID
    name: str
    notes: str | None = None
    current_revision_id: UUID
    created_at: datetime
    updated_at: datetime


class ExplorerExperimentListResponse(BaseModel):
    experiments: list[ExplorerExperimentSummaryResponse]


class ExplorerExperimentRevisionListResponse(BaseModel):
    revisions: list[ExplorerExperimentRevisionResponse]


def _missing() -> HTTPException:
    return HTTPException(status_code=404, detail="Explorer experiment unavailable in this project.")


@router.get("/experiments", response_model=ExplorerExperimentListResponse)
def list_experiments(request: Request) -> dict[str, Any]:
    auth = require_project_read(request)
    rows = ExplorerExperimentRepository(get_repository(request)).list(project_id=auth.project_id)
    return {"experiments": as_response(rows)}


@router.post("/experiments", status_code=201, response_model=ExplorerExperimentResponse)
def create_experiment(request: Request, body: CreateExplorerExperiment) -> dict[str, Any]:
    auth = require_project_write(request)
    try:
        return as_response(ExplorerExperimentService(get_context(request)).create(
            project_id=auth.project_id, name=body.name, request_id=body.request_id, definition=body.definition,
            actor_user_id=auth.user_id, actor_username=auth.username,
        ))
    except ExplorerExperimentConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/experiments/{experiment_id}", response_model=ExplorerExperimentResponse)
def get_experiment(request: Request, experiment_id: UUID) -> dict[str, Any]:
    auth = require_project_read(request)
    row = ExplorerExperimentRepository(get_repository(request)).get(experiment_id, project_id=auth.project_id)
    if row is None:
        raise _missing()
    # Match the create response, including merged view state, rather than expose
    # a storage-only scientific/document split to API consumers.
    current = ExplorerExperimentService._present_revision(row["current_revision"])
    return as_response({**row, "current_revision": current})


@router.get("/experiments/{experiment_id}/revisions", response_model=ExplorerExperimentRevisionListResponse)
def list_experiment_revisions(request: Request, experiment_id: UUID) -> dict[str, Any]:
    auth = require_project_read(request)
    repository = ExplorerExperimentRepository(get_repository(request))
    if repository.get(experiment_id, project_id=auth.project_id) is None:
        raise _missing()
    revisions = [ExplorerExperimentService._present_revision(row) for row in repository.list_revisions(
        experiment_id, project_id=auth.project_id,
    )]
    return {"revisions": as_response(revisions)}


@router.post(
    "/experiments/{experiment_id}/revisions", status_code=201,
    response_model=ExplorerExperimentRevisionResponse,
)
def create_experiment_revision(
    request: Request, experiment_id: UUID, body: CreateExplorerExperimentRevision,
) -> dict[str, Any]:
    auth = require_project_write(request)
    try:
        return as_response(ExplorerExperimentService(get_context(request)).add_revision(
            project_id=auth.project_id, experiment_id=str(experiment_id),
            expected_current_revision_id=str(body.expected_current_revision_id), request_id=body.request_id,
            definition=body.definition, actor_user_id=auth.user_id, actor_username=auth.username,
        ))
    except KeyError as exc:
        raise _missing() from exc
    except ExplorerExperimentConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/experiment-revisions/{revision_id}", response_model=ExplorerExperimentRevisionResponse)
def get_experiment_revision(request: Request, revision_id: UUID) -> dict[str, Any]:
    auth = require_project_read(request)
    row = ExplorerExperimentRepository(get_repository(request)).get_revision(
        revision_id, project_id=auth.project_id,
    )
    if row is None:
        raise _missing()
    return as_response(ExplorerExperimentService._present_revision(row))
