"""Durable handoff from CPU recipe publication to Oracle-backed ML evidence."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any
from uuid import UUID, uuid4, uuid5

from ..domain import PipelineStage
from .postgres import PostgresRepository, json_ready
from .preset_ml_result_spool import checkpoint_evidence_sql


_HANDOFF_NAMESPACE = UUID("9e593728-d67a-5b27-8d91-f3bcfbb53f7d")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
ML_CHILD_PAYLOAD_KIND = "preset_ml_evidence"
ML_ZERO_UNIT_WAIT_DETAIL = "awaiting_nonempty_or_closed_producer"


class PresetMlHandoffConflict(ValueError):
    """An idempotent handoff identity was replayed with different provenance."""


class PresetMlHandoffLeaseLost(RuntimeError):
    """A stale producer or ML consumer attempted a durable transition."""


def _target(value: Mapping[str, Any]) -> tuple[dict[str, Any], str]:
    normalized = json_ready(dict(value))
    if not isinstance(normalized, dict) or not {
        "model_ref", "model_fingerprint_sha256",
    } <= normalized.keys():
        raise ValueError("pinned_target requires model_ref and model_fingerprint_sha256.")
    if not str(normalized["model_ref"]).strip():
        raise ValueError("pinned_target.model_ref must not be empty.")
    fingerprint = str(normalized["model_fingerprint_sha256"]).lower()
    if not _SHA256.fullmatch(fingerprint):
        raise ValueError("pinned_target.model_fingerprint_sha256 must be a SHA-256 digest.")
    normalized["model_fingerprint_sha256"] = fingerprint
    scientific = {
        key: normalized.get(key)
        for key in ("model_ref", "model_fingerprint_sha256", "model_task", "crop_policy")
        if key in normalized
    }
    encoded = json.dumps(scientific, sort_keys=True, separators=(",", ":"), allow_nan=False)
    key = hashlib.sha256(b"pelagia-preset-ml-target:v1\0" + encoded.encode()).hexdigest()
    return normalized, key


class PresetMlHandoffRepository:
    """Persist and fence an independently scheduled ML evidence stage."""

    def __init__(self, repository: PostgresRepository) -> None:
        self.repository = repository
        self.schema = repository.schema

    def open_handoff(
        self, *, project_id: UUID | str, producer_job_id: UUID | str,
        request_job_id: UUID | str, worker_id: str, lease_token: UUID | str,
        pinned_target: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Create one immutable handoff and its sole CLASSIFY child atomically."""
        project = UUID(str(project_id))
        producer, request = UUID(str(producer_job_id)), UUID(str(request_job_id))
        target, target_key = _target(pinned_target)
        handoff_id = uuid5(_HANDOFF_NAMESPACE, f"{project}:{producer}:{target_key}")
        with self.repository.connect() as connection:
            try:
                with connection.cursor() as cursor:
                    self.repository._assert_refinement_publication_claim(
                        cursor, job_id=str(request), project_id=str(project),
                        worker_id=worker_id, lease_token=str(UUID(str(lease_token))),
                        stage=PipelineStage.SEGMENT.value,
                    )
                    cursor.execute(
                        f"""SELECT id,run_id,asset_id,payload,priority,max_attempts
                            FROM {self.schema}.processing_jobs
                            WHERE id=%s AND project_id=%s FOR SHARE""", (producer, project),
                    )
                    producer_job = cursor.fetchone()
                    if producer_job is None or not (
                        (producer_job.get("payload") or {}).get("registered_preset_recipe")
                    ):
                        raise ValueError("ML handoff producer is not a project recipe job.")
                    cursor.execute(
                        f"""SELECT handoff.*,link.cancelled_at AS request_cancelled_at
                            FROM {self.schema}.preset_ml_handoff_requests link
                            JOIN {self.schema}.preset_ml_handoffs handoff
                              ON handoff.id=link.handoff_id AND handoff.project_id=link.project_id
                            WHERE link.project_id=%s AND link.request_job_id=%s FOR UPDATE OF handoff""",
                        (project, request),
                    )
                    existing = cursor.fetchone()
                    if existing is not None:
                        if (
                            UUID(str(existing["id"])) != handoff_id
                            or UUID(str(existing["producer_job_id"])) != producer
                            or existing["target_key"] != target_key
                        ):
                            raise PresetMlHandoffConflict(
                                "Recipe request already has a different ML evidence handoff."
                            )
                        request_was_cancelled = existing.get("request_cancelled_at") is not None
                        if existing["status"] == "complete":
                            existing = self._reopen_damaged_completion_in_transaction(
                                cursor, project=project, handoff=existing,
                            )
                        if request_was_cancelled:
                            cursor.execute(
                                f"""UPDATE {self.schema}.preset_ml_handoff_requests
                                    SET cancelled_at=NULL,cancel_reason=NULL
                                    WHERE project_id=%s AND request_job_id=%s""",
                                (project, request),
                            )
                            if existing["status"] == "cancelled":
                                existing = self._revive_cancelled_in_transaction(
                                    cursor, project=project, handoff=existing,
                                )
                        existing = self._revive_cancelled_consumer_in_transaction(
                            cursor, project=project, handoff=existing,
                        )
                        connection.commit()
                        return existing
                    cursor.execute(
                        f"""SELECT * FROM {self.schema}.preset_ml_handoffs
                            WHERE project_id=%s AND producer_job_id=%s AND target_key=%s
                            FOR UPDATE""", (project, producer, target_key),
                    )
                    shared = cursor.fetchone()
                    if shared is not None:
                        if shared["status"] == "complete":
                            shared = self._reopen_damaged_completion_in_transaction(
                                cursor, project=project, handoff=shared,
                            )
                        if shared["status"] == "cancelled":
                            shared = self._revive_cancelled_in_transaction(
                                cursor, project=project, handoff=shared,
                            )
                        shared = self._revive_cancelled_consumer_in_transaction(
                            cursor, project=project, handoff=shared,
                        )
                        cursor.execute(
                            f"""INSERT INTO {self.schema}.preset_ml_handoff_requests
                                (project_id,handoff_id,request_job_id,request_provenance)
                                VALUES (%s,%s,%s,%s::jsonb)""",
                            (project, shared["id"], request, json.dumps(target, sort_keys=True)),
                        )
                        connection.commit()
                        return shared
                    cursor.execute(
                        f"""INSERT INTO {self.schema}.preset_ml_handoffs
                            (id,project_id,producer_job_id,request_job_id,target_key,pinned_target)
                            VALUES (%s,%s,%s,%s,%s,%s::jsonb) RETURNING *""",
                        (handoff_id, project, producer, request, target_key,
                         json.dumps(target, sort_keys=True)),
                    )
                    cursor.fetchone()
                    cursor.execute(
                        f"""INSERT INTO {self.schema}.preset_ml_handoff_requests
                            (project_id,handoff_id,request_job_id,request_provenance)
                            VALUES (%s,%s,%s,%s::jsonb)""",
                        (project, handoff_id, request, json.dumps(target, sort_keys=True)),
                    )
                    self._attach_existing_in_transaction(cursor, handoff_id, project, producer)
                    child = self.repository.create_job(
                        PipelineStage.CLASSIFY, project_id=str(project),
                        run_id=None if producer_job["run_id"] is None else str(producer_job["run_id"]),
                        asset_id=None if producer_job["asset_id"] is None else str(producer_job["asset_id"]),
                        priority=int(producer_job["priority"]),
                        max_attempts=max(3, int(producer_job["max_attempts"])),
                        payload={
                            "kind": ML_CHILD_PAYLOAD_KIND, "handoff_id": str(handoff_id),
                            "producer_job_id": str(producer), "request_job_id": str(request),
                            "target_key": target_key,
                        },
                        summary="Generate ML evidence for refined ROIs",
                        idempotency_key=f"preset-ml-evidence:{handoff_id}", _connection=connection,
                    )
                    cursor.execute(
                        f"""UPDATE {self.schema}.preset_ml_handoffs
                            SET consumer_job_id=%s,updated_at=NOW() WHERE id=%s AND project_id=%s
                            RETURNING *""", (child["id"], handoff_id, project),
                    )
                    handoff = cursor.fetchone()
                    adopted = self._adopt_legacy_run_in_transaction(
                        cursor, project=project, producer=producer,
                        consumer=UUID(str(child["id"])), handoff=handoff_id,
                        pinned_target=target,
                    )
                    if adopted is not None:
                        cursor.execute(
                            f"SELECT * FROM {self.schema}.preset_ml_handoffs "
                            "WHERE id=%s AND project_id=%s", (handoff_id, project),
                        )
                        handoff = cursor.fetchone()
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return handoff

    def _reopen_damaged_completion_in_transaction(
        self, cursor, *, project: UUID, handoff: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Reopen an exact run when any checkpoint lost first-success evidence."""
        run_id = handoff.get("inference_run_id")
        if run_id is None:
            raise PresetMlHandoffConflict("Completed ML handoff has no inference run.")
        coverage = checkpoint_evidence_sql(
            self.schema, project="unit.project_id", checkpoint="unit.checkpoint_id", run="inference.id",
        )
        cursor.execute(
            f"""SELECT unit.id,unit.checkpoint_id
                FROM {self.schema}.preset_ml_handoff_units unit
                CROSS JOIN (SELECT %s::uuid AS id) inference
                CROSS JOIN LATERAL ({coverage}) results
                WHERE unit.project_id=%s AND unit.handoff_id=%s
                  AND results.evidence_count <> unit.observation_count
                ORDER BY unit.id LIMIT 1""",
            (run_id, project, handoff["id"]),
        )
        damaged_rows = list(cursor.fetchall())
        damaged = [row["id"] for row in damaged_rows]
        if not damaged:
            return dict(handoff)
        cursor.execute(
            f"""UPDATE {self.schema}.preset_ml_handoff_units
                SET status='pending',consumer_job_id=NULL,lease_token=NULL,inference_run_id=NULL,
                    completed_at=NULL,leased_at=NULL,error_detail='evidence coverage requires repair',
                    updated_at=NOW()
                WHERE project_id=%s AND handoff_id=%s""",
            (project, handoff["id"]),
        )
        cursor.execute(
            f"""UPDATE {self.schema}.classification_inference_runs
                SET status='failed',completed_at=COALESCE(completed_at,NOW()),
                    metadata=metadata || jsonb_build_object(
                        'coverage_repair',jsonb_build_object('reason','evidence record missing'))
                WHERE id=%s AND project_id=%s AND status='complete'""", (run_id, project),
        )
        cursor.execute(
            f"""SELECT * FROM {self.schema}.processing_jobs
                WHERE id=%s AND project_id=%s AND status='succeeded' FOR SHARE""",
            (handoff["consumer_job_id"], project),
        )
        prior_child = cursor.fetchone()
        if prior_child is None:
            raise PresetMlHandoffConflict(
                "Damaged completed ML handoff does not have a resumable child job."
            )
        repair_key = f"preset-ml-evidence:{handoff['id']}:repair:{run_id}"
        repair_payload = dict(prior_child.get("payload") or {})
        cursor.execute(
            f"""INSERT INTO {self.schema}.processing_jobs
                (project_id,run_id,asset_id,stage,status,priority,attempt_count,max_attempts,
                 payload,progress,summary,submitted_by_user_id,submitted_by_username,idempotency_key)
                VALUES (%s,%s,%s,'classify','queued',%s,0,%s,%s::jsonb,'{{}}'::jsonb,%s,%s,%s,%s)
                ON CONFLICT DO NOTHING RETURNING *""",
            (project,prior_child.get("run_id"),prior_child.get("asset_id"),
             prior_child["priority"],prior_child["max_attempts"],
             json.dumps(repair_payload),prior_child.get("summary"),
             prior_child.get("submitted_by_user_id"),prior_child.get("submitted_by_username"),
             repair_key),
        )
        repair_child = cursor.fetchone()
        if repair_child is None:
            cursor.execute(
                f"SELECT * FROM {self.schema}.processing_jobs "
                "WHERE project_id=%s AND idempotency_key=%s", (project, repair_key),
            )
            repair_child = cursor.fetchone()
        if repair_child is None:
            raise PresetMlHandoffConflict("Could not create an ML coverage repair child.")
        self.repository._append_job_event(cursor, repair_child["id"], "job.created", {
            "stage": PipelineStage.CLASSIFY.value, "status": "queued",
            "project_id": str(project), "run_id": repair_child.get("run_id"),
            "asset_id": repair_child.get("asset_id"), "priority": repair_child["priority"],
            "depends_on": [], "repair_handoff_id": str(handoff["id"]),
        })
        cursor.execute(
            f"""UPDATE {self.schema}.preset_ml_handoffs target SET
                    status='closed',completed_at=NULL,inference_run_id=NULL,
                    consumer_job_id=%s,
                    completed_checkpoint_count=counts.units,
                    completed_observation_count=counts.observations,updated_at=NOW()
                FROM (SELECT count(*)::bigint AS units,
                             coalesce(sum(observation_count),0)::bigint AS observations
                      FROM {self.schema}.preset_ml_handoff_units
                      WHERE project_id=%s AND handoff_id=%s AND status='complete') counts
                WHERE target.project_id=%s AND target.id=%s RETURNING target.*""",
            (repair_child["id"], project, handoff["id"], project, handoff["id"]),
        )
        return cursor.fetchone()

    def _revive_cancelled_in_transaction(
        self, cursor, *, project: UUID, handoff: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Resume only under the explicit live request lease checked by open_handoff."""
        cursor.execute(
            f"""SELECT status FROM {self.schema}.processing_jobs
                WHERE id=%s AND project_id=%s FOR UPDATE""",
            (handoff["consumer_job_id"], project),
        )
        child = cursor.fetchone()
        if child is None or child["status"] != "cancelled":
            raise PresetMlHandoffConflict(
                "Cancelled ML work is still settling; retry after its child stops."
            )
        cursor.execute(
            f"""UPDATE {self.schema}.processing_jobs
                SET status='queued',attempt_count=0,available_at=NOW(),worker_id=NULL,
                    lease_token=NULL,lease_expires_at=NULL,control_reason=NULL,
                    failure_category=NULL,error_message=NULL,finished_at=NULL,updated_at=NOW()
                WHERE id=%s AND project_id=%s""", (handoff["consumer_job_id"], project),
        )
        cursor.execute(
            f"""UPDATE {self.schema}.preset_ml_handoffs
                SET status='open',producer_closed_at=NULL,completed_at=NULL,
                    expected_checkpoint_count=NULL,expected_observation_count=NULL,updated_at=NOW()
                WHERE id=%s AND project_id=%s RETURNING *""", (handoff["id"], project),
        )
        return cursor.fetchone()

    def _revive_cancelled_consumer_in_transaction(
        self, cursor, *, project: UUID, handoff: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Let an explicit live producer request restart a directly cancelled child."""
        if handoff["status"] not in {"open", "closed"}:
            return dict(handoff)
        cursor.execute(
            f"""SELECT status FROM {self.schema}.processing_jobs
                WHERE id=%s AND project_id=%s FOR UPDATE""",
            (handoff["consumer_job_id"], project),
        )
        child = cursor.fetchone()
        if child is None:
            raise PresetMlHandoffConflict("ML handoff consumer job is missing.")
        if child["status"] != "cancelled":
            return dict(handoff)
        cursor.execute(
            f"""UPDATE {self.schema}.processing_jobs
                SET status='queued',available_at=NOW(),worker_id=NULL,lease_token=NULL,
                    lease_expires_at=NULL,control_reason=NULL,failure_category=NULL,
                    error_message=NULL,finished_at=NULL,updated_at=NOW()
                WHERE id=%s AND project_id=%s AND status='cancelled' RETURNING id""",
            (handoff["consumer_job_id"], project),
        )
        if cursor.fetchone() is None:  # pragma: no cover - row is locked above
            raise PresetMlHandoffConflict("Cancelled ML consumer changed during restart.")
        self.repository._append_job_event(
            cursor, handoff["consumer_job_id"], "job.retried", {
                "reason": "explicit producer request for the same ML target",
                "handoff_id": str(handoff["id"]),
            },
        )
        return dict(handoff)

    def _adopt_legacy_run_in_transaction(
        self, cursor, *, project: UUID, producer: UUID, consumer: UUID,
        handoff: UUID, pinned_target: Mapping[str, Any],
    ) -> dict[str, Any] | None:
        """Transfer a matching pre-split partial run to the fenced ML child."""
        cursor.execute(
            f"""SELECT * FROM {self.schema}.classification_inference_runs
                WHERE project_id=%s AND job_id=%s AND status IN ('running','complete')
                ORDER BY created_at,id FOR UPDATE""", (project, producer),
        )
        matches = []
        for run in cursor.fetchall():
            parameters = dict(run.get("parameters") or {})
            run_model = str(run.get("oracle_artifact_id") or run.get("model_selector") or "")
            run_fingerprint = str(
                run.get("oracle_artifact_fingerprint_sha256")
                or parameters.get("model_fingerprint_sha256") or ""
            ).lower()
            if (
                run_model == str(pinned_target["model_ref"])
                and run_fingerprint == str(pinned_target["model_fingerprint_sha256"]).lower()
            ):
                matches.append(run)
        if not matches:
            return None
        if len(matches) != 1:
            raise PresetMlHandoffConflict(
                "More than one legacy inference run matches this exact ML target."
            )
        run = matches[0]
        cursor.execute(
            f"""UPDATE {self.schema}.classification_inference_runs
                SET job_id=%s WHERE id=%s AND project_id=%s AND job_id=%s RETURNING *""",
            (consumer, run["id"], project, producer),
        )
        adopted = cursor.fetchone()
        if adopted is None:
            raise PresetMlHandoffConflict("Legacy inference authority changed during adoption.")
        cursor.execute(
            f"""UPDATE {self.schema}.preset_ml_handoffs
                SET inference_run_id=%s,updated_at=NOW() WHERE id=%s AND project_id=%s""",
            (run["id"], handoff, project),
        )
        return adopted

    def attach_checkpoint_in_transaction(
        self, cursor, *, project_id: UUID | str, handoff_id: UUID | str,
        checkpoint_id: UUID | str, producer_job_id: UUID | str,
        generation_id: UUID | str, observation_count: int,
    ) -> dict[str, Any]:
        """Attach a projection marker and ML unit in the caller transaction."""
        if isinstance(observation_count, bool) or observation_count < 0:
            raise ValueError("observation_count must be non-negative.")
        project, handoff = UUID(str(project_id)), UUID(str(handoff_id))
        checkpoint, producer = UUID(str(checkpoint_id)), UUID(str(producer_job_id))
        generation = UUID(str(generation_id))
        cursor.execute(
            f"SELECT * FROM {self.schema}.preset_ml_handoffs WHERE id=%s AND project_id=%s FOR UPDATE",
            (handoff, project),
        )
        row = cursor.fetchone()
        if row is None:
            raise KeyError(str(handoff))
        if UUID(str(row["producer_job_id"])) != producer:
            raise PresetMlHandoffConflict("Checkpoint belongs to another handoff producer.")
        if row["status"] != "open":
            cursor.execute(
                f"""SELECT * FROM {self.schema}.preset_ml_handoff_units
                    WHERE project_id=%s AND handoff_id=%s AND checkpoint_id=%s""",
                (project, handoff, checkpoint),
            )
            unit = cursor.fetchone()
            if (
                unit is not None and UUID(str(unit["generation_id"])) == generation
                and int(unit["observation_count"]) == observation_count
            ):
                return unit
            raise PresetMlHandoffConflict("Cannot add checkpoints after the ML producer is closed.")
        cursor.execute(
            f"""INSERT INTO {self.schema}.preset_ml_handoff_units
                (id,project_id,handoff_id,checkpoint_id,generation_id,observation_count)
                VALUES (gen_random_uuid(),%s,%s,%s,%s,%s)
                ON CONFLICT (project_id,handoff_id,checkpoint_id) DO NOTHING RETURNING *""",
            (project, handoff, checkpoint, generation, observation_count),
        )
        unit = cursor.fetchone()
        if unit is None:
            cursor.execute(
                f"""SELECT * FROM {self.schema}.preset_ml_handoff_units
                    WHERE project_id=%s AND handoff_id=%s AND checkpoint_id=%s""",
                (project, handoff, checkpoint),
            )
            unit = cursor.fetchone()
            if (
                unit is None or UUID(str(unit["generation_id"])) != generation
                or int(unit["observation_count"]) != observation_count
            ):
                raise PresetMlHandoffConflict("ML checkpoint handoff was replayed with drift.")
        else:
            cursor.execute(
                f"""UPDATE {self.schema}.preset_ml_handoffs
                    SET checkpoint_count=checkpoint_count+1,
                        observation_count=observation_count+%s,updated_at=NOW()
                    WHERE id=%s AND project_id=%s""", (observation_count, handoff, project),
            )
        return unit

    def _attach_existing_in_transaction(
        self, cursor, handoff: UUID, project: UUID, producer: UUID,
    ) -> None:
        cursor.execute(
            f"""SELECT checkpoint.id,marker.generation_id,marker.observation_count
                FROM {self.schema}.processing_recipe_checkpoints checkpoint
                JOIN {self.schema}.recipe_observation_projection_checkpoints marker
                  ON marker.checkpoint_id=checkpoint.id AND marker.project_id=checkpoint.project_id
                WHERE checkpoint.project_id=%s AND checkpoint.job_id=%s
                  AND marker.eligible AND marker.generation_id IS NOT NULL
                ORDER BY checkpoint.completed_at,checkpoint.id""", (project, producer),
        )
        for marker in cursor.fetchall():
            self.attach_checkpoint_in_transaction(
                cursor, project_id=project, handoff_id=handoff, checkpoint_id=marker["id"],
                producer_job_id=producer, generation_id=marker["generation_id"],
                observation_count=int(marker["observation_count"]),
            )

    def close_handoff(
        self, *, project_id: UUID | str, handoff_id: UUID | str,
        request_job_id: UUID | str, worker_id: str, lease_token: UUID | str,
        expected_checkpoint_count: int, expected_observation_count: int,
    ) -> dict[str, Any]:
        """Close the producer only after its exact projected population is known."""
        project, handoff = UUID(str(project_id)), UUID(str(handoff_id))
        request, lease = UUID(str(request_job_id)), UUID(str(lease_token))
        if min(expected_checkpoint_count, expected_observation_count) < 0:
            raise ValueError("Expected handoff counts must be non-negative.")
        with self.repository.connect() as connection:
            try:
                with connection.cursor() as cursor:
                    self.repository._assert_refinement_publication_claim(
                        cursor, job_id=str(request), project_id=str(project), worker_id=worker_id,
                        lease_token=str(lease), stage=PipelineStage.SEGMENT.value,
                    )
                    cursor.execute(
                        f"SELECT * FROM {self.schema}.preset_ml_handoffs "
                        "WHERE id=%s AND project_id=%s FOR UPDATE", (handoff, project),
                    )
                    row = cursor.fetchone()
                    cursor.execute(
                        f"""SELECT 1 FROM {self.schema}.preset_ml_handoff_requests
                            WHERE project_id=%s AND handoff_id=%s AND request_job_id=%s""",
                        (project, handoff, request),
                    )
                    if row is None or cursor.fetchone() is None:
                        raise KeyError(str(handoff))
                    actual = (int(row["checkpoint_count"]), int(row["observation_count"]))
                    expected = (expected_checkpoint_count, expected_observation_count)
                    if actual != expected:
                        raise PresetMlHandoffConflict(
                            f"ML handoff population {actual} differs from producer close {expected}."
                        )
                    if row["status"] == "open":
                        cursor.execute(
                            f"""UPDATE {self.schema}.preset_ml_handoffs
                                SET status='closed',producer_closed_at=NOW(),
                                    expected_checkpoint_count=%s,expected_observation_count=%s,
                                    updated_at=NOW() WHERE id=%s AND project_id=%s RETURNING *""",
                            (*expected, handoff, project),
                        )
                        row = cursor.fetchone()
                    elif (
                        int(row["expected_checkpoint_count"]) != expected_checkpoint_count
                        or int(row["expected_observation_count"]) != expected_observation_count
                    ):
                        raise PresetMlHandoffConflict("ML producer was already closed with other counts.")
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return row

    def claim_units(
        self, *, project_id: UUID | str, handoff_id: UUID | str,
        consumer_job_id: UUID | str, worker_id: str, lease_token: UUID | str,
        limit: int | None = 8, roi_limit: int | None = None,
    ) -> list[dict[str, Any]]:
        """Lease a bounded group of checkpoint units under the CLASSIFY claim."""
        if limit is not None and not 1 <= limit <= 256:
            raise ValueError("ML handoff claim limit must be 1 through 256.")
        if roi_limit is not None and roi_limit < 1:
            raise ValueError("ML handoff ROI limit must be positive.")
        project, handoff = UUID(str(project_id)), UUID(str(handoff_id))
        consumer, lease = UUID(str(consumer_job_id)), UUID(str(lease_token))
        with self.repository.connect() as connection:
            try:
                with connection.cursor() as cursor:
                    self._assert_consumer(cursor, project, handoff, consumer, worker_id, lease)
                    cursor.execute(
                        f"""UPDATE {self.schema}.preset_ml_handoff_units
                            SET status='pending',consumer_job_id=NULL,lease_token=NULL,leased_at=NULL,
                                updated_at=NOW()
                            WHERE project_id=%s AND handoff_id=%s AND status='working'
                              AND lease_token<>%s""", (project, handoff, lease),
                    )
                    cursor.execute(
                        f"""WITH retry AS (
                                SELECT claim_group_id FROM {self.schema}.preset_ml_handoff_units
                                WHERE project_id=%s AND handoff_id=%s AND status='pending'
                                  AND claim_group_id IS NOT NULL
                                ORDER BY created_at,id LIMIT 1
                            ), candidates AS (
                                SELECT id, created_at, observation_count,
                                       CASE WHEN error_detail=%s THEN 1 ELSE 0 END AS priority
                                FROM {self.schema}.preset_ml_handoff_units
                                WHERE project_id=%s AND handoff_id=%s AND status='pending'
                                  AND claim_group_id IS NOT DISTINCT FROM (SELECT claim_group_id FROM retry)
                                ORDER BY priority, created_at, id
                                LIMIT (CASE WHEN EXISTS (SELECT 1 FROM retry) THEN NULL ELSE %s::bigint END)
                            ), ranked AS (
                                SELECT id, observation_count, row_number() OVER claim_order AS position,
                                       sum(observation_count) OVER claim_order AS cumulative_rois
                                FROM candidates
                                WINDOW claim_order AS (ORDER BY priority, created_at, id)
                            ), ready AS (
                                SELECT unit.id, ranked.position FROM ranked
                                JOIN {self.schema}.preset_ml_handoff_units unit ON unit.id=ranked.id
                                WHERE unit.status='pending'
                                  AND (EXISTS (SELECT 1 FROM retry) OR %s::bigint IS NULL OR ranked.cumulative_rois <= %s
                                       OR ranked.cumulative_rois = ranked.observation_count)
                                ORDER BY ranked.position
                                FOR UPDATE OF unit SKIP LOCKED
                            ), updated AS (
                                UPDATE {self.schema}.preset_ml_handoff_units unit
                                SET status='working',consumer_job_id=%s,lease_token=%s,
                                    claim_group_id=COALESCE(unit.claim_group_id,%s),
                                    attempt_count=attempt_count+1,leased_at=NOW(),updated_at=NOW(),
                                    error_detail=NULL
                                FROM ready WHERE unit.id=ready.id RETURNING unit.*
                            )
                            SELECT updated.* FROM updated JOIN ready USING (id)
                            ORDER BY ready.position""",
                        (project, handoff, ML_ZERO_UNIT_WAIT_DETAIL, project, handoff, limit,
                         roi_limit, roi_limit, consumer, lease,
                         uuid4()),
                    )
                    units = list(cursor.fetchall())
                    cursor.execute(
                        f"""SELECT producer_job_id,request_job_id,pinned_target,target_key,
                                   inference_run_id,
                                   producer_closed_at IS NOT NULL AS producer_closed
                            FROM {self.schema}.preset_ml_handoffs
                            WHERE id=%s AND project_id=%s""", (handoff, project),
                    )
                    context = cursor.fetchone()
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return [{**unit, **context} for unit in units]

    def release_units(
        self, *, project_id: UUID | str, handoff_id: UUID | str,
        consumer_job_id: UUID | str, worker_id: str, lease_token: UUID | str,
        unit_ids: Sequence[UUID | str], error_detail: str | None = None,
    ) -> int:
        return self._transition_units(
            project_id=project_id, handoff_id=handoff_id, consumer_job_id=consumer_job_id,
            worker_id=worker_id, lease_token=lease_token, unit_ids=unit_ids,
            inference_run_id=None, complete=False, error_detail=error_detail,
        )

    def complete_units(
        self, *, project_id: UUID | str, handoff_id: UUID | str,
        consumer_job_id: UUID | str, worker_id: str, lease_token: UUID | str,
        unit_ids: Sequence[UUID | str], inference_run_id: UUID | str,
        publish: Callable[[Any], None] | None = None,
    ) -> int:
        return self._transition_units(
            project_id=project_id, handoff_id=handoff_id, consumer_job_id=consumer_job_id,
            worker_id=worker_id, lease_token=lease_token, unit_ids=unit_ids,
            inference_run_id=inference_run_id, complete=True, error_detail=None, publish=publish,
        )

    def _transition_units(
        self, *, project_id, handoff_id, consumer_job_id, worker_id, lease_token,
        unit_ids, inference_run_id, complete: bool, error_detail: str | None,
        publish: Callable[[Any], None] | None = None,
    ) -> int:
        project, handoff, consumer = [
            UUID(str(value)) for value in (project_id, handoff_id, consumer_job_id)
        ]
        lease = UUID(str(lease_token))
        ids = list(dict.fromkeys(UUID(str(value)) for value in unit_ids))
        if not ids:
            return 0
        with self.repository.connect() as connection:
            try:
                with connection.cursor() as cursor:
                    self._assert_consumer(cursor, project, handoff, consumer, worker_id, lease)
                    if complete:
                        run = UUID(str(inference_run_id))
                        cursor.execute(
                            f"""SELECT id FROM {self.schema}.classification_inference_runs
                                WHERE id=%s AND project_id=%s AND job_id=%s""",
                            (run, project, consumer),
                        )
                        if cursor.fetchone() is None:
                            raise PresetMlHandoffConflict("Inference run is not owned by this ML child.")
                        cursor.execute(
                            f"""UPDATE {self.schema}.preset_ml_handoffs
                                SET inference_run_id=COALESCE(inference_run_id,%s),updated_at=NOW()
                                WHERE id=%s AND project_id=%s
                                  AND (inference_run_id IS NULL OR inference_run_id=%s)""",
                            (run, handoff, project, run),
                        )
                        if cursor.rowcount != 1:
                            raise PresetMlHandoffConflict(
                                "ML handoff is already bound to another inference run."
                            )
                        cursor.execute(
                            f"""UPDATE {self.schema}.preset_ml_handoff_units
                                SET status='complete',inference_run_id=%s,completed_at=NOW(),
                                    lease_token=NULL,updated_at=NOW(),error_detail=NULL
                                WHERE project_id=%s AND handoff_id=%s AND id=ANY(%s::uuid[])
                                  AND status='working' AND consumer_job_id=%s AND lease_token=%s""",
                            (run, project, handoff, ids, consumer, lease),
                        )
                    else:
                        cursor.execute(
                            f"""UPDATE {self.schema}.preset_ml_handoff_units
                                SET status='pending',consumer_job_id=NULL,lease_token=NULL,
                                    claim_group_id=CASE WHEN %s THEN NULL ELSE claim_group_id END,
                                    leased_at=NULL,updated_at=NOW(),error_detail=%s
                                WHERE project_id=%s AND handoff_id=%s AND id=ANY(%s::uuid[])
                                  AND status='working' AND consumer_job_id=%s AND lease_token=%s""",
                            (error_detail == ML_ZERO_UNIT_WAIT_DETAIL,
                             None if error_detail is None else str(error_detail)[:4000],
                             project, handoff, ids, consumer, lease),
                        )
                    changed = cursor.rowcount
                    if changed != len(ids):
                        raise PresetMlHandoffLeaseLost("ML unit lease changed before publication.")
                    if complete:
                        if publish is not None:
                            publish(cursor)
                        self._refresh_counts(cursor, project, handoff)
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return changed

    def completion_state(self, *, project_id: UUID | str, handoff_id: UUID | str) -> dict[str, Any]:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT handoff.*,
                           count(unit.id) FILTER (WHERE unit.status='pending') AS pending_units,
                           count(unit.id) FILTER (WHERE unit.status='working') AS working_units,
                           count(unit.id) FILTER (WHERE unit.status='complete') AS complete_units
                    FROM {self.schema}.preset_ml_handoffs handoff
                    LEFT JOIN {self.schema}.preset_ml_handoff_units unit
                      ON unit.handoff_id=handoff.id AND unit.project_id=handoff.project_id
                    WHERE handoff.project_id=%s AND handoff.id=%s GROUP BY handoff.id""",
                (UUID(str(project_id)), UUID(str(handoff_id))),
            )
            row = cursor.fetchone()
        if row is None:
            raise KeyError(str(handoff_id))
        return row

    def complete_handoff(
        self, *, project_id: UUID | str, handoff_id: UUID | str,
        consumer_job_id: UUID | str, worker_id: str, lease_token: UUID | str,
        inference_run_id: UUID | str,
    ) -> dict[str, Any]:
        project, handoff, consumer, lease, run = [
            UUID(str(value)) for value in (
                project_id, handoff_id, consumer_job_id, lease_token, inference_run_id,
            )
        ]
        with self.repository.connect() as connection:
            try:
                with connection.cursor() as cursor:
                    self._assert_consumer(cursor, project, handoff, consumer, worker_id, lease)
                    self._refresh_counts(cursor, project, handoff)
                    cursor.execute(
                        f"SELECT * FROM {self.schema}.preset_ml_handoffs "
                        "WHERE id=%s AND project_id=%s FOR UPDATE", (handoff, project),
                    )
                    row = cursor.fetchone()
                    if row is None or row["status"] == "open":
                        raise PresetMlHandoffConflict("ML handoff producer is still open.")
                    if row["status"] == "complete":
                        if UUID(str(row["inference_run_id"])) != run:
                            raise PresetMlHandoffConflict("ML handoff completed with another run.")
                        connection.commit()
                        return row
                    if row.get("inference_run_id") is not None and UUID(
                        str(row["inference_run_id"])
                    ) != run:
                        raise PresetMlHandoffConflict(
                            "ML handoff is already bound to another inference run."
                        )
                    exact = (
                        int(row["checkpoint_count"]) == int(row["completed_checkpoint_count"])
                        == int(row["expected_checkpoint_count"])
                        and int(row["observation_count"]) == int(row["completed_observation_count"])
                        == int(row["expected_observation_count"])
                    )
                    cursor.execute(
                        f"""SELECT id FROM {self.schema}.classification_inference_runs
                            WHERE id=%s AND project_id=%s AND job_id=%s AND status='complete'""",
                        (run, project, consumer),
                    )
                    if not exact or cursor.fetchone() is None:
                        raise PresetMlHandoffConflict(
                            "ML evidence cannot complete before exact closed coverage and its run."
                        )
                    cursor.execute(
                        f"""UPDATE {self.schema}.preset_ml_handoffs
                            SET status='complete',inference_run_id=%s,completed_at=NOW(),updated_at=NOW()
                            WHERE id=%s AND project_id=%s RETURNING *""", (run, handoff, project),
                    )
                    row = cursor.fetchone()
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return row

    def defer_consumer(
        self, *, project_id: UUID | str, handoff_id: UUID | str,
        consumer_job_id: UUID | str, worker_id: str, lease_token: UUID | str,
        delay_seconds: float = 1.0,
    ) -> dict[str, Any]:
        """Release a child claim without consuming a retry attempt."""
        project, handoff, consumer, lease = [
            UUID(str(value)) for value in (
                project_id, handoff_id, consumer_job_id, lease_token,
            )
        ]
        delay = max(0.0, min(float(delay_seconds), 300.0))
        with self.repository.connect() as connection:
            try:
                with connection.cursor() as cursor:
                    self._assert_consumer(cursor, project, handoff, consumer, worker_id, lease)
                    cursor.execute(
                        f"""UPDATE {self.schema}.preset_ml_handoff_units
                            SET status='pending',consumer_job_id=NULL,lease_token=NULL,leased_at=NULL,
                                updated_at=NOW() WHERE project_id=%s AND handoff_id=%s
                              AND status='working' AND consumer_job_id=%s AND lease_token=%s""",
                        (project, handoff, consumer, lease),
                    )
                    cursor.execute(
                        f"""UPDATE {self.schema}.processing_jobs
                            SET status='queued',available_at=NOW()+(%s * INTERVAL '1 second'),
                                attempt_count=GREATEST(0,attempt_count-1),worker_id=NULL,
                                lease_token=NULL,lease_expires_at=NULL,control_reason=NULL,
                                failure_category=NULL,error_message=NULL,updated_at=NOW()
                            WHERE id=%s AND project_id=%s AND stage='classify'
                              AND worker_id=%s AND lease_token=%s
                              AND status IN ('leased','working') RETURNING *""",
                        (delay, consumer, project, worker_id, lease),
                    )
                    job = cursor.fetchone()
                    if job is None:
                        raise PresetMlHandoffLeaseLost("ML consumer lease changed before deferral.")
                    self.repository._append_job_event(
                        cursor, consumer, "job.ml_handoff_deferred", {
                            "handoff_id": str(handoff),
                            "reason": "producer_open_or_more_work_pending",
                            "available_in_seconds": delay,
                        },
                    )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return job

    def cancel_for_requests(
        self, *, project_id: UUID | str, request_job_ids: Sequence[UUID | str],
        reason: str,
    ) -> dict[str, int]:
        """Cancel only handoffs whose every linked request has been cancelled."""
        project = UUID(str(project_id))
        requests = list(dict.fromkeys(UUID(str(value)) for value in request_job_ids))
        if not requests:
            return {"cancelled_requests": 0, "cancelled_handoffs": 0, "cancelled_children": 0}
        detail = str(reason).strip()[:1000] or "parent recipe cancelled"
        with self.repository.connect() as connection:
            try:
                with connection.cursor() as cursor:
                    result = self.cancel_for_requests_in_transaction(
                        cursor, project_id=project, request_job_ids=requests, reason=detail,
                    )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return result

    def cancel_for_requests_in_transaction(
        self, cursor, *, project_id: UUID | str,
        request_job_ids: Sequence[UUID | str], reason: str,
    ) -> dict[str, int]:
        """Transaction-local cascade hook for generic job cancellation paths."""
        project = UUID(str(project_id))
        requests = list(dict.fromkeys(UUID(str(value)) for value in request_job_ids))
        detail = str(reason).strip()[:1000] or "parent recipe cancelled"
        cursor.execute(
            f"""UPDATE {self.schema}.preset_ml_handoff_requests
                SET cancelled_at=COALESCE(cancelled_at,NOW()),cancel_reason=%s
                WHERE project_id=%s AND request_job_id=ANY(%s::uuid[])
                RETURNING handoff_id""", (detail, project, requests),
        )
        linked = list(cursor.fetchall())
        handoffs = list(dict.fromkeys(row["handoff_id"] for row in linked))
        cancelled_handoffs = cancelled_children = 0
        for handoff_id in handoffs:
            cursor.execute(
                f"""SELECT 1 FROM {self.schema}.preset_ml_handoff_requests
                    WHERE project_id=%s AND handoff_id=%s AND cancelled_at IS NULL LIMIT 1""",
                (project, handoff_id),
            )
            if cursor.fetchone() is not None:
                continue
            cursor.execute(
                f"""UPDATE {self.schema}.preset_ml_handoffs
                    SET status='cancelled',producer_closed_at=COALESCE(producer_closed_at,NOW()),
                        completed_at=NULL,updated_at=NOW()
                    WHERE project_id=%s AND id=%s AND status IN ('open','closed')
                    RETURNING consumer_job_id""", (project, handoff_id),
            )
            changed = cursor.fetchone()
            if changed is None:
                continue
            cancelled_handoffs += 1
            child_id = changed["consumer_job_id"]
            cursor.execute(
                f"""UPDATE {self.schema}.processing_jobs
                    SET status=CASE WHEN status IN ('queued','paused') THEN 'cancelled' ELSE status END,
                        finished_at=CASE WHEN status IN ('queued','paused') THEN NOW() ELSE finished_at END,
                        control_reason=CASE WHEN status IN ('leased','working')
                          THEN 'cancel_requested:ml_parent_cancelled' ELSE control_reason END,
                        error_message=CASE WHEN status IN ('queued','paused') THEN %s ELSE error_message END,
                        updated_at=NOW()
                    WHERE id=%s AND project_id=%s
                      AND status IN ('queued','paused','leased','working') RETURNING id""",
                (detail, child_id, project),
            )
            if cursor.fetchone() is not None:
                cancelled_children += 1
        return {
            "cancelled_requests": len(linked),
            "cancelled_handoffs": cancelled_handoffs,
            "cancelled_children": cancelled_children,
        }

    def list_statuses(
        self, *, project_id: UUID | str,
        producer_job_ids: Sequence[UUID | str] | None = None,
        asset_ids: Sequence[UUID | str] | None = None,
    ) -> list[dict[str, Any]]:
        clauses = ["handoff.project_id=%s"]
        params: list[Any] = [UUID(str(project_id))]
        if producer_job_ids is not None:
            clauses.append("handoff.producer_job_id=ANY(%s::uuid[])")
            params.append([UUID(str(value)) for value in producer_job_ids])
        if asset_ids is not None:
            clauses.append("producer.asset_id=ANY(%s::uuid[])")
            params.append([UUID(str(value)) for value in asset_ids])
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT handoff.*,producer.asset_id,consumer.status AS consumer_status,
                           consumer.failure_category AS consumer_failure_category,
                           consumer.control_reason AS consumer_control_reason,
                           consumer.error_message AS consumer_error_message,
                           count(unit.id) FILTER (WHERE unit.status='pending') AS pending_units,
                           count(unit.id) FILTER (WHERE unit.status='working') AS working_units,
                           count(unit.id) FILTER (WHERE unit.status='complete') AS complete_units
                    FROM {self.schema}.preset_ml_handoffs handoff
                    JOIN {self.schema}.processing_jobs producer
                      ON producer.id=handoff.producer_job_id AND producer.project_id=handoff.project_id
                    LEFT JOIN {self.schema}.processing_jobs consumer
                      ON consumer.id=handoff.consumer_job_id AND consumer.project_id=handoff.project_id
                    LEFT JOIN {self.schema}.preset_ml_handoff_units unit
                      ON unit.handoff_id=handoff.id AND unit.project_id=handoff.project_id
                    WHERE {' AND '.join(clauses)}
                    GROUP BY handoff.id,producer.asset_id,consumer.status,
                             consumer.failure_category,consumer.control_reason,consumer.error_message
                    ORDER BY handoff.created_at,handoff.id""", tuple(params),
            )
            return list(cursor.fetchall())

    def _assert_consumer(
        self, cursor, project: UUID, handoff: UUID, consumer: UUID,
        worker_id: str, lease: UUID,
    ) -> None:
        self.repository._assert_refinement_publication_claim(
            cursor, job_id=str(consumer), project_id=str(project), worker_id=worker_id,
            lease_token=str(lease), stage=PipelineStage.CLASSIFY.value,
        )
        cursor.execute(
            f"""SELECT id FROM {self.schema}.preset_ml_handoffs
                WHERE id=%s AND project_id=%s AND consumer_job_id=%s""",
            (handoff, project, consumer),
        )
        row = cursor.fetchone()
        if row is None:
            raise PresetMlHandoffConflict("CLASSIFY child is not bound to this ML handoff.")
        cursor.execute(
            f"SELECT status FROM {self.schema}.preset_ml_handoffs WHERE id=%s AND project_id=%s",
            (handoff, project),
        )
        if cursor.fetchone()["status"] == "cancelled":
            raise PresetMlHandoffConflict("ML handoff was cancelled with its parent request(s).")

    def _refresh_counts(self, cursor, project: UUID, handoff: UUID) -> None:
        cursor.execute(
            f"""UPDATE {self.schema}.preset_ml_handoffs target SET
                    completed_checkpoint_count=counts.units,
                    completed_observation_count=counts.observations,updated_at=NOW()
                FROM (SELECT count(*)::bigint AS units,
                             coalesce(sum(observation_count),0)::bigint AS observations
                      FROM {self.schema}.preset_ml_handoff_units
                      WHERE project_id=%s AND handoff_id=%s AND status='complete') counts
                WHERE target.project_id=%s AND target.id=%s""",
            (project, handoff, project, handoff),
        )
