"""Durable Oracle Builder outage holds and project-scoped recovery."""

from __future__ import annotations

from typing import Any


DEPENDENCY = "oracle_builder"
WAIT_REASON = f"dependency_wait:{DEPENDENCY}"
FAILURE_CATEGORY = f"dependency_unavailable:{DEPENDENCY}"

# Historical releases did not have a typed dependency category.  Keep this
# deliberately narrower than "Oracle request failed": semantic 4xx/model
# failures must retain normal retry/dead-letter behavior.
_LEGACY_UNAVAILABLE_SQL = """
    error_message ILIKE '%%Oracle Builder%%'
    AND error_message NOT ILIKE '%%rejected request%%'
    AND error_message NOT ILIKE '%%rejected the pinned artifact fingerprint%%'
    AND error_message !~* 'request failed \\(4[0-9]{2}\\)'
    AND (
        error_message ILIKE '%%connection refused%%'
        OR error_message ILIKE '%%timed out%%'
        OR error_message ILIKE '%%timeout%%'
        OR error_message ~* '(^|[^0-9])(502|503|504)([^0-9]|$)'
    )
"""


class OracleJobRecoveryRepository:
    """Queue mutations for one external dependency, using existing job fields."""

    def __init__(self, repository: Any) -> None:
        self.repository = repository

    @property
    def _schema(self) -> str:
        return str(self.repository.schema)

    def has_waiting_jobs(self) -> bool:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT EXISTS (
                    SELECT 1 FROM {self._schema}.processing_jobs jobs
                    JOIN {self._schema}.project_asset_lifecycle lifecycle
                      ON lifecycle.project_id = jobs.project_id AND lifecycle.state = 'open'
                    WHERE jobs.archived_at IS NULL AND jobs.status = 'queued'
                      AND jobs.control_reason = %s
                ) AS waiting""",
                (WAIT_REASON,),
            )
            return bool(cursor.fetchone()["waiting"])

    def hold_claim(
        self, job_id: str, *, worker_id: str, lease_token: str, error_message: str,
    ) -> dict[str, Any] | None:
        """Release a fenced claim without charging the job's retry budget."""
        safe_error = str(error_message).replace("\x00", "")[:2000]
        with self.repository.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""UPDATE {self._schema}.processing_jobs
                    SET status = 'queued',
                        worker_id = NULL,
                        lease_token = NULL,
                        lease_expires_at = NULL,
                        control_reason = %s,
                        available_at = NOW(),
                        attempt_count = GREATEST(0, attempt_count - 1),
                        started_at = CASE WHEN attempt_count <= 1 THEN NULL ELSE started_at END,
                        failure_category = %s,
                        error_message = %s,
                        finished_at = NULL,
                        updated_at = NOW()
                    WHERE id = %s AND worker_id = %s AND lease_token = %s::uuid
                      AND status IN ('leased', 'working') AND control_reason IS NULL
                    RETURNING *""",
                    (WAIT_REASON, FAILURE_CATEGORY, safe_error, job_id, worker_id, lease_token),
                )
                row = cursor.fetchone()
                if row is not None:
                    cursor.execute(
                        f"""INSERT INTO {self._schema}.job_events
                            (job_id, event_type, payload)
                        VALUES (
                            %s, 'job.dependency_waiting',
                            jsonb_build_object(
                                'dependency', %s::text,
                                'failure_category', %s::text,
                                'error_message', %s::text,
                                'worker_id', %s::text
                            )
                        )""",
                        (job_id, DEPENDENCY, FAILURE_CATEGORY, safe_error, worker_id),
                    )
                    self.repository._append_job_event(
                        cursor, job_id, "job.dependency_waiting",
                        {
                            "dependency": DEPENDENCY,
                            "failure_category": FAILURE_CATEGORY,
                            "error_message": safe_error,
                            "worker_id": worker_id,
                        },
                    )
            connection.commit()
        return row

    def summary(self, *, project_id: str) -> dict[str, Any]:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT
                    COUNT(*) FILTER (WHERE status = 'queued' AND control_reason = %s) AS waiting,
                    COUNT(*) FILTER (
                        WHERE status IN ('queued', 'failed', 'dead_lettered')
                          AND control_reason IS DISTINCT FROM %s
                          AND (failure_category = %s OR ({_LEGACY_UNAVAILABLE_SQL}))
                    ) AS manual_retry_eligible,
                    COALESCE((
                        SELECT lifecycle.state = 'open'
                        FROM {self._schema}.project_asset_lifecycle lifecycle
                        WHERE lifecycle.project_id = %s
                    ), TRUE) AS processing_open
                FROM {self._schema}.processing_jobs
                WHERE project_id = %s AND archived_at IS NULL
                  AND status IN ('queued', 'failed', 'dead_lettered')""",
                (WAIT_REASON, WAIT_REASON, FAILURE_CATEGORY, project_id, project_id),
            )
            row = cursor.fetchone()
        waiting = int(row["waiting"] or 0)
        manual = int(row["manual_retry_eligible"] or 0)
        return {
            "waiting": waiting,
            "manual_retry_eligible": manual,
            "total_recoverable": waiting + manual,
            "processing_open": bool(row["processing_open"]),
        }

    def retry_project(
        self, *, project_id: str, actor_user_id: str | None, actor_username: str,
    ) -> int:
        """Queue all recoverable Oracle jobs in one lifecycle-fenced transaction."""
        with self.repository.connect() as connection:
            with connection.cursor() as cursor:
                self.repository._assert_project_assets_open_in_cursor(
                    cursor, project_id, operation="retry Oracle Builder jobs",
                )
                cursor.execute(
                    f"""WITH candidates AS MATERIALIZED (
                        SELECT id, status::text AS previous_status,
                               failure_category AS previous_failure_category,
                               error_message AS previous_error_message
                        FROM {self._schema}.processing_jobs
                        WHERE project_id = %s AND archived_at IS NULL
                          AND status IN ('queued', 'failed', 'dead_lettered')
                          AND (
                              control_reason = %s
                              OR failure_category = %s
                              OR ({_LEGACY_UNAVAILABLE_SQL})
                          )
                        FOR UPDATE
                    ), recovered AS (
                        UPDATE {self._schema}.processing_jobs jobs
                        SET status = 'queued',
                            worker_id = NULL,
                            lease_token = NULL,
                            lease_expires_at = NULL,
                            control_reason = NULL,
                            available_at = NOW(),
                            attempt_count = 0,
                            failure_category = NULL,
                            error_message = NULL,
                            finished_at = NULL,
                            updated_at = NOW()
                        FROM candidates
                        WHERE jobs.id = candidates.id
                        RETURNING jobs.id, candidates.previous_status,
                                  candidates.previous_failure_category,
                                  candidates.previous_error_message
                    ), events AS (
                        INSERT INTO {self._schema}.job_events
                            (job_id, event_type, payload)
                        SELECT id, 'job.dependency_retried',
                               jsonb_strip_nulls(jsonb_build_object(
                                   'dependency', %s::text,
                                   'actor_user_id', %s::text,
                                   'actor_username', %s::text,
                                   'previous_status', previous_status,
                                   'previous_failure_category', previous_failure_category,
                                   'error_message', previous_error_message
                               ))
                        FROM recovered
                        RETURNING id
                    )
                    SELECT (SELECT COUNT(*) FROM recovered) AS count,
                           (SELECT COUNT(*) FROM events) AS event_count""",
                    (
                        project_id, WAIT_REASON, FAILURE_CATEGORY,
                        DEPENDENCY, actor_user_id, actor_username,
                    ),
                )
                count = int(cursor.fetchone()["count"] or 0)
            connection.commit()
        return count

    def release_waiting_jobs(self) -> int:
        """Release only current outage holds for projects still open.

        Lifecycle rows are share-locked before the update so finalization cannot
        cross the recovery boundary between a readiness check and queue release.
        """
        with self.repository.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""SELECT lifecycle.project_id
                    FROM {self._schema}.project_asset_lifecycle lifecycle
                    WHERE lifecycle.state = 'open'
                      AND EXISTS (
                          SELECT 1 FROM {self._schema}.processing_jobs jobs
                          WHERE jobs.project_id = lifecycle.project_id
                            AND jobs.archived_at IS NULL
                            AND jobs.status = 'queued' AND jobs.control_reason = %s
                      )
                    FOR SHARE""",
                    (WAIT_REASON,),
                )
                cursor.fetchall()
                cursor.execute(
                    f"""WITH candidates AS MATERIALIZED (
                        SELECT jobs.id,
                               jobs.failure_category AS previous_failure_category,
                               jobs.error_message AS previous_error_message
                        FROM {self._schema}.processing_jobs jobs
                        JOIN {self._schema}.project_asset_lifecycle lifecycle
                          ON lifecycle.project_id = jobs.project_id
                         AND lifecycle.state = 'open'
                        WHERE jobs.archived_at IS NULL
                          AND jobs.status = 'queued' AND jobs.control_reason = %s
                        FOR UPDATE OF jobs
                    ), released AS (
                        UPDATE {self._schema}.processing_jobs jobs
                        SET control_reason = NULL,
                            available_at = NOW(),
                            failure_category = NULL,
                            error_message = NULL,
                            updated_at = NOW()
                        FROM candidates
                        WHERE jobs.id = candidates.id
                        RETURNING jobs.id, candidates.previous_failure_category,
                                  candidates.previous_error_message
                    ), events AS (
                        INSERT INTO {self._schema}.job_events
                            (job_id, event_type, payload)
                        SELECT id, 'job.dependency_released',
                               jsonb_strip_nulls(jsonb_build_object(
                                   'dependency', %s::text,
                                   'reason', 'service_ready',
                                   'previous_failure_category', previous_failure_category,
                                   'error_message', previous_error_message
                               ))
                        FROM released
                        RETURNING id
                    )
                    SELECT (SELECT COUNT(*) FROM released) AS count,
                           (SELECT COUNT(*) FROM events) AS event_count""",
                    (WAIT_REASON, DEPENDENCY),
                )
                count = int(cursor.fetchone()["count"] or 0)
            connection.commit()
        return count

