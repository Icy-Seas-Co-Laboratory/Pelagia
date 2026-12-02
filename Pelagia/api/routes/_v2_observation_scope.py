"""Shared project and observation scope for Review browse and analysis."""

from typing import Literal
from uuid import UUID

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from ...storage.postgres import PostgresRepository
from ...storage.processing_runs import ProcessingRunRepository
from ...storage.refinement_generations import RefinementGenerationRepository
from ..auth import require_project_read
from ._common import get_repository


class ObservationScope(BaseModel):
    """Shared membership criteria for observation views and analysis."""

    model_config = ConfigDict(extra="forbid")

    generation_id: UUID | None = None
    run_id: UUID | None = None
    asset_id: UUID | None = None
    search: str | None = Field(default=None, max_length=256)
    method: str | None = Field(default=None, max_length=256)
    label_id: UUID | None = None
    annotation_state: Literal["any", "annotated", "unannotated"] = "any"


def validate_observation_scope(request: Request, scope: ObservationScope) -> tuple[UUID, PostgresRepository]:
    project = UUID(require_project_read(request).project_id)
    repository = get_repository(request)
    unavailable = HTTPException(status_code=404, detail="Resource unavailable in this project.")
    if scope.generation_id is not None and scope.run_id is not None:
        raise HTTPException(status_code=422, detail="Choose either an exact generation or a processing run.")
    if scope.label_id is not None and scope.annotation_state == "unannotated":
        raise HTTPException(status_code=422, detail="A human label requires an annotated observation.")
    if scope.generation_id is not None:
        generation = RefinementGenerationRepository(repository).get(scope.generation_id, project_id=project)
        if generation is None or (scope.asset_id is not None and generation["asset_id"] != scope.asset_id):
            raise unavailable
    if scope.asset_id is not None and repository.get_asset(str(scope.asset_id), project_id=str(project)) is None:
        raise unavailable
    if scope.run_id is not None and ProcessingRunRepository(repository).get(scope.run_id, project_id=project) is None:
        raise unavailable
    return project, repository
