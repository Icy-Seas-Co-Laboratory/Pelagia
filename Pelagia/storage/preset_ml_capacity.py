"""Aggregate-only backpressure accounting for optional preset ML evidence."""

from __future__ import annotations

import json
from typing import Any


CAPACITY_WAIT_REASON = "capacity_wait:preset_ml"


class PresetMlCapacityRepository:
    """Read bounded ML backlog counters and safely release a CPU claim."""

    def __init__(self, repository: Any) -> None:
        self.repository = repository
        self.schema = repository.schema

    def pending_observations(self, *, project_id: str) -> int:
        """Return unfinished observation count without scanning handoff units."""
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT coalesce(sum(
                        greatest(observation_count - completed_observation_count, 0)
                    ), 0)::bigint AS pending
                    FROM {self.schema}.preset_ml_handoffs
                    WHERE project_id=%s AND status IN ('open', 'closed')""",
                (project_id,),
            )
            return int(cursor.fetchone()["pending"])

    def hold_claim(
        self, job_id: str, *, worker_id: str, lease_token: str,
        pending_observations: int, high_watermark: int,
    ) -> dict[str, Any] | None:
        """Release a fenced CPU claim without consuming a retry attempt."""
        if pending_observations < 0 or high_watermark <= 0:
            raise ValueError("Invalid preset ML capacity counters.")
        detail = json.dumps({
            "pending_observations": pending_observations,
            "high_watermark": high_watermark,
        }, sort_keys=True)
        with self.repository.connect() as connection:
            try:
                with connection.cursor() as cursor:
                    cursor.execute(
                        f"""UPDATE {self.schema}.processing_jobs
                            SET status='queued', worker_id=NULL, lease_token=NULL,
                                lease_expires_at=NULL, control_reason=%s,
                                available_at=NOW(), attempt_count=GREATEST(0, attempt_count-1),
                                started_at=CASE WHEN attempt_count <= 1 THEN NULL ELSE started_at END,
                                error_message=NULL, failure_category=NULL, finished_at=NULL,
                                updated_at=NOW()
                            WHERE id=%s AND worker_id=%s AND lease_token=%s::uuid
                              AND status IN ('leased','working') AND control_reason IS NULL
                            RETURNING *""",
                        (CAPACITY_WAIT_REASON, job_id, worker_id, lease_token),
                    )
                    row = cursor.fetchone()
                    if row is not None:
                        self.repository._append_job_event(
                            cursor, job_id, "job.capacity_waiting", {
                                "capacity": "preset_ml",
                                "pending_observations": pending_observations,
                                "high_watermark": high_watermark,
                                "detail": json.loads(detail),
                                "worker_id": worker_id,
                            },
                        )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return row
