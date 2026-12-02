"""Scientific geometry products scoped to a single published generation."""

from __future__ import annotations

from hashlib import sha256
from typing import Literal
from uuid import UUID

try:
    from fastapi import APIRouter, HTTPException, Request, Response
    from pydantic import BaseModel, ConfigDict, Field
except ImportError:  # pragma: no cover
    router = None
else:
    from ...services.refinement_products import (
        GEOMETRY_OBSERVATION_LIMIT,
        generation_geometry_bundle,
        generation_geometry_count,
        load_generation_geometry,
        summarize_geometry,
    )
    from ..auth import require_project_read
    from ._common import get_repository

    router = APIRouter(prefix="/generations", tags=["v2-products"])
    _ZIP_RESPONSE = {200: {"content": {"application/zip": {}}}}

    class AreaBin(BaseModel):
        lower_inclusive: int
        upper_exclusive: int | None
        count: int

    class GeometrySummary(BaseModel):
        generation_id: UUID
        area_units: Literal["px2"]
        observation_count: int
        missing_area_count: int
        area_bins: list[AreaBin]

    class GeometryCount(BaseModel):
        observation_count: int

    class GeometrySelection(BaseModel):
        model_config = ConfigDict(extra="forbid")
        observation_ids: list[UUID] = Field(min_length=1, max_length=GEOMETRY_OBSERVATION_LIMIT)

    @router.get("/{generation_id}/geometry-count", response_model=GeometryCount)
    def geometry_count(request: Request, generation_id: UUID) -> dict:
        auth = require_project_read(request)
        try:
            count = generation_geometry_count(
                get_repository(request), project_id=UUID(auth.project_id), generation_id=generation_id,
            )
            return {"observation_count": count}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Generation unavailable in this project.") from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    def _geometry_summary(request: Request, generation_id: UUID, observation_ids: list[UUID] | None) -> dict:
        auth = require_project_read(request)
        try:
            _, rows = load_generation_geometry(
                get_repository(request), project_id=UUID(auth.project_id), generation_id=generation_id,
                observation_ids=observation_ids,
            )
            return summarize_geometry(generation_id, rows)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Generation unavailable in this project.") from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.get("/{generation_id}/geometry-summary", response_model=GeometrySummary)
    def geometry_summary(request: Request, generation_id: UUID) -> dict:
        return _geometry_summary(request, generation_id, None)

    @router.post("/{generation_id}/geometry-summary", response_model=GeometrySummary)
    def selected_geometry_summary(request: Request, generation_id: UUID, selection: GeometrySelection) -> dict:
        return _geometry_summary(request, generation_id, selection.observation_ids)

    def _geometry_export(request: Request, generation_id: UUID, observation_ids: list[UUID] | None) -> Response:
        auth = require_project_read(request)
        try:
            export_id, content = generation_geometry_bundle(
                get_repository(request), project_id=UUID(auth.project_id), generation_id=generation_id,
                observation_ids=observation_ids,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Generation unavailable in this project.") from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return Response(content, media_type="application/zip", headers={
            "Cache-Control": "no-store",
            "Content-Disposition": f'attachment; filename="{export_id}.zip"',
            "X-Pelagia-Artifact-Sha256": sha256(content).hexdigest(),
        })

    @router.get("/{generation_id}/geometry-export", response_class=Response, responses=_ZIP_RESPONSE)
    def geometry_export(request: Request, generation_id: UUID) -> Response:
        return _geometry_export(request, generation_id, None)

    @router.post("/{generation_id}/geometry-export", response_class=Response, responses=_ZIP_RESPONSE)
    def selected_geometry_export(request: Request, generation_id: UUID, selection: GeometrySelection) -> Response:
        return _geometry_export(request, generation_id, selection.observation_ids)
