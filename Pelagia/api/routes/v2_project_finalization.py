"""Project-scoped finalized asset lifecycle and durable analysis products."""

from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from ...services.project_finalization import ProjectFinalizationService
from ...services.project_settings import resolve_project_postprocessing_settings
from ...storage.project_finalization import (
    ProjectFinalizationConflict,
    ProjectFinalizationNotReady,
)
from ..auth import require_project_manager, require_project_read
from ._common import get_context, get_repository

router = APIRouter(tags=["v2 project finalization"])


class Lifecycle(BaseModel):
    project_id: UUID
    state: Literal["open", "sealing", "postprocessing", "finalized", "thawing"]
    revision: int = Field(ge=0)
    active_finalization_id: UUID | None = None
    updated_at: datetime | None = None


class ReadinessAsset(BaseModel):
    asset_id: UUID
    filename: str
    kind: str


class ReadinessJob(BaseModel):
    id: UUID
    stage: str
    status: str
    summary: str | None = None


class FinalizationPreview(BaseModel):
    lifecycle: Lifecycle
    eligible_asset_count: int = Field(ge=0)
    ready_asset_count: int = Field(ge=0)
    missing_preferred_assets: list[ReadinessAsset]
    active_job_count: int = Field(ge=0)
    active_jobs: list[ReadinessJob]
    observation_count: int = Field(ge=0)
    observation_asset_count: int = Field(ge=0)
    evidence_count: int = Field(ge=0)
    evidence_run_count: int = Field(ge=0)
    ml_evidence_status: Literal["none", "complete", "incomplete"]
    ml_evidence_ready: bool
    ml_evidence_model_source_id: UUID | None = None
    ml_evidence_covered_observation_count: int = Field(ge=0)
    ml_evidence_missing_observation_count: int = Field(ge=0)
    ml_evidence_eligible_model_source_count: int = Field(ge=0)
    ml_evidence_reason: str
    ready_to_finalize: bool
    unsupported_asset_kinds: list[str]
    scope: str


