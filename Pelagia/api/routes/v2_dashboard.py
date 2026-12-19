"""Project-scoped end-user activity and scientific progress dashboard."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from ...domain import JobStatus, PipelineStage
from ...services.dashboard import DashboardService
from ...services.storage_health import storage_health
from ...storage.dashboard import DashboardAssetConflict, DashboardJobConflict
from ...storage.postgres import ProjectAssetsFinalized
from ..auth import require_project_read, require_project_write
from ._common import as_response, get_context, get_repository


router = APIRouter(prefix="/dashboard", tags=["v2-dashboard"])


class ArchiveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=2_000)


class DashboardPage(BaseModel):
    items: list[dict[str, Any]]
    next_cursor: str | None


class DashboardProgressPage(DashboardPage):
    group_by: Literal["asset", "collection"]
    stage_catalog: list[str]
    comparison_target: dict[str, Any] | None = None
    target_assessment_scope: Literal["loaded_assets", "asset_pages_only"] | None = None
    column_catalog: list[dict[str, Any]] = Field(default_factory=list)
    column_catalog_truncated: bool = False
    asset_metadata_editable: bool = False
    asset_metadata_blocking_reason: str | None = None
    asset_lifecycle_state: str | None = None


class DashboardQueueTotal(BaseModel):
    """Stable queue counts with additive room for progress/status facets."""

    model_config = ConfigDict(extra="allow")

    job_count: int
    queued: int
    leased: int
    working: int
    paused: int
    failed: int
    dead_lettered: int
    recorded_failures: int
    retrying: int
    retry_backoff: int
    oracle_dependency_waiting: int = 0
    unarchived_failures: int


class DashboardQueueHealth(BaseModel):
    model_config = ConfigDict(extra="allow")

    retrying_jobs: int
    retry_backoff_jobs: int
    oracle_dependency_waiting: int = 0
    terminal_failures: int


class DashboardQueueAttentionJob(BaseModel):
    """Bounded project-scoped job projection requiring operator attention."""

    model_config = ConfigDict(extra="allow")

    id: UUID
    status: str
    attempt_count: int
    max_attempts: int
    error_message: str | None = None
    failure_category: str | None = None
    control_reason: str | None = None
    available_at: datetime | None = None


class DashboardQueueOverview(BaseModel):
    model_config = ConfigDict(extra="allow")

    total: DashboardQueueTotal
    by_stage: list[dict[str, Any]]
    health: DashboardQueueHealth
    retrying_jobs: list[DashboardQueueAttentionJob]
    dependency_waiting_jobs: list[DashboardQueueAttentionJob] = Field(default_factory=list)
    recent_failures: list[DashboardQueueAttentionJob]


class DashboardMaterializedBacklog(BaseModel):
    queued: int
    leased: int
    working: int
    paused: int
    active: int


class DashboardBacklog(BaseModel):
    """Durable, unit-preserving work waiting outside the visible job page."""

    materialized_jobs: DashboardMaterializedBacklog
    assets_awaiting_planning: int
    planned_assets: int
    blocked_assets: int
    planning_submissions: int
    deferred_successor_dispatches: int
    active_submission_units: int


class DashboardThroughputRate(BaseModel):
    unit: Literal["frames", "rois"]
    units_per_second: float | None
    method: str | None = None
    window_seconds: int | None = None
    committed_units: int | None = None


class DashboardThroughput(BaseModel):
    processing: DashboardThroughputRate
    ml: DashboardThroughputRate


class DashboardOverview(BaseModel):
    model_config = ConfigDict(extra="allow")

    as_of: datetime
    health: dict[str, Any]
    workers: dict[str, Any]
    backlog: DashboardBacklog
    throughput: DashboardThroughput
    queue: DashboardQueueOverview


class DashboardStorageDisk(BaseModel):
    used_bytes: int | None = None
    segment_bytes: int | None = None
    index_bytes: int | None = None
    live_payload_bytes: int | None = None


class DashboardStorageCache(BaseModel):
    entries: int | None = None
    bytes: int | None = None
    retained_bytes: int | None = None
    payload_budget_bytes: int | None = None
    metadata_bytes: int | None = None
    metadata_budget_bytes: int | None = None
    hits: int | None = None
    misses: int | None = None
    evictions: int | None = None


class DashboardStorageInstance(BaseModel):
    roles: list[Literal["cold", "hot"]]
    status: Literal[
        "available", "degraded", "unavailable", "unknown", "starting",
        "restricted", "not_configured", "unsupported",
    ]
    stats_stale: bool = False
    disk: DashboardStorageDisk | None = None
    cache: DashboardStorageCache | None = None


class DashboardStorageHealth(BaseModel):
    metrics_visible: bool
    total_disk_used_bytes: int | None = None
    instances: list[DashboardStorageInstance]


class ProcessingAssessmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    asset_ids: list[UUID] = Field(min_length=1, max_length=250)
    preset_revision_id: UUID | None = None


class ProcessingSummary(BaseModel):
    asset_count: int = Field(ge=0)
    ready_count: int = Field(ge=0)
    stages: dict[str, int]


class ProcessingSummaryCollection(ProcessingSummary):
    name: str


class ProcessingSummaryComparison(BaseModel):
    source: Literal["explicit_revision", "project_production_target", "recorded_production"]
    target_key: str | None = None
    preset_revision_id: str | None = None
    target_revision: int | None = None
    preset_name: str | None = None
    preset_revision_number: int | None = None


class ProcessingSummaryPage(BaseModel):
    project: ProcessingSummary
    collections: list[ProcessingSummaryCollection]
    next_cursor: str | None = None
    comparison: ProcessingSummaryComparison


class DashboardProjectTotals(BaseModel):
    source_frame_count: int = Field(ge=0)
    production_roi_count: int = Field(ge=0)


class CollectionMetadataChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation: Literal["set", "add", "remove"]
    values: list[str] = Field(min_length=1, max_length=100)


class DescriptiveMetadataChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    set: dict[str, str | int | float | bool] = Field(default_factory=dict, max_length=50)
    remove: list[str] = Field(default_factory=list, max_length=50)


class AssetMetadataUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    asset_ids: list[UUID] = Field(min_length=1, max_length=250)
    collections: CollectionMetadataChange | None = None
    metadata: DescriptiveMetadataChange | None = None


@router.post("/processing-status")
def processing_status(request: Request, body: ProcessingAssessmentRequest) -> dict[str, Any]:
    from ...services.processing_readiness import ProcessingReadinessService

    auth = require_project_read(request)
    try:
        return as_response(ProcessingReadinessService(get_repository(request)).assess(
            project_id=auth.project_id, asset_ids=[str(value) for value in body.asset_ids],
            preset_revision_id=str(body.preset_revision_id) if body.preset_revision_id else None,
        ))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Asset unavailable in this project.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/processing-summary", response_model=ProcessingSummaryPage)
def processing_summary(
    request: Request,
    preset_revision_id: UUID | None = None,
    cursor: str | None = Query(default=None, max_length=2_048),
    limit: int = Query(default=100, ge=1, le=250),
) -> dict[str, Any]:
    """A bounded asset population chunk for Process readiness rollups."""
    from ...services.processing_readiness import ProcessingReadinessService

    auth = require_project_read(request)
    try:
        return as_response(ProcessingReadinessService(get_repository(request)).summary(
            project_id=auth.project_id,
            preset_revision_id=str(preset_revision_id) if preset_revision_id else None,
            cursor=cursor,
            limit=limit,
        ))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Preset revision is unavailable in this project.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


class DashboardJobInspection(BaseModel):
    job: dict[str, Any]
    events: list[dict[str, Any]]
    next_event_after_id: int | None


def _service(request: Request) -> DashboardService:
    return DashboardService(get_repository(request))


@router.get("/project-totals", response_model=DashboardProjectTotals)
def project_totals(request: Request) -> dict[str, int]:
    """Exact registered source frame and Production ROI totals for one project."""
    auth = require_project_read(request)
    return _service(request).project_totals(project_id=auth.project_id)


def _unprocessable(exc: ValueError) -> HTTPException:
    return HTTPException(status_code=422, detail=str(exc))


@router.get("/overview", response_model=DashboardOverview)
def dashboard_overview(request: Request) -> dict[str, Any]:
    auth = require_project_read(request)
    context = get_context(request)
    return as_response(
        _service(request).overview(
            project_id=auth.project_id,
            cold_storage_configured=context.kvstore is not None,
            hot_storage_configured=context.hot_storage is not None,
        )
    )


@router.get("/storage-health", response_model=DashboardStorageHealth)
def dashboard_storage_health(request: Request) -> dict[str, Any]:
    auth = require_project_read(request)
    context = get_context(request)
    if context.dedicated_storage_for_project(auth.project_id) is not None:
        context = context.for_project(auth.project_id)
    return storage_health(context, include_metrics=auth.is_admin)


@router.get("/activities", response_model=DashboardPage)
def dashboard_activities(
    request: Request,
    limit: int = Query(default=50, ge=1, le=250),
    cursor: str | None = Query(default=None, max_length=2_048),
    include_archived: bool = False,
    status: list[JobStatus] | None = Query(default=None),
    stage: list[PipelineStage] | None = Query(default=None),
    asset_id: UUID | None = None,
    sort: Literal["summary", "stage", "status", "asset", "progress", "updated"] = "updated",
    direction: Literal["asc", "desc"] = "desc",
) -> dict[str, Any]:
    auth = require_project_read(request)
    try:
        return as_response(
            _service(request).activities(
                project_id=auth.project_id,
                limit=limit,
                cursor=cursor,
                include_archived=include_archived,
                statuses=[item.value for item in status or ()],
                stages=[item.value for item in stage or ()],
                asset_id=asset_id,
                sort=sort,
                direction=direction,
            )
        )
    except ValueError as exc:
        raise _unprocessable(exc) from exc


@router.get("/progress", response_model=DashboardProgressPage)
def dashboard_progress(
    request: Request,
    group_by: Literal["asset", "collection"] = "asset",
    limit: int = Query(default=50, ge=1, le=250),
    cursor: str | None = Query(default=None, max_length=2_048),
    search: str | None = Query(default=None, max_length=256),
    sort: Literal["name", "count"] = "name",
    direction: Literal["asc", "desc"] = "asc",
) -> dict[str, Any]:
    auth = require_project_read(request)
    try:
        return as_response(
            _service(request).progress(
                project_id=auth.project_id,
                group_by=group_by,
                limit=limit,
                cursor=cursor,
                search=search,
                sort=sort,
                direction=direction,
            )
        )
    except ValueError as exc:
        raise _unprocessable(exc) from exc


@router.patch("/assets/metadata")
def update_dashboard_asset_metadata(
    request: Request, body: AssetMetadataUpdateRequest
) -> dict[str, Any]:
    auth = require_project_write(request)
    try:
        return as_response(
            _service(request).update_asset_metadata(
                project_id=auth.project_id,
                asset_ids=[str(value) for value in body.asset_ids],
                collection_operation=(body.collections.operation if body.collections else None),
                collection_values=(body.collections.values if body.collections else []),
                metadata_set=(body.metadata.set if body.metadata else {}),
                metadata_remove=(body.metadata.remove if body.metadata else []),
                actor_user_id=auth.user_id,
                actor_username=auth.username,
            )
        )
    except KeyError as exc:
        raise HTTPException(
            status_code=404, detail="One or more assets are unavailable in this project."
        ) from exc
    except (DashboardAssetConflict, ProjectAssetsFinalized) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise _unprocessable(exc) from exc


@router.get("/jobs/{job_id}", response_model=DashboardJobInspection)
def inspect_dashboard_job(
    request: Request,
    job_id: UUID,
    event_limit: int = Query(default=100, ge=1, le=250),
    event_after_id: int | None = Query(default=None, ge=0),
) -> dict[str, Any]:
    auth = require_project_read(request)
    try:
        return as_response(
            _service(request).inspect_job(
                project_id=auth.project_id,
                job_id=str(job_id),
                event_limit=event_limit,
                event_after_id=event_after_id,
            )
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Job is unavailable in this project.") from exc


def _archive_job(request: Request, job_id: UUID, body: ArchiveRequest, *, archived: bool) -> dict[str, Any]:
    auth = require_project_write(request)
    try:
        job = _service(request).set_archived(
            job_id=str(job_id),
            project_id=auth.project_id,
            archived=archived,
            actor_user_id=auth.user_id,
            actor_username=auth.username,
            reason=body.reason,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Job is unavailable in this project.") from exc
    except DashboardJobConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise _unprocessable(exc) from exc
    return {"job": as_response(job)}


@router.post("/jobs/{job_id}/archive")
def archive_dashboard_job(request: Request, job_id: UUID, body: ArchiveRequest) -> dict[str, Any]:
    return _archive_job(request, job_id, body, archived=True)


@router.post("/jobs/{job_id}/unarchive")
def unarchive_dashboard_job(request: Request, job_id: UUID, body: ArchiveRequest) -> dict[str, Any]:
    return _archive_job(request, job_id, body, archived=False)
