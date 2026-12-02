"""Scientific geometry products scoped to a single published generation."""

from __future__ import annotations

from hashlib import sha256
from typing import Literal
from uuid import UUID

try:
    from fastapi import APIRouter, HTTPException, Request, Response
    from pydantic import BaseModel
except ImportError:  # pragma: no cover
    router = None
else:
    from ...services.refinement_products import generation_geometry_bundle, load_generation_geometry, summarize_geometry
    from ..auth import require_project_read
    from ._common import get_repository

    router = APIRouter(prefix="/generations", tags=["v2-products"])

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

    @router.get("/{generation_id}/geometry-summary", response_model=GeometrySummary)
    def geometry_summary(request: Request, generation_id: UUID) -> dict:
        auth = require_project_read(request)
        try:
            _, rows = load_generation_geometry(
                get_repository(request), project_id=UUID(auth.project_id), generation_id=generation_id,
            )
            return summarize_geometry(generation_id, rows)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Generation unavailable in this project.") from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.get("/{generation_id}/geometry-export", response_class=Response, responses={200: {"content": {"application/zip": {}}}})
    def geometry_export(request: Request, generation_id: UUID) -> Response:
        auth = require_project_read(request)
        try:
            export_id, content = generation_geometry_bundle(
                get_repository(request), project_id=UUID(auth.project_id), generation_id=generation_id,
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
