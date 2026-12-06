"""Durable, idempotent Oracle/Pelagia ROI interchange submissions."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any
from uuid import UUID

from ..domain import PipelineStage
from ..utils.serialization import json_ready
from .postgres import PostgresRepository


class RoiInterchangeConflict(ValueError):
    """A request UUID was reused with different immutable intent."""


def _uuid(value: str | UUID, name: str) -> str:
    try:
        return str(UUID(str(value)))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a UUID.") from exc


def _intent(kind: str, value: Mapping[str, Any]) -> tuple[str, str]:
    serialized = json.dumps(json_ready(dict(value)), sort_keys=True, separators=(",", ":"), allow_nan=False)
    return serialized, hashlib.sha256(f"pelagia-roi-interchange:{kind}:v1\0".encode() + serialized.encode()).hexdigest()


class RoiInterchangeRepository:
    def __init__(self, repository: PostgresRepository) -> None:
        self.repository = repository

    def submit_import(
        self, *, project_id: str, request_id: str, source_path: str,
        expected_source_sha256: str,
        collection_name: str, duplicate_policy: str, mask_policy: str,
        mask_preset_revision_id: str | None, requested_by_user_id: str | None,
        requested_by_username: str,
    ) -> tuple[dict[str, Any], dict[str, Any], str]:
        project = _uuid(project_id, "project_id")
        request = _uuid(request_id, "request_id")
        if duplicate_policy not in {"reuse", "reject"}:
            raise ValueError("duplicate_policy must be reuse or reject.")
        if len(expected_source_sha256) != 64 or any(character not in "0123456789abcdef" for character in expected_source_sha256):
            raise ValueError("expected_source_sha256 must be a lowercase SHA-256 digest.")
        if mask_policy not in {"preserve", "derive_missing"}:
            raise ValueError("mask_policy must be preserve or derive_missing.")
        preset = None if mask_preset_revision_id is None else _uuid(mask_preset_revision_id, "mask_preset_revision_id")
        if (mask_policy == "derive_missing") != (preset is not None):
            raise ValueError("derive_missing requires one explicit mask_preset_revision_id; preserve forbids it.")
        normalized_name = str(collection_name).strip()
        if not normalized_name or len(normalized_name) > 120:
            raise ValueError("collection_name must contain between 1 and 120 characters.")
        payload = {
            "source_path": str(source_path), "collection_name": normalized_name,
            "expected_source_sha256": str(expected_source_sha256),
            "duplicate_policy": duplicate_policy, "mask_policy": mask_policy,
            "mask_preset_revision_id": preset,
        }
        serialized, digest = _intent("import", payload)
        with self.repository.connect() as connection, connection.cursor() as cursor:
            self.repository._assert_project_assets_open_in_cursor(cursor, project, operation="import scientific observations")
            if preset is not None:
                cursor.execute(
                    f"""SELECT id FROM {self.repository.schema}.processing_preset_revisions
                    WHERE id=%s AND project_id=%s""", (preset, project),
                )
                if cursor.fetchone() is None:
                    raise KeyError(preset)
            cursor.execute(
                f"""INSERT INTO {self.repository.schema}.roi_interchange_imports
                (project_id,request_id,request_digest,requested_by_user_id,requested_by_username,
                 source_path,mask_policy,mask_preset_revision_id)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (project_id,request_id) DO NOTHING RETURNING *""",
                (project, request, digest, requested_by_user_id, requested_by_username,
                 source_path, mask_policy, preset),
            )
            row = cursor.fetchone()
            disposition = "created"
            if row is None:
                cursor.execute(
                    f"SELECT * FROM {self.repository.schema}.roi_interchange_imports WHERE project_id=%s AND request_id=%s FOR UPDATE",
                    (project, request),
                )
                row = cursor.fetchone()
                if row is None or row["request_digest"] != digest:
                    raise RoiInterchangeConflict("request_id was already used with different import intent.")
                disposition = "existing"
            if row.get("job_id") is None:
                job = self.repository.create_job(
                    PipelineStage.REGISTRY_LOAD, project_id=project,
                    payload={"operation": "roi_interchange_import", "import_id": str(row["id"]), **payload},
                    summary=f"Import ROI dataset {row['id']}",
                    submitted_by_user_id=requested_by_user_id,
                    submitted_by_username=requested_by_username,
                    idempotency_key=f"roi-interchange-import:{row['id']}", _connection=connection,
                )
                cursor.execute(
                    f"UPDATE {self.repository.schema}.roi_interchange_imports SET job_id=%s WHERE id=%s AND project_id=%s RETURNING *",
                    (job["id"], row["id"], project),
                )
                row = cursor.fetchone()
            else:
                cursor.execute(
                    f"SELECT * FROM {self.repository.schema}.processing_jobs WHERE id=%s AND project_id=%s",
                    (row["job_id"], project),
                )
                job = cursor.fetchone()
                if job is None:
                    raise RuntimeError("ROI import job is unavailable.")
            connection.commit()
        return row, job, disposition

    def submit_export(
        self, *, project_id: str, owner_user_id: str | None, selection_id: str,
        request_id: str, task: str, name: str, require_verified: bool,
        requested_by_username: str,
    ) -> tuple[dict[str, Any], dict[str, Any], str]:
        project = _uuid(project_id, "project_id")
        selection = _uuid(selection_id, "selection_id")
        request = _uuid(request_id, "request_id")
        owner = None if owner_user_id is None else _uuid(owner_user_id, "owner_user_id")
        if task not in {"classification", "mask_refinement"}:
            raise ValueError("task must be classification or mask_refinement.")
        normalized_name = str(name).strip()
        if not normalized_name or len(normalized_name) > 120:
            raise ValueError("name must contain between 1 and 120 characters.")
        payload = {"selection_id": selection, "task": task, "name": normalized_name,
                   "require_verified": bool(require_verified)}
        _serialized, digest = _intent("export", payload)
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT member_count,scope_digest FROM {self.repository.schema}.scientific_selections
                WHERE id=%s AND project_id=%s AND owner_user_id IS NOT DISTINCT FROM %s::uuid FOR SHARE""",
                (selection, project, owner),
            )
            frozen = cursor.fetchone()
            if frozen is None:
                raise KeyError(selection)
            cursor.execute(
                f"""INSERT INTO {self.repository.schema}.roi_interchange_exports
                (project_id,owner_user_id,request_id,request_digest,selection_id,task,name,require_verified)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT DO NOTHING RETURNING *""",
                (project, owner, request, digest, selection, task, normalized_name, bool(require_verified)),
            )
            row = cursor.fetchone()
            disposition = "created"
            if row is None:
                cursor.execute(
                    f"""SELECT * FROM {self.repository.schema}.roi_interchange_exports
                    WHERE project_id=%s AND owner_user_id IS NOT DISTINCT FROM %s::uuid AND request_id=%s FOR UPDATE""",
                    (project, owner, request),
                )
                row = cursor.fetchone()
                if row is None or row["request_digest"] != digest:
                    raise RoiInterchangeConflict("request_id was already used with different export intent.")
                disposition = "existing"
            if row.get("job_id") is None:
                job = self.repository.create_job(
                    PipelineStage.REGISTRY_EXPORT, project_id=project,
                    payload={"operation": "roi_interchange_export", "export_id": str(row["id"]), **payload},
                    summary=f"Export frozen ROI training dataset {row['id']}",
                    submitted_by_user_id=owner, submitted_by_username=requested_by_username,
                    idempotency_key=f"roi-interchange-export:{row['id']}", _connection=connection,
                )
                cursor.execute(
                    f"UPDATE {self.repository.schema}.roi_interchange_exports SET job_id=%s WHERE id=%s AND project_id=%s RETURNING *",
                    (job["id"], row["id"], project),
                )
                row = cursor.fetchone()
            else:
                cursor.execute(
                    f"SELECT * FROM {self.repository.schema}.processing_jobs WHERE id=%s AND project_id=%s",
                    (row["job_id"], project),
                )
                job = cursor.fetchone()
                if job is None:
                    raise RuntimeError("ROI export job is unavailable.")
            connection.commit()
        return row, job, disposition

    def get_import(self, import_id: str, *, project_id: str) -> dict[str, Any] | None:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"SELECT * FROM {self.repository.schema}.roi_interchange_imports WHERE id=%s AND project_id=%s",
                (_uuid(import_id, "import_id"), _uuid(project_id, "project_id")),
            )
            return cursor.fetchone()

    def get_export(self, export_id: str, *, project_id: str, owner_user_id: str | None) -> dict[str, Any] | None:
        owner = None if owner_user_id is None else _uuid(owner_user_id, "owner_user_id")
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT * FROM {self.repository.schema}.roi_interchange_exports
                WHERE id=%s AND project_id=%s AND owner_user_id IS NOT DISTINCT FROM %s::uuid""",
                (_uuid(export_id, "export_id"), _uuid(project_id, "project_id"), owner),
            )
            return cursor.fetchone()
