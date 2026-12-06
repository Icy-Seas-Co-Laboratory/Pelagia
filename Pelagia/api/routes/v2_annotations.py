"""Project-scoped human annotations for immutable versioned observations."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

try:
    from fastapi import APIRouter, HTTPException, Request
    from pydantic import BaseModel, ConfigDict, Field, field_validator
except ImportError:  # pragma: no cover
    router = None
else:
    from ...storage.observation_annotations import (
        ObservationAnnotationConflict,
        ObservationAnnotationRepository,
    )
    from ..auth import require_project_read, require_project_write
    from ._common import get_repository

    router = APIRouter(tags=["v2"])

    class Label(BaseModel):
        id: UUID
        name: str
        display_name: str | None = None
        stable_concept_id: str | None = None
        parent_label_id: UUID | None = None
        deprecated_at: datetime | None = None

    class LabelList(BaseModel):
        labels: list[Label]

    class CreateProjectLabel(BaseModel):
        model_config = ConfigDict(extra="forbid")

        name: str = Field(min_length=1, max_length=120)

        @field_validator("name", mode="before")
        @classmethod
        def trim_name(cls, value):
            return value.strip() if isinstance(value, str) else value

    class ObservationAnnotation(BaseModel):
        id: UUID
        observation_id: UUID
        label_id: UUID
        label_snapshot: dict[str, Any] | None = None
        actor_user_id: UUID | None = None
        actor_username: str
        parent_annotation_id: UUID | None = None
        notes: str | None = None
        status: str
        is_current: bool
        created_at: datetime

    class ObservationAnnotationList(BaseModel):
        annotations: list[ObservationAnnotation]

    class AssignObservationAnnotation(BaseModel):
        model_config = ConfigDict(extra="forbid")

        label_id: UUID
        expected_current_id: UUID | None = None
        notes: str | None = Field(default=None, max_length=4_000)

    def _missing() -> HTTPException:
        return HTTPException(status_code=404, detail="Observation unavailable in this project.")

    def _annotation_response(row: dict) -> dict:
        """Expose the versioned target under the API's observation terminology."""
        return {**row, "observation_id": row["versioned_observation_id"]}

    def _actor_user_id(value: str) -> str | None:
        try:
            return str(UUID(value))
        except ValueError:
            # Auth-disabled development uses the synthetic ``dev`` identity;
            # preserve its visible actor name without violating the FK.
            return None

    @router.get("/labels", response_model=LabelList)
    def labels(request: Request, include_deprecated: bool = False) -> dict:
        auth = require_project_read(request)
        return {"labels": ObservationAnnotationRepository(get_repository(request)).list_labels(
            project_id=auth.project_id, include_deprecated=include_deprecated,
        )}

    @router.post("/labels", response_model=Label, status_code=201)
    def create_label(request: Request, body: CreateProjectLabel) -> dict:
        auth = require_project_write(request)
        try:
            return get_repository(request).create_curation_label(project_id=auth.project_id, name=body.name)
        except Exception as exc:
            if getattr(exc, "sqlstate", None) == "23505":
                raise HTTPException(status_code=409, detail="A project label with that name already exists.") from exc
            raise

    @router.get("/observations/{observation_id}/annotations", response_model=ObservationAnnotationList)
    def list_annotations(request: Request, observation_id: UUID) -> dict:
        auth = require_project_read(request)
        try:
            annotations = ObservationAnnotationRepository(get_repository(request)).list_for_observation(
                observation_id, project_id=UUID(auth.project_id),
            )
        except KeyError as exc:
            raise _missing() from exc
        return {"annotations": [_annotation_response(annotation) for annotation in annotations]}

    @router.post("/observations/{observation_id}/annotations", response_model=ObservationAnnotation, status_code=201)
    def assign_annotation(
        request: Request, observation_id: UUID, body: AssignObservationAnnotation,
    ) -> dict:
        auth = require_project_write(request)
        try:
            annotation = ObservationAnnotationRepository(get_repository(request)).assign(
                project_id=UUID(auth.project_id),
                observation_id=observation_id,
                label_id=body.label_id,
                expected_current_id=body.expected_current_id,
                actor_user_id=_actor_user_id(auth.user_id),
                actor_username=auth.username,
                notes=body.notes,
            )
            return _annotation_response(annotation)
        except KeyError as exc:
            raise _missing() from exc
        except ObservationAnnotationConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
