"""Instance-wide exact UUID search for projects visible to the account."""

from __future__ import annotations

from datetime import datetime
from pathlib import PurePosixPath
from typing import Literal
from uuid import UUID

try:
    from fastapi import APIRouter, Request
    from pydantic import BaseModel
except ImportError:  # pragma: no cover
    router = None
else:
    from ...services.project_archive_locations import catalog_directory
    from ...storage.archive_catalog import ArchiveCatalog, ArchiveCatalogIntegrityError, ArchiveCatalogUnavailable
    from ...storage.project_search import ProjectSearchRepository
    from ..auth import require_auth
    from ._common import get_context, get_repository

    router = APIRouter(prefix="/search", tags=["v2-search"])

    class ProjectArchiveMatch(BaseModel):
        id: UUID
        copy_id: UUID
        artifact_name: str
        locator: str
        exported_at: datetime
        availability: Literal["available", "offline", "unknown"] = "unknown"
        checked_at: datetime | None = None

    class ProjectSearchMatch(BaseModel):
        id: UUID
        kind: str
        project_id: UUID
        project_key: str
        project_name: str
        state: Literal["online", "inactive", "archived"]
        path: str | None = None
        archive: ProjectArchiveMatch | None = None

    class ProjectSearchResults(BaseModel):
        matches: list[ProjectSearchMatch]
        archive_index: Literal["ready", "unavailable"]

    _PATH_PREFIXES = {
        "asset": "/assets",
        "frame": "/frames",
        "generation": "/v2/generations",
        "processing_run": "/v2/processing-runs",
        "observation": "/v2/observations",
    }

    @router.get("/uuid/{record_id}", response_model=ProjectSearchResults)
    def search_uuid(request: Request, record_id: UUID) -> ProjectSearchResults:
        """Find an exact record UUID without changing the selected project."""
        auth = require_auth(request)
        repository = ProjectSearchRepository(get_repository(request))
        authority = {"user_id": auth.user_id, "is_admin": auth.is_admin}
        matches = []
        for row in repository.lookup_live(record_id, **authority):
            active = row["is_active"]
            prefix = _PATH_PREFIXES.get(row["kind"])
            matches.append(ProjectSearchMatch(
                **row, state="online" if active else "inactive",
                path=(f"{prefix}/{record_id}/context" if row["kind"] == "frame" else f"{prefix}/{record_id}")
                if active and prefix else None,
            ))

        catalog = ArchiveCatalog(catalog_directory(get_context(request).config) / "locations.sqlite")
        try:
            entries, summary = catalog.lookup_with_summary(record_id)
        except (ArchiveCatalogUnavailable, ArchiveCatalogIntegrityError):
            # An account with no accessible archive shouldn't learn that the
            # global archive catalog exists because its lookup service failed.
            return ProjectSearchResults(
                matches=matches,
                archive_index="unavailable" if repository.has_missing_archives([], **authority) else "ready",
            )
        by_archive: dict[UUID, list[str]] = {}
        for kind, archive_id in entries:
            by_archive.setdefault(archive_id, []).append(kind)
        for row in repository.lookup_archives(list(by_archive), **authority):
            locator = row["locator"]
            location_path = PurePosixPath(locator)
            artifact_name = location_path.parent.name if row["artifact_kind"] == "directory" else location_path.name
            archive = ProjectArchiveMatch(
                id=row["id"], copy_id=row["copy_id"], artifact_name=artifact_name,
                locator=locator, exported_at=row["exported_at"], availability=row["availability"],
                checked_at=row["checked_at"],
            )
            for kind in by_archive[row["id"]]:
                matches.append(ProjectSearchMatch(
                    id=record_id, kind=kind, project_id=row["project_id"],
                    project_key=row["project_key"], project_name=row["project_name"],
                    state="archived", archive=archive,
                ))
        index = "unavailable" if repository.has_missing_archives(list(summary.archive_ids), **authority) else "ready"
        return ProjectSearchResults(matches=matches, archive_index=index)