class SubmitFinalization(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    expected_lifecycle_revision: int = Field(ge=0)
    include_embedding_analysis: bool = True


class ThawFinalization(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    expected_lifecycle_revision: int = Field(ge=1)


class RetryFinalization(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    expected_lifecycle_revision: int = Field(ge=1)


class Finalization(BaseModel):
    id: UUID
    project_id: UUID
    request_id: UUID
    lifecycle_revision: int
    status: Literal["sealing", "postprocessing", "ready", "failed", "cancelled", "archived"]
    selection_id: UUID | None = None
    job_id: UUID | None = None
    manifest: dict[str, Any]
    observation_count: int
    asset_count: int
    evidence_count: int
    requested_by_user_id: str | None = None
    requested_by_username: str
    failure_message: str | None = None
    created_at: datetime
    sealed_at: datetime | None = None
    ready_at: datetime | None = None
    archived_at: datetime | None = None
    updated_at: datetime


class FinalizationSubmission(BaseModel):
    finalization: Finalization
    disposition: Literal["created", "existing"]


class CurrentFinalization(BaseModel):
    lifecycle: Lifecycle
    finalization: Finalization | None


class AnalysisProduct(BaseModel):
    id: UUID
    finalization_id: UUID
    project_id: UUID
    product_key: str
    kind: Literal[
        "geometry_pca", "embedding_umap_hdbscan",
        "model_embedding_pca", "model_neighbor_graph",
    ]
    status: Literal["queued", "working", "ready", "unavailable", "failed", "archived"]
    manifest: dict[str, Any]
    point_count: int
    created_at: datetime
    completed_at: datetime | None = None
    archived_at: datetime | None = None


class AnalysisProductList(BaseModel):
    products: list[AnalysisProduct]


class AnalysisPoint(BaseModel):
    observation_id: UUID
    coordinates: list[float]
    cluster_label: int | None = None
    membership_strength: float | None = None


class AnalysisPointPage(BaseModel):
    points: list[AnalysisPoint]
    next_after_observation_id: UUID | None


class AnalysisArtifactBatch(BaseModel):
    id: UUID
    ordinal: int = Field(ge=0)
    payload_ref: str
    format: str
    dtype: str | None = None
    shape: Any | None = None
    item_count: int = Field(ge=0)
    byte_count: int = Field(ge=0)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class AnalysisArtifactBatchList(BaseModel):
    batches: list[AnalysisArtifactBatch]


class ThawResult(BaseModel):
    finalization: Finalization
    disposition: Literal["thawed", "existing"]


class RetryResult(BaseModel):
    finalization: Finalization
    disposition: Literal["created", "existing"]


def _service(request: Request) -> ProjectFinalizationService:
    return ProjectFinalizationService(get_repository(request))


def _not_found(message: str) -> HTTPException:
    return HTTPException(status_code=404, detail=message)


@router.get("/project-finalization/preview", response_model=FinalizationPreview)
def preview_finalization(request: Request) -> dict[str, Any]:
    auth = require_project_manager(request)
    try:
        return _service(request).preview(project_id=auth.project_id)
    except KeyError as exc:
        raise _not_found("Project unavailable.") from exc


@router.get("/project-finalization", response_model=CurrentFinalization)
def current_finalization(request: Request) -> dict[str, Any]:
    auth = require_project_read(request)
    try:
        return _service(request).current(project_id=auth.project_id)
    except KeyError as exc:
        raise _not_found("Project unavailable.") from exc


@router.post("/project-finalizations", response_model=FinalizationSubmission, status_code=202)
def submit_finalization(request: Request, body: SubmitFinalization) -> dict[str, Any]:
    auth = require_project_manager(request)
    try:
        finalization, disposition = _service(request).submit(
            project_id=auth.project_id, request_id=body.request_id,
            expected_revision=body.expected_lifecycle_revision,
            requested_by_user_id=None if auth.user_id == "dev" else auth.user_id,
            requested_by_username=auth.username,
            include_embedding_analysis=body.include_embedding_analysis,
            postprocessing_config=resolve_project_postprocessing_settings(
                get_context(request), auth.project_id,
            ).as_dict(),
        )
        return {"finalization": finalization, "disposition": disposition}
    except ProjectFinalizationConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ProjectFinalizationNotReady as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/project-finalizations/{finalization_id}", response_model=Finalization)
def get_finalization(request: Request, finalization_id: UUID) -> dict[str, Any]:
    auth = require_project_read(request)
    try:
        return _service(request).get(finalization_id, project_id=auth.project_id)
    except KeyError as exc:
        raise _not_found("Finalization unavailable in this project.") from exc


@router.get("/project-finalizations/{finalization_id}/products", response_model=AnalysisProductList)
def finalization_products(request: Request, finalization_id: UUID) -> dict[str, Any]:
    auth = require_project_read(request)
    try:
        return {"products": _service(request).products(finalization_id, project_id=auth.project_id)}
    except KeyError as exc:
        raise _not_found("Finalization unavailable in this project.") from exc


@router.get("/analysis-products/{product_id}/points", response_model=AnalysisPointPage)
def analysis_points(
    request: Request, product_id: UUID,
    after_observation_id: UUID | None = None,
    limit: int = Query(default=1_000, ge=1, le=2_000),
) -> dict[str, Any]:
    auth = require_project_read(request)
    try:
        rows = _service(request).points(
            product_id, project_id=auth.project_id,
            after_observation_id=after_observation_id, limit=limit + 1,
        )
    except KeyError as exc:
        raise _not_found("Analysis product unavailable in this project.") from exc
    page = rows[:limit]
    return {
        "points": page,
        "next_after_observation_id": page[-1]["observation_id"] if len(rows) > limit else None,
    }


@router.get(
    "/analysis-products/{product_id}/artifact-batches",
    response_model=AnalysisArtifactBatchList,
)
def analysis_artifact_batches(request: Request, product_id: UUID) -> dict[str, Any]:
    auth = require_project_read(request)
    try:
        batches = _service(request).artifact_batches(product_id, project_id=auth.project_id)
    except KeyError as exc:
        raise _not_found("Analysis product unavailable in this project.") from exc
    return {"batches": batches}


@router.get(
    "/analysis-products/{product_id}/artifact-batches/{ordinal}/content",
    response_class=Response,
    responses={200: {"content": {"application/x-npz": {}}}},
)
def analysis_artifact_batch_content(
    request: Request, product_id: UUID, ordinal: int,
) -> Response:
    auth = require_project_read(request)
    if ordinal < 0:
        raise _not_found("Analysis artifact batch unavailable in this project.")
    try:
        batch = _service(request).artifact_batch(
            product_id, project_id=auth.project_id, ordinal=ordinal,
        )
    except KeyError as exc:
        raise _not_found("Analysis artifact batch unavailable in this project.") from exc
    store = get_context(request).kvstore_for_project(auth.project_id)
    if store is None:
        raise HTTPException(status_code=409, detail="Project artifact storage is unavailable.")
    try:
        content = store.get_store(batch["payload_ref"])
    except KeyError as exc:
        raise HTTPException(status_code=409, detail="Analysis artifact payload is unavailable.") from exc
    digest = hashlib.sha256(content).hexdigest()
    if digest != batch["sha256"] or len(content) != int(batch["byte_count"]):
        raise HTTPException(status_code=409, detail="Analysis artifact payload failed integrity validation.")
    return Response(
        content,
        media_type="application/x-npz",
        headers={
            "Cache-Control": "private, immutable",
            "Content-Length": str(len(content)),
            "X-Pelagia-Artifact-Sha256": digest,
        },
    )


@router.post("/project-finalizations/{finalization_id}/thaw", response_model=ThawResult)
def thaw_finalization(
    request: Request, finalization_id: UUID, body: ThawFinalization,
) -> dict[str, Any]:
    auth = require_project_manager(request)
    try:
        finalization, disposition = _service(request).thaw(
            finalization_id, project_id=auth.project_id, request_id=body.request_id,
            expected_revision=body.expected_lifecycle_revision,
        )
        return {"finalization": finalization, "disposition": disposition}
    except KeyError as exc:
        raise _not_found("Finalization unavailable in this project.") from exc
    except ProjectFinalizationConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/project-finalizations/{finalization_id}/retry", response_model=RetryResult, status_code=202)
def retry_finalization(
    request: Request, finalization_id: UUID, body: RetryFinalization,
) -> dict[str, Any]:
    auth = require_project_manager(request)
    try:
        finalization, disposition = _service(request).retry(
            finalization_id, project_id=auth.project_id, request_id=body.request_id,
            expected_revision=body.expected_lifecycle_revision,
            requested_by_user_id=None if auth.user_id == "dev" else auth.user_id,
            requested_by_username=auth.username,
        )
        return {"finalization": finalization, "disposition": disposition}
    except KeyError as exc:
        raise _not_found("Finalization unavailable in this project.") from exc
    except ProjectFinalizationConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
