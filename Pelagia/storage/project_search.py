"""Project-authorized identity lookup across PostgreSQL and the archive registry."""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from .observation_visibility import visible_observation_sql


def _live_identities(schema: str) -> str:
    # Every branch starts with an exact identity lookup. Join the owning
    # project after resolving the true owner of legacy frame and ROI records.
    sources = [
        "SELECT id, id AS project_id, 'project' AS kind FROM {s}.projects WHERE id = target.id",
        "SELECT id, project_id, 'asset' FROM {s}.raw_assets WHERE id = target.id",
        "SELECT id, project_id, 'acquisition_run' FROM {s}.runs WHERE id = target.id",
        "SELECT id, project_id, 'processing_run' FROM {s}.processing_runs WHERE id = target.id",
        "SELECT id, project_id, 'generation' FROM {s}.refinement_generations WHERE id = target.id",
        f"""SELECT id, project_id, 'observation' FROM {schema}.versioned_refined_rois rois
            WHERE id = target.id AND {visible_observation_sql(schema)}""",
        """SELECT frame.id, asset.project_id, 'frame' FROM {s}.frames frame
            JOIN {s}.raw_assets asset ON asset.id = frame.asset_id
            WHERE frame.id = target.id
              AND frame.metadata #>> '{live_preview,is_sandbox}' IS DISTINCT FROM 'true'""",
    ]
    for table, kind in (("detection_candidate", "candidate_roi"), ("detections_refined", "legacy_refined_roi")):
        sources.append(f"""
            SELECT item.id, asset.project_id, '{kind}' FROM {schema}.{table} item
            JOIN {schema}.frames frame ON frame.id = item.frame_id
            JOIN {schema}.raw_assets asset ON asset.id = frame.asset_id
            WHERE item.id = target.id
              AND frame.metadata #>> '{{live_preview,is_sandbox}}' IS DISTINCT FROM 'true'
        """)
    return " UNION ALL ".join(query.replace("{s}", schema) for query in sources)


class ProjectSearchRepository:
    def __init__(self, repository):
        self.repository = repository
        self.schema = repository.schema

    def _authority(self, user_id: str, is_admin: bool) -> tuple[str, tuple]:
        if is_admin:
            return "TRUE", ()
        return f"""EXISTS (
            SELECT 1 FROM {self.schema}.project_memberships membership
            WHERE membership.project_id = project.id AND membership.user_id = %s
        )""", (user_id,)

    def lookup_live(self, record_id: UUID, *, user_id: str, is_admin: bool) -> list[dict]:
        authority, params = self._authority(user_id, is_admin)
        with self.repository.connect() as connection:
            return connection.execute(f"""
                SELECT match.id, match.kind, project.id AS project_id,
                       project.project_key, project.project_name, project.is_active
                FROM (VALUES (%s::uuid)) AS target(id)
                CROSS JOIN LATERAL ({_live_identities(self.schema)}) AS match(id, project_id, kind)
                JOIN {self.schema}.projects project ON project.id = match.project_id
                WHERE {authority}
                ORDER BY project.project_key, match.kind
            """, (record_id, *params)).fetchall()

    def lookup_archives(self, archive_ids: Sequence[UUID], *, user_id: str, is_admin: bool) -> list[dict]:
        if not archive_ids:
            return []
        authority, params = self._authority(user_id, is_admin)
        with self.repository.connect() as connection:
            return connection.execute(f"""
                SELECT archive.id, location.id AS copy_id, location.locator, archive.exported_at,
                       location.availability, location.checked_at, location.artifact_kind,
                       project.id AS project_id, project.project_key, project.project_name
                FROM {self.schema}.project_archives archive
                JOIN {self.schema}.project_archive_locations location ON location.archive_id = archive.id
                JOIN {self.schema}.projects project ON project.id = archive.project_id
                WHERE archive.id = ANY(%s::uuid[]) AND {authority}
                ORDER BY archive.exported_at DESC, archive.id, location.id
            """, (list(archive_ids), *params)).fetchall()

    def has_missing_archives(self, indexed: Sequence[UUID], *, user_id: str, is_admin: bool) -> bool:
        authority, params = self._authority(user_id, is_admin)
        with self.repository.connect() as connection:
            return connection.execute(f"""
                SELECT EXISTS (
                    SELECT 1 FROM {self.schema}.project_archives archive
                    JOIN {self.schema}.projects project ON project.id = archive.project_id
                    WHERE NOT archive.id = ANY(%s::uuid[]) AND {authority}
                ) AS has_archives
            """, (list(indexed), *params)).fetchone()["has_archives"]
