"""Register one verified server-side source without scheduling extraction."""

from __future__ import annotations

from datetime import datetime, timezone
from itertools import islice
from os import scandir
from pathlib import Path
from stat import S_ISDIR, S_ISREG
from typing import Literal
from uuid import UUID, uuid5

try:
    from fastapi import APIRouter, HTTPException, Query, Request
    from pydantic import BaseModel, ConfigDict, Field, field_validator
except ImportError:  # pragma: no cover
    router = None
else:
    from ...domain import AssetKind, PlannedRun, RawAssetManifest, RunManifest
    from ...processing.ingest import list_image_frame_files
    from ...processing.ingest_analysis import AnalyzedAsset, analyze_ingest_path, discover_ingest_sources
    from ..auth import require_project_write
    from ._common import get_repository
    from .ingestion import _configured_import_roots, _is_relative_to, _resolve_allowed_import_path

    router = APIRouter(prefix="/imports", tags=["v2-imports"])
    _MAX_BROWSE_CHILDREN = 2_000

    class SourcePreviewRequest(BaseModel):
        model_config = ConfigDict(extra="forbid")
        source_path: str = Field(min_length=1, max_length=4096)
        kind: Literal["auto", "video", "image_sequence"] = "auto"

    class SourceRegistrationRequest(SourcePreviewRequest):
        request_id: UUID
        checksum: str = Field(min_length=71, max_length=71)

        @field_validator("checksum")
        @classmethod
        def validate_checksum(cls, value: str) -> str:
            if len(value) != 71 or not value.startswith("sha256:") or any(
                character not in "0123456789abcdef" for character in value[7:]
            ):
                raise ValueError("checksum must be a lowercase sha256:<64 hexadecimal characters> value.")
            return value

    class SourcePreview(BaseModel):
        filename: str
        kind: Literal["video", "image_sequence"]
        size_bytes: int = Field(ge=0)
        checksum: str
        checksum_status: Literal["computed"]
        media_count: int = Field(ge=0)
        warnings: list[str]

    class SourceRegistration(BaseModel):
        run_id: UUID
        asset_id: UUID
        job_count: Literal[0] = 0
        preview: SourcePreview

    class SourceBrowseRoot(BaseModel):
        label: str
        path: str

    class SourceBrowseEntry(BaseModel):
        name: str
        path: str
        is_directory: bool
        size_bytes: int | None = Field(default=None, ge=0)

    class SourceBrowsePage(BaseModel):
        directory: str | None
        parent_directory: str | None
        roots: list[SourceBrowseRoot]
        entries: list[SourceBrowseEntry]
        truncated: bool

    def _canonical_input(request: Request, body: SourceRegistrationRequest) -> dict[str, str]:
        source = _resolve_allowed_import_path(request, body.source_path)
        return {"request_id": str(body.request_id), "source_path": str(source), "kind": body.kind, "checksum": body.checksum}

    def _single_asset(request: Request, body: SourcePreviewRequest) -> AnalyzedAsset:
        source = _resolve_allowed_import_path(request, body.source_path)
        if not source.exists():
            raise HTTPException(status_code=404, detail="Source path was not found.")
        kind = body.kind
        try:
            if kind == "auto":
                discovered = discover_ingest_sources(source, recursive=False)
                if len(discovered) != 1:
                    raise ValueError("A source registration must resolve to exactly one source asset.")
                kind = discovered[0].kind
                source = _resolve_allowed_import_path(request, str(discovered[0].path))
            if kind not in {AssetKind.VIDEO.value, AssetKind.IMAGE_SEQUENCE.value}:
                raise ValueError("Source type must be video or image_sequence.")
            if kind == AssetKind.IMAGE_SEQUENCE.value:
                folder = source.parent if source.is_file() else source
                for child in list_image_frame_files(folder, recursive=False):
                    _resolve_allowed_import_path(request, str(child))
            [asset] = analyze_ingest_path(source, kind=kind, compute_checksum=True, recursive=False)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Source path was not found.") from exc
        if not asset.checksum.startswith("sha256:") or asset.checksum_status != "computed":
            raise HTTPException(status_code=422, detail="Source did not produce a server-computed SHA-256 checksum.")
        return asset

    def _preview(asset: AnalyzedAsset) -> SourcePreview:
        return SourcePreview(
            filename=asset.filename, kind=asset.kind, size_bytes=asset.size_bytes,
            checksum=asset.checksum, checksum_status="computed", media_count=asset.media_count,
            warnings=list(asset.warnings[:20]),
        )

    def _stored_replay(existing: dict, canonical_input: dict[str, str]) -> SourceRegistration | None:
        stored = dict(existing.get("metadata") or {}).get("source_registration")
        if not isinstance(stored, dict):
            return None
        if stored.get("input") != canonical_input:
            raise HTTPException(status_code=409, detail="request_id was already used with different source input.")
        try:
            return SourceRegistration.model_validate(stored["response"])
        except (KeyError, TypeError, ValueError) as exc:
            raise HTTPException(status_code=409, detail="request_id has an incompatible prior registration.") from exc

    def _lock(cursor, key: str) -> None:
        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (key,))

    @router.post("/preview", response_model=SourcePreview)
    def preview_source(request: Request, body: SourcePreviewRequest) -> SourcePreview:
        require_project_write(request)
        return _preview(_single_asset(request, body))

    def _browse_roots(request: Request) -> list[Path]:
        return [root for root in _configured_import_roots(request) if root.is_dir()]

    def _browse_root_label(root: Path) -> str:
        return root.name or str(root)

    def _is_visible_source(path: Path, root: Path) -> bool:
        return _is_relative_to(path, root) and not any(part.startswith(".") for part in path.relative_to(root).parts)

    @router.get("/browse", response_model=SourceBrowsePage)
    def browse_sources(
        request: Request,
        directory: str | None = Query(None, min_length=1, max_length=4096),
        limit: int = Query(100, ge=1, le=200),
    ) -> SourceBrowsePage:
        """List one configured import directory without scanning descendants."""
        require_project_write(request)
        roots = _browse_roots(request)
        root_models = [SourceBrowseRoot(label=_browse_root_label(root), path=str(root)) for root in roots]
        if directory is None:
            return SourceBrowsePage(
                directory=None,
                parent_directory=None,
                roots=root_models,
                entries=[],
                truncated=False,
            )

        try:
            resolved = _resolve_allowed_import_path(request, directory)
        except (OSError, RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail="Source browser directory is invalid.") from exc
        owning_root = max(
            (root for root in roots if _is_visible_source(resolved, root)),
            key=lambda root: len(root.parts), default=None,
        )
        if owning_root is None:
            raise HTTPException(status_code=403, detail="Directory is outside the visible import roots.")
        if not resolved.exists():
            raise HTTPException(status_code=404, detail="Directory was not found.")
        if not resolved.is_dir():
            raise HTTPException(status_code=422, detail="Source browser paths must be directories.")
        entries: list[SourceBrowseEntry] = []
        truncated = False
        try:
            with scandir(resolved) as children:
                for index, child in enumerate(islice(children, _MAX_BROWSE_CHILDREN + 1)):
                    if index == _MAX_BROWSE_CHILDREN:
                        truncated = True
                        break
                    if child.name.startswith("."):
                        continue
                    try:
                        target = Path(child.path).resolve()
                        if not _is_visible_source(target, owning_root):
                            continue
                        metadata = target.stat()
                    except (OSError, RuntimeError):
                        continue
                    is_directory = S_ISDIR(metadata.st_mode)
                    if is_directory or S_ISREG(metadata.st_mode):
                        entries.append(SourceBrowseEntry(
                            name=child.name, path=str(target), is_directory=is_directory,
                            size_bytes=None if is_directory else metadata.st_size,
                        ))
        except OSError as exc:
            raise HTTPException(status_code=404, detail="Directory could not be read.") from exc
        entries.sort(key=lambda entry: (not entry.is_directory, entry.name.casefold(), entry.name))
        parent = resolved.parent.resolve()
        return SourceBrowsePage(
            directory=str(resolved),
            parent_directory=str(parent) if resolved != owning_root and _is_relative_to(parent, owning_root) else None,
            roots=root_models,
            entries=entries[:limit],
            truncated=truncated or len(entries) > limit,
        )

    @router.post("", status_code=201, response_model=SourceRegistration)
    def register_source(request: Request, body: SourceRegistrationRequest) -> SourceRegistration:
        """Freeze a checked source into an acquisition run with no worker jobs."""
        auth = require_project_write(request)
        project_id = UUID(auth.project_id)
        run_id = uuid5(project_id, f"pelagia-source-registration:{body.request_id}")
        canonical_input = _canonical_input(request, body)
        repository = get_repository(request)

        # An exact retry is safe after the source has disappeared: only the
        # configured root check above runs before consulting the frozen reply.
        with repository.connect() as connection:
            with connection.cursor() as cursor:
                _lock(cursor, f"{project_id}:request:{body.request_id}")
                cursor.execute(
                    f"SELECT metadata FROM {repository.schema}.runs WHERE id = %s AND project_id = %s FOR UPDATE",
                    (run_id, project_id),
                )
                existing = cursor.fetchone()
                if existing is not None:
                    replay = _stored_replay(existing, canonical_input)
                    if replay is not None:
                        connection.commit()
                        return replay

        asset = _single_asset(request, body)
        if asset.checksum != body.checksum:
            raise HTTPException(status_code=409, detail="Source content changed since preview; preview it again before registering.")
        asset_id = uuid5(run_id, f"{asset.path}\0{asset.checksum}")
        fresh_reply = SourceRegistration(run_id=run_id, asset_id=asset_id, preview=_preview(asset))

        with repository.connect() as connection:
            with connection.cursor() as cursor:
                _lock(cursor, f"{project_id}:request:{body.request_id}")
                cursor.execute(
                    f"SELECT metadata FROM {repository.schema}.runs WHERE id = %s AND project_id = %s FOR UPDATE",
                    (run_id, project_id),
                )
                existing = cursor.fetchone()
                if existing is not None:
                    replay = _stored_replay(existing, canonical_input)
                    if replay is not None:
                        connection.commit()
                        return replay
                _lock(cursor, f"{project_id}:source:{asset.path}")
                cursor.execute(
                    f"SELECT assets.id FROM {repository.schema}.raw_assets assets "
                    "WHERE assets.project_id = %s AND assets.path = %s AND assets.checksum = %s LIMIT 1 FOR KEY SHARE",
                    (project_id, asset.path, asset.checksum),
                )
                if cursor.fetchone() is not None:
                    raise HTTPException(status_code=409, detail="This source path and checksum are already registered in the project.")
                manifest = RawAssetManifest(
                    asset_id=str(asset_id), filename=asset.filename, path=asset.path,
                    kind=AssetKind(asset.kind), size_bytes=asset.size_bytes, checksum=asset.checksum,
                    collections=asset.collections, media_count=asset.media_count,
                    metadata={**dict(asset.metadata), "checksum_status": asset.checksum_status,
                              "source_registration_request_id": str(body.request_id)},
                )
                repository.register_planned_run(
                    PlannedRun(manifest=RunManifest(
                        run_id=str(run_id), run_key=f"source-registration-{run_id}",
                        instrument="source-registration", source_path=asset.path, source_type=asset.kind,
                        created_at=datetime.now(timezone.utc),
                        metadata={
                            "project_id": auth.project_id, "api_endpoint": "POST /v2/imports",
                            "source_registration": {
                                "input": canonical_input,
                                "response": fresh_reply.model_dump(mode="json"),
                            },
                        },
                        assets=[manifest],
                    ), jobs=[]),
                    project_id=auth.project_id, _connection=connection,
                )
            connection.commit()
        return fresh_reply
