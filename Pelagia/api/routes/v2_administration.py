"""Bounded, privilege-checked system administration reads for the v2 UI."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

try:
    from fastapi import APIRouter, HTTPException, Query, Request
    from pydantic import BaseModel
except ImportError:  # pragma: no cover
    router = None
else:
    from ...version import build_info
    from ...storage.project_archive_inventory import build_project_archive_inventory
    from ..auth import require_admin
    from ._common import as_response, get_context, get_repository, kvstore_status, page_metadata, postgres_ping

    router = APIRouter(prefix="/administration", tags=["v2-administration"])

    class ArchiveLocation(BaseModel):
        archive_id: UUID
        copy_id: UUID
        locator: str
        exported_at: datetime
        availability: Literal["available", "offline", "unknown"]
        checked_at: datetime | None

    @router.get("/projects/{project_id}/archive-preview")
    def project_archive_preview(
        request: Request, project_id: UUID, dependency_sample_limit: int = Query(default=0, ge=0, le=100),
    ) -> dict[str, Any]:
        require_admin(request)
        from psycopg.errors import QueryCanceled

        try:
            return build_project_archive_inventory(
                get_repository(request), project_id, dependency_sample_limit=dependency_sample_limit,
            )
        except KeyError as error:
            raise HTTPException(status_code=404, detail="Project was not found.") from error
        except QueryCanceled as error:
            raise HTTPException(status_code=503, detail="Archive preview exceeded the database time limit.") from error

    @router.get("/projects/{project_id}/archive-locations", response_model=list[ArchiveLocation])
    def project_archive_locations(request: Request, project_id: UUID) -> list[dict]:
        require_admin(request)
        repository = get_repository(request)
        if repository.get_project(str(project_id)) is None:
            raise HTTPException(status_code=404, detail="Project was not found.")
        with repository.connect() as connection:
            return connection.execute(f"""
                SELECT archive.id AS archive_id, location.id AS copy_id, location.locator,
                       archive.exported_at, location.availability, location.checked_at
                FROM {repository.schema}.project_archives archive
                JOIN {repository.schema}.project_archive_locations location ON location.archive_id = archive.id
                WHERE archive.project_id = %s
                ORDER BY archive.exported_at DESC, location.id LIMIT 100
            """, (project_id,)).fetchall()

    _STORAGE_STATUS_FIELDS = {
        "backend",
        "configured",
        "healthy",
        "initialized",
        "object_count",
        "total_blob_file_bytes",
        "total_file_bytes",
        "total_index_file_bytes",
        "total_physical_file_bytes",
        "total_sqlite_file_bytes",
        "total_storage_file_bytes",
    }
    _WORKER_FIELDS = {
        "worker_id",
        "status",
        "leased_job_id",
        "capabilities",
        "shutdown_requested",
        "shutdown_reason",
        "last_heartbeat",
        "created_at",
        "updated_at",
    }

    def _storage_summary(store: Any) -> dict[str, Any]:
        if store is None:
            return {"configured": False, "initialized": False}
        try:
            status = kvstore_status(store, deep=False)
        except Exception as exc:
            return {
                "configured": True,
                "healthy": False,
                "error": type(exc).__name__,
            }
        return {key: value for key, value in status.items() if key in _STORAGE_STATUS_FIELDS}

    def _worker_summary(worker: dict[str, Any]) -> dict[str, Any]:
        return {key: value for key, value in worker.items() if key in _WORKER_FIELDS}

    @router.get("/overview")
    def administration_overview(
        request: Request,
        worker_limit: int = Query(default=50, ge=1, le=100),
    ) -> dict[str, Any]:
        """Return safe operational state without exposing effective configuration."""
        require_admin(request)
        repository = get_repository(request)
        context = get_context(request)
        postgres: dict[str, Any]
        try:
            postgres = postgres_ping(repository)
        except Exception as exc:
            postgres = {
                "healthy": False,
                "schema": repository.schema,
                "error": type(exc).__name__,
            }
        status = repository.get_status_summary()
        worker_rows = repository.list_worker_sessions(limit=worker_limit + 1, offset=0)
        workers = worker_rows[:worker_limit]
        return as_response(
            {
                "build": build_info(),
                "postgres": postgres,
                "database": repository.schema_status(),
                "storage": {
                    "cold": _storage_summary(context.kvstore),
                    "hot": _storage_summary(context.hot_storage),
                },
                "queue": status.get("queue", {}),
                "workers": status.get("workers", {}),
                "worker_sessions": {
                    "items": [_worker_summary(worker) for worker in workers],
                    "limit": worker_limit,
                    "has_more": len(worker_rows) > worker_limit,
                },
            }
        )

    @router.get("/projects")
    def administration_projects(
        request: Request,
        active_only: bool = False,
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
        sort: Literal["project_key", "project_name", "is_active"] = Query(default="project_key"),
        direction: Literal["asc", "desc"] = Query(default="asc"),
    ) -> dict[str, Any]:
        """List active and inactive projects for global administration."""
        require_admin(request)
        repository = get_repository(request)
        if sort == "project_key" and direction == "asc":
            project_rows = repository.list_projects(active_only=active_only, limit=limit + 1, offset=offset)
        else:
            project_rows = repository.list_projects(active_only=active_only, limit=limit + 1, offset=offset, sort=sort, direction=direction)
        projects = project_rows[:limit]
        return as_response(
            {
                "projects": projects,
                "page": page_metadata(limit=limit, offset=offset, count=len(projects)),
                "has_more": len(project_rows) > limit,
            }
        )
