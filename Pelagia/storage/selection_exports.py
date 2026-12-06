"""Durable owner-scoped export submission for frozen Review selections."""

from __future__ import annotations

import json
from uuid import UUID

from ..domain import PipelineStage
from ..utils.serialization import json_ready
from .postgres import PostgresRepository


class SelectionExportConflict(ValueError):
    """An idempotency key was reused for a different frozen selection."""


class SelectionExportRepository:
    def __init__(self, repository: PostgresRepository) -> None:
        self.repository = repository

    def submit_geometry(
        self, *, project_id: str, owner_user_id: str | None, selection_id: str,
        request_id: str, requested_by_username: str,
    ) -> tuple[dict, dict, str]:
        project = str(UUID(project_id))
        selection = str(UUID(selection_id))
        request = str(UUID(request_id))
        owner = None if owner_user_id is None else str(UUID(owner_user_id))
        owner_key = owner or "dev"
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT member_count FROM {self.repository.schema}.scientific_selections
                WHERE id=%s AND project_id=%s
                  AND owner_user_id IS NOT DISTINCT FROM %s::uuid FOR SHARE""",
                (selection, project, owner),
            )
            selected = cursor.fetchone()
            if selected is None:
                raise KeyError(selection)
            artifact_request = {
                "kind": "frozen_selection_geometry",
                "request_id": request,
                "selection_id": selection,
                "selection_owner_key": owner_key,
                "selection_owner_user_id": owner,
                "selection_member_count": int(selected["member_count"]),
                "products": ["frozen_selection_geometry"],
            }
            cursor.execute(
                f"""INSERT INTO {self.repository.schema}.export_artifacts
                (project_id, requested_by_user_id, requested_by_username, request, estimate)
                VALUES (%s,%s,%s,%s::jsonb,%s::jsonb)
                ON CONFLICT DO NOTHING RETURNING *""",
                (project, owner, requested_by_username,
                 json.dumps(json_ready(artifact_request)),
                 json.dumps({
                     "status": "pending",
                     "advisory": True,
                     "counts": {"roi_count": int(selected["member_count"])},
                     "message": "The export worker streams the exact frozen selection.",
                 })),
            )
            artifact = cursor.fetchone()
            disposition = "created"
            if artifact is None:
                cursor.execute(
                    f"""SELECT * FROM {self.repository.schema}.export_artifacts
                    WHERE project_id=%s
                      AND request->>'kind'='frozen_selection_geometry'
                      AND request->>'selection_owner_key'=%s
                      AND request->>'request_id'=%s FOR UPDATE""",
                    (project, owner_key, request),
                )
                artifact = cursor.fetchone()
                if artifact is None:
                    raise RuntimeError("Selection export idempotency lookup failed.")
                if str((artifact.get("request") or {}).get("selection_id")) != selection:
                    raise SelectionExportConflict(
                        "request_id was already used for a different frozen selection export."
                    )
                disposition = "existing"
            if artifact.get("job_id") is None:
                job = self.repository.create_job(
                    PipelineStage.EXPORT_BUNDLE, project_id=project,
                    payload={"export_id": str(artifact["id"])},
                    summary=f"Frozen selection geometry export {artifact['id']}",
                    submitted_by_user_id=owner,
                    submitted_by_username=requested_by_username,
                    idempotency_key=f"frozen-selection-geometry-export:{artifact['id']}",
                    _connection=connection,
                )
                cursor.execute(
                    f"""UPDATE {self.repository.schema}.export_artifacts
                    SET job_id=%s WHERE id=%s AND project_id=%s RETURNING *""",
                    (job["id"], artifact["id"], project),
                )
                artifact = cursor.fetchone()
            else:
                cursor.execute(
                    f"SELECT * FROM {self.repository.schema}.processing_jobs WHERE id=%s AND project_id=%s",
                    (artifact["job_id"], project),
                )
                job = cursor.fetchone()
                if job is None:
                    raise RuntimeError("Selection export job is unavailable.")
            connection.commit()
        return artifact, job, disposition
