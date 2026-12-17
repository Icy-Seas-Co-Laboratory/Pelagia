"""Shared project and observation scope for Review browse and analysis."""

import math
import sys
from typing import Literal
from uuid import UUID

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ...storage.postgres import PostgresRepository
from ...storage.processing_runs import ProcessingRunRepository
from ...storage.refinement_generations import RefinementGenerationRepository
from ..auth import require_project_read
from ._common import get_repository


class ObservationPlotFilter(BaseModel):
    """An inclusive axis range in the plot's displayed transform domain."""

    model_config = ConfigDict(extra="forbid")

    axis: Literal[
        "area_px2", "perimeter_px", "major_axis_px", "minor_axis_px",
        "bbox_width_px", "bbox_height_px", "crop_width_px", "crop_height_px",
        "bbox_area_px2", "contour_area_px2", "aspect_ratio",
        "centroid_x_px", "centroid_y_px", "mean_gray_value",
        "analysis_component_1", "analysis_component_2", "analysis_component_3",
    ]
    transform: Literal["linear", "log10", "sqrt", "reciprocal"] = "linear"
    minimum: float | None = None
    maximum: float | None = None

    @model_validator(mode="after")
    def validate_bounds(self) -> "ObservationPlotFilter":
        for value in (self.minimum, self.maximum):
            if value is not None and not math.isfinite(value):
                raise ValueError("Plot bounds must be finite.")
            if value is not None and self.transform == "sqrt" and abs(value) > math.sqrt(sys.float_info.max):
                raise ValueError("Sqrt plot bounds are too large.")
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("Plot minimum cannot exceed its maximum.")
        # Bounds live in the displayed (transformed) coordinate system.  For
        # example, log10(0.1) is -1, and a reciprocal brush can span zero;
        # the SQL compiler safely excludes raw values outside each transform's
        # domain rather than rejecting useful screen-space rectangles.
        return self


class ObservationScope(BaseModel):
    """Shared membership criteria for observation views and analysis."""

    model_config = ConfigDict(extra="forbid")

    population: Literal["production", "retained"] = "production"
    generation_id: UUID | None = None
    run_id: UUID | None = None
    # A model result is scientific evidence, not a mutable display preference.
    # When it is selected, every Review renderer must read the same sealed run.
    inference_run_id: UUID | None = None
    # Enrichment source only: this does not narrow the returned population.
    evidence_source_run_id: UUID | None = None
    # Immutable registered model identity. Unlike an inference run, this can
    # resolve evidence produced by several executions of the same artifact.
    model_source_id: UUID | None = None
    asset_id: UUID | None = None
    collection_id: UUID | None = None
    search: str | None = Field(default=None, max_length=256)
    method: str | None = Field(default=None, max_length=256)
    label_id: UUID | None = None
    annotation_state: Literal["any", "annotated", "unannotated"] = "any"
    # Review reserves three filters for the geometry controls while retaining
    # the prior sixteen plot-brush ranges.
    plot_filters: list[ObservationPlotFilter] = Field(default_factory=list, max_length=19)
    review_state: Literal["any", "verified", "rejected", "needs_review", "unreviewed"] = "any"
    tag_ids_any: list[UUID] = Field(default_factory=list, max_length=100)
    tag_ids_all: list[UUID] = Field(default_factory=list, max_length=100)
    tag_ids_none: list[UUID] = Field(default_factory=list, max_length=100)
    evidence_state: Literal["any", "with", "without"] = "any"
    confidence_min: float | None = None
    confidence_max: float | None = None
    prototype_similarity_min: float | None = None
    prototype_similarity_max: float | None = None
    evidence_disagreement: bool = False
    analysis_product_id: UUID | None = None
    analysis_cluster_labels: list[int] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def validate_evidence_ranges(self) -> "ObservationScope":
        if self.model_source_id is not None and (
            self.inference_run_id is not None or self.evidence_source_run_id is not None
        ):
            raise ValueError("Choose either a model source or an exact inference run.")
        if (
            self.inference_run_id is not None
            and self.evidence_source_run_id is not None
            and self.inference_run_id != self.evidence_source_run_id
        ):
            raise ValueError("Conflicting exact inference runs were selected.")
        for lower, upper, name in (
            (self.confidence_min, self.confidence_max, "Confidence"),
            (self.prototype_similarity_min, self.prototype_similarity_max, "Prototype similarity"),
        ):
            for value in (lower, upper):
                if value is not None and not math.isfinite(value):
                    raise ValueError(f"{name} bounds must be finite.")
            if lower is not None and upper is not None and lower > upper:
                raise ValueError(f"{name} minimum cannot exceed its maximum.")
        return self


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
    if scope.collection_id is not None:
        with repository.connect() as connection:
            collection = connection.execute(
                f"SELECT 1 FROM {repository.schema}.review_collections WHERE id = %s AND project_id = %s",
                (scope.collection_id, project),
            ).fetchone()
        if collection is None:
            raise unavailable
    if scope.asset_id is not None and repository.get_asset(str(scope.asset_id), project_id=str(project)) is None:
        raise unavailable
    if scope.run_id is not None and ProcessingRunRepository(repository).get(scope.run_id, project_id=project) is None:
        raise unavailable
    if scope.inference_run_id is not None:
        with repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"SELECT 1 FROM {repository.schema}.classification_inference_runs "
                "WHERE id = %s AND project_id = %s",
                (scope.inference_run_id, project),
            )
            if cursor.fetchone() is None:
                raise unavailable
    if scope.evidence_source_run_id is not None:
        with repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"SELECT 1 FROM {repository.schema}.classification_inference_runs "
                "WHERE id = %s AND project_id = %s",
                (scope.evidence_source_run_id, project),
            )
            if cursor.fetchone() is None:
                raise unavailable
    if scope.model_source_id is not None:
        with repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"SELECT 1 FROM {repository.schema}.model_artifacts "
                "WHERE id = %s AND project_id = %s",
                (scope.model_source_id, project),
            )
            if cursor.fetchone() is None:
                raise unavailable
    if scope.analysis_product_id is not None:
        with repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT 1 FROM {repository.schema}.project_analysis_products product
                    JOIN {repository.schema}.project_finalizations finalization
                      ON finalization.id = product.finalization_id AND finalization.project_id = product.project_id
                    JOIN {repository.schema}.project_asset_lifecycle lifecycle
                      ON lifecycle.project_id = product.project_id
                    WHERE product.id = %s AND product.project_id = %s
                      AND product.status = 'ready' AND finalization.status = 'ready'
                      AND lifecycle.state = 'finalized'
                      AND lifecycle.active_finalization_id = finalization.id""",
                (scope.analysis_product_id, project),
            )
            if cursor.fetchone() is None:
                raise unavailable
    tag_ids = set(scope.tag_ids_any) | set(scope.tag_ids_all) | set(scope.tag_ids_none)
    if tag_ids:
        with repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"SELECT count(*) AS count FROM {repository.schema}.vocabulary_concepts "
                "WHERE project_id = %s AND id = ANY(%s::uuid[])",
                (project, list(tag_ids)),
            )
            if cursor.fetchone()["count"] != len(tag_ids):
                raise unavailable
    return project, repository
