"""Manage project-scoped source registrations shown in Import."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ...processing.ingest_analysis import is_bounded_source_identity
from ...services.asset_registrations import AssetRegistrationConflict, AssetRegistrationService
from ..auth import require_project_read, require_project_write
from ._common import get_repository
from .v2_imports import SourcePreviewRequest, _single_asset


router = APIRouter()


class AssetRegistration(BaseModel):
    id: UUID
    acquisition_run_id: UUID
    filename: str
    path: str
    kind: str
    checksum: str
    size_bytes: int = Field(ge=0)
    media_count: int = Field(ge=0)
    collections: list[str]
    scan_mode: Literal["area_scan", "line_scan"] | None
    line_scan_axis: Literal["x", "y"] | None
    source_foreground_polarity: Literal["dark", "bright"] | None
    frame_count: int = Field(ge=0)
    archived: bool
    archived_at: datetime | None
    source_context_editable: bool
    removable: bool
    restorable: bool
    removal_action: Literal["delete", "archive"] | None
    blocking_reason: str | None
    superseded_by_asset_id: UUID | None
    supersedes_asset_id: UUID | None


class AssetRegistrationResponse(BaseModel):
    asset: AssetRegistration


class AssetRegistrationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    collections: list[str] | None = Field(default=None, max_length=100)
    scan_mode: Literal["area_scan", "line_scan"] | None = None
    line_scan_axis: Literal["x", "y"] | None = None
    source_foreground_polarity: Literal["dark", "bright"] | None = None

    @model_validator(mode="after")
    def validate_axis(self) -> "AssetRegistrationUpdate":
        context_fields = {"scan_mode", "line_scan_axis", "source_foreground_polarity"}
        context_supplied = bool(self.model_fields_set & context_fields)
        if not self.model_fields_set:
            raise ValueError("At least one registration field is required.")
        if "collections" in self.model_fields_set and self.collections is None:
            raise ValueError("collections cannot be null.")
        if context_supplied:
            if self.scan_mode is None or self.source_foreground_polarity is None:
                raise ValueError("scan_mode and source_foreground_polarity must be updated together.")
            if self.scan_mode == "line_scan" and self.line_scan_axis is None:
                raise ValueError("line_scan_axis is required for line_scan assets.")
            if self.scan_mode != "line_scan" and self.line_scan_axis is not None:
                raise ValueError("line_scan_axis is only valid for line_scan assets.")
        return self


class AssetRegistrationRemoved(BaseModel):
    status: Literal["deleted", "archived"]
    asset_id: UUID
    acquisition_run_id: UUID
    archived_at: datetime | None


class SourceContext(BaseModel):
    scan_mode: Literal["area_scan", "line_scan"]
    line_scan_axis: Literal["x", "y"] | None
    source_foreground_polarity: Literal["dark", "bright"]


class AssetContextCorrectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: UUID
    expected_checksum: str = Field(min_length=1, max_length=128)
    expected_scan_mode: Literal["area_scan", "line_scan"]
    expected_line_scan_axis: Literal["x", "y"] | None = None
    expected_source_foreground_polarity: Literal["dark", "bright"]
    corrected_scan_mode: Literal["area_scan", "line_scan"]
    corrected_line_scan_axis: Literal["x", "y"] | None = None
    corrected_source_foreground_polarity: Literal["dark", "bright"]
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("expected_checksum")
    @classmethod
    def validate_checksum(cls, value: str) -> str:
        legacy_full_sha = len(value) == 71 and value.startswith("sha256:") and all(
            character in "0123456789abcdef" for character in value[7:]
        )
        if not is_bounded_source_identity(value) and not legacy_full_sha:
            raise ValueError(
                "expected_checksum must be a canonical source identity or legacy full SHA-256 value."
            )
        return value

    @field_validator("reason")
    @classmethod
    def normalize_reason(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("reason must contain non-whitespace characters.")
        return normalized

    @model_validator(mode="after")
    def validate_contexts(self) -> "AssetContextCorrectionRequest":
        for label, scan_mode, axis in (
            ("expected", self.expected_scan_mode, self.expected_line_scan_axis),
            ("corrected", self.corrected_scan_mode, self.corrected_line_scan_axis),
        ):
            if scan_mode == "line_scan" and axis is None:
                raise ValueError(f"{label}_line_scan_axis is required for line_scan context.")
            if scan_mode != "line_scan" and axis is not None:
                raise ValueError(f"{label}_line_scan_axis is only valid for line_scan context.")
        if (
            self.expected_scan_mode,
            self.expected_line_scan_axis,
            self.expected_source_foreground_polarity,
        ) == (
            self.corrected_scan_mode,
            self.corrected_line_scan_axis,
            self.corrected_source_foreground_polarity,
        ):
            raise ValueError("Corrected source context must differ from expected source context.")
        return self


class AssetContextCorrectionResponse(BaseModel):
    status: Literal["superseded"]
    archived_asset_id: UUID
    archived_run_id: UUID
    replacement_asset_id: UUID
    replacement_run_id: UUID
    checksum: str
    previous_context: SourceContext
    corrected_context: SourceContext
    corrected_at: datetime


def _missing() -> HTTPException:
    return HTTPException(status_code=404, detail="Registered asset was not found in the active project.")


@router.get("/assets/{asset_id}/registration", response_model=AssetRegistrationResponse)
def get_registration(request: Request, asset_id: UUID) -> dict:
    auth = require_project_read(request)
    asset = AssetRegistrationService(get_repository(request)).get(
        project_id=auth.project_id, asset_id=asset_id,
    )
    if asset is None:
        raise _missing()
    return {"asset": asset}


@router.patch("/assets/{asset_id}/registration", response_model=AssetRegistrationResponse)
def update_registration(request: Request, asset_id: UUID, body: AssetRegistrationUpdate) -> dict:
    auth = require_project_write(request)
    try:
        asset = AssetRegistrationService(get_repository(request)).update(
            project_id=auth.project_id,
            asset_id=asset_id,
            collections=body.collections,
            scan_mode=body.scan_mode,
            line_scan_axis=body.line_scan_axis,
            source_foreground_polarity=body.source_foreground_polarity,
            actor_user_id=auth.user_id,
            actor_username=auth.username,
        )
    except AssetRegistrationConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if asset is None:
        raise _missing()
    return {"asset": asset}


@router.delete("/assets/{asset_id}/registration", response_model=AssetRegistrationRemoved)
def delete_registration(request: Request, asset_id: UUID) -> dict:
    auth = require_project_write(request)
    try:
        result = AssetRegistrationService(get_repository(request)).remove(
            project_id=auth.project_id, asset_id=asset_id,
            actor_user_id=auth.user_id, actor_username=auth.username,
        )
    except AssetRegistrationConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if result is None:
        raise _missing()
    return result


@router.post("/assets/{asset_id}/registration/restore", response_model=AssetRegistrationResponse)
def restore_registration(request: Request, asset_id: UUID) -> dict:
    auth = require_project_write(request)
    try:
        asset = AssetRegistrationService(get_repository(request)).restore(
            project_id=auth.project_id,
            asset_id=asset_id,
            actor_user_id=auth.user_id,
            actor_username=auth.username,
        )
    except AssetRegistrationConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if asset is None:
        raise _missing()
    return {"asset": asset}


@router.post(
    "/assets/{asset_id}/registration/context-correction",
    status_code=201,
    response_model=AssetContextCorrectionResponse,
)
def correct_registration_context(
    request: Request,
    asset_id: UUID,
    body: AssetContextCorrectionRequest,
) -> dict:
    """Create an audited successor for immutable, incorrectly registered facts."""
    auth = require_project_write(request)
    service = AssetRegistrationService(get_repository(request))
    canonical_input = service.correction_input(asset_id=asset_id, **body.model_dump())
    try:
        replay = service.correction_replay(
            project_id=auth.project_id,
            request_id=body.request_id,
            canonical_input=canonical_input,
        )
    except AssetRegistrationConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if replay is not None:
        return replay

    registered = service.get(project_id=auth.project_id, asset_id=asset_id)
    if registered is None:
        raise _missing()
    try:
        before = service.source_revision(path=registered["path"], kind=registered["kind"])
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Registered source path was not found.") from exc
    except OSError as exc:
        raise HTTPException(status_code=409, detail="Registered source could not be inspected.") from exc

    analyzed = _single_asset(request, SourcePreviewRequest(
        source_path=registered["path"], kind=registered["kind"],
    ))
    try:
        after = service.source_revision(path=analyzed.path, kind=analyzed.kind)
    except (FileNotFoundError, OSError) as exc:
        raise HTTPException(
            status_code=409,
            detail="Source changed or disappeared during verification; try the correction again.",
        ) from exc
    if before != after:
        raise HTTPException(
            status_code=409,
            detail="Source changed during verification; try the correction again.",
        )
    try:
        corrected = service.correct_context(
            project_id=auth.project_id,
            asset_id=asset_id,
            request_id=body.request_id,
            canonical_input=canonical_input,
            verified_asset=analyzed.as_dict(),
            verified_revision=after,
            actor_user_id=auth.user_id,
            actor_username=auth.username,
        )
    except AssetRegistrationConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if corrected is None:
        raise _missing()
    return corrected
