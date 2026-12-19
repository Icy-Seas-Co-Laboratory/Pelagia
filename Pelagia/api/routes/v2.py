"""Project-scoped API for the first versioned processing pipeline."""

from __future__ import annotations

import base64
import hashlib
import json
import math

from psycopg.errors import QueryCanceled
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

try:
    from fastapi import APIRouter, HTTPException, Query, Request
    from pydantic import BaseModel, ConfigDict, Field
except ImportError:  # pragma: no cover
    router = None
else:
    from ...services.refinement_runs import (
        MAX_VERSIONED_REFINEMENT_ASSETS,
        VERSIONED_REFINEMENT_PIPELINE_VERSION,
        RefinementPlanChanged,
        RefinementRunService,
    )
    from ...storage.processing_runs import ProcessingRunConflict, ProcessingRunRepository
    from ...storage.refinement_generations import RefinementGenerationRepository
    from ...storage.refinement_profile import RefinementProfileRepository
    from ..auth import require_project_manager, require_project_read, require_project_write
    from . import v2_collections, v2_media_browser, v2_roi_interchange, v2_administration, v2_annotations, v2_asset_registrations, v2_dashboard, v2_explorer, v2_explorer_experiments, v2_imports, v2_observation_images, v2_oracle_job_recovery, v2_payload_verification, v2_processing_preparations, v2_processing_presets, v2_processing_populations, v2_project_finalization, v2_project_preset_targets, v2_project_settings, v2_refinement_products, v2_recipe_products, v2_review_analysis, v2_selection_operations, v2_selection_products, v2_selections, v2_vocabularies
    from ._common import get_repository
    from ._v2_observation_scope import ObservationScope, validate_observation_scope

    router = APIRouter(prefix="/v2", tags=["v2"])
    router.include_router(v2_collections.router)
    router.include_router(v2_media_browser.router)
    router.include_router(v2_roi_interchange.router)
    router.include_router(v2_administration.router)
    router.include_router(v2_dashboard.router)
    router.include_router(v2_asset_registrations.router)
    router.include_router(v2_explorer.router)
    router.include_router(v2_explorer_experiments.router)
    router.include_router(v2_observation_images.router)
    from . import v2_oracle_settings, v2_project_search, v2_worker_control
    router.include_router(v2_oracle_job_recovery.router)
    router.include_router(v2_oracle_settings.router)
    router.include_router(v2_worker_control.router)
    router.include_router(v2_project_search.router)
    router.include_router(v2_imports.router)
    router.include_router(v2_processing_preparations.router)
    router.include_router(v2_processing_presets.router)
    router.include_router(v2_processing_populations.router)
    router.include_router(v2_annotations.router)
    router.include_router(v2_vocabularies.router)
    router.include_router(v2_project_finalization.router)
    router.include_router(v2_project_preset_targets.router)
    router.include_router(v2_project_settings.router)
    router.include_router(v2_refinement_products.router)
    router.include_router(v2_recipe_products.router)
    router.include_router(v2_payload_verification.router)
    router.include_router(v2_review_analysis.router)
    router.include_router(v2_selections.router)
    router.include_router(v2_selection_operations.router)
    router.include_router(v2_selection_products.router)

    class Capabilities(BaseModel):
        version: Literal[2] = 2
        pipelines: list[str]

    class Project(BaseModel):
        id: UUID
        project_key: str
        project_name: str
        role: str

    class AssetMedia(BaseModel):
        width_px: int | None = None
        height_px: int | None = None
        frame_count: int | None = None
        frame_rate_hz: float | None = None
        scan_rate_hz: float | None = None
        color_mode: str | None = None
        duration_seconds: float | None = None
        sha256: str | None = None
        scan_mode: str | None = None
        line_scan_axis: str | None = None
        source_foreground_polarity: str | None = None

    class AssetSummary(BaseModel):
        media: AssetMedia = Field(default_factory=AssetMedia)
        id: UUID
        acquisition_run_id: UUID
        filename: str
        kind: str
        collections: list[str]
        size_bytes: int
        revision: int | None
        preferred_generation_id: UUID | None

    class AssetKindFacet(BaseModel):
        kind: str
        count: int = Field(ge=0)

    class AssetFacets(BaseModel):
        kinds: list[AssetKindFacet]

    class AssetPage(BaseModel):
        assets: list[AssetSummary]
        next_after_id: UUID | None
        matching_count: int = Field(ge=0)
        facets: AssetFacets

    class SubmitRun(BaseModel):
        model_config = ConfigDict(extra="forbid")

        request_id: UUID
        asset_ids: list[UUID] = Field(min_length=1, max_length=MAX_VERSIONED_REFINEMENT_ASSETS)
        policy: Literal["complete", "refresh", "reprocess", "experiment"] = "complete"
        expected_plan_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    class RunPreviewRequest(BaseModel):
        model_config = ConfigDict(extra="forbid")

        asset_ids: list[UUID] = Field(min_length=1, max_length=MAX_VERSIONED_REFINEMENT_ASSETS)
        policy: Literal["complete", "refresh", "reprocess", "experiment"] = "complete"

    class RunPreviewTarget(BaseModel):
        asset_id: UUID
        decision: Literal["queue", "reuse", "blocked"]
        candidate_count: int | None
        generation_id: UUID | None
        reason: str | None

    class RunPreview(BaseModel):
        targets: list[RunPreviewTarget]
        plan_digest: str | None

    class RunAccepted(BaseModel):
        id: UUID

    class Generation(BaseModel):
        id: UUID
        asset_id: UUID | None
        processing_run_id: UUID | None
        fingerprint: str
        job_id: UUID | None = None
        job_status: str | None = None
        completed_at: datetime | None

    class ProcessingRun(BaseModel):
        id: UUID
        request_id: UUID
        pipeline_version: str
        resolved_config: dict[str, Any]
        created_at: datetime
        generations: list[Generation]

    class Target(BaseModel):
        asset_id: UUID
        acquisition_run_id: UUID
        source_checksum: str
        source_size_bytes: int

    class RunTargets(BaseModel):
        targets: list[Target]

    class RunActionResult(BaseModel):
        affected_jobs: int

    class CropRegion(BaseModel):
        x: int = Field(ge=0)
        y: int = Field(ge=0)
        width: int = Field(gt=0)
        height: int = Field(gt=0)

    class ModelEvidenceEmbedding(BaseModel):
        dimension: int = Field(ge=1)
        dtype: str
        normalized: bool | None
        l2_norm: float

    class ModelEvidence(BaseModel):
        id: UUID
        inference_run_id: UUID
        model_source_id: UUID | None = None
        status: Literal["complete"]
        inference_run_status: Literal["running", "complete", "failed", "cancelled"]
        model_ref: str
        model_fingerprint_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
        model_task: Literal["classification", "embedding", "clustering"]
        inference_parameters: dict[str, Any] = Field(default_factory=dict)
        input_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
        recipe_product_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
        decision: dict[str, Any]
        probabilities: list[dict[str, Any]]
        evidence: dict[str, Any] | None = None
        clustering_evidence: dict[str, Any] | None = None
        embedding: ModelEvidenceEmbedding | None = None
        created_at: datetime

    class Observation(BaseModel):
        id: UUID
        generation_id: UUID
        candidate_detection_id: UUID | None
        frame_id: UUID | None
        bbox_x: int | None
        bbox_y: int | None
        bbox_w: int | None
        bbox_h: int | None
        area: float | None
        refinement_method: str
        roi_index: int | None = None
        image_width: int | None = None
        image_height: int | None = None
        bbox_in_crop: CropRegion | None = None
        model_evidence: ModelEvidence | None = None
        origin_kind: Literal["processed_roi", "imported_roi"] = "processed_roi"
        has_mask: bool = False
        metadata: dict[str, Any] = Field(default_factory=dict)

    class ObservationPage(BaseModel):
        observations: list[Observation]
        next_after_id: UUID | None

    class ObservationQuery(ObservationScope):
        sort: Literal["recorded", "area", "image_area", "source", "method", "annotation", "ml_label", "ml_confidence", "prototype_similarity", "random"] = "recorded"
        direction: Literal["asc", "desc"] | None = None
        random_seed: int = Field(default=0, ge=0, le=2_147_483_647)
        cursor: str | None = Field(default=None, max_length=2048)
        limit: int = Field(default=50, ge=1, le=250)

    class CurrentAnnotationSummary(BaseModel):
        id: UUID
        label_id: UUID
        label_name: str
        status: str
        actor_username: str
        created_at: datetime

    class ReviewDecisionSummary(BaseModel):
        id: UUID
        status: Literal["verified", "rejected", "needs_review"]
        actor_username: str
        created_at: datetime

    class ObservationTagSummary(BaseModel):
        id: UUID
        name: str
        kind: Literal["taxonomy", "target_tag", "image_tag"]

    class ObservationQueryItem(Observation):
        asset_id: UUID | None
        asset_filename: str
        current_annotation: CurrentAnnotationSummary | None = None
        review_decision: ReviewDecisionSummary | None = None
        tags: list[ObservationTagSummary] = Field(default_factory=list)

    class ObservationQueryPage(BaseModel):
        observations: list[ObservationQueryItem]
        next_cursor: str | None
        methods: list[str]
        matching_count: int | None = Field(ge=0)
        count_status: Literal["exact", "at_least", "unknown"]
        results_status: Literal["complete", "partial", "timed_out"] = "complete"

    class GeometryRange(BaseModel):
        minimum: float | None = None
        maximum: float | None = None

    class GeometryBounds(BaseModel):
        bbox_area: GeometryRange
        aspect_ratio: GeometryRange
        contour_area: GeometryRange

    class ReviewTaxonomyFacet(BaseModel):
        label_id: UUID
        label_name: str
        verified_count: int = Field(ge=0)
        unverified_count: int = Field(ge=0)
        ml_count: int = Field(ge=0)

    class ReviewTaxonomyFacets(BaseModel):
        facets: list[ReviewTaxonomyFacet]
        matching_count: int = Field(ge=0)
        count_status: Literal["exact", "at_least"]

    class ReviewInferenceRun(BaseModel):
        """One sealed model-evidence run available to the current Review scope."""

        id: UUID
        model_ref: str
        model_fingerprint_sha256: str | None = None
        model_task: str
        status: str
        created_at: datetime
        observation_count: int = Field(ge=0)

    class ReviewInferenceRunList(BaseModel):
        inference_runs: list[ReviewInferenceRun]

    class ReviewModelSource(BaseModel):
        """One immutable registered model represented in the Review scope."""

        id: UUID
        external_artifact_id: str
        model_fingerprint_sha256: str | None = None
        model_task: str
        contract_version: str | None = None
        model_ref: str
        model_refs: list[str]
        latest_evidence_at: datetime
        observation_count: int | None = Field(default=None, ge=0)
        run_count: int = Field(ge=1)
        count_status: Literal["exact", "unknown"]

    class ReviewModelSourceList(BaseModel):
        model_sources: list[ReviewModelSource]

    class ProfilePreference(BaseModel):
        asset_id: UUID
        revision: int
        generation_id: UUID | None
        promoted_at: datetime | None = None

    class PromoteGeneration(BaseModel):
        model_config = ConfigDict(extra="forbid")

        generation_id: UUID
        expected_revision: int = Field(ge=0)

    class ResolvedIdentity(BaseModel):
        id: UUID
        kind: Literal["asset", "processing_run", "generation", "observation"]
        path: str

    def _project_id(request: Request) -> UUID:
        return UUID(require_project_read(request).project_id)

    def _missing() -> HTTPException:
        return HTTPException(status_code=404, detail="Resource unavailable in this project.")

    def _observation_view(row: dict[str, Any], *, detail: bool = False) -> dict[str, Any]:
        """Separate known raster extents from optional recorded object geometry."""
        metadata = dict(row.get("metadata") or {})
        if not detail or not row.get("import_generation_id"):
            metadata = {key: metadata[key] for key in ("source_filename", "external_item_id", "source_import_id", "availability", "mask_derivation")
                        if row.get("import_generation_id") and key in metadata and metadata[key] is not None}
        enriched = {**row, "metadata": metadata,
            "origin_kind": "imported_roi" if row.get("import_generation_id") else "processed_roi",
            "has_mask": bool(row.get("mask_payload_ref"))}
        shape = row.get("roi_shape")
        if not isinstance(shape, list) or len(shape) not in {2, 3} or any(type(side) is not int or side < 1 for side in shape):
            return enriched
        height, width = shape[:2]
        bounds = None
        if row.get("crop_bbox_w") == width and row.get("crop_bbox_h") == height:
            values = [row.get(key) for key in ("bbox_x", "bbox_y", "bbox_w", "bbox_h", "crop_bbox_x", "crop_bbox_y")]
            if all(isinstance(value, int) for value in values):
                bx, by, w, h, cx, cy = values
                x, y = bx - cx, by - cy
                if 0 <= x < x + w <= width and 0 <= y < y + h <= height:
                    bounds = {"x": x, "y": y, "width": w, "height": h}
        return {**enriched, "image_width": width, "image_height": height, "bbox_in_crop": bounds}

    def _query_fingerprint(project: UUID, body: ObservationQuery) -> str:
        scope = body.model_dump(mode="json", exclude={"cursor", "limit"})
        if scope.get("population") == "production":
            scope.pop("population")  # Retain fingerprints for pre-population Production cursors.
        scope["project_id"] = str(project)
        return hashlib.sha256(json.dumps(scope, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def _decode_query_cursor(cursor: str, *, fingerprint: str, sort: str, direction: str | None, random_seed: int) -> tuple[Any, UUID] | None:
        try:
            decoded = base64.urlsafe_b64decode(cursor.encode() + b"=" * (-len(cursor) % 4))
            payload = json.loads(decoded)
            if (not isinstance(payload, dict) or payload.get("fingerprint") != fingerprint
                    or payload.get("sort") != sort or payload.get("direction") != direction
                    or payload.get("random_seed") != random_seed):
                raise ValueError
            output_id = UUID(payload["id"])
            key = payload.get("key")
            if sort == "recorded" and key is not None:
                key = datetime.fromisoformat(key)
                if key.utcoffset() is None:
                    raise ValueError
            elif sort == "random":
                if not (isinstance(key, list) and len(key) == 2 and key[0] in {0, 1} and type(key[1]) is int):
                    raise ValueError
                key = (key[0], key[1])
            elif key is not None and (type(key) not in (int, float, str) or (isinstance(key, float) and not math.isfinite(key))):
                raise ValueError
            return key, output_id
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise HTTPException(status_code=422, detail="Invalid observation query cursor.") from exc

    def _encode_query_cursor(
        row: dict[str, Any], *, fingerprint: str, sort: str, direction: str | None, random_seed: int,
    ) -> str:
        annotation = row.get("current_annotation") or {}
        if sort == "recorded": key: Any = row["created_at"].isoformat()
        elif sort == "area": key = row["area"]
        elif sort == "image_area": key = row.get("image_sort_area")
        elif sort == "source": key = row["asset_filename"]
        elif sort == "method": key = row["refinement_method"]
        elif sort == "annotation": key = annotation.get("label_name")
        elif sort == "ml_label": key = row.get("model_sort_label")
        elif sort == "ml_confidence": key = row.get("model_sort_confidence")
        elif sort == "prototype_similarity": key = row.get("model_sort_prototype_similarity")
        else:
            pivot = (random_seed * 1_103_515_245 + 12_345) % 2_147_483_647
            shuffle = row["review_shuffle_key"]
            phase_zero = shuffle < pivot if direction == "desc" else shuffle >= pivot
            key = [0 if phase_zero else 1, shuffle]
        payload: dict[str, Any] = {
            "fingerprint": fingerprint, "sort": sort, "direction": direction,
            "random_seed": random_seed, "id": str(row["id"]), "key": key,
        }
        return base64.urlsafe_b64encode(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).decode().rstrip("=")

    @router.get("/capabilities", response_model=Capabilities)
    def capabilities() -> Capabilities:
        return Capabilities(pipelines=[VERSIONED_REFINEMENT_PIPELINE_VERSION])

    @router.get("/projects/current", response_model=Project)
    def current_project(request: Request) -> dict:
        auth = require_project_read(request)
        project = get_repository(request).get_project(auth.project_id)
        if project is None:
            raise _missing()
        return {**project, "role": auth.role or "viewer"}

    @router.get("/assets", response_model=AssetPage)
    def list_assets(
        request: Request, after_id: UUID | None = None, limit: int = Query(50, ge=1, le=250),
        preferred_only: bool = False, search: str | None = Query(default=None, max_length=256),
        kind: Literal["video", "image", "image_sequence", "interchange", "telemetry"] | None = None,
        archived: bool = False,
        sort: Literal["id", "filename", "kind", "size", "frames", "created_at"] = "id",
        direction: Literal["asc", "desc"] = "asc",
    ) -> dict:
        project = _project_id(request)
        try:
            rows, matching_count, kind_facets = RefinementProfileRepository(get_repository(request)).query_assets(
                project_id=project, after_id=after_id, limit=limit + 1, preferred_only=preferred_only,
                search=search, kind=kind, archived=archived, sort=sort, direction=direction,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        from ...services.asset_media import asset_media_summary
        for row in rows:
            row["media"] = asset_media_summary(row.pop("media_metadata", {}) or {}, row.pop("checksum", ""), row["kind"])
        return {
            "assets": rows[:limit],
            "next_after_id": rows[limit - 1]["id"] if len(rows) > limit else None,
            "matching_count": matching_count,
            "facets": {"kinds": kind_facets},
        }

    @router.post("/processing-runs/preview", response_model=RunPreview)
    def preview_run(request: Request, body: RunPreviewRequest) -> dict[str, Any]:
        auth = require_project_write(request)
        try:
            return RefinementRunService(get_repository(request)).preview(
                project_id=auth.project_id, asset_ids=body.asset_ids, policy=body.policy,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/processing-runs", response_model=RunAccepted, status_code=202)
    def submit_run(request: Request, body: SubmitRun) -> RunAccepted:
        auth = require_project_write(request)
        try:
            run_id = RefinementRunService(get_repository(request)).submit(
                project_id=auth.project_id, request_id=body.request_id, asset_ids=body.asset_ids,
                policy=body.policy, expected_plan_digest=body.expected_plan_digest,
                submitted_by_user_id=auth.user_id, submitted_by_username=auth.username,
            )
        except RefinementPlanChanged as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ProcessingRunConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return RunAccepted(id=run_id)

    @router.get("/processing-runs/{run_id}", response_model=ProcessingRun)
    def get_run(request: Request, run_id: UUID) -> dict:
        project = _project_id(request)
        repository = get_repository(request)
        run = ProcessingRunRepository(repository).get(run_id, project_id=project)
        if run is None:
            raise _missing()
        return {**run, "generations": RefinementGenerationRepository(repository).list_for_run(run_id, project_id=project)}

    @router.get("/processing-runs/{run_id}/targets", response_model=RunTargets)
    def run_targets(request: Request, run_id: UUID) -> dict:
        project = _project_id(request)
        runs = ProcessingRunRepository(get_repository(request))
        if runs.get(run_id, project_id=project) is None:
            raise _missing()
        return {"targets": runs.list_targets(run_id, project_id=project)}

    @router.post("/processing-runs/{run_id}/actions/{action}", response_model=RunActionResult)
    def control_run(
        request: Request, run_id: UUID, action: Literal["pause", "resume", "cancel", "retry"],
    ) -> RunActionResult:
        auth = require_project_write(request)
        repository = get_repository(request)
        if ProcessingRunRepository(repository).get(run_id, project_id=auth.project_id) is None:
            raise _missing()
        generations = RefinementGenerationRepository(repository).list_for_run(run_id, project_id=auth.project_id)
        job_ids = [str(row["job_id"]) for row in generations if row["processing_run_id"] == run_id and row["job_id"]]
        if not job_ids:
            return RunActionResult(affected_jobs=0)
        scope = {"project_id": auth.project_id, "reason": "versioned_processing_run"}
        if action == "pause":
            result = repository.pause_jobs(job_ids=job_ids, **scope)
            affected = result["paused_count"] + result["pause_requested_count"]
        elif action == "resume":
            affected = repository.resume_jobs(job_ids=job_ids, **scope)["resumed_count"]
        elif action == "cancel":
            affected = repository.cancel_jobs(job_ids=job_ids, **scope)["cancelled_count"]
        else:
            affected = sum(repository.retry_job(job_id, **scope) is not None for job_id in job_ids)
        return RunActionResult(affected_jobs=affected)

    @router.get("/generations/{generation_id}", response_model=Generation)
    def get_generation(request: Request, generation_id: UUID) -> dict:
        generation = RefinementGenerationRepository(get_repository(request)).get(
            generation_id, project_id=_project_id(request),
        )
        if generation is None:
            raise _missing()
        return generation

    @router.get("/generations/{generation_id}/observations", response_model=ObservationPage)
    def observations(
        request: Request, generation_id: UUID, after_id: UUID | None = None,
        limit: int = Query(50, ge=1, le=100),
    ) -> dict:
        project = _project_id(request)
        generations = RefinementGenerationRepository(get_repository(request))
        if generations.get(generation_id, project_id=project) is None:
            raise _missing()
        rows = generations.list_outputs(generation_id, project_id=project, after_id=after_id, limit=limit + 1)
        return {
            "observations": [_observation_view(row) for row in rows[:limit]],
            "next_after_id": rows[limit - 1]["id"] if len(rows) > limit else None,
        }

    @router.post("/query/observations", response_model=ObservationQueryPage)
    def query_observations(request: Request, body: ObservationQuery) -> dict[str, Any]:
        """Browse live Production, one exact generation, or results mapped to a run."""
        project, repository = validate_observation_scope(request, body)
        generations = RefinementGenerationRepository(repository)
        fingerprint = _query_fingerprint(project, body)
        after = None
        if body.cursor is not None:
            after = _decode_query_cursor(
                body.cursor, fingerprint=fingerprint, sort=body.sort,
                direction=body.direction, random_seed=body.random_seed,
            )
        scope = dict(
            project_id=project, generation_id=body.generation_id, asset_id=body.asset_id,
            run_id=body.run_id, inference_run_id=body.inference_run_id,
            search=body.search, method=body.method, label_id=body.label_id,
            annotation_state=body.annotation_state, population=body.population,
            evidence_source_run_id=body.evidence_source_run_id,
            model_source_id=body.model_source_id,
            plot_filters=[item.model_dump() for item in body.plot_filters],
            review_state=body.review_state, tag_ids_any=body.tag_ids_any,
            tag_ids_all=body.tag_ids_all, tag_ids_none=body.tag_ids_none,
            evidence_state=body.evidence_state, confidence_min=body.confidence_min,
            confidence_max=body.confidence_max, prototype_similarity_min=body.prototype_similarity_min,
            prototype_similarity_max=body.prototype_similarity_max,
            evidence_disagreement=body.evidence_disagreement, analysis_product_id=body.analysis_product_id,
            analysis_cluster_labels=body.analysis_cluster_labels, collection_id=body.collection_id,
        )
        ordering = dict(sort=body.sort, direction=body.direction, after=after,
                        random_seed=body.random_seed, limit=body.limit + 1)
        candidate_rows = []
        candidate_checked = False
        complete_area_prefix = False
        if body.sort == "area":
            try:
                candidate_rows = generations.query_outputs(
                    **scope, **ordering, statement_timeout_ms=900, area_window=True,
                )
                candidate_checked = True
            except QueryCanceled:
                pass
            # The candidate scan uses the area index's UUID tie order. A page
            # strictly inside the window edge contains every tie it could show
            # under the public sort order, so the normal cursor is safe.
            if len(candidate_rows) > body.limit:
                edge = candidate_rows[0]["area_window_edge"]
                last = candidate_rows[-1]["area"]
                complete_area_prefix = edge is not None and last is not None and (
                    last < edge if body.direction == "asc" else last > edge
                )

        results_status = "complete"
        if complete_area_prefix:
            rows = candidate_rows
        else:
            try:
                rows = generations.query_outputs(**scope, **ordering, statement_timeout_ms=2000)
            except QueryCanceled:
                rows = candidate_rows
                results_status = "partial" if candidate_checked else "timed_out"
                # A broad recorded page with ML evidence can have millions of
                # retained ROIs.  If its exact membership scan reaches the UI
                # deadline, seed a *bounded* candidate set from the durable
                # evidence ledger, then reapply the complete Review scope.
                # This is intentionally partial: it has no cursor or count,
                # but it is preferable to claiming that committed evidence is
                # absent.  Other sorts keep their existing exact/timeout
                # behavior because this fallback cannot preserve their global
                # ordering contract.
                if (
                    not candidate_checked and body.cursor is None
                    and body.sort == "recorded" and body.evidence_state == "with"
                    and body.confidence_min is None and body.confidence_max is None
                    and body.prototype_similarity_min is None and body.prototype_similarity_max is None
                    and not body.evidence_disagreement
                ):
                    try:
                        candidate_ids = generations.evidence_candidate_observation_ids(
                            project_id=project,
                            inference_run_id=body.evidence_source_run_id or body.inference_run_id,
                            model_source_id=body.model_source_id,
                            limit=min(10_000, max(1_024, body.limit * 16)),
                            statement_timeout_ms=500,
                        )
                        if candidate_ids:
                            candidates = generations.query_outputs(
                                **{**scope, "evidence_state": "any"}, **ordering,
                                candidate_observation_ids=candidate_ids,
                                statement_timeout_ms=2000,
                            )
                            rows = [row for row in candidates if row.get("model_evidence") is not None]
                            if rows:
                                results_status = "partial"
                    except QueryCanceled:
                        pass

        methods = []
        count, count_status = None, "unknown"
        if results_status == "complete" and body.cursor is None:
            try:
                count, count_status = generations.query_output_count_bounded(**scope, statement_timeout_ms=600)
            except QueryCanceled:
                pass
            try:
                methods = generations.list_output_methods(
                    **{key: value for key, value in scope.items() if key != "method"},
                    statement_timeout_ms=600,
                )
            except QueryCanceled:
                pass

        page = rows[:body.limit]
        return {
            "observations": [_observation_view(row) for row in page],
            "next_cursor": _encode_query_cursor(
                page[-1], fingerprint=fingerprint, sort=body.sort, direction=body.direction,
                random_seed=body.random_seed,
            ) if results_status == "complete" and len(rows) > body.limit else None,
            "methods": methods,
            "matching_count": count,
            "count_status": count_status,
            "results_status": results_status,
        }

    @router.post("/review/taxonomy-facets", response_model=ReviewTaxonomyFacets)
    def review_taxonomy_facets(request: Request, body: ObservationScope) -> dict[str, Any]:
        """Bounded label facets for the complete Review cohort.

        ``label_id`` is deliberately excluded while calculating facets so the
        taxonomy remains useful for replacing an active label filter.
        """
        project, repository = validate_observation_scope(request, body)
        facets, matching_count, count_status = RefinementGenerationRepository(repository).taxonomy_facets_bounded(
            project_id=project, generation_id=body.generation_id, run_id=body.run_id,
            inference_run_id=body.inference_run_id, asset_id=body.asset_id, search=body.search,
            method=body.method, annotation_state=body.annotation_state, population=body.population,
            plot_filters=[item.model_dump() for item in body.plot_filters], review_state=body.review_state,
            tag_ids_any=body.tag_ids_any, tag_ids_all=body.tag_ids_all, tag_ids_none=body.tag_ids_none,
            evidence_state=body.evidence_state, confidence_min=body.confidence_min,
            confidence_max=body.confidence_max, prototype_similarity_min=body.prototype_similarity_min,
            prototype_similarity_max=body.prototype_similarity_max,
            evidence_disagreement=body.evidence_disagreement,
            evidence_source_run_id=body.evidence_source_run_id,
            model_source_id=body.model_source_id,
            analysis_product_id=body.analysis_product_id, analysis_cluster_labels=body.analysis_cluster_labels, collection_id=body.collection_id,
        )
        return {"facets": facets, "matching_count": matching_count, "count_status": count_status}

    @router.post("/observations/geometry-bounds", response_model=GeometryBounds)
    def observation_geometry_bounds(request: Request, body: ObservationScope) -> dict[str, Any]:
        """Exact raw geometry domains for the current Review scope."""
        project, repository = validate_observation_scope(request, body)
        return RefinementGenerationRepository(repository).geometry_bounds(
            project_id=project, generation_id=body.generation_id, run_id=body.run_id,
            inference_run_id=body.inference_run_id, asset_id=body.asset_id,
            search=body.search, method=body.method, label_id=body.label_id,
            annotation_state=body.annotation_state, population=body.population,
            plot_filters=[item.model_dump() for item in body.plot_filters],
            review_state=body.review_state, tag_ids_any=body.tag_ids_any,
            tag_ids_all=body.tag_ids_all, tag_ids_none=body.tag_ids_none,
            evidence_state=body.evidence_state, confidence_min=body.confidence_min,
            confidence_max=body.confidence_max,
            prototype_similarity_min=body.prototype_similarity_min,
            prototype_similarity_max=body.prototype_similarity_max,
            evidence_disagreement=body.evidence_disagreement,
            evidence_source_run_id=body.evidence_source_run_id,
            model_source_id=body.model_source_id,
            analysis_product_id=body.analysis_product_id,
            analysis_cluster_labels=body.analysis_cluster_labels,
            collection_id=body.collection_id,
        )

    @router.get("/review/inference-runs", response_model=ReviewInferenceRunList)
    def review_inference_runs(
        request: Request,
        generation_id: UUID | None = None,
        run_id: UUID | None = None,
        asset_id: UUID | None = None,
        search: str | None = Query(default=None, max_length=256),
        method: str | None = Query(default=None, max_length=256),
        label_id: UUID | None = None,
        annotation_state: Literal["any", "annotated", "unannotated"] = "any",
        population: Literal["production", "retained"] = "production",
    ) -> dict[str, Any]:
        """List model runs with evidence in a Review scope.

        This intentionally does not select an evidence run: selection stays a
        separate read context from human annotation state.
        """
        scope = ObservationScope(
            generation_id=generation_id, run_id=run_id, asset_id=asset_id,
            search=search, method=method, label_id=label_id,
            annotation_state=annotation_state, population=population,
        )
        project, repository = validate_observation_scope(request, scope)
        return {"inference_runs": RefinementGenerationRepository(repository).list_model_inference_runs(
            project_id=project, generation_id=scope.generation_id, run_id=scope.run_id,
            asset_id=scope.asset_id, search=scope.search, method=scope.method,
            label_id=scope.label_id, annotation_state=scope.annotation_state,
            population=scope.population,
        )}

    @router.get("/review/model-sources", response_model=ReviewModelSourceList)
    def review_model_sources(
        request: Request,
        generation_id: UUID | None = None,
        run_id: UUID | None = None,
        asset_id: UUID | None = None,
        search: str | None = Query(default=None, max_length=256),
        method: str | None = Query(default=None, max_length=256),
        label_id: UUID | None = None,
        annotation_state: Literal["any", "annotated", "unannotated"] = "any",
        population: Literal["production", "retained"] = "production",
        include_coverage: bool = False,
    ) -> dict[str, Any]:
        """List project model identities; optionally audit exact scoped coverage."""
        scope = ObservationScope(
            generation_id=generation_id, run_id=run_id, asset_id=asset_id,
            search=search, method=method, label_id=label_id,
            annotation_state=annotation_state, population=population,
        )
        project, repository = validate_observation_scope(request, scope)
        return {"model_sources": RefinementGenerationRepository(repository).list_model_sources(
            project_id=project, generation_id=scope.generation_id, run_id=scope.run_id,
            asset_id=scope.asset_id, search=scope.search, method=scope.method,
            label_id=scope.label_id, annotation_state=scope.annotation_state,
            population=scope.population, include_coverage=include_coverage,
        )}

    @router.get("/observations/{observation_id}", response_model=Observation)
    def get_observation(request: Request, observation_id: UUID) -> dict:
        observation = RefinementGenerationRepository(get_repository(request)).get_output(
            observation_id, project_id=_project_id(request),
        )
        if observation is None:
            raise _missing()
        return _observation_view(observation)

    @router.get("/observations/{observation_id}/context", response_model=ObservationQueryItem)
    def get_observation_context(
        request: Request, observation_id: UUID, inference_run_id: UUID | None = None,
        model_source_id: UUID | None = None,
    ) -> dict:
        scope = ObservationScope(inference_run_id=inference_run_id, model_source_id=model_source_id)
        project, repository = validate_observation_scope(request, scope)
        observation = RefinementGenerationRepository(repository).get_output(
            observation_id, project_id=project, include_context=True,
            inference_run_id=scope.inference_run_id, model_source_id=scope.model_source_id,
        )
        if observation is None:
            raise _missing()
        return _observation_view(observation, detail=True)

    @router.get("/profiles/production/assets/{asset_id}", response_model=ProfilePreference)
    def get_preference(request: Request, asset_id: UUID) -> dict:
        project = _project_id(request)
        repository = get_repository(request)
        if repository.get_asset(str(asset_id), project_id=str(project)) is None:
            raise _missing()
        preference = RefinementProfileRepository(repository).preferred(project_id=project, asset_id=asset_id)
        return preference or {"asset_id": asset_id, "revision": 0, "generation_id": None}

    @router.put("/profiles/production/assets/{asset_id}", response_model=ProfilePreference)
    def promote(request: Request, asset_id: UUID, body: PromoteGeneration) -> dict:
        auth = require_project_manager(request)
        profiles = RefinementProfileRepository(get_repository(request))
        try:
            return profiles.promote(
                project_id=UUID(auth.project_id), asset_id=asset_id, generation_id=body.generation_id,
                expected_revision=body.expected_revision, promoted_by=auth.user_id,
            )
        except KeyError as exc:
            raise _missing() from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.get("/resolve/{record_id}", response_model=ResolvedIdentity)
    def resolve(request: Request, record_id: UUID) -> ResolvedIdentity:
        project = _project_id(request)
        repository = get_repository(request)
        generations = RefinementGenerationRepository(repository)
        if generations.get_output(record_id, project_id=project) is not None:
            return ResolvedIdentity(id=record_id, kind="observation", path=f"/v2/observations/{record_id}")
        if generations.get(record_id, project_id=project) is not None:
            return ResolvedIdentity(id=record_id, kind="generation", path=f"/v2/generations/{record_id}")
        if ProcessingRunRepository(repository).get(record_id, project_id=project) is not None:
            return ResolvedIdentity(id=record_id, kind="processing_run", path=f"/v2/processing-runs/{record_id}")
        if repository.get_asset(str(record_id), project_id=str(project)) is not None:
            return ResolvedIdentity(id=record_id, kind="asset", path=f"/assets/{record_id}")
        raise _missing()
