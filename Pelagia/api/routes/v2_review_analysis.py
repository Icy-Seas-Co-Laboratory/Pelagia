"""Bounded scientific scatter analysis for the shared Review scope."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

try:
    from fastapi import APIRouter, HTTPException, Request
    from pydantic import BaseModel, ConfigDict, Field
except ImportError:  # pragma: no cover
    router = None
else:
    from ...services.observation_scatter import AxisKey, ObservationScatterError, axis_catalog, scatter
    from ...storage.refinement_generations import RefinementGenerationRepository
    from ._v2_observation_scope import ObservationScope, validate_observation_scope

    router = APIRouter(prefix="/analysis", tags=["v2-analysis"])

    class AxisDescriptor(BaseModel):
        key: AxisKey
        label: str
        unit: str

    class ScatterRequest(BaseModel):
        """A scoped, reproducible display sample for the interactive Review plot."""

        model_config = ConfigDict(extra="forbid")

        scope: ObservationScope = Field(default_factory=ObservationScope)
        x: AxisKey = "area_px2"
        y: AxisKey = "aspect_ratio"
        max_points: int = Field(default=1_000, ge=1, le=2_000)
        cluster_count: int = Field(default=0, ge=0, le=12)
        seed: int = Field(default=0, ge=0, le=2_147_483_647)

    class ScatterPoint(BaseModel):
        observation_id: UUID
        asset_id: UUID
        asset_filename: str
        x: float
        y: float
        cluster: int | None = None

    class ClusterProvenance(BaseModel):
        algorithm: Literal["kmeans-zscore"]
        requested_clusters: int
        clusters: int
        seed: int
        iterations: int

    class ScatterAnalysis(BaseModel):
        x: AxisDescriptor
        y: AxisDescriptor
        total_observations: int
        count_status: Literal["exact", "at_least"]
        evaluated_observations: int
        valid_observations: int
        missing_observations: int
        displayed_observations: int
        sample_limit: int
        sampling: Literal["full_scope", "stable_index_sample"]
        clustering: ClusterProvenance | None = None
        points: list[ScatterPoint]

    class AxisCatalog(BaseModel):
        axes: list[AxisDescriptor]

    @router.get("/scatter/axes", response_model=AxisCatalog)
    def scatter_axes() -> dict:
        return {"axes": axis_catalog()}

    @router.post("/scatter", response_model=ScatterAnalysis)
    def observation_scatter(request: Request, body: ScatterRequest) -> dict:
        project, repository = validate_observation_scope(request, body.scope)
        try:
            total, count_status, rows = RefinementGenerationRepository(repository).analysis_rows(
                project_id=project,
                generation_id=body.scope.generation_id,
                run_id=body.scope.run_id,
                inference_run_id=body.scope.inference_run_id,
                asset_id=body.scope.asset_id,
                search=body.scope.search,
                method=body.scope.method,
                label_id=body.scope.label_id,
                annotation_state=body.scope.annotation_state,
                population=body.scope.population,
                plot_filters=[item.model_dump() for item in body.scope.plot_filters],
                review_state=body.scope.review_state,
                tag_ids_any=body.scope.tag_ids_any, tag_ids_all=body.scope.tag_ids_all,
                tag_ids_none=body.scope.tag_ids_none, evidence_state=body.scope.evidence_state,
                confidence_min=body.scope.confidence_min, confidence_max=body.scope.confidence_max,
                prototype_similarity_min=body.scope.prototype_similarity_min,
                prototype_similarity_max=body.scope.prototype_similarity_max,
                evidence_disagreement=body.scope.evidence_disagreement,
                evidence_source_run_id=body.scope.evidence_source_run_id,
                model_source_id=body.scope.model_source_id,
                analysis_product_id=body.scope.analysis_product_id,
                analysis_cluster_labels=body.scope.analysis_cluster_labels, collection_id=body.scope.collection_id,
                sample_seed=body.seed,
                limit=body.max_points,
                include_count_status=True,
            )
            return scatter(
                rows, x=body.x, y=body.y, cluster_count=body.cluster_count,
                seed=body.seed, total_observations=total,
                evaluated_observations=len(rows), sample_limit=body.max_points, count_status=count_status,
            )
        except ObservationScatterError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
