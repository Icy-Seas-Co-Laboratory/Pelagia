"""Project-scoped pinned processing-preset comparison targets."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from ...services.project_preset_targets import ProjectPresetTargetService
from ...storage.project_preset_targets import ProjectPresetTargetConflict
from ..auth import require_project_manager, require_project_read
from ._common import as_response, get_repository


router = APIRouter(prefix="/project-preset-targets", tags=["v2-project-preset-targets"])


class UpdateProjectPresetTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")

    preset_revision_id: UUID | None
    expected_revision: int = Field(ge=0)


@router.get("/production")
def get_production_target(request: Request) -> dict[str, Any]:
    auth = require_project_read(request)
    return as_response(
        ProjectPresetTargetService(get_repository(request)).get(project_id=auth.project_id)
    )


@router.patch("/production")
def update_production_target(
    request: Request, body: UpdateProjectPresetTarget
) -> dict[str, Any]:
    auth = require_project_manager(request)
    try:
        row = ProjectPresetTargetService(get_repository(request)).set(
            project_id=auth.project_id,
            preset_revision_id=(
                None if body.preset_revision_id is None else str(body.preset_revision_id)
            ),
            expected_revision=body.expected_revision,
            actor_user_id=auth.user_id,
            actor_username=auth.username,
        )
    except KeyError as exc:
        raise HTTPException(
            status_code=404,
            detail="Processing preset revision unavailable in this project.",
        ) from exc
    except ProjectPresetTargetConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return as_response(row)
