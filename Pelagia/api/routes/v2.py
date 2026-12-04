"""Project-scoped API for the first versioned processing pipeline."""

from __future__ import annotations

import base64
import hashlib
import json
import math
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
    from . import v2_administration, v2_annotations, v2_asset_registrations, v2_explorer, v2_explorer_experiments, v2_imports, v2_observation_images, v2_payload_verification, v2_processing_preparations, v2_processing_presets, v2_processing_populations, v2_refinement_products, v2_recipe_products, v2_review_analysis, v2_selection_products, v2_selections
    from ._common import get_repository
    from ._v2_observation_scope import ObservationScope, validate_observation_scope

    router = APIRouter(prefix="/v2", tags=["v2"])
    router.include_router(v2_administration.router)
    router.include_router(v2_asset_registrations.router)
    router.include_router(v2_explorer.router)
    router.include_router(v2_explorer_experiments.router)
    router.include_router(v2_observation_images.router)
    router.include_router(v2_imports.router)
    router.include_router(v2_processing_preparations.router)
    router.include_router(v2_processing_presets.router)
    router.include_router(v2_processing_populations.router)
    router.include_router(v2_annotations.router)
    router.include_router(v2_refinement_products.router)
    router.include_router(v2_recipe_products.router)
    router.include_router(v2_payload_verification.router)
    router.include_router(v2_review_analysis.router)
    router.include_router(v2_selections.router)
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
        asset_id: UUID
        processing_run_id: UUID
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

    class Observation(BaseModel):
        id: UUID
        generation_id: UUID
        candidate_detection_id: UUID
        frame_id: UUID
        bbox_x: int
        bbox_y: int
        bbox_w: int
        bbox_h: int
        area: float | None
        refinement_method: str
        roi_index: int | None = None
        image_width: int | None = None
        image_height: int | None = None
        bbox_in_crop: CropRegion | None = None

    class ObservationPage(BaseModel):
        observations: list[Observation]
        next_after_id: UUID | None

    class ObservationQuery(ObservationScope):
        sort: Literal["recorded", "area"] = "recorded"
        cursor: str | None = Field(default=None, max_length=2048)
        limit: int = Field(default=50, ge=1, le=250)

    class CurrentAnnotationSummary(BaseModel):
        id: UUID
        label_id: UUID
        label_name: str
        status: str
        actor_username: str
        created_at: datetime

    class ObservationQueryItem(Observation):
        asset_id: UUID
        asset_filename: str
        current_annotation: CurrentAnnotationSummary | None = None

    class ObservationQueryPage(BaseModel):
        observations: list[ObservationQueryItem]
        next_cursor: str | None
        methods: list[str]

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

    def _observation_view(row: dict[str, Any]) -> dict[str, Any]:
        shape = row.get("roi_shape")
        if not isinstance(shape, list) or len(shape) != 2 or any(type(side) is not int or side < 1 for side in shape):
            return row
        height, width = shape
        bounds = None
        if row.get("crop_bbox_w") == width and row.get("crop_bbox_h") == height:
            crop_x, crop_y = row.get("crop_bbox_x"), row.get("crop_bbox_y")
            if isinstance(crop_x, int) and isinstance(crop_y, int):
                x, y = row["bbox_x"] - crop_x, row["bbox_y"] - crop_y
                w, h = row["bbox_w"], row["bbox_h"]
                if 0 <= x < x + w <= width and 0 <= y < y + h <= height:
                    bounds = {"x": x, "y": y, "width": w, "height": h}
        return {**row, "image_width": width, "image_height": height, "bbox_in_crop": bounds}

    def _query_fingerprint(project: UUID, body: ObservationQuery) -> str:
        scope = body.model_dump(mode="json", exclude={"cursor", "limit"})
        scope["project_id"] = str(project)
        return hashlib.sha256(json.dumps(scope, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def _decode_query_cursor(cursor: str, *, fingerprint: str, sort: str) -> tuple[tuple[Any, UUID] | None, tuple[float | None, UUID] | None]:
        try:
            decoded = base64.urlsafe_b64decode(cursor.encode() + b"=" * (-len(cursor) % 4))
            payload = json.loads(decoded)
            if not isinstance(payload, dict) or payload.get("fingerprint") != fingerprint or payload.get("sort") != sort:
                raise ValueError
            output_id = UUID(payload["id"])
            if sort == "recorded":
                recorded = datetime.fromisoformat(payload["recorded"])
                if recorded.utcoffset() is None:
                    raise ValueError
                return (recorded, output_id), None
            area = payload.get("area")
            if area is not None and (type(area) not in (int, float) or not math.isfinite(area)):
                raise ValueError
            return None, (None if area is None else float(area), output_id)
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise HTTPException(status_code=422, detail="Invalid observation query cursor.") from exc

    def _encode_query_cursor(row: dict[str, Any], *, fingerprint: str, sort: str) -> str:
        payload: dict[str, Any] = {"fingerprint": fingerprint, "sort": sort, "id": str(row["id"])}
        if sort == "recorded":
            payload["recorded"] = row["created_at"].isoformat()
        else:
            payload["area"] = row["area"]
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
    ) -> dict:
        project = _project_id(request)
        rows, matching_count, kind_facets = RefinementProfileRepository(get_repository(request)).query_assets(
            project_id=project, after_id=after_id, limit=limit + 1, preferred_only=preferred_only,
            search=search, kind=kind, archived=archived,
        )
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
        after_recorded = after_area = None
        if body.cursor is not None:
            after_recorded, after_area = _decode_query_cursor(
                body.cursor, fingerprint=fingerprint, sort=body.sort,
            )
        rows = generations.query_outputs(
            project_id=project, generation_id=body.generation_id, asset_id=body.asset_id,
            run_id=body.run_id,
            search=body.search, method=body.method, sort=body.sort,
            label_id=body.label_id, annotation_state=body.annotation_state,
            after_recorded=after_recorded, after_area=after_area, limit=body.limit + 1,
        )
        page = rows[:body.limit]
        return {
            "observations": [_observation_view(row) for row in page],
            "next_cursor": _encode_query_cursor(page[-1], fingerprint=fingerprint, sort=body.sort)
            if len(rows) > body.limit else None,
            "methods": generations.list_output_methods(
                project_id=project, generation_id=body.generation_id, run_id=body.run_id,
                asset_id=body.asset_id, search=body.search, label_id=body.label_id,
                annotation_state=body.annotation_state,
            ) if body.cursor is None else [],
        }

    @router.get("/observations/{observation_id}", response_model=Observation)
    def get_observation(request: Request, observation_id: UUID) -> dict:
        observation = RefinementGenerationRepository(get_repository(request)).get_output(
            observation_id, project_id=_project_id(request),
        )
        if observation is None:
            raise _missing()
        return _observation_view(observation)

    @router.get("/observations/{observation_id}/context", response_model=ObservationQueryItem)
    def get_observation_context(request: Request, observation_id: UUID) -> dict:
        project = _project_id(request)
        repository = get_repository(request)
        observation = RefinementGenerationRepository(repository).get_output(observation_id, project_id=project, include_context=True)
        if observation is None:
            raise _missing()
        return _observation_view(observation)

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
