"""Register one verified server-side source without scheduling extraction."""

from __future__ import annotations

from datetime import datetime, timezone
from itertools import islice
from os import scandir, walk
from pathlib import Path
from stat import S_ISDIR, S_ISREG
from typing import Literal
from uuid import UUID, uuid5

try:
    from fastapi import APIRouter, HTTPException, Query, Request
    from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
except ImportError:  # pragma: no cover
    router = None
else:
    from ...domain import AssetKind, PlannedRun, RawAssetManifest, RunManifest, normalize_collections
    from ...processing.ingest import is_interchange_dataset, is_supported_image_file, is_supported_video_file, list_image_frame_files
    from ...processing.ingest_analysis import (
        BOUNDED_SOURCE_IDENTITY_SCHEME,
        AnalyzedAsset,
        analyze_image_asset,
        analyze_ingest_path,
        bounded_source_identity,
        discover_ingest_sources,
        is_bounded_source_identity,
    )
    from ..auth import require_project_write
    from ._common import get_repository
    from .ingestion import _configured_import_roots, _is_relative_to, _resolve_allowed_import_path

    router = APIRouter(prefix="/imports", tags=["v2-imports"])
    _MAX_BROWSE_CHILDREN = 2_000
    _MAX_DISCOVERED_SOURCES = 10_000
    _MAX_DISCOVERY_DIRECTORIES = 100_000

    def _is_legacy_full_sha256(value: str) -> bool:
        return len(value) == 71 and value.startswith("sha256:") and all(
            character in "0123456789abcdef" for character in value[7:]
        )

    class SourcePreviewRequest(BaseModel):
        model_config = ConfigDict(extra="forbid")
        source_path: str = Field(min_length=1, max_length=4096)
        kind: Literal["auto", "video", "image", "image_sequence"] = "auto"
        collections: list[str] | None = None
        scan_mode: Literal["area_scan", "line_scan"] | None = None
        line_scan_axis: Literal["x", "y"] | None = None
        source_foreground_polarity: Literal["dark", "bright"] | None = None

        @model_validator(mode="after")
        def validate_scan_context(self):
            if self.scan_mode == "line_scan" and self.line_scan_axis is None:
                raise ValueError("line_scan_axis is required when scan_mode is line_scan.")
            if self.scan_mode != "line_scan" and self.line_scan_axis is not None:
                raise ValueError("line_scan_axis is only valid when scan_mode is line_scan.")
            return self

    class SourceRegistrationRequest(SourcePreviewRequest):
        request_id: UUID
        checksum: str = Field(
            min_length=1, max_length=128,
            description="Versioned bounded source identity; legacy full SHA-256 is accepted only for replay compatibility.",
        )

        @field_validator("checksum")
        @classmethod
        def validate_checksum(cls, value: str) -> str:
            if not is_bounded_source_identity(value) and not _is_legacy_full_sha256(value):
                raise ValueError(
                    "checksum must be a canonical sha256-prefix16m-v1 source identity "
                    "or a legacy full SHA-256 value."
                )
            return value

    class SourceDuplicate(BaseModel):
        """One matching, project-local registered source identity."""

        asset_id: UUID
        run_id: UUID
        filename: str
        path: str

    class SourcePreview(BaseModel):
        filename: str
        kind: Literal["video", "image", "image_sequence"]
        size_bytes: int = Field(ge=0)
        checksum: str = Field(description="Versioned source identity, not necessarily a whole-file checksum.")
        checksum_status: Literal["computed", "bounded_prefix16m_v1"] = Field(
            description="`computed` denotes legacy full SHA-256; `bounded_prefix16m_v1` hashes only source prefixes and sizes."
        )
        media_count: int = Field(ge=0)
        warnings: list[str]
        collections: list[str] = Field(default_factory=lambda: normalize_collections(None))
        scan_mode: Literal["area_scan", "line_scan"] | None = None
        line_scan_axis: Literal["x", "y"] | None = None
        source_foreground_polarity: Literal["dark", "bright"] | None = None
        duplicate_of: SourceDuplicate | None = None

    class SourceRegistration(BaseModel):
        run_id: UUID
        asset_id: UUID
        job_count: Literal[0] = 0
        preview: SourcePreview
        status: Literal["registered", "skipped_duplicate"] = "registered"
        duplicate_of: SourceDuplicate | None = None

    class SourceBrowseRoot(BaseModel):
        label: str
        path: str

    class SourceBrowseEntry(BaseModel):
        name: str
        path: str
        is_directory: bool
        size_bytes: int | None = Field(default=None, ge=0)
        modified_at: datetime | None = None

    class SourceBrowsePage(BaseModel):
        directory: str | None
        parent_directory: str | None
        roots: list[SourceBrowseRoot]
        entries: list[SourceBrowseEntry]
        truncated: bool

    class SourceDiscoveryRequest(BaseModel):
        model_config = ConfigDict(extra="forbid")
        source_paths: list[str] = Field(min_length=1, max_length=10_000)
        recursive: bool = True

        @field_validator("source_paths")
        @classmethod
        def validate_paths(cls, values: list[str]) -> list[str]:
            if any(not value or len(value) > 4096 for value in values):
                raise ValueError("source_paths entries must be non-empty paths no longer than 4096 characters.")
            return values

    class DiscoveredSource(BaseModel):
        source_path: str
        kind: Literal["video", "image", "image_sequence"]
        filename: str

    class SourceDiscovery(BaseModel):
        sources: list[DiscoveredSource]
        selected_path_count: int = Field(ge=0)
        warnings: list[str]

    def _source_context(body: SourcePreviewRequest) -> dict[str, object]:
        return {
            "collections": normalize_collections(body.collections),
            "scan_mode": body.scan_mode,
            "line_scan_axis": body.line_scan_axis,
            "source_foreground_polarity": body.source_foreground_polarity,
        }

    def _default_source_context() -> dict[str, object]:
        return {
            "collections": normalize_collections(None),
            "scan_mode": None,
            "line_scan_axis": None,
            "source_foreground_polarity": None,
        }

    def _require_registration_context(body: SourceRegistrationRequest) -> None:
        """New records must not silently infer source-scientific facts."""
        missing = []
        if body.scan_mode is None:
            missing.append("scan_mode")
        if body.source_foreground_polarity is None:
            missing.append("source_foreground_polarity")
        if missing:
            raise HTTPException(status_code=422, detail=f"Explicit {', '.join(missing)} is required for a new source registration.")

    def _canonical_input(request: Request, body: SourceRegistrationRequest) -> dict[str, object]:
        source = _resolve_allowed_import_path(request, body.source_path)
        return {
            "request_id": str(body.request_id),
            "source_path": str(source),
            "kind": body.kind,
            "checksum": body.checksum,
            **_source_context(body),
        }

    def _single_asset(request: Request, body: SourcePreviewRequest) -> AnalyzedAsset:
        source = _resolve_allowed_import_path(request, body.source_path)
        if not source.exists():
            raise HTTPException(status_code=404, detail="Source path was not found.")
        kind = body.kind
        try:
            if source.is_dir() and is_interchange_dataset(source):
                raise ValueError("Pelagia interchange packages are not supported by source registration.")
            if kind == "auto":
                if source.is_file() and is_supported_image_file(source):
                    kind = AssetKind.IMAGE.value
                else:
                    discovered = discover_ingest_sources(source, recursive=False)
                    if len(discovered) != 1:
                        raise ValueError("A source registration must resolve to exactly one source asset.")
                    kind = discovered[0].kind
                    source = _resolve_allowed_import_path(request, str(discovered[0].path))
            if kind not in {AssetKind.VIDEO.value, AssetKind.IMAGE.value, AssetKind.IMAGE_SEQUENCE.value}:
                raise ValueError("Source type must be video, image, or image_sequence.")
            if kind == AssetKind.IMAGE_SEQUENCE.value:
                folder = source.parent if source.is_file() else source
                frames = list_image_frame_files(folder, recursive=False)
                for child in frames:
                    _resolve_allowed_import_path(request, str(child))
                [asset] = analyze_ingest_path(source, kind=kind, compute_checksum=False, recursive=False)
                if any(frame.name.startswith(".") for frame in frames):
                    asset.warnings.append("Sequence includes hidden image frames under the legacy whole-directory policy.")
            elif kind == AssetKind.IMAGE.value:
                asset = analyze_image_asset(source, compute_checksum=False)
            else:
                [asset] = analyze_ingest_path(source, kind=kind, compute_checksum=False, recursive=False)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Source path was not found.") from exc
        asset.checksum = bounded_source_identity(Path(asset.path), asset.kind)
        asset.checksum_status = "bounded_prefix16m_v1"
        asset.metadata = {
            **asset.metadata,
            "checksum_status": asset.checksum_status,
            "source_identity": {
                "scheme": BOUNDED_SOURCE_IDENTITY_SCHEME,
                "content_read_budget_bytes": 16 * 1024 * 1024,
                "semantic_target": "source_file" if asset.kind != AssetKind.IMAGE_SEQUENCE.value else "source_sequence_members",
                "integrity_scope": "source size/member metadata plus a 16 MiB total content-read budget; not a whole-file checksum",
            },
        }
        return asset

    def _duplicate_from_row(row: dict | None) -> SourceDuplicate | None:
        if row is None:
            return None
        return SourceDuplicate(
            asset_id=row["id"], run_id=row["run_id"], filename=row["filename"], path=row["path"],
        )

    def _exact_checksum_duplicate(
        repository, *, project_id: UUID, asset: AnalyzedAsset, cursor=None, lock: bool = False,
    ) -> SourceDuplicate | None:
        """Find one matching project-local source identity, including legacy rows.

        Historical rows retain a full SHA-256 checksum, which cannot be converted
        from the digest alone.  For same-size legacy candidates with a readable
        source path, compare the current bounded identity instead.  Missing or
        unreadable legacy sources deliberately remain non-matches; no unbounded
        fallback read is performed.
        """
        query = f"""SELECT id,run_id,filename,path FROM {repository.schema}.raw_assets
            WHERE project_id=%s AND checksum=%s
            ORDER BY id LIMIT 1{' FOR KEY SHARE' if lock else ''}"""
        candidate_query = f"""SELECT id,run_id,filename,path,kind,size_bytes,checksum FROM {repository.schema}.raw_assets
            WHERE project_id=%s AND size_bytes=%s AND checksum LIKE 'sha256:%%'
            ORDER BY id{' FOR KEY SHARE' if lock else ''}"""

        def match(query_cursor) -> SourceDuplicate | None:
            query_cursor.execute(query, (project_id, asset.checksum))
            direct = query_cursor.fetchone()
            if direct is not None:
                return _duplicate_from_row(direct)
            query_cursor.execute(candidate_query, (project_id, asset.size_bytes))
            for candidate in query_cursor.fetchall():
                try:
                    candidate_identity = bounded_source_identity(
                        Path(candidate["path"]), str(candidate["kind"]),
                    )
                except (FileNotFoundError, OSError, ValueError):
                    continue
                if candidate_identity == asset.checksum:
                    return _duplicate_from_row(candidate)
            return None

        if cursor is not None:
            return match(cursor)
        with repository.connect() as connection, connection.cursor() as query_cursor:
            return match(query_cursor)

    def _preview(
        asset: AnalyzedAsset, body: SourcePreviewRequest,
        duplicate_of: SourceDuplicate | None = None,
    ) -> SourcePreview:
        return SourcePreview(
            filename=asset.filename, kind=asset.kind, size_bytes=asset.size_bytes,
            checksum=asset.checksum, checksum_status="bounded_prefix16m_v1", media_count=asset.media_count,
            warnings=list(asset.warnings[:20]), duplicate_of=duplicate_of, **_source_context(body),
        )

    def _stored_replay(existing: dict, canonical_input: dict[str, object]) -> SourceRegistration | None:
        stored = dict(existing.get("metadata") or {}).get("source_registration")
        if not isinstance(stored, dict):
            return None
        stored_input = stored.get("input")
        if not isinstance(stored_input, dict):
            raise HTTPException(status_code=409, detail="request_id has an incompatible prior registration.")
        # Registrations written before scientific source context was added did
        # not freeze these keys. They are exactly compatible with the default
        # context, but never with a newly supplied scientific declaration.
        normalized_stored_input = dict(stored_input)
        for key, value in _default_source_context().items():
            normalized_stored_input.setdefault(key, value)
        if normalized_stored_input != canonical_input:
            raise HTTPException(status_code=409, detail="request_id was already used with different source input.")
        try:
            return SourceRegistration.model_validate(stored["response"])
        except (KeyError, TypeError, ValueError) as exc:
            raise HTTPException(status_code=409, detail="request_id has an incompatible prior registration.") from exc

    def _lock(cursor, key: str) -> None:
        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (key,))

    @router.post("/preview", response_model=SourcePreview)
    def preview_source(request: Request, body: SourcePreviewRequest) -> SourcePreview:
        auth = require_project_write(request)
        repository = get_repository(request)
        asset = _single_asset(request, body)
        return _preview(
            asset, body,
            _exact_checksum_duplicate(
                repository, project_id=UUID(auth.project_id), asset=asset,
            ),
        )

    def _browse_roots(request: Request) -> list[Path]:
        return [root for root in _configured_import_roots(request) if root.is_dir()]

    def _browse_root_label(root: Path) -> str:
        return root.name or str(root)

    def _is_visible_source(path: Path, root: Path) -> bool:
        return _is_relative_to(path, root) and not any(part.startswith(".") for part in path.relative_to(root).parts)

    def _selected_paths(request: Request, paths: list[str], *, recursive: bool) -> tuple[list[Path], list[str]]:
        """Resolve, deduplicate, and discard selections covered by another folder."""
        selected = sorted({_resolve_allowed_import_path(request, value) for value in paths}, key=lambda path: (len(path.parts), str(path)))
        roots = _browse_roots(request)
        if any(not any(_is_visible_source(path, root) for root in roots) for path in selected):
            raise HTTPException(status_code=403, detail="Selected paths must be inside visible import roots.")
        result: list[Path] = []
        warnings: list[str] = []
        for path in selected:
            covering_parent = next(
                (
                    parent for parent in result
                    if parent.is_dir()
                    and _is_relative_to(path, parent)
                    and (recursive or (path.is_file() and path.parent == parent))
                ),
                None,
            )
            if covering_parent is not None:
                warnings.append(f"Covered selection will be imported through folder {covering_parent.name}: {path.name}")
                continue
            result.append(path)
        return result, warnings

    def _discovered_path(request: Request, path: Path) -> Path | None:
        """Keep a derived source inside a configured root and out of hidden paths."""
        try:
            resolved = _resolve_allowed_import_path(request, str(path))
        except HTTPException:
            return None
        roots = _browse_roots(request)
        if not any(_is_visible_source(resolved, root) for root in roots):
            return None
        return resolved

    def _allowed_derived_path(request: Request, path: Path) -> Path | None:
        """Resolve a sequence frame without applying browser hidden-path policy."""
        try:
            return _resolve_allowed_import_path(request, str(path))
        except HTTPException:
            return None

    def _discover_selected_sources(request: Request, selected: list[Path], recursive: bool) -> tuple[list[DiscoveredSource], list[str]]:
        """Bounded discovery deliberately does not interpret interchange packages as frames."""
        sources: dict[tuple[str, str], DiscoveredSource] = {}
        warnings: list[str] = []
        directories_seen = 0

        def add(path: Path, kind: str) -> None:
            nonlocal sources
            resolved = _discovered_path(request, path)
            if resolved is None:
                warnings.append(f"Skipped source outside the configured import roots: {path}")
                return
            if len(sources) >= _MAX_DISCOVERED_SOURCES and (str(resolved), kind) not in sources:
                raise HTTPException(status_code=422, detail=f"Discovery exceeds the {_MAX_DISCOVERED_SOURCES} source limit; narrow the selection.")
            key = (str(resolved), kind)
            sources[key] = DiscoveredSource(source_path=str(resolved), kind=kind, filename=resolved.name)

        def on_walk_error(error: OSError) -> None:
            name = Path(error.filename).name if error.filename else "directory"
            raise HTTPException(
                status_code=422,
                detail=f"Discovery could not read selected directory {name!r}; check its permissions and retry.",
            ) from error

        for selected_path in selected:
            if not selected_path.exists():
                warnings.append(f"Skipped missing selected path: {selected_path}")
                continue
            if selected_path.is_file():
                if is_supported_image_file(selected_path):
                    add(selected_path, AssetKind.IMAGE.value)
                elif is_supported_video_file(selected_path):
                    add(selected_path, AssetKind.VIDEO.value)
                else:
                    warnings.append(f"Unsupported selected file type: {selected_path.name}")
                continue
            if not selected_path.is_dir():
                warnings.append(f"Unsupported selected path: {selected_path}")
                continue
            if is_interchange_dataset(selected_path):
                warnings.append(f"Skipped unsupported Pelagia interchange package: {selected_path}")
                continue
            for current, directory_names, file_names in walk(
                selected_path, topdown=True, followlinks=False, onerror=on_walk_error,
            ):
                directories_seen += 1
                if directories_seen > _MAX_DISCOVERY_DIRECTORIES:
                    raise HTTPException(status_code=422, detail=f"Discovery exceeds the {_MAX_DISCOVERY_DIRECTORIES} directory limit; narrow the selection.")
                folder = Path(current)
                # Prune hidden directories, all directory symlinks, and packages before descent.
                kept_directories: list[str] = []
                for name in sorted(directory_names, key=str.casefold):
                    child = folder / name
                    if name.startswith("."):
                        continue
                    if child.is_symlink():
                        warnings.append(f"Skipped symlinked directory: {child}")
                        continue
                    if _discovered_path(request, child) is None:
                        warnings.append(f"Skipped directory outside the configured import roots: {child}")
                        continue
                    if is_interchange_dataset(child):
                        warnings.append(f"Skipped unsupported Pelagia interchange package: {child}")
                        continue
                    kept_directories.append(name)
                directory_names[:] = kept_directories if recursive else []

                image_files: list[Path] = []
                unsafe_image_frame = False
                for name in sorted(file_names, key=str.casefold):
                    child = folder / name
                    if name.startswith("."):
                        if not is_supported_image_file(child):
                            continue
                        if _allowed_derived_path(request, child) is None:
                            warnings.append(f"Skipped hidden image frame outside the configured import roots: {child.name}")
                            unsafe_image_frame = True
                            continue
                        image_files.append(child)
                        warnings.append(f"Sequence includes hidden image frame under the legacy whole-directory policy: {child.name}")
                        continue
                    if child.is_symlink() and _discovered_path(request, child) is None:
                        warnings.append(f"Skipped symlinked file outside the configured import roots: {child}")
                        unsafe_image_frame = unsafe_image_frame or is_supported_image_file(child)
                        continue
                    if _discovered_path(request, child) is None:
                        warnings.append(f"Skipped file outside the configured import roots: {child}")
                        unsafe_image_frame = unsafe_image_frame or is_supported_image_file(child)
                        continue
                    if is_supported_image_file(child):
                        image_files.append(child)
                    elif is_supported_video_file(child):
                        add(child, AssetKind.VIDEO.value)
                if image_files and not unsafe_image_frame:
                    # A sequence must not later dereference an escaped frame symlink.
                    if all(_allowed_derived_path(request, image) is not None for image in image_files):
                        add(folder, AssetKind.IMAGE_SEQUENCE.value)
        return sorted(sources.values(), key=lambda source: (source.kind, source.source_path.casefold())), warnings

    @router.post("/discover", response_model=SourceDiscovery)
    def discover_sources(request: Request, body: SourceDiscoveryRequest) -> SourceDiscovery:
        require_project_write(request)
        selected, selection_warnings = _selected_paths(request, body.source_paths, recursive=body.recursive)
        sources, discovery_warnings = _discover_selected_sources(request, selected, body.recursive)
        return SourceDiscovery(
            sources=sources,
            selected_path_count=len(selected),
            warnings=selection_warnings + discovery_warnings,
        )

    @router.get("/browse", response_model=SourceBrowsePage)
    def browse_sources(
        request: Request,
        directory: str | None = Query(None, min_length=1, max_length=4096),
        limit: int = Query(100, ge=1, le=200),
        sort: Literal["name", "type", "size", "modified"] = "name",
        direction: Literal["asc", "desc"] = "asc",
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
                            modified_at=datetime.fromtimestamp(metadata.st_mtime, tz=timezone.utc),
                        ))
        except OSError as exc:
            raise HTTPException(status_code=404, detail="Directory could not be read.") from exc
        # Sort after scanning the authorized page, before applying ``limit``;
        # otherwise a client would see a misleading partial ordering.
        entries.sort(key=lambda entry: (entry.name.casefold(), entry.name, entry.path))
        if sort == "name":
            entries.sort(
                key=lambda entry: (not entry.is_directory, entry.name.casefold(), entry.name, entry.path),
                reverse=direction == "desc",
            )
        else:
            def sort_value(entry: SourceBrowseEntry):
                if sort == "type":
                    return "directory" if entry.is_directory else Path(entry.name).suffix.casefold()
                if sort == "size":
                    return entry.size_bytes
                return entry.modified_at

            # Keep unknown values (notably folder byte sizes) last for either direction.
            present = [entry for entry in entries if sort_value(entry) is not None]
            missing = [entry for entry in entries if sort_value(entry) is None]
            present.sort(key=sort_value, reverse=direction == "desc")
            entries = present + missing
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

        # Preview deliberately permits unknown facts for inspection. New
        # scientific records do not: callers must state them before writes.
        _require_registration_context(body)
        asset = _single_asset(request, body)
        if asset.checksum != body.checksum:
            raise HTTPException(status_code=409, detail="Source content changed since preview; preview it again before registering.")
        asset_id = uuid5(run_id, f"{asset.path}\0{asset.checksum}")
        preview = _preview(asset, body)
        fresh_reply = SourceRegistration(
            run_id=run_id, asset_id=asset_id, preview=preview, status="registered",
        )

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
                # The immutable source identity is its bounded, versioned
                # source fingerprint, not its current filesystem location. This project-local lock
                # serializes concurrent registrations before the lookup; it
                # also protects differently named paths in one bulk selection.
                _lock(cursor, f"{project_id}:checksum:{asset.checksum}")
                duplicate_of = _exact_checksum_duplicate(
                    repository, project_id=project_id, asset=asset,
                    cursor=cursor, lock=True,
                )
                if duplicate_of is not None:
                    skipped = SourceRegistration(
                        run_id=duplicate_of.run_id, asset_id=duplicate_of.asset_id,
                        preview=_preview(asset, body, duplicate_of),
                        status="skipped_duplicate", duplicate_of=duplicate_of,
                    )
                    connection.commit()
                    return skipped
                collections = normalize_collections(body.collections)
                metadata = {
                    **dict(asset.metadata),
                    "checksum_status": asset.checksum_status,
                    "source_registration_request_id": str(body.request_id),
                    "collections": collections,
                }
                if body.source_foreground_polarity is not None:
                    metadata["source_foreground_polarity"] = body.source_foreground_polarity
                if body.scan_mode is not None:
                    metadata["source_scan_mode"] = body.scan_mode
                if body.scan_mode == "line_scan":
                    metadata["line_scan_geometry"] = {"scan_axis": body.line_scan_axis}
                manifest = RawAssetManifest(
                    asset_id=str(asset_id), filename=asset.filename, path=asset.path,
                    kind=AssetKind(asset.kind), size_bytes=asset.size_bytes, checksum=asset.checksum,
                    collections=collections, media_count=asset.media_count, metadata=metadata,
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
