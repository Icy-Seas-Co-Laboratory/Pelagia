"""Read-only registered-source entry point for the Explorer workbench."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
import json
import threading
from typing import Any, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ...services.source_explorer_preview import (
    MAX_FRAME_INDEX,
    SourceExplorerPreviewError,
    SourceExplorerPreviewNotFound,
    SourceExplorerPreviewService,
)
from ...services.explorer_processing_preview import (
    ExplorerPreviewBusy,
    ExplorerPreviewError,
    ExplorerPreviewTimedOut,
    ExplorerProcessingPreviewService,
)
from ...services.explorer_oracle_evidence import (
    ExplorerOracleEvidenceError,
    ExplorerOracleEvidenceService,
    ExplorerOracleUnavailable,
)
from ..auth import require_project_read
from ._common import as_response, get_context, get_repository


router = APIRouter(prefix="/explorer", tags=["v2-explorer"])
_authority_lock = threading.Lock()
_thumbnail_lock = threading.Lock()
_thumbnail_cache: OrderedDict[str, tuple[dict[str, Any], int]] = OrderedDict()
_thumbnail_cache_bytes = 0
_THUMBNAIL_CACHE_MAX_BYTES = 32 * 1024 * 1024
_THUMBNAIL_CACHE_MAX_ENTRIES = 128


def _runtime_authority_id(request: Request) -> str:
    """Return one non-secret identity owned by this FastAPI application."""
    value = getattr(request.app.state, "explorer_runtime_authority_id", None)
    if value is not None:
        return str(value)
    with _authority_lock:
        value = getattr(request.app.state, "explorer_runtime_authority_id", None)
        if value is None:
            value = uuid4().hex
            request.app.state.explorer_runtime_authority_id = value
    return str(value)


class ExplorerSourcePreviewRequest(BaseModel):
    """Select one exact registered source sample; no processing options exist yet."""

    model_config = ConfigDict(extra="forbid")

    registered_asset_id: UUID
    frame_index: int = Field(default=0, ge=0, le=MAX_FRAME_INDEX)
    # Display-only, server-resampled thumbnail. Omit this for the exact source
    # rendition used by the Explorer workbench.
    max_edge: int | None = Field(default=None, ge=32, le=1024)


class SourcePreviewGeometry(BaseModel):
    registered_asset_id: UUID
    filename: str
    kind: Literal["image", "video", "image_sequence"]
    checksum: str
    size_bytes: int = Field(ge=0)
    frame_index: int = Field(ge=0)
    frame_count: int | None = Field(default=None, ge=1)
    width_px: int = Field(ge=1)
    height_px: int = Field(ge=1)
    channels: Literal[1, 3, 4]
    dtype: str
    scan_mode: Literal["area_scan", "line_scan"] | None = None
    line_scan_axis: Literal["x", "y"] | None = None
    source_foreground_polarity: Literal["dark", "bright"] | None = None


class SourcePreviewCapabilities(BaseModel):
    raw: Literal[True]
    advanced: Literal[True]
    display_resampled: bool | None = None
    display_max_edge: int | None = Field(default=None, ge=32, le=1024)
    rendered_width_px: int | None = Field(default=None, ge=1)
    rendered_height_px: int | None = Field(default=None, ge=1)


class SourcePreviewResponse(BaseModel):
    data_url: str
    source: SourcePreviewGeometry
    preview_capabilities: SourcePreviewCapabilities
    source_array_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    source_revision: dict[str, Any] | None = None


def _thumbnail_cache_get(key: str) -> dict[str, Any] | None:
    with _thumbnail_lock:
        cached = _thumbnail_cache.get(key)
        if cached is None:
            return None
        _thumbnail_cache.move_to_end(key)
        return dict(cached[0])


def _thumbnail_cache_put(key: str, value: dict[str, Any]) -> None:
    global _thumbnail_cache_bytes
    size = len(str(value.get("data_url") or "").encode("ascii"))
    if size > _THUMBNAIL_CACHE_MAX_BYTES:
        return
    with _thumbnail_lock:
        old = _thumbnail_cache.pop(key, None)
        if old is not None:
            _thumbnail_cache_bytes -= old[1]
        _thumbnail_cache[key] = (dict(value), size)
        _thumbnail_cache_bytes += size
        while (
            len(_thumbnail_cache) > _THUMBNAIL_CACHE_MAX_ENTRIES
            or _thumbnail_cache_bytes > _THUMBNAIL_CACHE_MAX_BYTES
        ):
            _, (_, removed_size) = _thumbnail_cache.popitem(last=False)
            _thumbnail_cache_bytes -= removed_size


class ExplorerCorrectionSupportFrameRequest(BaseModel):
    """One explicit, project-scoped source frame used to generate a field."""

    model_config = ConfigDict(extra="forbid")

    registered_asset_id: UUID
    frame_index: int = Field(ge=0, le=MAX_FRAME_INDEX)
    expected_source_array_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    expected_source_revision: dict[str, Any] | None = None


class ExplorerCorrectionInputRequest(BaseModel):
    """Explicit Explorer-only support population for an in-memory correction."""

    model_config = ConfigDict(extra="forbid")

    method: Literal["mean_background", "flatfield_profile"]
    support_frames: list[ExplorerCorrectionSupportFrameRequest] | None = None
    window_size: int | None = Field(default=None, ge=1)
    flatfield_axis: Literal[0, 1] | None = None

    @model_validator(mode="after")
    def validate_binding(self) -> "ExplorerCorrectionInputRequest":
        if (self.support_frames is None) == (self.window_size is None):
            raise ValueError("Choose either window_size or support_frames, not both.")
        if self.support_frames is not None and not self.support_frames:
            raise ValueError("support_frames must not be empty.")
        if self.window_size is not None and self.flatfield_axis is not None:
            raise ValueError("Centered correction windows use the project flatfield axis.")
        if (
            self.support_frames is not None
            and self.method == "flatfield_profile"
            and self.flatfield_axis is None
        ):
            raise ValueError("Legacy explicit flatfield support requires flatfield_axis.")
        if self.method == "mean_background" and self.flatfield_axis is not None:
            raise ValueError("flatfield_axis is only valid for flatfield_profile.")
        identities = [
            (str(item.registered_asset_id), item.frame_index)
            for item in (self.support_frames or [])
        ]
        if len(identities) != len(set(identities)):
            raise ValueError("support_frames must not contain duplicate frames.")
        return self


class ExplorerProcessingPreviewRequest(BaseModel):
    """Run one exact stored preset or normalized unsaved draft in memory."""

    model_config = ConfigDict(extra="forbid")

    registered_asset_id: UUID
    expected_source_array_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    expected_source_revision: dict[str, Any] | None = None
    frame_index: int = Field(default=0, ge=0, le=MAX_FRAME_INDEX)
    preset_revision_id: UUID | None = None
    settings: dict[str, Any] | None = None
    settings_draft: dict[str, Any] | None = None
    compatibility: dict[str, Any] | None = None
    correction_input: ExplorerCorrectionInputRequest | None = None
    preview_session_id: str | None = Field(default=None, min_length=1, max_length=128)
    target_stage: Literal["source", "preprocessing", "segmentation", "roi_refinement"] | None = None
    target_product: Literal[
        "source", "preprocessed", "threshold_mask", "augmented_mask",
        "candidates", "segmentation_frame", "refined_mask", "refinements",
    ] | None = None

    @model_validator(mode="after")
    def validate_settings_alias(self) -> "ExplorerProcessingPreviewRequest":
        if self.settings is not None and self.settings_draft is not None:
            raise ValueError("Use settings_draft or legacy settings, not both.")
        source_only = self.target_stage == "source" or self.target_product == "source"
        if self.preset_revision_id is None and self.settings is None and self.settings_draft is None and not source_only:
            raise ValueError("Provide settings_draft/settings or preset_revision_id.")
        return self


class ExplorerOracleEvidenceRequest(ExplorerProcessingPreviewRequest):
    """Run one explicitly selected Oracle model against an exact RAM-only preview."""

    model_ref: str = Field(min_length=1, max_length=512)
    evidence_request_id: UUID

    @model_validator(mode="after")
    def validate_evidence_target(self) -> "ExplorerOracleEvidenceRequest":
        if self.target_stage is not None or self.target_product is not None:
            raise ValueError("Oracle evidence always targets the exact ROI refinement population.")
        return self


class ExplorerStagePreview(BaseModel):
    id: Literal["source", "preprocessed", "threshold_mask", "augmented_mask", "refined_mask"]
    label: str
    available: bool
    image_data_url: str | None = None
    width_px: int = Field(ge=1)
    height_px: int = Field(ge=1)
    coordinate_space: Literal["source_pixels", "processed_frame_pixels_with_source_origin"]
    status: Literal["current", "completed_zero"] = "current"
    presentation_reason: str | None = None


class ExplorerCandidatePreview(BaseModel):
    candidate_id: str | None = None
    roi_index: int | None = None
    bbox: dict[str, int]
    crop_bbox: dict[str, int]
    area: float
    perimeter: float
    coordinate_space: Literal["processed_frame_pixels_with_source_origin"]
    roi_data_url: str | None = None
    mask_data_url: str | None = None
    roi_presentation_reason: str | None = None
    mask_presentation_reason: str | None = None


class ExplorerMaskChange(BaseModel):
    baseline_kind: Literal["primary_candidate_mask"]
    candidate_pixels: int = Field(ge=0)
    refined_pixels: int = Field(ge=0)
    added_pixels: int = Field(ge=0)
    removed_pixels: int = Field(ge=0)
    unchanged_foreground_pixels: int = Field(ge=0)


class ExplorerRefinementRelationships(BaseModel):
    split_parent_candidate_id: str | None = None
    split_child_candidate_ids: list[str] = Field(default_factory=list)
    split_relationship_kind: Literal["recorded_residual_discovery"] | None = None
    merged_candidate_ids: list[str] = Field(default_factory=list)
    merge_relationship_kind: Literal["recorded_overlap_reconciliation_consumption"] | None = None
    recorded_merge_evidence: list[dict[str, Any]] = Field(default_factory=list)
    component_evidence_kind: Literal["within_roi_component_counts_not_lineage"]
    candidate_component_count: int | None = Field(default=None, ge=0)
    refined_component_count: int | None = Field(default=None, ge=0)
    overlap_reconciliation_action: str | None = None
    residual_generation: int | None = None
    residual_component_index: int | None = None


class ExplorerRefinementPopulation(BaseModel):
    candidate_count: int = Field(ge=0)
    returned_refinement_count: int = Field(ge=0)
    synthetic_refinement_count: int = Field(ge=0)
    recorded_consumed_candidate_count: int = Field(ge=0)
    unresolved_candidate_count: int = Field(ge=0)
    unresolved_candidate_ids: list[str]
    status: Literal["complete", "partial_unresolved"]


class ExplorerRefinementPreview(BaseModel):
    """A production-measured in-memory refinement; geometry is source-relative."""

    candidate_id: str | None = None
    refinement_id: str | None = None
    roi_index: int | None = None
    candidate_crop_bbox: dict[str, int] | None = None
    candidate_mask_data_url: str | None = None
    change_overlay_data_url: str | None = None
    mask_change: ExplorerMaskChange | None = None
    relationships: ExplorerRefinementRelationships | None = None
    candidate_mask_presentation_reason: str | None = None
    change_overlay_presentation_reason: str | None = None
    bbox: dict[str, int]
    crop_bbox: dict[str, int]
    method: str
    coordinate_space: Literal["processed_frame_pixels_with_source_origin"]
    area: float
    perimeter: float
    major_axis_length: float
    minor_axis_length: float
    min_gray_value: int
    mean_gray_value: float
    centroid_x: float
    centroid_y: float
    major_axis_center_x: float | None = None
    major_axis_center_y: float | None = None
    major_axis_orientation_degrees: float | None = None
    major_axis_direction_degrees: float | None = None
    roi_data_url: str | None = None
    mask_data_url: str | None = None
    roi_presentation_reason: str | None = None
    mask_presentation_reason: str | None = None


class ExplorerRecipePreview(BaseModel):
    stages: list[ExplorerStagePreview]
    candidates: list[ExplorerCandidatePreview]
    refinements: list[ExplorerRefinementPreview]
    refinement_population: ExplorerRefinementPopulation | None = None
    counts: dict[str, int]
    timings_ms: dict[str, float]
    array_bytes: int = Field(ge=0)
    effective_preprocessing: dict[str, Any]
    coordinate_system: dict[str, Any]
    status: Literal["current", "completed_zero"] = "current"
    status_reason: str | None = None
    layers: dict[str, Any] = Field(default_factory=dict)


class ExplorerPreviewProvenance(BaseModel):
    preset_revision_id: UUID | None = None
    stored_revision_config_hash: str | None = None
    settings_hash: str
    draft: bool
    pipeline_version: str
    settings_schema_version: str
    source_array_hash: str
    resolved_settings: dict[str, Any]
    compatibility: dict[str, list[str]]
    source_revision: dict[str, Any] | None = None
    correction_input: dict[str, Any] | None = None


class ExplorerPreviewSandbox(BaseModel):
    process_isolated: Literal[True]
    durable_writes: Literal[False]
    source_read: Literal[
        "one_authorized_frame",
        "authorized_frame_or_session_ram",
        "authorized_source_and_correction_frames",
        "authorized_source_and_correction_frames_or_session_ram",
    ]
    max_array_bytes: int
    max_response_bytes: int
    max_candidates: int | None


class ExplorerPreviewWarning(BaseModel):
    code: Literal[
        "declared_compatibility_mismatch",
        "missing_acquisition_context",
        "correction_applicability",
    ]
    field: str
    message: str
    actual: Any = None
    allowed: list[str] = Field(default_factory=list)


class ExplorerProcessingPreviewResponse(BaseModel):
    source: SourcePreviewGeometry
    preview: ExplorerRecipePreview
    capabilities: list[dict[str, Any]]
    provenance: ExplorerPreviewProvenance
    sandbox: ExplorerPreviewSandbox
    reuse: dict[str, Any] | None = None
    warnings: list[ExplorerPreviewWarning] = Field(default_factory=list)


async def _await_preview_result(request: Request, preview_process: Any) -> dict[str, Any]:
    """Poll one bounded Explorer process and always release its interactive slot."""
    try:
        while True:
            result = preview_process.poll()
            if result is not None:
                return result
            if await request.is_disconnected():
                preview_process.cancel()
                raise HTTPException(status_code=499, detail="Explorer preview cancelled after client disconnect.")
            if preview_process.deadline_exceeded():
                preview_process.cancel()
                raise HTTPException(status_code=504, detail="Explorer preview exceeded its 12-second wall-clock budget.")
            if preview_process.rss_exceeded():
                preview_process.cancel()
                raise HTTPException(status_code=422, detail="Explorer preview exceeded its 1 GiB operational memory budget.")
            await asyncio.sleep(0.02)
    except ExplorerPreviewTimedOut as exc:
        raise HTTPException(status_code=504, detail=str(exc)) from exc
    except ExplorerPreviewError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    finally:
        # A completed child releases its slot in poll(). Any exceptional path
        # still reaps the child and releases shared interactive capacity.
        preview_process.cancel()


@router.post(
    "/source-preview", response_model=SourcePreviewResponse,
    response_model_exclude_none=True,
)
async def preview_registered_source(request: Request, body: ExplorerSourcePreviewRequest) -> dict:
    """Decode one registered source sample without persisting work or scheduling jobs."""
    auth = require_project_read(request)
    service = SourceExplorerPreviewService(get_repository(request))
    if body.max_edge is not None:
        # Gallery thumbnails use the same credential-free, memory/wall-clock
        # bounded child as scientific previews. Only the display rendition is
        # resampled; source geometry and the decoded-array hash remain exact.
        try:
            source = service.resolve(
                project_id=auth.project_id,
                registered_asset_id=body.registered_asset_id,
                frame_index=body.frame_index,
            )
            source_revision = service.source_snapshot(source)
            cache_key = json.dumps({
                "project_id": str(auth.project_id),
                "registered_asset_id": str(body.registered_asset_id),
                "frame_index": body.frame_index,
                "max_edge": body.max_edge,
                "source_revision": source_revision,
            }, sort_keys=True, separators=(",", ":"))
            cached = _thumbnail_cache_get(cache_key)
            if cached is not None:
                return as_response(cached)
            preview_process = ExplorerProcessingPreviewService().start(
                source=source, settings={}, provenance={"display_only": True},
                expected_source_revision=source_revision,
                target_stage="source", target_product="source",
                render_max_edge=body.max_edge,
            )
            result = await _await_preview_result(request, preview_process)
        except SourceExplorerPreviewNotFound as exc:
            raise HTTPException(status_code=404, detail="Registered asset is unavailable in this project.") from exc
        except ExplorerPreviewBusy as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        except SourceExplorerPreviewError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except ExplorerPreviewError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        stages = (result.get("preview") or {}).get("stages") or []
        stage = next((item for item in stages if item.get("id") == "source"), None)
        if not isinstance(stage, dict) or not isinstance(stage.get("image_data_url"), str):
            raise HTTPException(status_code=422, detail="Source thumbnail could not be represented within its display budget.")
        source_view = dict(result["source"])
        payload = {
            "data_url": stage["image_data_url"],
            "source": source_view,
            "source_array_hash": result.get("source_array_hash"),
            "source_revision": result.get("source_revision"),
            "preview_capabilities": {
                "raw": True,
                "advanced": True,
                "display_resampled": (
                    int(stage["width_px"]) != int(source_view["width_px"])
                    or int(stage["height_px"]) != int(source_view["height_px"])
                ),
                "display_max_edge": body.max_edge,
                "rendered_width_px": int(stage["width_px"]),
                "rendered_height_px": int(stage["height_px"]),
            },
        }
        # Cache only the completed, source-revision-bound display response.
        if result.get("source_revision") == source_revision:
            _thumbnail_cache_put(cache_key, payload)
        return as_response(payload)
    try:
        return service.preview(
            project_id=auth.project_id,
            registered_asset_id=body.registered_asset_id,
            frame_index=body.frame_index,
        )
    except SourceExplorerPreviewNotFound as exc:
        # Never reveal that an asset exists in another project or was archived.
        raise HTTPException(status_code=404, detail="Registered asset is unavailable in this project.") from exc
    except SourceExplorerPreviewError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/processing-preview", response_model=ExplorerProcessingPreviewResponse)
async def preview_processing_recipe(
    request: Request, body: ExplorerProcessingPreviewRequest,
) -> dict[str, Any]:
    """Run one normalized recipe in an ephemeral, credential-free child."""
    auth = require_project_read(request)
    context = get_context(request)
    try:
        prepared = ExplorerProcessingPreviewService().prepare(
            context=context,
            project_id=auth.project_id,
            registered_asset_id=body.registered_asset_id,
            frame_index=body.frame_index,
            preset_revision_id=body.preset_revision_id,
            settings_draft=(body.settings_draft if body.settings_draft is not None else body.settings),
            expected_source_array_hash=body.expected_source_array_hash,
            expected_source_revision=body.expected_source_revision,
            compatibility_draft=body.compatibility,
            user_id=auth.user_id,
            preview_session_id=body.preview_session_id,
            authority_id=_runtime_authority_id(request),
            target_stage=body.target_stage,
            target_product=body.target_product,
            correction_input=(
                body.correction_input.model_dump(mode="json")
                if body.correction_input is not None else None
            ),
        )
    except SourceExplorerPreviewNotFound as exc:
        raise HTTPException(status_code=404, detail="Registered asset is unavailable in this project.") from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Processing preset revision unavailable in this project.") from exc
    except SourceExplorerPreviewError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ExplorerPreviewBusy as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except (ExplorerPreviewError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    result = await _await_preview_result(request, prepared.process)

    source_array_hash = result.pop("source_array_hash")
    source_revision = result.pop("source_revision", None)
    correction_provenance = result.pop("correction_input", None)
    has_correction_frames = correction_provenance is not None
    return as_response({
        **result,
        "warnings": list(prepared.warnings),
        "provenance": {
            **prepared.provenance,
            "source_array_hash": source_array_hash,
            "source_revision": source_revision,
            "correction_input": correction_provenance,
        },
        "sandbox": {
            "process_isolated": True,
            "durable_writes": False,
            "source_read": (
                "authorized_source_and_correction_frames_or_session_ram"
                if has_correction_frames and body.preview_session_id is not None
                else "authorized_source_and_correction_frames"
                if has_correction_frames
                else "authorized_frame_or_session_ram"
                if body.preview_session_id is not None
                else "one_authorized_frame"
            ),
            "max_array_bytes": 192 * 1024 * 1024,
            "max_response_bytes": 64 * 1024 * 1024,
            "max_candidates": None,
        },
    })


@router.get("/oracle-models")
def list_explorer_oracle_models(request: Request) -> dict[str, Any]:
    """List sealed Oracle image-evidence artifacts without exposing service paths."""
    require_project_read(request)
    try:
        return as_response(ExplorerOracleEvidenceService().list_models(get_context(request)))
    except ExplorerOracleUnavailable as exc:
        # This is a truthful capability response, not evidence that a model or
        # project resource exists elsewhere.
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/oracle-evidence")
async def preview_oracle_evidence(
    request: Request, body: ExplorerOracleEvidenceRequest,
) -> dict[str, Any]:
    """Run remote ML evidence manually against one exact in-memory ROI population."""
    auth = require_project_read(request)
    context = get_context(request)
    try:
        prepared = ExplorerProcessingPreviewService().prepare(
            context=context,
            project_id=auth.project_id,
            registered_asset_id=body.registered_asset_id,
            frame_index=body.frame_index,
            preset_revision_id=body.preset_revision_id,
            settings_draft=(body.settings_draft if body.settings_draft is not None else body.settings),
            expected_source_array_hash=body.expected_source_array_hash,
            expected_source_revision=body.expected_source_revision,
            compatibility_draft=body.compatibility,
            user_id=auth.user_id,
            preview_session_id=body.preview_session_id,
            authority_id=_runtime_authority_id(request),
            target_stage="roi_refinement",
            target_product="refinements",
            correction_input=(
                body.correction_input.model_dump(mode="json")
                if body.correction_input is not None else None
            ),
        )
    except SourceExplorerPreviewNotFound as exc:
        raise HTTPException(status_code=404, detail="Registered asset is unavailable in this project.") from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Processing preset revision unavailable in this project.") from exc
    except SourceExplorerPreviewError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ExplorerPreviewBusy as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except (ExplorerPreviewError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    result = await _await_preview_result(request, prepared.process)
    source_array_hash = result.pop("source_array_hash")
    source_revision = result.pop("source_revision", None)
    correction_provenance = result.pop("correction_input", None)
    provenance = {
        **prepared.provenance,
        "source_array_hash": source_array_hash,
        "source_revision": source_revision,
        "correction_input": correction_provenance,
    }
    try:
        evidence = await asyncio.to_thread(
            ExplorerOracleEvidenceService().run,
            context,
            model_ref=body.model_ref,
            preview=result,
            preview_provenance=provenance,
            project_id=auth.project_id,
        )
    except ExplorerOracleUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ExplorerOracleEvidenceError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return as_response({
        **evidence,
        # Keep the displayed ROI pixels and evidence rows in one response so
        # the UI never joins a newly returned model result to an older gallery.
        "refinements": (result.get("preview") or {}).get("refinements") or [],
        # The UI accepts a response only if this exact invocation is still
        # current; model, input, and settings identities remain independently
        # attested in the evidence provenance.
        "evidence_request_id": body.evidence_request_id,
        "warnings": list(prepared.warnings),
    })
