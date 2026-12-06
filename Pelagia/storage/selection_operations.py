"""Durable, idempotent actions over immutable frozen Review selections."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from .postgres import PostgresRepository


class SelectionOperationConflict(ValueError):
    pass


class SelectionOperationRepository:
    def __init__(self, repository: PostgresRepository) -> None:
        self.repository = repository

    def submit(
        self,
        *,
        project_id: str,
        selection_id: str,
        request_id: str,
        kind: str,
        request: dict[str, Any],
        actor_user_id: str | None,
        actor_username: str,
        source_operation_id: str | None = None,
    ) -> dict[str, Any]:
        canonical = json.dumps(
            {"selection_id": selection_id, "kind": kind, "request": request},
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        digest = hashlib.sha256(canonical.encode()).hexdigest()
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT member_count FROM {self.repository.schema}.scientific_selections
                WHERE id=%s AND project_id=%s
                  AND owner_user_id IS NOT DISTINCT FROM %s
                FOR SHARE""",
                (selection_id, project_id, actor_user_id),
            )
            selection = cursor.fetchone()
            if selection is None:
                raise KeyError(selection_id)
            if source_operation_id is not None:
                cursor.execute(
                    f"""SELECT 1 FROM {self.repository.schema}.selection_operations
                    WHERE id=%s AND project_id=%s AND selection_id=%s
                      AND created_by_user_id IS NOT DISTINCT FROM %s
                      AND status='completed'""",
                    (source_operation_id, project_id, selection_id, actor_user_id),
                )
                if cursor.fetchone() is None:
                    raise SelectionOperationConflict(
                        "Source operation is unavailable for this selection."
                    )
            cursor.execute(
                f"""INSERT INTO {self.repository.schema}.selection_operations
                (project_id, selection_id, request_id, kind, request, request_digest, source_operation_id, status, total_count, created_by_user_id, created_by_username)
                VALUES (%s,%s,%s,%s,%s::jsonb,%s,%s,'queued',%s,%s,%s) ON CONFLICT (project_id, request_id) DO NOTHING RETURNING *""",
                (
                    project_id,
                    selection_id,
                    request_id,
                    kind,
                    json.dumps(request),
                    digest,
                    source_operation_id,
                    selection["member_count"],
                    actor_user_id,
                    actor_username,
                ),
            )
            row = cursor.fetchone()
            if row is None:
                cursor.execute(
                    f"SELECT * FROM {self.repository.schema}.selection_operations WHERE project_id=%s AND request_id=%s",
                    (project_id, request_id),
                )
                row = cursor.fetchone()
                if row is None or row["request_digest"] != digest:
                    raise SelectionOperationConflict(
                        "request_id was already used with a different selection operation."
                    )
            connection.commit()
            return row

    def get(self, *, project_id: str, operation_id: str) -> dict[str, Any] | None:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"SELECT * FROM {self.repository.schema}.selection_operations WHERE id=%s AND project_id=%s",
                (operation_id, project_id),
            )
            return cursor.fetchone()

    def get_for_actor(
        self, *, project_id: str, operation_id: str, actor_user_id: str | None
    ) -> dict[str, Any] | None:
        """Read an operation only for its creator (workers use :meth:`get`)."""
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT * FROM {self.repository.schema}.selection_operations
                WHERE id=%s AND project_id=%s
                  AND created_by_user_id IS NOT DISTINCT FROM %s""",
                (operation_id, project_id, actor_user_id),
            )
            return cursor.fetchone()

    def set_job(
        self, *, project_id: str, operation_id: str, job_id: str
    ) -> dict[str, Any]:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"UPDATE {self.repository.schema}.selection_operations SET job_id=%s WHERE id=%s AND project_id=%s RETURNING *",
                (job_id, operation_id, project_id),
            )
            row = cursor.fetchone()
            connection.commit()
            if row is None:
                raise KeyError(operation_id)
            return row

    def list_results(
        self,
        *,
        project_id: str,
        operation_id: str,
        after_position: int | None,
        limit: int,
    ) -> list[dict[str, Any]] | None:
        if self.get(project_id=project_id, operation_id=operation_id) is None:
            return None
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"SELECT * FROM {self.repository.schema}.selection_operation_results WHERE operation_id=%s AND (%s::bigint IS NULL OR position>%s) ORDER BY position LIMIT %s",
                (operation_id, after_position, after_position, limit),
            )
            return cursor.fetchall()

    def list_results_for_actor(
        self,
        *,
        project_id: str,
        operation_id: str,
        actor_user_id: str | None,
        after_position: int | None,
        limit: int,
    ) -> list[dict[str, Any]] | None:
        if (
            self.get_for_actor(
                project_id=project_id,
                operation_id=operation_id,
                actor_user_id=actor_user_id,
            )
            is None
        ):
            return None
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT * FROM {self.repository.schema}.selection_operation_results
                WHERE operation_id=%s AND (%s::bigint IS NULL OR position>%s)
                ORDER BY position LIMIT %s""",
                (operation_id, after_position, after_position, limit),
            )
            return cursor.fetchall()

    def begin(self, *, project_id: str, operation_id: str) -> dict[str, Any]:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"UPDATE {self.repository.schema}.selection_operations SET status='running', started_at=coalesce(started_at, now()) WHERE id=%s AND project_id=%s AND status='queued' RETURNING *",
                (operation_id, project_id),
            )
            row = cursor.fetchone()
            if row is None:
                cursor.execute(
                    f"SELECT * FROM {self.repository.schema}.selection_operations WHERE id=%s AND project_id=%s",
                    (operation_id, project_id),
                )
                row = cursor.fetchone()
            connection.commit()
            if row is None:
                raise KeyError(operation_id)
            return row

    def members(
        self, *, project_id: str, operation_id: str, after_position: int, limit: int
    ) -> list[dict[str, Any]]:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT member.* FROM {self.repository.schema}.selection_operations operation
              JOIN {self.repository.schema}.scientific_selection_observations member ON member.selection_id=operation.selection_id AND member.project_id=operation.project_id
              WHERE operation.id=%s AND operation.project_id=%s AND member.position>%s
                AND NOT EXISTS (
                    SELECT 1 FROM {self.repository.schema}.selection_operation_results result
                    WHERE result.operation_id=operation.id AND result.position=member.position
                )
              ORDER BY member.position LIMIT %s""",
                (operation_id, project_id, after_position, limit),
            )
            return cursor.fetchall()

    def is_running(self, *, project_id: str, operation_id: str) -> bool:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"SELECT 1 FROM {self.repository.schema}.selection_operations WHERE id=%s AND project_id=%s AND status='running'",
                (operation_id, project_id),
            )
            return cursor.fetchone() is not None

    def actor_can_continue(self, *, project_id: str, operation_id: str) -> bool:
        """Recheck a queued actor's live membership before every worker chunk.

        ``NULL`` actors are system/test submissions; normal API submissions are
        UUID-backed and must retain an active write-capable membership.
        """
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT 1
                FROM {self.repository.schema}.selection_operations operation
                LEFT JOIN {self.repository.schema}.users actor
                  ON actor.id=operation.created_by_user_id
                JOIN {self.repository.schema}.projects project
                  ON project.id=operation.project_id AND project.is_active
                LEFT JOIN {self.repository.schema}.project_memberships membership
                  ON membership.user_id=operation.created_by_user_id
                 AND membership.project_id=operation.project_id
                WHERE operation.id=%s AND operation.project_id=%s
                  AND operation.status='running'
                  AND (operation.created_by_user_id IS NULL OR (
                      actor.is_active AND (
                          actor.is_admin OR membership.role IN ('editor', 'manager', 'admin')
                      )
                  ))""",
                (operation_id, project_id),
            )
            return cursor.fetchone() is not None

    def assert_actor_can_continue_in_cursor(
        self, cursor, *, project_id: str, operation_id: str
    ) -> None:
        """Fence authorization in the same transaction as a member mutation."""
        cursor.execute(
            f"""SELECT created_by_user_id
            FROM {self.repository.schema}.selection_operations
            WHERE id=%s AND project_id=%s AND status='running' FOR UPDATE""",
            (operation_id, project_id),
        )
        operation = cursor.fetchone()
        if operation is None:
            raise SelectionOperationConflict(
                "Selection operation is no longer running."
            )
        if operation["created_by_user_id"] is None:
            return
        cursor.execute(
            f"""SELECT actor.is_admin, membership.role
            FROM {self.repository.schema}.users actor
            JOIN {self.repository.schema}.projects project
              ON project.id=%s AND project.is_active
            LEFT JOIN {self.repository.schema}.project_memberships membership
              ON membership.user_id=actor.id AND membership.project_id=project.id
            WHERE actor.id=%s AND actor.is_active
              AND (actor.is_admin OR membership.role IN ('editor','manager','admin'))
            FOR SHARE OF actor, project""",
            (project_id, operation["created_by_user_id"]),
        )
        authorization = cursor.fetchone()
        if authorization is None:
            raise SelectionOperationConflict(
                "Selection operation actor no longer has write access."
            )
        if not authorization["is_admin"]:
            cursor.execute(
                f"""SELECT 1 FROM {self.repository.schema}.project_memberships
                WHERE project_id=%s AND user_id=%s
                  AND role IN ('editor','manager','admin') FOR SHARE""",
                (project_id, operation["created_by_user_id"]),
            )
            if cursor.fetchone() is None:
                raise SelectionOperationConflict(
                    "Selection operation actor no longer has write access."
                )

    def source_result(
        self, *, project_id: str, operation_id: str, position: int
    ) -> dict[str, Any] | None:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT result.* FROM {self.repository.schema}.selection_operations operation
              JOIN {self.repository.schema}.selection_operation_results result ON result.operation_id=operation.source_operation_id
              WHERE operation.id=%s AND operation.project_id=%s AND result.position=%s""",
                (operation_id, project_id, position),
            )
            return cursor.fetchone()

    def record(
        self,
        *,
        project_id: str,
        operation_id: str,
        position: int,
        observation_id: str,
        status: str,
        detail: dict[str, Any],
        cursor=None,
    ) -> None:
        if cursor is not None:
            self._record(
                cursor,
                project_id=project_id,
                operation_id=operation_id,
                position=position,
                observation_id=observation_id,
                status=status,
                detail=detail,
            )
            return
        with self.repository.connect() as connection, connection.cursor() as cursor:
            self._record(
                cursor,
                project_id=project_id,
                operation_id=operation_id,
                position=position,
                observation_id=observation_id,
                status=status,
                detail=detail,
            )
            connection.commit()

    def _record(
        self,
        cursor,
        *,
        project_id: str,
        operation_id: str,
        position: int,
        observation_id: str,
        status: str,
        detail: dict[str, Any],
    ) -> bool:
        cursor.execute(
            f"""INSERT INTO {self.repository.schema}.selection_operation_results
            (operation_id,position,observation_id,status,detail)
            VALUES (%s,%s,%s,%s,%s::jsonb)
            ON CONFLICT (operation_id,position) DO NOTHING RETURNING status""",
            (operation_id, position, observation_id, status, json.dumps(detail)),
        )
        inserted = cursor.fetchone()
        if inserted is None:
            return False
        cursor.execute(
            f"""UPDATE {self.repository.schema}.selection_operations
            SET processed_count = processed_count + 1,
                applied_count = applied_count + %s,
                conflict_count = conflict_count + %s,
                failed_count = failed_count + %s
            WHERE id=%s AND project_id=%s AND status='running'""",
            (
                1 if status in {"applied", "undone"} else 0,
                1 if status == "conflict" else 0,
                1 if status == "failed" else 0,
                operation_id,
                project_id,
            ),
        )
        if cursor.rowcount != 1:
            raise SelectionOperationConflict(
                "Selection operation stopped before its result could be checkpointed."
            )
        return True

    def finish(
        self, *, project_id: str, operation_id: str, status: str = "completed"
    ) -> dict[str, Any]:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"SELECT * FROM {self.repository.schema}.selection_operations "
                "WHERE id=%s AND project_id=%s FOR UPDATE",
                (operation_id, project_id),
            )
            row = cursor.fetchone()
            if row is None:
                raise KeyError(operation_id)
            if row["status"] != "running":
                connection.commit()
                return row
            cursor.execute(
                f"""SELECT count(*)::bigint AS processed,
                count(*) FILTER (WHERE status IN ('applied','undone'))::bigint AS applied,
                count(*) FILTER (WHERE status='conflict')::bigint AS conflicts,
                count(*) FILTER (WHERE status='failed')::bigint AS failed
                FROM {self.repository.schema}.selection_operation_results
                WHERE operation_id=%s""",
                (operation_id,),
            )
            counts = cursor.fetchone()
            if int(counts["processed"]) != int(row["total_count"]):
                raise SelectionOperationConflict(
                    "Selection operation cannot complete before every frozen member is checkpointed."
                )
            cursor.execute(
                f"""UPDATE {self.repository.schema}.selection_operations
                SET status=%s, completed_at=now(), processed_count=%s,
                    applied_count=%s, conflict_count=%s, failed_count=%s
                WHERE id=%s AND project_id=%s AND status='running'
                RETURNING *""",
                (status, counts["processed"], counts["applied"], counts["conflicts"],
                 counts["failed"], operation_id, project_id),
            )
            row = cursor.fetchone()
            if row is None:
                raise SelectionOperationConflict(
                    "Selection operation changed before completion."
                )
            connection.commit()
            return row

    def cancel(self, *, project_id: str, operation_id: str) -> dict[str, Any] | None:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""UPDATE {self.repository.schema}.selection_operations
                SET status = CASE WHEN status IN ('queued', 'running') THEN 'cancelled' ELSE status END,
                    completed_at = CASE WHEN status IN ('queued', 'running') THEN now() ELSE completed_at END
                WHERE id = %s AND project_id = %s RETURNING *""",
                (operation_id, project_id),
            )
            row = cursor.fetchone()
            connection.commit()
            return row

    def cancel_for_actor(
        self, *, project_id: str, operation_id: str, actor_user_id: str | None
    ) -> dict[str, Any] | None:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""UPDATE {self.repository.schema}.selection_operations
                SET status = CASE WHEN status IN ('queued', 'running') THEN 'cancelled' ELSE status END,
                    completed_at = CASE WHEN status IN ('queued', 'running') THEN now() ELSE completed_at END
                WHERE id=%s AND project_id=%s AND created_by_user_id IS NOT DISTINCT FROM %s
                RETURNING *""",
                (operation_id, project_id, actor_user_id),
            )
            row = cursor.fetchone()
            connection.commit()
            return row
