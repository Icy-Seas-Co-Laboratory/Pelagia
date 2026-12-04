from __future__ import annotations

import hashlib
import uuid
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from ...domain import AssetKind, PipelineStage, PlannedRun, RawAssetManifest, RunManifest, normalize_collections
from ...processing.ingest_analysis import analyze_ingest_path
from ...processing.ingest import is_interchange_dataset

try:
    from fastapi import APIRouter, HTTPException, Request
    from pydantic import BaseModel, Field, field_validator
except ImportError:  # pragma: no cover
    APIRouter = None  # type: ignore


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


if APIRouter is not None:
    from ..auth import require_project_write
    from ...services.project_settings import resolve_project_storage_settings
    from ...services.job_commands import ExtractFramesCommand
    from ...services.pipeline import PipelineService
    from ...processing.codec_registry import normalize_image_encoding
    from ._common import as_response, get_context, get_repository

    def _canonical_ingestion_metadata(value: dict[str, Any] | None) -> dict[str, Any]:
        metadata = dict(value or {})
        geometry = metadata.get("line_scan_geometry")
        if geometry is None:
            return metadata
        if not isinstance(geometry, dict):
            raise ValueError("metadata.line_scan_geometry must be an object.")
        axis = str(geometry.get("scan_axis", geometry.get("axis", ""))).strip().lower()
        if axis not in {"x", "y"}:
            raise ValueError(
                "metadata.line_scan_geometry.scan_axis must be either 'x' or 'y'."
            )
        metadata["line_scan_geometry"] = {"scan_axis": axis}
        return metadata

    class CreateInterchangeRequest(BaseModel):
        source_path: str = Field(min_length=1)
        output_path: str = Field(min_length=1)
        title: str | None = None
        description: str = ""
        stream: str = Field(default="camera", min_length=1)
        recursive: bool = False
        shard_target_size: str = "10GB"
        jpeg_quality: int = Field(default=90, ge=1, le=100)
        jpeg_subsampling: Literal["444", "422", "420"] = "444"
        grayscale: bool = False
        source_file_boundary: bool = False
        generate_previews: bool = True

    class QueueVideoRequest(BaseModel):
        source_path: str
        n_tile: int | None = None
        image_encoding: str | None = None
        image_quality: int | None = None
        generate_backgrounds: bool | None = None
        generate_flatfield_profiles: bool | None = None
        flatfield_axis: int | None = None
        background_window_stride: int | None = None
        background_window_width: int | None = None
        flatfield_window_stride: int | None = None
        flatfield_window_width: int | None = None
        background_encoding: str | None = None
        background_quality: int | None = None
        adaptive_background_subtraction: bool | None = None
        adaptive_background_period: int | None = None
        apply_mask: bool | None = None
        mask_path: str | None = None
        enqueue_segment: bool = False
        roi_padding: int | None = None
        roi_encoding: str | None = None
        collections: str | list[str] | None = None
        run_id: str | None = None
        asset_id: str | None = None
        run_key: str | None = None
        instrument: str = "api"
        compute_checksum: bool = False
        metadata: dict[str, Any] = Field(default_factory=dict)
        source_foreground_polarity: Literal["dark", "bright"] | None = None

        @field_validator("metadata")
        @classmethod
        def _validate_metadata(cls, value: dict[str, Any]) -> dict[str, Any]:
            return _canonical_ingestion_metadata(value)

    class AnalyzeIngestionRequest(BaseModel):
        source_path: str
        kind: str = "auto"
        recursive: bool = False
        compute_checksum: bool = False
        collections: str | list[str] | None = None
        n_tile: int | None = None
        image_encoding: str | None = None
        image_quality: int | None = None
        generate_backgrounds: bool | None = None
        generate_flatfield_profiles: bool | None = None
        flatfield_axis: int | None = None
        background_window_stride: int | None = None
        background_window_width: int | None = None
        flatfield_window_stride: int | None = None
        flatfield_window_width: int | None = None
        background_encoding: str | None = None
        background_quality: int | None = None
        metadata: dict[str, Any] = Field(default_factory=dict)

        @field_validator("metadata")
        @classmethod
        def _validate_metadata(cls, value: dict[str, Any]) -> dict[str, Any]:
            return _canonical_ingestion_metadata(value)

    class IngestionAssetRequest(BaseModel):
        asset_id: str | None = None
        filename: str | None = None
        path: str
        kind: str
        size_bytes: int | None = None
        checksum: str | None = None
        checksum_status: str | None = None
        collections: str | list[str] | None = None
        media_count: int | None = None
        metadata: dict[str, Any] = Field(default_factory=dict)
        source_foreground_polarity: Literal["dark", "bright"] | None = None
        n_tile: int | None = None
        image_encoding: str | None = None
        image_quality: int | None = None
        generate_backgrounds: bool | None = None
        generate_flatfield_profiles: bool | None = None
        flatfield_axis: int | None = None
        background_window_stride: int | None = None
        background_window_width: int | None = None
        flatfield_window_stride: int | None = None
        flatfield_window_width: int | None = None
        background_encoding: str | None = None
        background_quality: int | None = None
        recursive: bool | None = None
        adaptive_background_subtraction: bool | None = None
        adaptive_background_period: int | None = None
        apply_mask: bool | None = None
        mask_path: str | None = None
        enqueue_segment: bool | None = None
        roi_padding: int | None = None
        roi_encoding: str | None = None

        @field_validator("metadata")
        @classmethod
        def _validate_metadata(cls, value: dict[str, Any]) -> dict[str, Any]:
            return _canonical_ingestion_metadata(value)

        @field_validator("kind")
        @classmethod
        def _validate_kind(cls, value: str) -> str:
            normalized = str(value).lower()
            if normalized not in {
                AssetKind.VIDEO.value,
                AssetKind.IMAGE_SEQUENCE.value,
                AssetKind.INTERCHANGE.value,
            }:
                raise ValueError("kind must be one of: video, image_sequence, interchange.")
            return normalized

    class QueueAssetsRequest(BaseModel):
        assets: list[IngestionAssetRequest]
        run_id: str | None = None
        run_key: str | None = None
        instrument: str = "api"
        source_path: str | None = None
        source_type: str | None = None
        metadata: dict[str, Any] = Field(default_factory=dict)
        n_tile: int | None = None
        image_encoding: str | None = None
        image_quality: int | None = None
        generate_backgrounds: bool | None = None
        generate_flatfield_profiles: bool | None = None
        flatfield_axis: int | None = None
        background_window_stride: int | None = None
        background_window_width: int | None = None
        flatfield_window_stride: int | None = None
        flatfield_window_width: int | None = None
        background_encoding: str | None = None
        background_quality: int | None = None
        adaptive_background_subtraction: bool | None = None
        adaptive_background_period: int | None = None
        apply_mask: bool | None = None
        mask_path: str | None = None
        enqueue_segment: bool = False
        roi_padding: int | None = None
        roi_encoding: str | None = None

    router = APIRouter(prefix="/ingestion", tags=["ingestion"])

    def _is_relative_to(path: Path, root: Path) -> bool:
        try:
            path.relative_to(root)
            return True
        except ValueError:
            return False

    def _configured_import_roots(request: Request) -> list[Path]:
        config = request.app.state.context.config
        browser = config.file_browser
        roots = [browser.root_path_import_dir, *browser.allowed_root_paths]
        resolved: list[Path] = []
        seen: set[str] = set()
        for root in roots:
            path = Path(root).expanduser().resolve()
            key = str(path)
            if key in seen:
                continue
            seen.add(key)
            resolved.append(path)
        return resolved

    def _resolve_allowed_import_path(request: Request, source_path: str) -> Path:
        resolved = Path(source_path).expanduser().resolve()
        roots = _configured_import_roots(request)
        if not roots:
            return resolved
        for root in roots:
            if resolved == root or _is_relative_to(resolved, root):
                return resolved
        raise HTTPException(
            status_code=403,
            detail="Source path is outside the configured import roots.",
        )

    def _checksum_for_asset(path: Path, *, compute_checksum: bool, provided_checksum: str | None = None) -> tuple[str, str]:
        if provided_checksum:
            return provided_checksum, "provided"
        stat = path.stat()
        if compute_checksum and path.is_file():
            return f"sha256:{_sha256_file(path)}", "computed"
        return f"uncomputed:size={stat.st_size}:mtime_ns={stat.st_mtime_ns}", "deferred"

    def _normalize_image_encoding(value: str | None) -> str | None:
        if value is None:
            return None
        try:
            return normalize_image_encoding(value)
        except ValueError:
            raise HTTPException(status_code=422, detail="image_encoding must be one of: zstd, jpg, jxl, jxs, png, raw.")

    def _normalize_image_quality(value: int | None, default: int) -> int:
        quality = int(default if value is None else value)
        if quality < 0 or quality > 100:
            raise HTTPException(status_code=422, detail="image_quality must be between 0 and 100.")
        return quality

    def _validate_background_windows(stride: int, width: int) -> None:
        if stride < 1 or width < 1 or stride > width:
            raise HTTPException(
                status_code=422,
                detail="background_window_stride and background_window_width must be positive integers with stride no larger than width.",
            )

    def _validate_flatfield_axis(value: int) -> int:
        axis = int(value)
        if axis not in {0, 1}:
            raise HTTPException(status_code=422, detail="flatfield_axis must be 0 or 1.")
        return axis

    def _require_full_frame_ingest(n_tile: int | None) -> int:
        """Resolve retired tiling independently of legacy configuration values."""
        if n_tile is None:
            return 1
        if int(n_tile) != 1:
            raise HTTPException(
                status_code=422,
                detail="n_tile must be 1; input-frame tiling has been retired.",
            )
        return 1

    def _resolved_ingest_defaults(
        request: Request,
        *,
        project_id: str | None = None,
        n_tile: int | None = None,
        image_encoding: str | None = None,
        image_quality: int | None = None,
    ) -> dict[str, Any]:
        defaults = request.app.state.context.config.processing
        ingest_defaults = defaults.video_ingest
        preprocessing_defaults = defaults.preprocessing
        flatfield_defaults = defaults.flatfield
        roi_recording_defaults = defaults.roi_recording
        storage_settings = resolve_project_storage_settings(
            request.app.state.context,
            project_id,
            frame_encoding=image_encoding,
            frame_quality=image_quality,
        )
        return {
            "n_tile": _require_full_frame_ingest(n_tile),
            "image_encoding": storage_settings.frame_encoding,
            "image_quality": storage_settings.frame_quality,
            "adaptive_background_subtraction": preprocessing_defaults.adaptive_background_subtraction,
            "adaptive_background_period": preprocessing_defaults.adaptive_background_period,
            "apply_mask": preprocessing_defaults.apply_mask,
            "mask_path": preprocessing_defaults.mask_path,
            "roi_padding": roi_recording_defaults.padding,
            "roi_encoding": None,
            **storage_settings.roi_policy_payload(),
            "generate_backgrounds": preprocessing_defaults.background_correction,
            "generate_flatfield_profiles": (
                flatfield_defaults.flatfield_correction
                and not preprocessing_defaults.background_correction
            ),
            "flatfield_axis": flatfield_defaults.flatfield_axis,
            "background_window_stride": preprocessing_defaults.background_window_stride,
            "background_window_width": preprocessing_defaults.background_window_width,
            "flatfield_window_stride": flatfield_defaults.background_window_stride,
            "flatfield_window_width": flatfield_defaults.background_window_width,
            "background_encoding": "zstd",
            "background_quality": storage_settings.frame_quality,
        }

    def _job_payload_for_asset(
        request: Request,
        asset: IngestionAssetRequest,
        *,
        global_body: QueueAssetsRequest | QueueVideoRequest,
        project_id: str | None,
        collections: list[str],
        checksum_status: str,
    ) -> dict[str, Any]:
        defaults = _resolved_ingest_defaults(
            request,
            project_id=project_id,
            n_tile=getattr(global_body, "n_tile", None),
            image_encoding=getattr(global_body, "image_encoding", None),
            image_quality=getattr(global_body, "image_quality", None),
        )
        if asset.n_tile is not None:
            n_tile = asset.n_tile
        elif asset.kind == AssetKind.INTERCHANGE.value and getattr(global_body, "n_tile", None) is None:
            n_tile = 1
        else:
            n_tile = defaults["n_tile"]
        image_encoding = _normalize_image_encoding(asset.image_encoding) or defaults["image_encoding"]
        image_quality = _normalize_image_quality(asset.image_quality, defaults["image_quality"])
        background_encoding = _normalize_image_encoding(
            asset.background_encoding
            if asset.background_encoding is not None
            else getattr(global_body, "background_encoding", None)
        ) or defaults["background_encoding"]
        background_quality = _normalize_image_quality(
            asset.background_quality
            if asset.background_quality is not None
            else getattr(global_body, "background_quality", None),
            defaults["background_quality"],
        )
        adaptive_background_period = (
            asset.adaptive_background_period
            if asset.adaptive_background_period is not None
            else (
                getattr(global_body, "adaptive_background_period", None)
                if getattr(global_body, "adaptive_background_period", None) is not None
                else defaults["adaptive_background_period"]
            )
        )
        _require_full_frame_ingest(n_tile)
        if adaptive_background_period < 1:
            raise HTTPException(status_code=422, detail="adaptive_background_period must be >= 1.")

        def resolve_option(asset_value: Any, body_name: str, default_name: str) -> Any:
            if asset_value is not None:
                return asset_value
            body_value = getattr(global_body, body_name, None)
            if body_value is not None:
                return body_value
            return defaults[default_name]

        interchange_fast_defaults = asset.kind == AssetKind.INTERCHANGE.value
        generate_backgrounds = (
            False
            if interchange_fast_defaults
            and asset.generate_backgrounds is None
            and getattr(global_body, "generate_backgrounds", None) is None
            else bool(resolve_option(asset.generate_backgrounds, "generate_backgrounds", "generate_backgrounds"))
        )
        requested_flatfield_profiles = (
            asset.generate_flatfield_profiles
            if asset.generate_flatfield_profiles is not None
            else getattr(global_body, "generate_flatfield_profiles", None)
        )
        generate_flatfield_profiles = (
            False
            if interchange_fast_defaults and requested_flatfield_profiles is None
            else bool(requested_flatfield_profiles)
            if requested_flatfield_profiles is not None
            else bool(defaults["generate_flatfield_profiles"] and not generate_backgrounds)
        )
        flatfield_axis = _validate_flatfield_axis(
            resolve_option(asset.flatfield_axis, "flatfield_axis", "flatfield_axis")
        )

        background_window_stride = int(
            resolve_option(
                asset.background_window_stride,
                "background_window_stride",
                "background_window_stride",
            )
        )
        background_window_width = int(
            resolve_option(
                asset.background_window_width,
                "background_window_width",
                "background_window_width",
            )
        )
        flatfield_window_stride = int(
            resolve_option(
                asset.flatfield_window_stride,
                "flatfield_window_stride",
                "flatfield_window_stride",
            )
        )
        flatfield_window_width = int(
            resolve_option(
                asset.flatfield_window_width,
                "flatfield_window_width",
                "flatfield_window_width",
            )
        )
        _validate_background_windows(background_window_stride, background_window_width)
        _validate_background_windows(flatfield_window_stride, flatfield_window_width)

        return ExtractFramesCommand.from_payload({
            "source_path": str(Path(asset.path).expanduser().resolve()),
            "kind": asset.kind,
            "n_tile": n_tile,
            "recursive": bool(asset.recursive) if asset.recursive is not None else False,
            "adaptive_background_subtraction": resolve_option(
                asset.adaptive_background_subtraction,
                "adaptive_background_subtraction",
                "adaptive_background_subtraction",
            ),
            "adaptive_background_period": adaptive_background_period,
            "apply_mask": resolve_option(asset.apply_mask, "apply_mask", "apply_mask"),
            "mask_path": resolve_option(asset.mask_path, "mask_path", "mask_path"),
            "enqueue_segment": (
                getattr(global_body, "enqueue_segment", False)
                if asset.enqueue_segment is None
                else asset.enqueue_segment
            ),
            "padding": resolve_option(asset.roi_padding, "roi_padding", "roi_padding"),
            "roi_encoding": resolve_option(asset.roi_encoding, "roi_encoding", "roi_encoding"),
            "small_roi_encoding": defaults["small_roi_encoding"],
            "large_roi_encoding": defaults["large_roi_encoding"],
            "large_roi_min_pixels": defaults["large_roi_min_pixels"],
            "roi_quality": defaults["roi_quality"],
            "mask_encoding": defaults["mask_encoding"],
            "generate_backgrounds": generate_backgrounds,
            "generate_flatfield_profiles": generate_flatfield_profiles,
            "flatfield_axis": flatfield_axis,
            "background_window_stride": background_window_stride,
            "background_window_width": background_window_width,
            "flatfield_window_stride": flatfield_window_stride,
            "flatfield_window_width": flatfield_window_width,
            "background_encoding": background_encoding,
            "background_quality": background_quality,
            "collections": collections,
            "checksum_status": checksum_status,
            "metadata": {
                **dict(asset.metadata or {}),
                "kvstore_encoding": image_encoding,
                "array_encoding": image_encoding,
                "kvstore_quality": image_quality,
                "array_quality": image_quality,
            },
        }).to_payload()

    @router.post("/analyze")
    def analyze_ingestion_source(request: Request, body: AnalyzeIngestionRequest) -> dict:
        auth = require_project_write(request)
        source_path = _resolve_allowed_import_path(request, body.source_path)
        if not source_path.exists():
            raise HTTPException(status_code=404, detail=f"Source path {str(source_path)!r} was not found.")
        try:
            assets = analyze_ingest_path(
                source_path,
                kind=body.kind,
                recursive=body.recursive,
                collections=body.collections,
                compute_checksum=body.compute_checksum,
                metadata=body.metadata,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=f"Source path {str(exc)!r} was not found.") from exc
        defaults = _resolved_ingest_defaults(
            request,
            project_id=auth.project_id,
            n_tile=body.n_tile,
            image_encoding=body.image_encoding,
            image_quality=body.image_quality,
        )
        generate_backgrounds = (
            defaults["generate_backgrounds"]
            if body.generate_backgrounds is None
            else bool(body.generate_backgrounds)
        )
        generate_flatfield_profiles = (
            bool(body.generate_flatfield_profiles)
            if body.generate_flatfield_profiles is not None
            else bool(defaults["generate_flatfield_profiles"] and not generate_backgrounds)
        )
        defaults.update(
            {
                "generate_backgrounds": generate_backgrounds,
                "generate_flatfield_profiles": generate_flatfield_profiles,
                "flatfield_axis": (
                    defaults["flatfield_axis"]
                    if body.flatfield_axis is None
                    else _validate_flatfield_axis(body.flatfield_axis)
                ),
                "background_window_stride": (
                    defaults["background_window_stride"]
                    if body.background_window_stride is None
                    else body.background_window_stride
                ),
                "background_window_width": (
                    defaults["background_window_width"]
                    if body.background_window_width is None
                    else body.background_window_width
                ),
                "flatfield_window_stride": (
                    defaults["flatfield_window_stride"]
                    if body.flatfield_window_stride is None
                    else body.flatfield_window_stride
                ),
                "flatfield_window_width": (
                    defaults["flatfield_window_width"]
                    if body.flatfield_window_width is None
                    else body.flatfield_window_width
                ),
                "background_encoding": (
                    _normalize_image_encoding(body.background_encoding)
                    or defaults["background_encoding"]
                ),
                "background_quality": _normalize_image_quality(
                    body.background_quality,
                    defaults["background_quality"],
                ),
            }
        )
        _validate_background_windows(
            int(defaults["background_window_stride"]),
            int(defaults["background_window_width"]),
        )
        _validate_background_windows(
            int(defaults["flatfield_window_stride"]),
            int(defaults["flatfield_window_width"]),
        )
        asset_payloads = [asset.as_dict() for asset in assets]
        interchange_only = bool(asset_payloads) and all(
            asset["kind"] == AssetKind.INTERCHANGE.value for asset in asset_payloads
        )
        if interchange_only and body.generate_backgrounds is None:
            defaults["generate_backgrounds"] = False
        if interchange_only and body.generate_flatfield_profiles is None:
            defaults["generate_flatfield_profiles"] = False
        return as_response(
            {
                "source_path": str(source_path),
                "kind": body.kind,
                "recursive": body.recursive,
                "asset_count": len(asset_payloads),
                "assets": asset_payloads,
                "defaults": defaults,
                "suggested_ingestion_request": {
                    "source_path": str(source_path),
                    "assets": asset_payloads,
                    "n_tile": defaults["n_tile"],
                    "image_encoding": defaults["image_encoding"],
                    "image_quality": defaults["image_quality"],
                    "adaptive_background_subtraction": defaults["adaptive_background_subtraction"],
                    "adaptive_background_period": defaults["adaptive_background_period"],
                    "apply_mask": defaults["apply_mask"],
                    "mask_path": defaults["mask_path"],
                    "roi_padding": defaults["roi_padding"],
                    "roi_encoding": defaults["roi_encoding"],
                    "small_roi_encoding": defaults["small_roi_encoding"],
                    "large_roi_encoding": defaults["large_roi_encoding"],
                    "large_roi_min_pixels": defaults["large_roi_min_pixels"],
                    "roi_quality": defaults["roi_quality"],
                    "mask_encoding": defaults["mask_encoding"],
                    "generate_backgrounds": defaults["generate_backgrounds"],
                    "generate_flatfield_profiles": defaults["generate_flatfield_profiles"],
                    "flatfield_axis": defaults["flatfield_axis"],
                    "background_window_stride": defaults["background_window_stride"],
                    "background_window_width": defaults["background_window_width"],
                    "flatfield_window_stride": defaults["flatfield_window_stride"],
                    "flatfield_window_width": defaults["flatfield_window_width"],
                    "background_encoding": defaults["background_encoding"],
                    "background_quality": defaults["background_quality"],
                },
            }
        )

    @router.post("/assets")
    def queue_asset_ingestion(request: Request, body: QueueAssetsRequest) -> dict:
        if not body.assets:
            raise HTTPException(status_code=422, detail="Provide at least one asset.")
        repository = get_repository(request)
        auth = require_project_write(request)
        run_id = body.run_id or str(uuid.uuid4())
        first_path = Path(body.assets[0].path).expanduser().resolve()
        run_key = body.run_key or f"assets:{first_path.stem}:{uuid.uuid4().hex[:12]}"
        run_source_path = body.source_path or str(first_path.parent if len(body.assets) == 1 else first_path)
        run_source_type = body.source_type or (
            body.assets[0].kind if len({asset.kind for asset in body.assets}) == 1 else "mixed"
        )

        manifests: list[RawAssetManifest] = []
        resolved_assets: list[tuple[IngestionAssetRequest, str, list[str], str]] = []
        for asset in body.assets:
            path = _resolve_allowed_import_path(request, asset.path)
            if not path.exists():
                raise HTTPException(status_code=404, detail=f"Source asset path {str(path)!r} was not found.")
            if asset.kind == AssetKind.VIDEO.value and not path.is_file():
                raise HTTPException(status_code=422, detail=f"Video asset path must be a file: {str(path)!r}.")
            if asset.kind == AssetKind.IMAGE_SEQUENCE.value and not path.is_dir():
                raise HTTPException(status_code=422, detail=f"Image sequence asset path must be a folder: {str(path)!r}.")
            if asset.kind == AssetKind.INTERCHANGE.value and not is_interchange_dataset(path):
                raise HTTPException(
                    status_code=422,
                    detail=f"Interchange asset path must be a complete pelagia_interchange dataset: {str(path)!r}.",
                )
            if asset.size_bytes is not None:
                stat_size = asset.size_bytes
            elif asset.kind == AssetKind.INTERCHANGE.value:
                from pelagia_interchange import Dataset

                stat_size = int(Dataset.open(path).manifest_summary()["declared_data_bytes"])
            else:
                stat_size = path.stat().st_size if path.is_file() else sum(item.stat().st_size for item in path.rglob("*") if item.is_file())
            checksum, checksum_status = _checksum_for_asset(
                path,
                compute_checksum=False,
                provided_checksum=asset.checksum,
            )
            if asset.checksum_status:
                checksum_status = asset.checksum_status
            collections = normalize_collections(asset.collections)
            metadata = dict(asset.metadata or {})
            if asset.source_foreground_polarity is not None:
                metadata["source_foreground_polarity"] = asset.source_foreground_polarity
            metadata["project_id"] = auth.project_id
            metadata.setdefault("api_endpoint", "POST /ingestion/assets")
            metadata.setdefault("collections", collections)
            metadata.setdefault("checksum_status", checksum_status)
            manifest = RawAssetManifest(
                asset_id=asset.asset_id or str(uuid.uuid4()),
                filename=asset.filename or path.name,
                path=str(path),
                kind=AssetKind(asset.kind),
                size_bytes=asset.size_bytes if asset.size_bytes is not None else stat_size,
                checksum=checksum,
                collections=collections,
                media_count=asset.media_count if asset.media_count is not None else int(metadata.get("source_frame_count") or 1),
                metadata=metadata,
            )
            manifests.append(manifest)
            resolved_assets.append((asset, manifest.asset_id, collections, checksum_status))

        planned_run = PlannedRun(
            manifest=RunManifest(
                run_id=run_id,
                run_key=run_key,
                instrument=body.instrument,
                source_path=run_source_path,
                source_type=run_source_type,
                created_at=datetime.now(timezone.utc),
                metadata={
                    **dict(body.metadata or {}),
                    "project_id": auth.project_id,
                    "api_endpoint": "POST /ingestion/assets",
                    "asset_count": len(manifests),
                },
                assets=manifests,
            )
        )
        registration = repository.register_planned_run(planned_run, project_id=auth.project_id)
        jobs = []
        for asset, asset_id, collections, checksum_status in resolved_assets:
            payload = _job_payload_for_asset(
                request,
                asset,
                global_body=body,
                project_id=auth.project_id,
                collections=collections,
                checksum_status=checksum_status,
            )
            shard_payloads = [payload]
            if asset.kind == AssetKind.INTERCHANGE.value:
                from pelagia_interchange import Dataset

                dataset = Dataset.open(Path(asset.path).expanduser().resolve())
                shard_payloads = []
                next_frame_index = 1
                for shard in dataset.manifest.shards:
                    shard_payloads.append({
                        **payload,
                        "interchange_dataset_uuid": dataset.manifest.dataset_uuid,
                        "interchange_shard_uuid": str(shard["shard_uuid"]),
                        "interchange_shard_start_index": next_frame_index,
                        "interchange_shard_frame_count": int(shard["frame_count"]),
                    })
                    next_frame_index += int(shard["frame_count"])
                if not shard_payloads:
                    shard_payloads = [payload]
            for shard_payload in shard_payloads:
                job = PipelineService(get_context(request)).queue(
                    PipelineStage.EXTRACT_FRAMES,
                    project_id=auth.project_id,
                    run_id=run_id,
                    asset_id=asset_id,
                    payload=shard_payload,
                    summary=f"extract_frames queued for {Path(asset.path).name}"
                    + (f" shard {shard_payload['interchange_shard_uuid']}" if "interchange_shard_uuid" in shard_payload else ""),
                    submitted_by_user_id=auth.user_id,
                    submitted_by_username=auth.username,
                )
                jobs.append(job)

        return as_response(
            {
                "run_id": run_id,
                "run_key": run_key,
                "asset_count": len(manifests),
                "assets": [asdict(manifest) for manifest in manifests],
                "registration": registration,
                "jobs": jobs,
            }
        )

    @router.post("/interchange")
    def queue_interchange(request: Request, body: CreateInterchangeRequest) -> dict:
        auth = require_project_write(request)
        source = _resolve_allowed_import_path(request, body.source_path)
        output = _resolve_allowed_import_path(request, body.output_path)
        if not source.is_dir():
            raise HTTPException(status_code=400, detail="Source must be an existing video directory.")
        if output == source or source in output.parents or output in source.parents:
            raise HTTPException(status_code=400, detail="Source and output directories must not overlap.")
        if output.exists():
            raise HTTPException(status_code=400, detail="Output path already exists; choose a new path.")
        if not output.parent.is_dir():
            raise HTTPException(status_code=400, detail="Output parent directory does not exist.")
        payload = body.model_dump()
        payload.update(source_path=str(source), output_path=str(output))
        job = PipelineService(get_context(request)).queue(
            PipelineStage.INTERCHANGE_CREATE, project_id=auth.project_id, payload=payload,
            max_attempts=1, summary=f"Create interchange: {output.name}",
            submitted_by_user_id=auth.user_id, submitted_by_username=auth.username,
        )
        return as_response({"job": job})

    @router.post("/videos")
    def queue_video_ingestion(request: Request, body: QueueVideoRequest) -> dict:
        repository = get_repository(request)
        auth = require_project_write(request)
        defaults = _resolved_ingest_defaults(
            request,
            project_id=auth.project_id,
            n_tile=body.n_tile,
            image_encoding=body.image_encoding,
            image_quality=body.image_quality,
        )
        processing_defaults = request.app.state.context.config.processing
        preprocessing_defaults = processing_defaults.preprocessing
        roi_recording_defaults = processing_defaults.roi_recording
        n_tile = defaults["n_tile"]
        image_encoding = defaults["image_encoding"]
        image_quality = defaults["image_quality"]
        generate_backgrounds = (
            defaults["generate_backgrounds"]
            if body.generate_backgrounds is None
            else body.generate_backgrounds
        )
        generate_flatfield_profiles = (
            bool(body.generate_flatfield_profiles)
            if body.generate_flatfield_profiles is not None
            else bool(defaults["generate_flatfield_profiles"] and not generate_backgrounds)
        )
        flatfield_axis = _validate_flatfield_axis(
            defaults["flatfield_axis"] if body.flatfield_axis is None else body.flatfield_axis
        )
        background_window_stride = (
            defaults["background_window_stride"]
            if body.background_window_stride is None
            else body.background_window_stride
        )
        background_window_width = (
            defaults["background_window_width"]
            if body.background_window_width is None
            else body.background_window_width
        )
        flatfield_window_stride = (
            defaults["flatfield_window_stride"]
            if body.flatfield_window_stride is None
            else body.flatfield_window_stride
        )
        flatfield_window_width = (
            defaults["flatfield_window_width"]
            if body.flatfield_window_width is None
            else body.flatfield_window_width
        )
        background_encoding = (
            _normalize_image_encoding(body.background_encoding)
            or defaults["background_encoding"]
        )
        background_quality = _normalize_image_quality(
            body.background_quality,
            defaults["background_quality"],
        )
        _validate_background_windows(
            int(background_window_stride),
            int(background_window_width),
        )
        _validate_background_windows(
            int(flatfield_window_stride),
            int(flatfield_window_width),
        )
        adaptive_background_subtraction = (
            preprocessing_defaults.adaptive_background_subtraction
            if body.adaptive_background_subtraction is None
            else body.adaptive_background_subtraction
        )
        adaptive_background_period = (
            preprocessing_defaults.adaptive_background_period
            if body.adaptive_background_period is None
            else body.adaptive_background_period
        )
        apply_mask = preprocessing_defaults.apply_mask if body.apply_mask is None else body.apply_mask
        mask_path = preprocessing_defaults.mask_path if body.mask_path is None else body.mask_path
        roi_padding = (
            roi_recording_defaults.padding
            if body.roi_padding is None
            else body.roi_padding
        )
        roi_encoding = body.roi_encoding
        _require_full_frame_ingest(n_tile)
        if adaptive_background_period < 1:
            raise HTTPException(status_code=422, detail="adaptive_background_period must be >= 1.")

        source_path = Path(body.source_path).expanduser().resolve()
        if not source_path.exists() or not source_path.is_file():
            raise HTTPException(
                status_code=404,
                detail=f"Source video {str(source_path)!r} was not found.",
            )

        run_id = body.run_id or str(uuid.uuid4())
        asset_id = body.asset_id or str(uuid.uuid4())
        run_key = body.run_key or f"video:{source_path.stem}:{uuid.uuid4().hex[:12]}"
        collections = normalize_collections(body.collections)
        run_metadata = {
            "project_id": auth.project_id,
            "api_endpoint": "POST /ingestion/videos",
            "asset_count": 1,
        }
        stat = source_path.stat()
        if body.compute_checksum:
            checksum = f"sha256:{_sha256_file(source_path)}"
            checksum_status = "computed"
        else:
            checksum = f"uncomputed:size={stat.st_size}:mtime_ns={stat.st_mtime_ns}"
            checksum_status = "deferred"
        asset_metadata = dict(body.metadata)
        if body.source_foreground_polarity is not None:
            asset_metadata["source_foreground_polarity"] = body.source_foreground_polarity
        asset_metadata["project_id"] = auth.project_id
        asset_metadata.setdefault("api_endpoint", "POST /ingestion/videos")
        asset_metadata.setdefault("collections", collections)
        asset_metadata.setdefault("checksum_status", checksum_status)

        planned_run = PlannedRun(
            manifest=RunManifest(
                run_id=run_id,
                run_key=run_key,
                instrument=body.instrument,
                source_path=str(source_path),
                source_type=AssetKind.VIDEO.value,
                created_at=datetime.now(timezone.utc),
                metadata=run_metadata,
                assets=[
                    RawAssetManifest(
                        asset_id=asset_id,
                        filename=source_path.name,
                        path=str(source_path),
                        kind=AssetKind.VIDEO,
                        size_bytes=stat.st_size,
                        checksum=checksum,
                        collections=collections,
                        metadata={
                            **asset_metadata,
                            "collections": collections,
                            "checksum_status": checksum_status,
                        },
                    )
                ],
            )
        )
        registration = repository.register_planned_run(planned_run, project_id=auth.project_id)
        job = PipelineService(get_context(request)).queue(
            PipelineStage.EXTRACT_FRAMES,
            project_id=auth.project_id,
            run_id=run_id,
            asset_id=asset_id,
            payload=ExtractFramesCommand.from_payload({
                "source_path": str(source_path),
                "n_tile": n_tile,
                "adaptive_background_subtraction": adaptive_background_subtraction,
                "adaptive_background_period": adaptive_background_period,
                "apply_mask": apply_mask,
                "mask_path": mask_path,
                "enqueue_segment": body.enqueue_segment,
                "metadata": {
                    **asset_metadata,
                    "kvstore_encoding": image_encoding,
                    "array_encoding": image_encoding,
                    "kvstore_quality": image_quality,
                    "array_quality": image_quality,
                },
                "padding": roi_padding,
                "roi_encoding": roi_encoding,
                "small_roi_encoding": defaults["small_roi_encoding"],
                "large_roi_encoding": defaults["large_roi_encoding"],
                "large_roi_min_pixels": defaults["large_roi_min_pixels"],
                "roi_quality": defaults["roi_quality"],
                "mask_encoding": defaults["mask_encoding"],
                "generate_backgrounds": generate_backgrounds,
                "generate_flatfield_profiles": generate_flatfield_profiles,
                "flatfield_axis": flatfield_axis,
                "background_window_stride": background_window_stride,
                "background_window_width": background_window_width,
                "flatfield_window_stride": flatfield_window_stride,
                "flatfield_window_width": flatfield_window_width,
                "background_encoding": background_encoding,
                "background_quality": background_quality,
                "collections": collections,
                "checksum_status": checksum_status,
            }).to_payload(),
            summary=f"extract_frames queued for {source_path.name}",
            submitted_by_user_id=auth.user_id,
            submitted_by_username=auth.username,
        )
        return as_response(
            {
                "run_id": run_id,
                "asset_id": asset_id,
                "run_key": run_key,
                "collections": collections,
                "checksum_status": checksum_status,
                "registration": registration,
                "job": job,
            }
        )
else:
    router = None
