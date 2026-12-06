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
                           asset.metadata AS media_metadata, asset.checksum,
                           captured.generation_id AS preferred_generation_id
                FROM {schema}.raw_assets AS asset
                {preference_join} LATERAL (
                    SELECT revision, generation_id FROM {schema}.preferred_refinement_revisions
                    WHERE project_id = asset.project_id AND asset_id = asset.id
                    ORDER BY revision DESC LIMIT 1
                ) AS captured ON true
                WHERE asset.project_id = %s
                  AND NOT (asset.metadata ? 'asset_archive') {keyset}
                ORDER BY asset.id LIMIT %s""",
                params,
            )
            return cursor.fetchall()

    def query_assets(
        self,
        *,
        project_id: UUID,
        after_id: UUID | None,
        limit: int,
        preferred_only: bool = False,
        search: str | None = None,
        kind: str | None = None,
        archived: bool = False,
        sort: str = "id",
        direction: str = "asc",
    ) -> tuple[list[dict[str, Any]], int, list[dict[str, Any]]]:
        """Return one bounded page plus exact count and bounded kind facets."""
        if not 1 <= limit <= 251:
            raise ValueError("Invalid asset page size.")
        frame_values = []
        for key in ("source_frame_count", "opencv_source_frame_count"):
            text = f"asset.metadata->>'{key}'"
            frame_values.append(f"CASE WHEN ({text}) ~ '^[0-9]{{1,15}}([.]0+)?$' THEN nullif(({text})::numeric,0) END")
        frames = f"CASE WHEN asset.kind::text='image' THEN 1 ELSE coalesce({', '.join(frame_values)}) END"
        fields = {"id": "asset.id", "filename": "lower(asset.filename)",
                  "kind": "asset.kind::text", "size": "asset.size_bytes",
                  "frames": frames, "created_at": "asset.created_at"}
        if sort not in fields or direction not in {"asc", "desc"}:
            raise ValueError("Unsupported asset ordering.")
        expression = fields[sort]
        comparison = ">" if direction == "asc" else "<"
        order = direction.upper()
        schema = self.repository.schema
        preference_join = "JOIN" if preferred_only else "LEFT JOIN"
        archive_clause = (
            "asset.metadata ? 'asset_archive'"
            if archived else "NOT (asset.metadata ? 'asset_archive')"
        )
        base_clauses = ["asset.project_id = %s", archive_clause]
        base_params: list[Any] = [project_id]
        normalized_search = (search or "").strip()
        if normalized_search:
            escaped = normalized_search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pattern = f"%{escaped}%"
            base_clauses.append(
                "(asset.filename ILIKE %s ESCAPE E'\\\\' "
                "OR asset.id::text ILIKE %s ESCAPE E'\\\\' "
                "OR asset.run_id::text ILIKE %s ESCAPE E'\\\\' "
                "OR EXISTS (SELECT 1 FROM unnest(asset.collections) AS collection(value) "
                "WHERE collection.value ILIKE %s ESCAPE E'\\\\'))"
            )
            base_params.extend([pattern, pattern, pattern, pattern])
        matching_clauses = list(base_clauses)
        matching_params = list(base_params)
        if kind is not None:
            matching_clauses.append(f"asset.kind = %s::{schema}.asset_kind")
            matching_params.append(kind)
        page_clauses = list(matching_clauses)
        page_params = list(matching_params)
        lateral = f"""{preference_join} LATERAL (
            SELECT revision, generation_id FROM {schema}.preferred_refinement_revisions
            WHERE project_id = asset.project_id AND asset_id = asset.id
            ORDER BY revision DESC LIMIT 1
        ) AS captured ON true"""
        with self.repository.connect() as connection, connection.cursor() as cursor:
            # This remains a live query rather than a frozen population. Keep
            # its page, exact count, and facets coherent at one DB snapshot.
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            if after_id is not None:
                cursor.execute(
                    f"SELECT {expression} AS value FROM {schema}.raw_assets asset WHERE asset.id=%s AND asset.project_id=%s",
                    (after_id, project_id),
                )
                anchor = cursor.fetchone()
                if anchor is None:
                    raise ValueError("Asset cursor is unavailable in this project.")
                if anchor["value"] is None:
                    page_clauses.append(f"({expression}) IS NULL AND asset.id {comparison} %s")
                    page_params.append(after_id)
                else:
                    page_clauses.append(f"(({expression}) IS NULL OR (({expression}),asset.id) {comparison} (%s,%s))")
                    page_params.extend([anchor["value"], after_id])
            cursor.execute(
                f"""SELECT asset.id, asset.run_id AS acquisition_run_id, asset.filename,
                           asset.kind::text, asset.collections, asset.size_bytes, captured.revision,
                           asset.metadata AS media_metadata, asset.checksum,
                           captured.generation_id AS preferred_generation_id
                FROM {schema}.raw_assets AS asset
                {lateral}
                WHERE {' AND '.join(page_clauses)}
                ORDER BY {expression} {order} NULLS LAST, asset.id {order} LIMIT %s""",
                (*page_params, limit),
            )
            rows = cursor.fetchall()
            cursor.execute(
                f"""SELECT COUNT(*) AS count
                FROM {schema}.raw_assets AS asset
                {lateral}
                WHERE {' AND '.join(matching_clauses)}""",
                tuple(matching_params),
            )
            matching_count = int(cursor.fetchone()["count"])
            cursor.execute(
                f"""SELECT asset.kind::text AS kind, COUNT(*) AS count
                FROM {schema}.raw_assets AS asset
                {lateral}
                WHERE {' AND '.join(base_clauses)}
                GROUP BY asset.kind ORDER BY asset.kind::text""",
                tuple(base_params),
            )
            facets = [{"kind": row["kind"], "count": int(row["count"])} for row in cursor.fetchall()]
        return rows, matching_count, facets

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
