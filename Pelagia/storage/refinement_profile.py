"""Preferred refinement generations in the project's default Production profile."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from .postgres import PostgresRepository


class RefinementProfileConflict(ValueError):
    """The preferred generation changed after the caller read its revision."""


class RefinementProfileRepository:
    def __init__(self, repository: PostgresRepository) -> None:
        self.repository = repository

    def preferred(self, *, project_id: UUID, asset_id: UUID) -> dict[str, Any] | None:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            return self._current(cursor, project_id, asset_id)

    def list_assets(
        self, *, project_id: UUID, after_id: UUID | None, limit: int, preferred_only: bool = False,
    ) -> list[dict[str, Any]]:
        if not 1 <= limit <= 251:
            raise ValueError("Invalid asset page size.")
        schema = self.repository.schema
        keyset = "AND asset.id > %s" if after_id is not None else ""
        preference_join = "JOIN" if preferred_only else "LEFT JOIN"
        params = (project_id, limit) if after_id is None else (project_id, after_id, limit)
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT asset.id, asset.run_id AS acquisition_run_id, asset.filename,
                           asset.kind::text, asset.collections, asset.size_bytes, captured.revision,
                           captured.generation_id AS preferred_generation_id
                FROM {schema}.raw_assets AS asset
                {preference_join} LATERAL (
                    SELECT revision, generation_id FROM {schema}.preferred_refinement_revisions
                    WHERE project_id = asset.project_id AND asset_id = asset.id
                    ORDER BY revision DESC LIMIT 1
                ) AS captured ON true
                WHERE asset.project_id = %s {keyset}
                ORDER BY asset.id LIMIT %s""",
                params,
            )
            return cursor.fetchall()

    def _current(self, cursor, project_id: UUID, asset_id: UUID) -> dict[str, Any] | None:
        cursor.execute(
            f"""SELECT asset_id, revision, generation_id, promoted_by, promoted_at
            FROM {self.repository.schema}.preferred_refinement_revisions
            WHERE project_id = %s AND asset_id = %s
            ORDER BY revision DESC LIMIT 1""",
            (project_id, asset_id),
        )
        return cursor.fetchone()

    def promote(
        self, *, project_id: UUID, asset_id: UUID, generation_id: UUID,
        expected_revision: int, promoted_by: str | None = None,
    ) -> dict[str, Any]:
        if expected_revision < 0:
            raise ValueError("expected_revision must be nonnegative.")
        schema = self.repository.schema
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                (f"{schema}:production-refinement:{project_id}:{asset_id}",),
            )
            cursor.execute(
                f"""SELECT completed_at FROM {schema}.refinement_generations
                WHERE id = %s AND project_id = %s AND asset_id = %s""",
                (generation_id, project_id, asset_id),
            )
            generation = cursor.fetchone()
            if generation is None:
                raise KeyError(generation_id)
            if generation["completed_at"] is None:
                raise ValueError("Only completed generations can be promoted.")
            current = self._current(cursor, project_id, asset_id)
            revision = current["revision"] if current is not None else 0
            if revision != expected_revision:
                raise RefinementProfileConflict(f"The current revision is {revision}.")
            if current is not None and current["generation_id"] == generation_id:
                return current
            cursor.execute(
                f"""INSERT INTO {schema}.preferred_refinement_revisions
                (project_id, asset_id, revision, generation_id, promoted_by)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING asset_id, revision, generation_id, promoted_by, promoted_at""",
                (project_id, asset_id, revision + 1, generation_id, promoted_by),
            )
            return cursor.fetchone()
