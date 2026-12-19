"""Project-scoped durable read models for the end-user status dashboard."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from typing import Any, Sequence
from uuid import UUID

from psycopg.errors import QueryCanceled

from ..domain import AssetKind, DEFAULT_COLLECTION, normalize_collections
from ..utils.serialization import json_ready
from .postgres import PostgresRepository


TERMINAL_JOB_STATUSES = frozenset({"succeeded", "failed", "cancelled", "dead_lettered"})
DASHBOARD_SOURCE_METADATA_FIELDS = (
    "display_name", "description", "instrument", "deployment", "deployment_id",
    "cruise", "station", "station_id", "sample_id", "depth_m", "operator",
    "acquired_at", "source_timestamp_utc", "source_frame_count", "fps", "width",
    "height", "duration_seconds", "line_scan_rate_hz", "calibration_revision",
    "pixel_size_um",
)
_SOURCE_METADATA_SQL = "jsonb_strip_nulls(jsonb_build_object(" + ",".join(
    f"'{key}',asset.metadata->'{key}'" for key in DASHBOARD_SOURCE_METADATA_FIELDS
) + "))"


class DashboardJobConflict(ValueError):
    """A requested job visibility transition is not valid for its durable state."""


class DashboardAssetConflict(ValueError):
    """A requested asset metadata transition is not valid for its durable state."""


# Recipe and preparation activity labels omit the separately displayed asset.
# The frozen recipe also recovers the preset name from older progress summaries.
_JOB_ACTIVITY_SUMMARY = """COALESCE(
    'Apply ' || NULLIF(payload #>> '{registered_preset_recipe,preset,name}', ''),
    CASE WHEN payload->>'preparation_pipeline' = 'full_frame_extract_segment_v1'
         THEN 'Prepare registered source' END,
    summary
)"""


_SAFE_JOB_COLUMNS = """
    id, project_id, run_id, asset_id, stage::text, status::text, priority,
    attempt_count, max_attempts, available_at, failure_category,
    submitted_by_user_id, submitted_by_username, """ + _JOB_ACTIVITY_SUMMARY + """ AS summary, progress,
    control_reason, error_message, created_at, updated_at, started_at,
    finished_at, lease_expires_at, archived_at, archived_by_user_id,
    archived_by_username, archive_reason,
    CASE WHEN jsonb_typeof(result->'warnings') = 'array' THEN result->'warnings' ELSE NULL END AS processing_warnings,
    result->'source_frame_count_reported' AS source_frame_count_reported,
    result->'source_frame_count_decoded' AS source_frame_count_decoded,
    result->'reused_stages' AS reused_stages,
    result->'executed_stages' AS executed_stages,
    result->'ml_evidence'->>'inference_run_id' AS inference_run_id,
    payload->>'kind' AS job_kind,
    payload->>'producer_job_id' AS producer_job_id,
    COALESCE(payload->>'handoff_id',result#>>'{ml_evidence,handoff_id}') AS ml_handoff_id,
    payload#>>'{registered_preset_recipe,preset,settings,ml_evidence,enabled}' AS requested_ml
"""


def _uuid(value: UUID | str, *, name: str) -> UUID:
    try:
        return UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a UUID.") from exc


class DashboardRepository:
    """Read and mutate only the operational state exposed by the user dashboard."""

    def __init__(self, repository: PostgresRepository) -> None:
        self.repository = repository

    def source_frame_total(self, *, project_id: str) -> int:
        with self.repository.connect() as connection:
            row = connection.execute(
                f"""SELECT coalesce(sum(media_count), 0) AS total
                    FROM {self.repository.schema}.raw_assets
                    WHERE project_id = %s AND kind IN ('image', 'video', 'image_sequence')
                      AND NOT (metadata ? 'asset_archive')""",
                (project_id,),
            ).fetchone()
        return int(row["total"])

    def overview_backlog(
        self,
        *,
        project_id: str,
        ml_window_seconds: int = 300,
        include_processing_throughput: bool = True,
    ) -> dict[str, Any]:
        """Return the durable work that is intentionally absent from job pages.

        A versioned population freezes every selected asset up front but only
        materializes a bounded number of child jobs.  Counting only
        ``processing_jobs`` therefore makes a large submission look nearly
        complete when it has merely reached its materialization window.  Keep
        that population backlog separate from the job queue; the two values
        have different units and must never be summed in the UI.

        ML throughput is measured from committed handoff units, not requests
        sent to Oracle.  That makes the rate durable and avoids claiming work
        which has not yet been published to Pelagia.
        """
        project = _uuid(project_id, name="project_id")
        window = min(max(30, int(ml_window_seconds)), 3_600)
        with self.repository.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    WITH active_populations AS (
                        SELECT id
                        FROM {self.repository.schema}.processing_submissions
                        WHERE project_id = %s
                          AND kind = 'versioned_population'
                          AND status IN ('accepted', 'planning', 'processing')
                    ), population AS (
                        SELECT
                            COUNT(*) FILTER (WHERE member.state = 'pending')::bigint
                                AS unmaterialized_assets,
                            COUNT(*) FILTER (WHERE member.state = 'planned')::bigint
                                AS planned_assets,
                            COUNT(*) FILTER (WHERE member.state = 'blocked')::bigint
                                AS blocked_assets
                        FROM {self.repository.schema}.processing_population_assets member
                        JOIN active_populations population
                          ON population.id = member.submission_id
                    ), submissions AS (
                        SELECT COUNT(*)::bigint AS planning_submissions
                        FROM {self.repository.schema}.processing_submissions submission
                        WHERE submission.project_id = %s
                          AND submission.status IN ('accepted', 'planning')
                          AND COALESCE(
                              submission.progress->>'more_jobs_being_prepared', 'false'
                          ) = 'true'
                    ), dispatches AS (
                        SELECT COUNT(*)::bigint AS deferred_successor_dispatches
                        FROM {self.repository.schema}.processing_job_dispatches
                        WHERE project_id = %s AND status = 'pending'
                    ), active_submission_units AS (
                        SELECT COUNT(*)::bigint AS active_submission_units
                        FROM {self.repository.schema}.processing_submission_units unit
                        JOIN {self.repository.schema}.processing_jobs job ON job.id = unit.job_id
                        WHERE unit.project_id = %s
                          AND unit.released_at IS NULL
                          AND job.status IN ('queued', 'leased', 'working', 'paused')
                    )
                    SELECT population.unmaterialized_assets, population.planned_assets,
                           population.blocked_assets, submissions.planning_submissions,
                           dispatches.deferred_successor_dispatches,
                           active_submission_units.active_submission_units
                    FROM population CROSS JOIN submissions CROSS JOIN dispatches
                    CROSS JOIN active_submission_units
                    """,
                    (project, project, project, project),
                )
                row = cursor.fetchone() or {}
        processing_frames = None
        ml_rois = None
        if include_processing_throughput:
            try:
                with self.repository.connect() as connection:
                    with connection.cursor() as cursor:
                        cursor.execute("SELECT set_config('statement_timeout', '1200', true)")
                        cursor.execute(
                            f"""
                            WITH recent_jobs AS MATERIALIZED (
                                SELECT id, project_id
                                FROM {self.repository.schema}.processing_jobs
                                WHERE project_id = %s AND archived_at IS NULL
                                  AND updated_at >= NOW() - (%s * INTERVAL '1 second')
                            )
                            SELECT COALESCE(SUM(frames.count), 0)::bigint AS committed_frames
                            FROM recent_jobs job
                            CROSS JOIN LATERAL (
                                SELECT COUNT(DISTINCT checkpoint.frame_id)::bigint AS count
                                FROM {self.repository.schema}.processing_recipe_checkpoints checkpoint
                                WHERE checkpoint.project_id = job.project_id
                                  AND checkpoint.job_id = job.id
                                  AND checkpoint.completed_at >= NOW() - (%s * INTERVAL '1 second')
                                OFFSET 0
                            ) frames
                            """,
                            (project, window, window),
                        )
                        processing_frames = int((cursor.fetchone() or {}).get("committed_frames") or 0)
            except QueryCanceled:
                # Optional rate telemetry is bounded independently from the
                # durable queue/backlog response.
                processing_frames = None
        try:
            with self.repository.connect() as connection:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT set_config('statement_timeout', '1200', true)")
                    cursor.execute(
                        f"""
                        WITH recent_handoffs AS MATERIALIZED (
                            SELECT id, project_id
                            FROM {self.repository.schema}.preset_ml_handoffs
                            WHERE project_id = %s
                              AND updated_at >= NOW() - (%s * INTERVAL '1 second')
                        )
                        SELECT COALESCE(SUM(observations.count), 0)::bigint AS committed_rois
                        FROM recent_handoffs handoff
                        CROSS JOIN LATERAL (
                            SELECT COALESCE(SUM(unit.observation_count), 0)::bigint AS count
                            FROM {self.repository.schema}.preset_ml_handoff_units unit
                            WHERE unit.project_id = handoff.project_id
                              AND unit.handoff_id = handoff.id
                              AND unit.status = 'complete'
                              AND unit.completed_at >= NOW() - (%s * INTERVAL '1 second')
                            OFFSET 0
                        ) observations
                        """,
                        (project, window, window),
                    )
                    ml_rois = int((cursor.fetchone() or {}).get("committed_rois") or 0)
        except QueryCanceled:
            # Preserve any processing sample: ML has its own bounded query.
            ml_rois = None
        return {
            "assets_awaiting_planning": int(row.get("unmaterialized_assets") or 0),
            "planned_assets": int(row.get("planned_assets") or 0),
            "blocked_assets": int(row.get("blocked_assets") or 0),
            "planning_submissions": int(row.get("planning_submissions") or 0),
            "deferred_successor_dispatches": int(row.get("deferred_successor_dispatches") or 0),
            "active_submission_units": int(row.get("active_submission_units") or 0),
            "processing_committed_frames": processing_frames,
            "ml_committed_rois": ml_rois,
            "ml_window_seconds": window,
        }

    def list_activities(
        self,
        *,
        project_id: UUID | str,
        limit: int,
        after_sort_value: Any | None = None,
        after_sort_is_null: bool = False,
        after_id: UUID | str | None = None,
        include_archived: bool = False,
        statuses: Sequence[str] = (),
        stages: Sequence[str] = (),
        asset_id: UUID | str | None = None,
        sort: str = "updated",
        direction: str = "desc",
    ) -> list[dict[str, Any]]:
        project = _uuid(project_id, name="project_id")
        if not 1 <= int(limit) <= 251:
            raise ValueError("Activity page size must be between 1 and 251.")
        sort_expressions = {
            "summary": f"COALESCE(NULLIF(btrim({_JOB_ACTIVITY_SUMMARY}), ''), job.id::text)",
            "stage": "job.stage::text",
            "status": "job.status::text",
            "asset": "COALESCE(asset.filename, job.asset_id::text, 'Not attributed')",
            # This deliberately mirrors queue_status.normalize_job(): counters
            # from a prior attempt and unknown/unreported totals do not claim a
            # percentage.  A NULL value is sorted after known progress in both
            # directions, rather than inventing a zero-percent value.
            "progress": """
                CASE
                    WHEN jsonb_typeof(job.progress) = 'object'
                     -- Queued/retry and dependency-wait states are displayed as
                     -- waiting, rather than as an in-progress percentage.
                     AND job.status::text <> 'queued'
                     AND job.control_reason IS DISTINCT FROM 'dependency_wait:oracle_builder'
                     AND (job.progress->>'attempt_count' IS NULL
                          OR (CASE WHEN job.progress->>'attempt_count' ~ '^-?[0-9]+$'
                                   THEN (job.progress->>'attempt_count')::numeric END
                              = job.attempt_count::numeric))
                     AND (CASE WHEN job.progress->>'total' ~ '^-?(?:[0-9]+(?:\\.[0-9]*)?|\\.[0-9]+)(?:[eE][+-]?[0-9]+)?$'
                               THEN (job.progress->>'total')::numeric END) > 0
                     AND (job.progress->'total_known' = 'true'::jsonb
                          OR (NOT job.progress ? 'total_known'
                              AND (CASE WHEN job.progress->>'total' ~ '^-?(?:[0-9]+(?:\\.[0-9]*)?|\\.[0-9]+)(?:[eE][+-]?[0-9]+)?$'
                                        THEN (job.progress->>'total')::numeric END) > 0))
                    THEN LEAST(100.0, GREATEST(0.0,
                        (CASE WHEN job.progress->>'completed' ~ '^-?(?:[0-9]+(?:\\.[0-9]*)?|\\.[0-9]+)(?:[eE][+-]?[0-9]+)?$'
                              THEN (job.progress->>'completed')::numeric ELSE 0.0 END)
                        / (CASE WHEN job.progress->>'total' ~ '^-?(?:[0-9]+(?:\\.[0-9]*)?|\\.[0-9]+)(?:[eE][+-]?[0-9]+)?$'
                                  THEN (job.progress->>'total')::numeric END) * 100.0
                    ))
                END
            """,
            "updated": "job.updated_at",
        }
        if sort not in sort_expressions:
            raise ValueError("Unknown activity sort.")
        if direction not in {"asc", "desc"}:
            raise ValueError("Unknown activity sort direction.")
        sort_expression = sort_expressions[sort]
        comparison = ">" if direction == "asc" else "<"
        sql_direction = direction.upper()
        clauses = ["job.project_id = %s"]
        params: list[Any] = [project]
        if not include_archived:
            clauses.append("job.archived_at IS NULL")
        if statuses:
            clauses.append("job.status::text = ANY(%s::text[])")
            params.append(list(statuses))
        if stages:
            clauses.append("job.stage::text = ANY(%s::text[])")
            params.append(list(stages))
        if asset_id is not None:
            clauses.append("job.asset_id = %s")
            params.append(_uuid(asset_id, name="asset_id"))
        if after_sort_value is not None or after_id is not None:
            if after_id is None:
                raise ValueError("Activity cursor value and id must be supplied together.")
            after_uuid = _uuid(after_id, name="after_id")
            if after_sort_is_null:
                clauses.append(f"{sort_expression} IS NULL AND job.id {comparison} %s")
                params.append(after_uuid)
            else:
                # NULL values always form the final group, independent of sort
                # direction.  Include that group after all remaining known
                # values so keyset pagination cannot skip unknown progress.
                clauses.append(
                    f"({sort_expression} IS NULL OR "
                    f"({sort_expression} IS NOT NULL AND ({sort_expression}, job.id) {comparison} (%s, %s)))"
                )
                params.extend([after_sort_value, after_uuid])
        params.append(int(limit))
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT {_SAFE_JOB_COLUMNS}, asset.filename AS asset_filename,
                    {sort_expression} AS dashboard_sort_value
                FROM {self.repository.schema}.processing_jobs job
                LEFT JOIN LATERAL (
                    SELECT source.filename
                    FROM {self.repository.schema}.raw_assets source
                    WHERE source.id = job.asset_id AND source.project_id = job.project_id
                    LIMIT 1
                ) asset ON TRUE
                WHERE {' AND '.join(clauses)}
                ORDER BY {sort_expression} {sql_direction} NULLS LAST,
                         job.id {sql_direction} LIMIT %s""",
                tuple(params),
            )
            return cursor.fetchall()

    def get_job(self, job_id: UUID | str, *, project_id: UUID | str) -> dict[str, Any] | None:
        job = _uuid(job_id, name="job_id")
        project = _uuid(project_id, name="project_id")
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT {_SAFE_JOB_COLUMNS},
                    (SELECT asset.filename FROM {self.repository.schema}.raw_assets asset
                     WHERE asset.id = job.asset_id AND asset.project_id = job.project_id) AS asset_filename,
                    (SELECT generation.id FROM {self.repository.schema}.refinement_generations generation
                     WHERE generation.project_id = job.project_id AND (generation.job_id = job.id OR (
                         job.payload #>> '{{registered_preset_recipe,reuse,mode}}' = 'ml_only'
                         AND generation.id::text = job.payload #>> '{{registered_preset_recipe,reuse,generation_id}}'))
                     ORDER BY generation.created_at, generation.id LIMIT 1) AS generation_id,
                    (SELECT generation.completed_at FROM {self.repository.schema}.refinement_generations generation
                     WHERE generation.project_id = job.project_id AND (generation.job_id = job.id OR (
                         job.payload #>> '{{registered_preset_recipe,reuse,mode}}' = 'ml_only'
                         AND generation.id::text = job.payload #>> '{{registered_preset_recipe,reuse,generation_id}}'))
                     ORDER BY generation.created_at, generation.id LIMIT 1) AS generation_completed_at
                FROM {self.repository.schema}.processing_jobs job
                WHERE id = %s AND project_id = %s""",
                (job, project),
            )
            return cursor.fetchone()

    def set_job_archived(
        self,
        job_id: UUID | str,
        *,
        project_id: UUID | str,
        archived: bool,
        actor_user_id: str | None,
        actor_username: str,
        reason: str | None,
    ) -> dict[str, Any]:
        job = _uuid(job_id, name="job_id")
        project = _uuid(project_id, name="project_id")
        normalized_reason = None if reason is None else str(reason).strip() or None
        if normalized_reason is not None and len(normalized_reason) > 2_000:
            raise ValueError("Archive reason must be at most 2000 characters.")
        with self.repository.connect() as connection:
            try:
                with connection.cursor() as cursor:
                    cursor.execute(
                        f"""SELECT id, status::text, archived_at
                        FROM {self.repository.schema}.processing_jobs
                        WHERE id = %s AND project_id = %s FOR UPDATE""",
                        (job, project),
                    )
                    current = cursor.fetchone()
                    if current is None:
                        raise KeyError(str(job))
                    if archived:
                        if current["archived_at"] is not None:
                            raise DashboardJobConflict("Job is already archived.")
                        if current["status"] not in TERMINAL_JOB_STATUSES:
                            raise DashboardJobConflict("Only terminal jobs can be archived.")
                        cursor.execute(
                            f"""UPDATE {self.repository.schema}.processing_jobs
                            SET archived_at = NOW(), archived_by_user_id = %s,
                                archived_by_username = %s, archive_reason = %s
                            WHERE id = %s AND project_id = %s
                              AND archived_at IS NULL
                              AND status IN ('succeeded', 'failed', 'cancelled', 'dead_lettered')
                            RETURNING {_SAFE_JOB_COLUMNS}""",
                            (actor_user_id, actor_username, normalized_reason, job, project),
                        )
                        event_type = "job.archived"
                    else:
                        if current["archived_at"] is None:
                            raise DashboardJobConflict("Job is not archived.")
                        cursor.execute(
                            f"""UPDATE {self.repository.schema}.processing_jobs
                            SET archived_at = NULL, archived_by_user_id = NULL,
                                archived_by_username = NULL, archive_reason = NULL
                            WHERE id = %s AND project_id = %s AND archived_at IS NOT NULL
                            RETURNING {_SAFE_JOB_COLUMNS}""",
                            (job, project),
                        )
                        event_type = "job.unarchived"
                    row = cursor.fetchone()
                    if row is None:
                        raise DashboardJobConflict("Job state changed while its archive state was updated.")
                    self.repository._append_job_event(  # transaction-coupled operational history
                        cursor,
                        str(job),
                        event_type,
                        {
                            "reason": normalized_reason,
                            "actor_user_id": actor_user_id,
                            "actor_username": actor_username,
                        },
                    )
                connection.commit()
                return row
            except Exception:
                connection.rollback()
                raise

    def asset_progress_page(
        self,
        *,
        project_id: UUID | str,
        limit: int,
        after_value: Any | None = None,
        after_id: UUID | str | None = None,
        search: str | None = None,
        sort: str = "name",
        direction: str = "asc",
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        project = _uuid(project_id, name="project_id")
        after = None if after_id is None else _uuid(after_id, name="after_id")
        if not 1 <= int(limit) <= 251:
            raise ValueError("Progress page size must be between 1 and 251.")
        sort_expressions = {"name": "asset.filename", "count": "1::bigint"}
        if sort not in sort_expressions:
            raise ValueError("Unknown progress sort.")
        if direction not in {"asc", "desc"}:
            raise ValueError("Unknown progress sort direction.")
        sort_expression = sort_expressions[sort]
        comparison = ">" if direction == "asc" else "<"
        sql_direction = direction.upper()
        clauses = ["asset.project_id = %s", "NOT (asset.metadata ? 'asset_archive')"]
        params: list[Any] = [project]
        normalized_search = (search or "").strip()
        if normalized_search:
            escaped = normalized_search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            clauses.append("(asset.filename ILIKE %s ESCAPE E'\\\\' OR asset.id::text ILIKE %s ESCAPE E'\\\\')")
            params.extend([f"%{escaped}%", f"%{escaped}%"])
        if after_value is not None or after is not None:
            if after_value is None or after is None:
                raise ValueError("Progress cursor value and id must be supplied together.")
            clauses.append(f"({sort_expression}, asset.id) {comparison} (%s, %s)")
            params.extend([after_value, after])
        schema = self.repository.schema
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            cursor.execute(
                f"""SELECT asset.id, asset.run_id, asset.filename, asset.kind::text,
                    asset.collections, asset.size_bytes, asset.checksum, asset.media_count,
                    asset.created_at, run.instrument,
                    asset.metadata->>'source_scan_mode' AS source_scan_mode,
                    asset.metadata->>'source_foreground_polarity' AS source_foreground_polarity,
                    asset.metadata#>>'{{line_scan_geometry,scan_axis}}' AS line_scan_axis,
                    CASE WHEN jsonb_typeof(asset.metadata->'user_metadata') = 'object'
                         THEN asset.metadata->'user_metadata' ELSE '{{}}'::jsonb END AS user_metadata,
                    {_SOURCE_METADATA_SQL} AS source_metadata_raw,
                    jsonb_build_object(
                        'source_frame_count',asset.metadata->'source_frame_count',
                        'opencv_source_frame_count',asset.metadata->'opencv_source_frame_count'
                    ) AS registered_media_metadata,
                    (SELECT generation_id FROM {schema}.preferred_refinement_revisions
                     WHERE project_id=asset.project_id AND asset_id=asset.id
                     ORDER BY revision DESC LIMIT 1) AS preferred_generation_id,
                    (SELECT job.payload #>> '{{registered_preset_recipe,preset,name}}'
                     FROM {schema}.preferred_refinement_revisions preferred
                     JOIN {schema}.refinement_generations generation
                       ON generation.id=preferred.generation_id AND generation.project_id=preferred.project_id
                     LEFT JOIN {schema}.processing_jobs job
                       ON job.id=generation.job_id AND job.project_id=generation.project_id
                     WHERE preferred.project_id=asset.project_id AND preferred.asset_id=asset.id
                     ORDER BY preferred.revision DESC LIMIT 1) AS production_preset_name
                FROM {schema}.raw_assets asset
                JOIN {schema}.runs run ON run.id=asset.run_id AND run.project_id=asset.project_id
                WHERE {' AND '.join(clauses)}
                ORDER BY {sort_expression} {sql_direction}, asset.id {sql_direction} LIMIT %s""",
                (*params, int(limit)),
            )
            assets = cursor.fetchall()
            stages = self._asset_stage_rows(cursor, project, [row["id"] for row in assets])
        return assets, stages

    def update_asset_metadata(
        self,
        *,
        project_id: UUID | str,
        asset_ids: Sequence[UUID | str],
        collection_operation: str | None,
        collection_values: Sequence[str],
        metadata_set: dict[str, Any],
        metadata_remove: Sequence[str],
        actor_user_id: str | None,
        actor_username: str,
    ) -> list[dict[str, Any]]:
        """Atomically edit non-scientific asset metadata for an exact project scope."""
        project = _uuid(project_id, name="project_id")
        assets = list(dict.fromkeys(_uuid(value, name="asset_id") for value in asset_ids))
        if not assets:
            raise ValueError("At least one asset is required.")
        if len(assets) > 250:
            raise ValueError("At most 250 assets may be edited at once.")
        if collection_operation not in {None, "set", "add", "remove"}:
            raise ValueError("Unknown collection operation.")
        now = datetime.now(timezone.utc).isoformat()
        schema = self.repository.schema
        with self.repository.connect() as connection:
            try:
                with connection.cursor() as cursor:
                    cursor.execute(
                        f"""SELECT asset.id, asset.run_id, asset.kind::text,
                            asset.collections, asset.metadata, run.metadata AS run_metadata
                        FROM {schema}.raw_assets asset
                        JOIN {schema}.runs run
                          ON run.id=asset.run_id AND run.project_id=asset.project_id
                        WHERE asset.project_id=%s AND asset.id=ANY(%s::uuid[])
                        ORDER BY asset.id FOR UPDATE OF asset, run""",
                        (project, assets),
                    )
                    rows = cursor.fetchall()
                    if len(rows) != len(assets):
                        raise KeyError("One or more assets are unavailable in this project.")
                    updated: list[tuple[UUID, list[str], str]] = []
                    audits: list[tuple[UUID, UUID, dict[str, Any]]] = []
                    for row in rows:
                        metadata = dict(row.get("metadata") or {})
                        if isinstance(metadata.get("asset_archive"), dict):
                            raise DashboardAssetConflict(
                                "Archived assets must be restored before their metadata can be edited."
                            )
                        if str(row["kind"]) == AssetKind.TELEMETRY.value:
                            raise DashboardAssetConflict(
                                "Telemetry source metadata is managed through the telemetry workflow."
                            )
                        old_collections = list(row.get("collections") or [])
                        collections = self._updated_collections(
                            old_collections,
                            collection_operation,
                            collection_values,
                        )
                        user_metadata = metadata.get("user_metadata")
                        user_metadata = dict(user_metadata) if isinstance(user_metadata, dict) else {}
                        old_user_metadata = dict(user_metadata)
                        for key in metadata_remove:
                            user_metadata.pop(key, None)
                        user_metadata.update(metadata_set)
                        changed_keys = sorted({
                            key for key in [*metadata_set, *metadata_remove]
                            if old_user_metadata.get(key) != user_metadata.get(key)
                            or (key in old_user_metadata) != (key in user_metadata)
                        })
                        collections_changed = old_collections != collections
                        if not collections_changed and not changed_keys:
                            continue
                        metadata["user_metadata"] = user_metadata
                        metadata["collections"] = collections
                        metadata["user_metadata_updated_at"] = now
                        metadata["user_metadata_updated_by_username"] = actor_username
                        if actor_user_id:
                            metadata["user_metadata_updated_by_user_id"] = str(actor_user_id)
                        updated.append(
                            (UUID(str(row["id"])), collections, json.dumps(json_ready(metadata)))
                        )
                        run_id = UUID(str(row["run_id"]))
                        if collections_changed:
                            self._update_registration_collections(
                                cursor,
                                project_id=project,
                                run_id=run_id,
                                run_metadata=dict(row.get("run_metadata") or {}),
                                collections=collections,
                            )
                        changes: dict[str, Any] = {}
                        if collections_changed:
                            changes["collections"] = {
                                "old": old_collections, "new": collections,
                            }
                        if changed_keys:
                            changes["metadata"] = {
                                key: {
                                    "old": self._audit_value(old_user_metadata.get(key)),
                                    "new": self._audit_value(user_metadata.get(key)),
                                }
                                for key in changed_keys
                            }
                        audits.append((UUID(str(row["id"])), run_id, changes))
                    if updated:
                        values_sql = ",".join(["(%s::uuid,%s::text[],%s::jsonb)"] * len(updated))
                        values_params: list[Any] = []
                        for asset, collections, metadata_json in updated:
                            values_params.extend([asset, collections, metadata_json])
                        cursor.execute(
                            f"""UPDATE {schema}.raw_assets asset
                            SET collections=value.collections, metadata=value.metadata
                            FROM (VALUES {values_sql}) value(id, collections, metadata)
                            WHERE asset.id=value.id AND asset.project_id=%s""",
                            (*values_params, project),
                        )
                        cursor.execute(
                            f"""UPDATE {schema}.frame_processing_status status
                            SET collections=asset.collections, updated_at=NOW()
                            FROM {schema}.raw_assets asset
                            WHERE status.project_id=%s AND status.asset_id=asset.id
                              AND asset.project_id=%s AND asset.id=ANY(%s::uuid[])""",
                            (project, project, [item[0] for item in updated]),
                        )
                        for asset, run_id, changes in audits:
                            self.repository._append_job_event(
                                cursor,
                                None,
                                "asset.metadata_updated",
                                {
                                    "project_id": str(project),
                                    "run_id": str(run_id),
                                    "asset_id": str(asset),
                                    "actor_user_id": actor_user_id,
                                    "actor_username": actor_username,
                                    "changes": changes,
                                },
                            )
                    cursor.execute(
                        f"""SELECT id, collections,
                            CASE WHEN jsonb_typeof(metadata->'user_metadata')='object'
                                 THEN metadata->'user_metadata' ELSE '{{}}'::jsonb END AS user_metadata
                        FROM {schema}.raw_assets
                        WHERE project_id=%s AND id=ANY(%s::uuid[]) ORDER BY id""",
                        (project, assets),
                    )
                    changed_ids = {str(item[0]) for item in updated}
                    result = [
                        {**dict(row), "changed": str(row["id"]) in changed_ids}
                        for row in cursor.fetchall()
                    ]
                connection.commit()
                return result
            except Exception:
                connection.rollback()
                raise

    @staticmethod
    def _audit_value(value: Any) -> Any:
        ready = json_ready(value)
        encoded = json.dumps(ready, sort_keys=True, separators=(",", ":"))
        if len(encoded.encode("utf-8")) <= 512:
            return ready
        return {
            "truncated": True,
            "preview": encoded[:256],
            "utf8_bytes": len(encoded.encode("utf-8")),
            "sha256": hashlib.sha256(encoded.encode("utf-8")).hexdigest(),
        }

    def asset_lifecycle_state(self, *, project_id: UUID | str) -> str:
        project = _uuid(project_id, name="project_id")
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"SELECT state FROM {self.repository.schema}.project_asset_lifecycle "
                "WHERE project_id=%s",
                (project,),
            )
            row = cursor.fetchone()
        return str(row["state"]) if row is not None else "open"

    @staticmethod
    def _updated_collections(
        current: list[str], operation: str | None, requested: Sequence[str]
    ) -> list[str]:
        if operation is None:
            return normalize_collections(current)
        values = normalize_collections(requested)
        if operation == "set":
            result = values
        elif operation == "add":
            result = normalize_collections([*current, *values])
        else:
            removed = set(values)
            result = normalize_collections([value for value in current if value not in removed])
        if any(value != DEFAULT_COLLECTION for value in result):
            result = [value for value in result if value != DEFAULT_COLLECTION]
        return result or [DEFAULT_COLLECTION]

    def _update_registration_collections(
        self,
        cursor: Any,
        *,
        project_id: UUID,
        run_id: UUID,
        run_metadata: dict[str, Any],
        collections: list[str],
    ) -> None:
        """Keep mutable registration replay fields aligned with collection edits."""
        registration = run_metadata.get("source_registration")
        if not isinstance(registration, dict):
            return
        registration = dict(registration)
        stored_input = registration.get("input")
        if isinstance(stored_input, dict):
            registration["input"] = {**stored_input, "collections": collections}
        response = registration.get("response")
        if isinstance(response, dict) and isinstance(response.get("preview"), dict):
            registration["response"] = {
                **response,
                "preview": {**response["preview"], "collections": collections},
            }
        run_metadata["source_registration"] = registration
        cursor.execute(
            f"UPDATE {self.repository.schema}.runs SET metadata=%s::jsonb "
            "WHERE id=%s AND project_id=%s",
            (json.dumps(json_ready(run_metadata)), run_id, project_id),
        )

    def collection_progress_page(
        self,
        *,
        project_id: UUID | str,
        limit: int,
        after_value: Any | None = None,
        after_name: str | None = None,
        search: str | None = None,
        sort: str = "name",
        direction: str = "asc",
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        project = _uuid(project_id, name="project_id")
        if not 1 <= int(limit) <= 251:
            raise ValueError("Progress page size must be between 1 and 251.")
        if sort not in {"name", "count"}:
            raise ValueError("Unknown progress sort.")
        if direction not in {"asc", "desc"}:
            raise ValueError("Unknown progress sort direction.")
        sort_expression = "collection" if sort == "name" else "asset_count"
        comparison = ">" if direction == "asc" else "<"
        sql_direction = direction.upper()
        clauses = ["asset.project_id = %s", "NOT (asset.metadata ? 'asset_archive')"]
        params: list[Any] = [project]
        normalized_search = (search or "").strip()
        if normalized_search:
            escaped = normalized_search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            clauses.append("collection.value ILIKE %s ESCAPE E'\\\\'")
            params.append(f"%{escaped}%")
        schema = self.repository.schema
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            cursor_clause = ""
            if after_value is not None or after_name is not None:
                if after_value is None or after_name is None:
                    raise ValueError("Progress cursor value and collection must be supplied together.")
                cursor_clause = f"WHERE ({sort_expression}, collection) {comparison} (%s, %s)"
                params.extend([after_value, str(after_name)])
            cursor.execute(
                f"""WITH grouped AS (
                    SELECT collection.value AS collection, COUNT(*)::bigint AS asset_count
                    FROM {schema}.raw_assets asset
                    CROSS JOIN LATERAL unnest(asset.collections) collection(value)
                    WHERE {' AND '.join(clauses)}
                    GROUP BY collection.value
                )
                SELECT collection, asset_count FROM grouped
                {cursor_clause}
                ORDER BY {sort_expression} {sql_direction}, collection {sql_direction} LIMIT %s""",
                (*params, int(limit)),
            )
            collections = cursor.fetchall()
            stages = self._collection_stage_rows(
                cursor, project, [str(row["collection"]) for row in collections]
            )
        return collections, stages

    def _asset_stage_rows(self, cursor: Any, project_id: UUID, asset_ids: list[Any]) -> list[dict[str, Any]]:
        if not asset_ids:
            return []
        cursor.execute(
            self._stage_progress_sql(group_by_collection=False),
            (project_id, asset_ids, project_id, project_id, project_id),
        )
        return cursor.fetchall()

    def _collection_stage_rows(
        self, cursor: Any, project_id: UUID, collections: list[str]
    ) -> list[dict[str, Any]]:
        if not collections:
            return []
        cursor.execute(
            self._stage_progress_sql(group_by_collection=True),
            (project_id, collections, project_id, project_id, project_id),
        )
        return cursor.fetchall()

    def _stage_progress_sql(self, *, group_by_collection: bool) -> str:
        schema = self.repository.schema
        if group_by_collection:
            scope = f"""SELECT asset.id AS asset_id, collection.value AS group_id
                FROM {schema}.raw_assets asset
                CROSS JOIN LATERAL unnest(asset.collections) collection(value)
                WHERE asset.project_id = %s AND collection.value = ANY(%s::text[])
                  AND NOT (asset.metadata ? 'asset_archive')"""
        else:
            scope = f"""SELECT asset.id AS asset_id, asset.id::text AS group_id
                FROM {schema}.raw_assets asset
                WHERE asset.project_id = %s AND asset.id = ANY(%s::uuid[])
                  AND NOT (asset.metadata ? 'asset_archive')"""
        return f"""
            WITH scope AS ({scope}),
            ordinary_job_assets AS (
                SELECT scope.group_id, scope.asset_id, job.id AS job_id
                FROM scope JOIN {schema}.processing_jobs job ON job.asset_id = scope.asset_id
                UNION
                SELECT scope.group_id, scope.asset_id, unit.job_id
                FROM scope
                JOIN {schema}.frames frame ON frame.asset_id = scope.asset_id
                JOIN {schema}.processing_submission_units unit
                  ON unit.unit_id = frame.id AND unit.stage IN ('preprocess_frames', 'segment')
                UNION
                SELECT scope.group_id, scope.asset_id, unit.job_id
                FROM scope
                JOIN {schema}.frames frame ON frame.asset_id = scope.asset_id
                JOIN {schema}.detection_candidate candidate ON candidate.frame_id = frame.id
                JOIN {schema}.processing_submission_units unit
                  ON unit.unit_id = candidate.id AND unit.stage = 'roi_refinement'
            ),
            ordinary_candidates AS (
                SELECT association.group_id, association.asset_id, job.stage::text AS stage,
                       CASE WHEN attribution.submission_id IS NULL THEN 'latest_job'
                            WHEN job.asset_id = association.asset_id THEN 'submission_jobs'
                            ELSE 'submission_jobs_shared' END::text AS evidence_source,
                       COALESCE(
                           'submission:' || attribution.submission_id::text
                               || ':step:' || COALESCE(attribution.step_id::text, 'none'),
                           'job:' || job.id::text
                       ) AS cohort_id,
                       job.id, job.status::text,
                       job.progress, job.result, job.created_at, job.updated_at,
                       job.archived_at,
                       attribution.planning_finished_at IS NOT NULL AS denominator_final,
                       COALESCE(attribution.created_at, job.created_at) AS cohort_member_created_at
                FROM ordinary_job_assets association
                JOIN {schema}.processing_jobs job ON job.id = association.job_id
                LEFT JOIN LATERAL (
                    SELECT link.submission_id, link.step_id, link.created_at,
                           submission.planning_finished_at
                    FROM {schema}.processing_submission_jobs link
                    JOIN {schema}.processing_submissions submission
                      ON submission.id = link.submission_id
                    WHERE link.job_id = job.id
                    ORDER BY link.created_at DESC, link.submission_id DESC
                    LIMIT 1
                ) attribution ON TRUE
                WHERE job.project_id = %s
                  AND NOT (job.payload ? 'registered_preset_recipe')
            ),
            ordinary_cohorts AS (
                SELECT ordinary_candidates.*,
                       MAX(cohort_member_created_at) OVER (
                           PARTITION BY group_id, asset_id, stage, cohort_id
                       ) AS cohort_created_at
                FROM ordinary_candidates
            ),
            ordinary AS (
                SELECT ordinary_cohorts.*,
                       DENSE_RANK() OVER (
                           PARTITION BY group_id, asset_id, stage
                           ORDER BY cohort_created_at DESC, cohort_id DESC
                       ) AS asset_stage_rank
                FROM ordinary_cohorts
            ),
            recipe_jobs AS (
                SELECT scope.group_id, job.asset_id, configured.stage,
                       'recipe_checkpoint'::text AS evidence_source,
                       job.id, job.status::text, job.progress, job.result,
                       job.created_at, job.updated_at, job.archived_at,
                       TRUE AS denominator_final,
                       ROW_NUMBER() OVER (
                           PARTITION BY scope.group_id, job.asset_id, configured.stage
                           ORDER BY EXISTS (
                               SELECT 1 FROM {schema}.refinement_generations generation
                               WHERE generation.project_id=job.project_id AND generation.job_id=job.id
                                 AND generation.id=(SELECT generation_id
                                   FROM {schema}.preferred_refinement_revisions preferred
                                   WHERE preferred.project_id=job.project_id AND preferred.asset_id=job.asset_id
                                   ORDER BY revision DESC LIMIT 1)
                           ) DESC, job.created_at DESC, job.id DESC
                       ) AS asset_stage_rank
                FROM scope JOIN {schema}.processing_jobs job ON job.asset_id = scope.asset_id
                CROSS JOIN LATERAL (
                    SELECT 'preprocessing'::text AS stage
                    WHERE job.payload->'registered_preset_recipe'->'preset'->'settings' ? 'preprocessing'
                    UNION ALL SELECT 'segmentation'
                    WHERE job.payload->'registered_preset_recipe'->'preset'->'settings' ? 'segmentation'
                    UNION ALL SELECT 'roi_refinement'
                    WHERE job.payload->'registered_preset_recipe'->'preset'->'settings' ? 'roi_refinement'
                ) configured
                WHERE job.project_id = %s AND job.payload ? 'registered_preset_recipe'
            ),
            latest AS (
                SELECT group_id, asset_id, stage, evidence_source, id, status,
                       progress, result, created_at, updated_at, archived_at,
                       denominator_final
                FROM ordinary WHERE asset_stage_rank = 1
                UNION ALL
                SELECT group_id, asset_id, stage, evidence_source, id, status,
                       progress, result, created_at, updated_at, archived_at,
                       denominator_final
                FROM recipe_jobs WHERE asset_stage_rank = 1
            ),
            checkpoint_stages AS (
                SELECT checkpoint.job_id, stage.value AS stage,
                       COUNT(*)::bigint AS committed_units,
                       MAX(checkpoint.completed_at) AS last_checkpoint_at
                FROM {schema}.processing_recipe_checkpoints checkpoint
                CROSS JOIN LATERAL jsonb_array_elements_text(
                    CASE WHEN jsonb_typeof(checkpoint.result_metadata->'stages') = 'array'
                         THEN checkpoint.result_metadata->'stages' ELSE '[]'::jsonb END
                ) stage(value)
                WHERE checkpoint.project_id = %s
                  AND checkpoint.asset_id IN (SELECT asset_id FROM scope)
                GROUP BY checkpoint.job_id, stage.value
            )
            SELECT latest.group_id, latest.stage, latest.evidence_source,
                   COUNT(DISTINCT latest.asset_id)::bigint AS asset_count,
                   COUNT(DISTINCT latest.id)::bigint AS job_count,
                   BOOL_AND(latest.denominator_final) AS denominator_final,
                   BOOL_AND(COALESCE(latest.result->>'frame_count' ~ '^[0-9]+$', FALSE)) AS decoded_totals_known,
                   COUNT(DISTINCT COALESCE(NULLIF(latest.progress->>'unit', ''), 'unknown'))::bigint AS unit_count,
                   MIN(COALESCE(NULLIF(latest.progress->>'unit', ''), 'unknown')) AS progress_unit,
                   COUNT(DISTINCT latest.id) FILTER (WHERE latest.status = 'queued')::bigint AS queued,
                   COUNT(DISTINCT latest.id) FILTER (WHERE latest.status = 'leased')::bigint AS leased,
                   COUNT(DISTINCT latest.id) FILTER (WHERE latest.status = 'working')::bigint AS working,
                   COUNT(DISTINCT latest.id) FILTER (WHERE latest.status = 'paused')::bigint AS paused,
                   COUNT(DISTINCT latest.id) FILTER (WHERE latest.status = 'succeeded')::bigint AS succeeded,
                   COUNT(DISTINCT latest.id) FILTER (WHERE latest.status = 'failed')::bigint AS failed,
                   COUNT(DISTINCT latest.id) FILTER (WHERE latest.status = 'cancelled')::bigint AS cancelled,
                   COUNT(DISTINCT latest.id) FILTER (WHERE latest.status = 'dead_lettered')::bigint AS dead_lettered,
                   SUM(COALESCE(checkpoint_stages.committed_units, CASE
                       WHEN latest.evidence_source = 'submission_jobs'
                            AND latest.progress->>'completed' ~ '^[0-9]+$'
                           THEN (latest.progress->>'completed')::bigint
                       WHEN latest.evidence_source = 'latest_job'
                            AND latest.status = 'succeeded' THEN 1
                       ELSE 0 END))::bigint AS completed_units,
                   SUM(CASE
                       WHEN latest.evidence_source = 'recipe_checkpoint'
                            AND latest.result->>'frame_count' ~ '^[0-9]+$'
                           THEN (latest.result->>'frame_count')::bigint
                       WHEN latest.evidence_source = 'recipe_checkpoint'
                            AND latest.progress->>'total_known' = 'true'
                            AND latest.progress->>'total' ~ '^[0-9]+$'
                           THEN (latest.progress->>'total')::bigint
                       WHEN latest.evidence_source = 'submission_jobs'
                            AND latest.denominator_final
                            AND latest.progress->>'total_known' = 'true'
                            AND latest.progress->>'total' ~ '^[0-9]+$'
                           THEN (latest.progress->>'total')::bigint
                       ELSE NULL
                   END)::bigint AS total_units,
                   COUNT(DISTINCT latest.asset_id) FILTER (WHERE NOT CASE
                       WHEN latest.evidence_source = 'recipe_checkpoint' THEN COALESCE((
                           latest.result->>'frame_count' ~ '^[0-9]+$' OR
                           (latest.progress->>'total_known' = 'true' AND
                            latest.progress->>'total' ~ '^[0-9]+$')
                       ), FALSE)
                       WHEN latest.evidence_source = 'submission_jobs' THEN COALESCE((
                           latest.denominator_final AND
                           latest.progress->>'total_known' = 'true' AND
                           latest.progress->>'total' ~ '^[0-9]+$'
                       ), FALSE)
                       ELSE FALSE END)::bigint AS unknown_total_assets,
                   COUNT(*) FILTER (WHERE NOT CASE
                       WHEN latest.evidence_source = 'recipe_checkpoint' THEN COALESCE((
                           latest.result->>'frame_count' ~ '^[0-9]+$' OR
                           (latest.progress->>'total_known' = 'true' AND
                            latest.progress->>'total' ~ '^[0-9]+$')
                       ), FALSE)
                       WHEN latest.evidence_source = 'submission_jobs' THEN COALESCE((
                           latest.denominator_final AND
                           latest.progress->>'total_known' = 'true' AND
                           latest.progress->>'total' ~ '^[0-9]+$'
                       ), FALSE)
                       ELSE FALSE END)::bigint AS unknown_total_members,
                   (ARRAY_AGG(jsonb_build_object(
                       'id', latest.id, 'asset_id', latest.asset_id,
                       'status', latest.status, 'updated_at', latest.updated_at,
                       'archived', latest.archived_at IS NOT NULL
                   ) ORDER BY latest.updated_at DESC, latest.id DESC))[1] AS latest_job
            FROM latest
            LEFT JOIN checkpoint_stages
              ON checkpoint_stages.job_id = latest.id AND checkpoint_stages.stage = latest.stage
            GROUP BY latest.group_id, latest.stage, latest.evidence_source
            ORDER BY latest.group_id, latest.stage, latest.evidence_source
        """

