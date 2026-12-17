"""Durable Oracle evidence for immutable recipe Review observations.

This adapter deliberately reuses the existing inference run and batch ledger.
The legacy ledger originally named only ``detections_refined`` rows; migration
0058 adds an exclusive versioned-observation target without weakening either
project boundary.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID

from ..utils.serialization import json_ready
from .model_labels import register_model_label_catalog
from .processing_recipe_products import RECIPE_JOB_STAGE


class PresetMlEvidenceRepository:
    def __init__(self, repository: Any) -> None:
        self.repository = repository
        self.schema = repository.schema

    def checkpoint(
        self, *, project_id: str, checkpoint_id: str,
        consumer_job_id: str | None = None,
    ) -> dict[str, Any]:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            if consumer_job_id is None:
                cursor.execute(
                    f"""SELECT checkpoint.*, checkpoint.job_id AS producer_job_id,
                           job.payload AS job_payload, job.stage AS job_stage,
                           marker.generation_id, marker.eligible, marker.observation_count
                    FROM {self.schema}.processing_recipe_checkpoints checkpoint
                    JOIN {self.schema}.processing_jobs job
                      ON job.id = checkpoint.job_id AND job.project_id = checkpoint.project_id
                    LEFT JOIN {self.schema}.recipe_observation_projection_checkpoints marker
                      ON marker.checkpoint_id = checkpoint.id AND marker.project_id = checkpoint.project_id
                    WHERE checkpoint.id = %s AND checkpoint.project_id = %s""",
                    (checkpoint_id, project_id),
                )
            else:
                cursor.execute(
                    f"""SELECT checkpoint.*, checkpoint.job_id AS producer_job_id,
                           consumer.id AS job_id, consumer.payload AS job_payload,
                           consumer.stage AS job_stage, marker.generation_id,
                           marker.eligible, marker.observation_count
                    FROM {self.schema}.processing_recipe_checkpoints checkpoint
                    JOIN {self.schema}.recipe_analysis_reuse_consumers reuse
                      ON reuse.producer_job_id=checkpoint.job_id
                     AND reuse.project_id=checkpoint.project_id
                     AND reuse.consumer_job_id=%s
                    JOIN {self.schema}.processing_jobs consumer
                      ON consumer.id=reuse.consumer_job_id AND consumer.project_id=reuse.project_id
                    JOIN {self.schema}.recipe_observation_projection_checkpoints marker
                      ON marker.checkpoint_id=checkpoint.id AND marker.project_id=checkpoint.project_id
                     AND marker.generation_id=reuse.generation_id AND marker.eligible
                    WHERE checkpoint.id=%s AND checkpoint.project_id=%s""",
                    (consumer_job_id, checkpoint_id, project_id),
                )
            row = cursor.fetchone()
        if row is None:
            raise KeyError(checkpoint_id)
        if str(row["job_stage"]) != RECIPE_JOB_STAGE:
            raise ValueError("ML evidence requires a preset recipe checkpoint.")
        if row.get("eligible") is not True or row.get("generation_id") is None:
            raise ValueError("Recipe checkpoint must be projected into Review before ML evidence.")
        return row

    def observations(self, *, project_id: str, checkpoint_id: str) -> list[dict[str, Any]]:
        return self.observations_by_checkpoint(project_id=project_id, checkpoint_ids=[checkpoint_id])[checkpoint_id]

    def observations_by_checkpoint(
        self, *, project_id: str, checkpoint_ids: Sequence[str],
    ) -> dict[str, list[dict[str, Any]]]:
        """Use the checkpoint expression index for each checkpoint in one round trip."""
        grouped: dict[str, list[dict[str, Any]]] = {checkpoint_id: [] for checkpoint_id in checkpoint_ids}
        if not grouped:
            return grouped
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute("SET LOCAL jit = off")
            cursor.execute(
                f"""SELECT checkpoint.id AS ml_checkpoint_id, roi.*
                    FROM unnest(%s::text[]) WITH ORDINALITY checkpoint(id, position)
                    CROSS JOIN LATERAL (
                        SELECT roi.* FROM {self.schema}.versioned_refined_rois roi
                        WHERE roi.project_id = %s AND roi.metadata->>'recipe_checkpoint_id'=checkpoint.id
                        ORDER BY roi.roi_index, roi.id OFFSET 0
                    ) roi
                    ORDER BY checkpoint.position, roi.roi_index, roi.id""",
                (list(grouped), project_id),
            )
            for row in cursor:
                grouped[row.pop("ml_checkpoint_id")].append(row)
        return grouped

    def completed_observation_ids(
        self, *, project_id: str, inference_run_id: str, checkpoint_id: str,
        observation_ids: Sequence[str],
    ) -> set[str]:
        """Return completed observations in one checkpoint-bounded ledger lookup."""
        if not observation_ids:
            return set()
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT DISTINCT item.versioned_observation_id::text AS observation_id
                    FROM {self.schema}.classification_inference_batch_items item
                    JOIN {self.schema}.classification_inference_batches batch
                      ON batch.id=item.batch_id AND batch.project_id=item.project_id
                    JOIN {self.schema}.classification_evidence evidence
                      ON evidence.inference_run_id=item.inference_run_id
                     AND evidence.versioned_observation_id=item.versioned_observation_id
                    WHERE item.project_id=%s AND item.inference_run_id=%s
                      AND COALESCE(item.recipe_checkpoint_id,batch.recipe_checkpoint_id)=%s
                      AND item.versioned_observation_id=ANY(%s::uuid[])
                      AND item.status='succeeded'""",
                (project_id, inference_run_id, checkpoint_id, list(observation_ids)),
            )
            return {str(row["observation_id"]) for row in cursor.fetchall()}

    def completed_observations_by_checkpoint(
        self, *, project_id: str, inference_run_id: str,
        observation_ids_by_checkpoint: Mapping[str, Sequence[str]],
    ) -> dict[str, set[str]]:
        grouped: dict[str, set[str]] = {checkpoint_id: set() for checkpoint_id in observation_ids_by_checkpoint}
        requests = [
            {"checkpoint_id": checkpoint_id, "observation_id": observation_id}
            for checkpoint_id, observation_ids in observation_ids_by_checkpoint.items()
            for observation_id in observation_ids
        ]
        if not requests:
            return grouped
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute("SET LOCAL jit = off")
            cursor.execute(
                f"""SELECT wanted.checkpoint_id, wanted.observation_id
                    FROM jsonb_to_recordset(%s::jsonb) wanted(checkpoint_id uuid, observation_id uuid)
                    JOIN {self.schema}.classification_inference_batch_items item
                      ON item.inference_run_id=%s AND item.project_id=%s
                     AND item.versioned_observation_id=wanted.observation_id AND item.status='succeeded'
                    JOIN {self.schema}.classification_inference_batches batch
                      ON batch.id=item.batch_id AND batch.project_id=item.project_id
                     AND COALESCE(item.recipe_checkpoint_id,batch.recipe_checkpoint_id)=wanted.checkpoint_id
                    JOIN {self.schema}.classification_evidence evidence
                      ON evidence.inference_run_id=item.inference_run_id
                     AND evidence.versioned_observation_id=item.versioned_observation_id""",
                (json.dumps(requests), inference_run_id, project_id),
            )
            for row in cursor:
                grouped[str(row["checkpoint_id"])].add(str(row["observation_id"]))
        return grouped

    def create_run(
        self, *, project_id: str, job_id: str, model_ref: str, fingerprint: str,
        model_task: str, parameters: Mapping[str, Any],
    ) -> dict[str, Any]:
        row = self.repository.create_classification_inference_run(
            project_id=project_id,
            job_id=job_id,
            model_selector=model_ref,
            evidence_kind=model_task,
            parameters=dict(parameters),
            artifact_id=model_ref,
            artifact_fingerprint=fingerprint,
            output_schema_version="1.0.0",
        )
        actual_parameters = row.get("parameters") or {}
        if isinstance(actual_parameters, str):
            actual_parameters = json.loads(actual_parameters)
        expected = dict(parameters)
        if (
            str(row.get("model_selector")) != model_ref
            or str(row.get("evidence_kind")) != model_task
            or actual_parameters != expected
        ):
            raise ValueError("Recipe inference run differs from its immutable preset contract.")
        return row

    def ensure_model_artifact(
        self, *, project_id: str, inference_run_id: str, model: Mapping[str, Any],
        labels: object | None = None,
    ) -> str:
        with self.repository.connect() as connection:
            try:
                with connection.cursor() as cursor:
                    cursor.execute(
                        f"""SELECT model_artifact_id
                            FROM {self.schema}.classification_inference_runs
                            WHERE id=%s AND project_id=%s FOR UPDATE""",
                        (inference_run_id, project_id),
                    )
                    run = cursor.fetchone()
                    if run is None:
                        raise KeyError(inference_run_id)
                    artifact_id = self.repository._ensure_evidence_artifact(
                        cursor, project_id=project_id, model=dict(model),
                    )
                    cursor.execute(
                        f"SELECT task FROM {self.schema}.model_artifacts "
                        "WHERE id=%s AND project_id=%s",
                        (artifact_id, project_id),
                    )
                    artifact = cursor.fetchone()
                    if artifact is None or str(artifact["task"]) != str(model.get("task")):
                        raise ValueError(
                            "Oracle artifact ID is already registered for a different model task."
                        )
                    existing_artifact = run.get("model_artifact_id")
                    if existing_artifact is not None and str(existing_artifact) != artifact_id:
                        raise ValueError(
                            "Inference run is already bound to a different immutable model artifact."
                        )
                    register_model_label_catalog(
                        cursor, schema=self.schema, project_id=project_id,
                        model_artifact_id=artifact_id, labels=labels,
                    )
                    cursor.execute(
                        f"""UPDATE {self.schema}.classification_inference_runs
                            SET model_artifact_id = %s
                            WHERE id = %s AND project_id = %s""",
                        (artifact_id, inference_run_id, project_id),
                    )
                    if cursor.rowcount != 1:  # pragma: no cover - row is locked above
                        raise RuntimeError("Inference run disappeared while registering its model.")
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return artifact_id

    def reserve_observation(
        self, *, project_id: str, inference_run_id: str, checkpoint_id: str,
        request_id: str, observation_id: str, item_id: str, input_sha256: str,
        worker_id: str | None = None, lease_token: str | None = None,
    ) -> dict[str, Any]:
        with self.repository.connect() as connection:
            try:
                with connection.cursor() as cursor:
                    cursor.execute(
                        f"""SELECT id, job_id FROM {self.schema}.classification_inference_runs
                            WHERE id = %s AND project_id = %s FOR UPDATE""",
                        (inference_run_id, project_id),
                    )
                    run = cursor.fetchone()
                    if run is None:
                        raise KeyError(inference_run_id)
                    self._assert_claim(
                        cursor, job_id=str(run["job_id"]), project_id=project_id,
                        worker_id=worker_id, lease_token=lease_token,
                    )
                    cursor.execute(
                        f"""SELECT id FROM {self.schema}.versioned_refined_rois
                            WHERE id = %s AND project_id = %s
                              AND metadata->>'recipe_checkpoint_id' = %s""",
                        (observation_id, project_id, checkpoint_id),
                    )
                    if cursor.fetchone() is None:
                        raise ValueError("Inference observation does not belong to this recipe checkpoint.")
                    cursor.execute(
                        f"""SELECT batch.*, item.versioned_observation_id::text, item.item_id,
                                   item.input_sha256, item.status AS item_status
                            FROM {self.schema}.classification_inference_batches batch
                            LEFT JOIN {self.schema}.classification_inference_batch_items item
                              ON item.batch_id = batch.id
                            WHERE batch.inference_run_id = %s AND batch.request_id = %s
                            FOR UPDATE OF batch""",
                        (inference_run_id, request_id),
                    )
                    existing = cursor.fetchone()
                    if existing is not None:
                        if (
                            str(existing.get("recipe_checkpoint_id")) != checkpoint_id
                            or str(existing.get("versioned_observation_id")) != observation_id
                            or str(existing.get("item_id")) != item_id
                            or str(existing.get("input_sha256")) != input_sha256
                        ):
                            raise ValueError("Inference request is already reserved for different input.")
                        connection.commit()
                        return existing
                    cursor.execute(
                        f"""SELECT coalesce(max(batch_index), -1) + 1 AS next_index
                            FROM {self.schema}.classification_inference_batches
                            WHERE inference_run_id = %s""",
                        (inference_run_id,),
                    )
                    batch_index = int(cursor.fetchone()["next_index"])
                    cursor.execute(
                        f"""INSERT INTO {self.schema}.classification_inference_batches
                            (project_id, inference_run_id, request_id, batch_index,
                             recipe_checkpoint_id)
                            VALUES (%s, %s, %s, %s, %s) RETURNING *""",
                        (project_id, inference_run_id, request_id, batch_index, checkpoint_id),
                    )
                    batch = cursor.fetchone()
                    cursor.execute(
                        f"""INSERT INTO {self.schema}.classification_inference_batch_items
                            (project_id, inference_run_id, batch_id, versioned_observation_id,
                             item_id, input_sha256)
                            VALUES (%s, %s, %s, %s, %s, %s)""",
                        (project_id, inference_run_id, batch["id"], observation_id, item_id, input_sha256),
                    )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return batch

    def reserve_observation_batch(
        self, *, project_id: str, inference_run_id: str, checkpoint_id: str,
        request_id: str, items: Sequence[Mapping[str, str]],
        worker_id: str | None = None, lease_token: str | None = None,
    ) -> dict[str, Any]:
        normalized = [{key: str(item[key]) for key in (
            "observation_id", "item_id", "input_sha256",
        )} for item in items]
        if not normalized:
            raise ValueError("Inference batch must contain at least one observation.")
        if len({row["observation_id"] for row in normalized}) != len(normalized):
            raise ValueError("Inference batch observations must be unique.")
        if len({row["item_id"] for row in normalized}) != len(normalized):
            raise ValueError("Inference batch item IDs must be unique.")
        with self.repository.connect() as connection:
            try:
                with connection.cursor() as cursor:
                    cursor.execute(
                        f"""SELECT id, job_id FROM {self.schema}.classification_inference_runs
                            WHERE id = %s AND project_id = %s FOR UPDATE""",
                        (inference_run_id, project_id),
                    )
                    run = cursor.fetchone()
                    if run is None:
                        raise KeyError(inference_run_id)
                    self._assert_claim(cursor, job_id=str(run["job_id"]), project_id=project_id,
                                       worker_id=worker_id, lease_token=lease_token)
                    cursor.execute(
                        f"""SELECT count(*)::bigint AS total
                            FROM {self.schema}.versioned_refined_rois
                            WHERE project_id = %s AND id = ANY(%s::uuid[])
                              AND metadata->>'recipe_checkpoint_id' = %s""",
                        (project_id, [row["observation_id"] for row in normalized], checkpoint_id),
                    )
                    if int(cursor.fetchone()["total"]) != len(normalized):
                        raise ValueError("Inference observations do not belong to this recipe checkpoint.")
                    cursor.execute(
                        f"""SELECT * FROM {self.schema}.classification_inference_batches
                            WHERE inference_run_id = %s AND request_id = %s FOR UPDATE""",
                        (inference_run_id, request_id),
                    )
                    batch = cursor.fetchone()
                    if batch is None:
                        cursor.execute(
                            f"""SELECT coalesce(max(batch_index), -1) + 1 AS next_index
                                FROM {self.schema}.classification_inference_batches
                                WHERE inference_run_id = %s""", (inference_run_id,),
                        )
                        batch_index = int(cursor.fetchone()["next_index"])
                        cursor.execute(
                            f"""INSERT INTO {self.schema}.classification_inference_batches
                                (project_id,inference_run_id,request_id,batch_index,recipe_checkpoint_id)
                                VALUES (%s,%s,%s,%s,%s) RETURNING *""",
                            (project_id, inference_run_id, request_id, batch_index, checkpoint_id),
                        )
                        batch = cursor.fetchone()
                        cursor.execute(
                            f"""INSERT INTO {self.schema}.classification_inference_batch_items
                                (project_id,inference_run_id,batch_id,versioned_observation_id,
                                 item_id,input_sha256)
                                SELECT %s,%s,%s,input.observation_id,input.item_id,input.input_sha256
                                FROM jsonb_to_recordset(%s::jsonb) AS input(
                                    observation_id uuid, item_id text, input_sha256 text
                                )""",
                            (project_id, inference_run_id, batch["id"],
                             json.dumps(normalized)),
                        )
                    else:
                        if str(batch.get("recipe_checkpoint_id")) != checkpoint_id:
                            raise ValueError("Inference request belongs to a different checkpoint.")
                        cursor.execute(
                            f"""SELECT versioned_observation_id::text AS observation_id,
                                       item_id, input_sha256
                                FROM {self.schema}.classification_inference_batch_items
                                WHERE batch_id = %s ORDER BY versioned_observation_id""",
                            (batch["id"],),
                        )
                        existing = list(cursor.fetchall())
                        if existing != sorted(normalized, key=lambda row: row["observation_id"]):
                            raise ValueError("Inference request is reserved for different inputs.")
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return batch

    def reserve_cross_checkpoint_batch(
        self, *, project_id: str, inference_run_id: str, request_id: str,
        items: Sequence[Mapping[str, str]], worker_id: str | None = None,
        lease_token: str | None = None,
    ) -> dict[str, Any]:
        """Reserve one deterministic Oracle request spanning published checkpoints."""
        fields = ("checkpoint_id", "observation_id", "item_id", "input_sha256")
        normalized = [{key: str(item[key]) for key in fields} for item in items]
        if not normalized or len({row["observation_id"] for row in normalized}) != len(normalized):
            raise ValueError("Cross-checkpoint inference inputs must be nonempty and unique.")
        if len({row["item_id"] for row in normalized}) != len(normalized):
            raise ValueError("Cross-checkpoint inference item IDs must be unique.")
        normalized.sort(key=lambda row: (row["checkpoint_id"], row["observation_id"]))
        with self.repository.connect() as connection:
            try:
                with connection.cursor() as cursor:
                    cursor.execute(
                        f"""SELECT id,job_id FROM {self.schema}.classification_inference_runs
                            WHERE id=%s AND project_id=%s FOR UPDATE""",
                        (inference_run_id, project_id),
                    )
                    run = cursor.fetchone()
                    if run is None:
                        raise KeyError(inference_run_id)
                    self._assert_claim(cursor, job_id=str(run["job_id"]), project_id=project_id,
                                       worker_id=worker_id, lease_token=lease_token)
                    cursor.execute(
                        f"""SELECT count(*)::bigint AS total
                            FROM {self.schema}.versioned_refined_rois roi
                            JOIN jsonb_to_recordset(%s::jsonb) AS input(
                                checkpoint_id uuid, observation_id uuid, item_id text, input_sha256 text
                            ) ON input.observation_id=roi.id
                            WHERE roi.project_id=%s
                              AND roi.metadata->>'recipe_checkpoint_id'=input.checkpoint_id::text""",
                        (json.dumps(normalized), project_id),
                    )
                    if int(cursor.fetchone()["total"]) != len(normalized):
                        raise ValueError("Inference observations do not belong to their checkpoint inputs.")
                    cursor.execute(
                        f"""SELECT * FROM {self.schema}.classification_inference_batches
                            WHERE inference_run_id=%s AND request_id=%s FOR UPDATE""",
                        (inference_run_id, request_id),
                    )
                    batch = cursor.fetchone()
                    if batch is None:
                        cursor.execute(
                            f"""SELECT coalesce(max(batch_index),-1)+1 AS next_index
                                FROM {self.schema}.classification_inference_batches
                                WHERE inference_run_id=%s""", (inference_run_id,),
                        )
                        cursor.execute(
                            f"""INSERT INTO {self.schema}.classification_inference_batches
                                (project_id,inference_run_id,request_id,batch_index,recipe_checkpoint_id)
                                VALUES (%s,%s,%s,%s,NULL) RETURNING *""",
                            (project_id, inference_run_id, request_id,
                             int(cursor.fetchone()["next_index"])),
                        )
                        batch = cursor.fetchone()
                        cursor.execute(
                            f"""INSERT INTO {self.schema}.classification_inference_batch_items
                                (project_id,inference_run_id,batch_id,versioned_observation_id,
                                 recipe_checkpoint_id,item_id,input_sha256)
                                SELECT %s,%s,%s,input.observation_id,input.checkpoint_id,
                                       input.item_id,input.input_sha256
                                FROM jsonb_to_recordset(%s::jsonb) AS input(
                                    checkpoint_id uuid,observation_id uuid,item_id text,input_sha256 text
                                )""",
                            (project_id, inference_run_id, batch["id"], json.dumps(normalized)),
                        )
                    else:
                        if batch.get("recipe_checkpoint_id") is not None:
                            raise ValueError("Cross-checkpoint request conflicts with a single-checkpoint batch.")
                        cursor.execute(
                            f"""SELECT recipe_checkpoint_id::text AS checkpoint_id,
                                       versioned_observation_id::text AS observation_id,item_id,input_sha256
                                FROM {self.schema}.classification_inference_batch_items
                                WHERE batch_id=%s ORDER BY recipe_checkpoint_id,versioned_observation_id""",
                            (batch["id"],),
                        )
                        if list(cursor.fetchall()) != normalized:
                            raise ValueError("Inference request is reserved for different inputs.")
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return batch

    def commit_observation(
        self, *, project_id: str, inference_run_id: str, request_id: str,
        observation_id: str, item_id: str, input_sha256: str, status: str,
        detail: Mapping[str, Any], evidence: Mapping[str, Any] | None,
        worker_id: str | None = None, lease_token: str | None = None,
    ) -> dict[str, Any]:
        if status not in {"succeeded", "failed"}:
            raise ValueError("Inference item status must be succeeded or failed.")
        if (status == "succeeded") != (evidence is not None):
            raise ValueError("Successful inference requires exactly one evidence record.")
        with self.repository.connect() as connection:
            try:
                with connection.cursor() as cursor:
                    cursor.execute(
                        f"""SELECT batch.*, run.job_id
                            FROM {self.schema}.classification_inference_batches batch
                            JOIN {self.schema}.classification_inference_runs run
                              ON run.id = batch.inference_run_id AND run.project_id = batch.project_id
                            WHERE batch.project_id = %s AND batch.inference_run_id = %s
                              AND batch.request_id = %s FOR UPDATE OF batch""",
                        (project_id, inference_run_id, request_id),
                    )
                    batch = cursor.fetchone()
                    if batch is None:
                        raise KeyError(request_id)
                    self._assert_claim(
                        cursor, job_id=str(batch["job_id"]), project_id=project_id,
                        worker_id=worker_id, lease_token=lease_token,
                    )
                    cursor.execute(
                        f"""UPDATE {self.schema}.classification_inference_batch_items
                            SET status = %s, detail = %s::jsonb, completed_at = NOW()
                            WHERE batch_id = %s AND versioned_observation_id = %s
                              AND item_id = %s AND input_sha256 = %s
                              AND status <> 'succeeded'""",
                        (status, json.dumps(json_ready(detail)), batch["id"], observation_id,
                         item_id, input_sha256),
                    )
                    if cursor.rowcount == 0:
                        cursor.execute(
                            f"""SELECT status FROM {self.schema}.classification_inference_batch_items
                                WHERE batch_id = %s AND versioned_observation_id = %s
                                  AND item_id = %s AND input_sha256 = %s""",
                            (batch["id"], observation_id, item_id, input_sha256),
                        )
                        prior = cursor.fetchone()
                        if prior is None:
                            raise ValueError("Inference result does not match its reserved observation.")
                        if prior["status"] == "succeeded":
                            connection.commit()
                            return batch
                    if evidence is not None:
                        self._insert_evidence(
                            cursor, project_id=project_id, inference_run_id=inference_run_id,
                            observation_id=observation_id, evidence=evidence,
                        )
                    cursor.execute(
                        f"""UPDATE {self.schema}.classification_inference_batches
                            SET status = %s, error_detail = %s, completed_at = NOW()
                            WHERE id = %s RETURNING *""",
                        ("complete" if status == "succeeded" else "failed",
                         None if status == "succeeded" else str(detail.get("message") or "Oracle item failed"),
                         batch["id"]),
                    )
                    batch = cursor.fetchone()
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return batch

    def commit_observation_batch(
        self, *, project_id: str, inference_run_id: str, request_id: str,
        results: Sequence[Mapping[str, Any]],
        worker_id: str | None = None, lease_token: str | None = None,
    ) -> dict[str, Any]:
        normalized = [dict(row) for row in results]
        if not normalized:
            raise ValueError("Inference batch outcomes must not be empty.")
        with self.repository.connect() as connection:
            try:
                with connection.cursor() as cursor:
                    cursor.execute(
                        f"""SELECT batch.*, run.job_id
                            FROM {self.schema}.classification_inference_batches batch
                            JOIN {self.schema}.classification_inference_runs run
                              ON run.id=batch.inference_run_id AND run.project_id=batch.project_id
                            WHERE batch.project_id=%s AND batch.inference_run_id=%s
                              AND batch.request_id=%s FOR UPDATE OF batch""",
                        (project_id, inference_run_id, request_id),
                    )
                    batch = cursor.fetchone()
                    if batch is None:
                        raise KeyError(request_id)
                    self._assert_claim(cursor, job_id=str(batch["job_id"]), project_id=project_id,
                                       worker_id=worker_id, lease_token=lease_token)
                    cursor.execute(
                        f"""SELECT versioned_observation_id::text AS observation_id,
                                   item_id,input_sha256,status
                            FROM {self.schema}.classification_inference_batch_items
                            WHERE batch_id=%s""", (batch["id"],),
                    )
                    reserved = {row["observation_id"]: row for row in cursor.fetchall()}
                    outcomes = {str(row["observation_id"]): row for row in normalized}
                    if len(outcomes) != len(normalized) or set(outcomes) != set(reserved):
                        raise ValueError("Inference outcomes differ from their reserved batch.")
                    for observation_id, outcome in outcomes.items():
                        expected = reserved[observation_id]
                        status = str(outcome["status"])
                        evidence = outcome.get("evidence")
                        if status not in {"succeeded", "failed"} or (
                            (status == "succeeded") != (evidence is not None)
                        ):
                            raise ValueError("Inference outcome status and evidence disagree.")
                        if (
                            str(outcome["item_id"]) != str(expected["item_id"])
                            or str(outcome["input_sha256"]) != str(expected["input_sha256"])
                        ):
                            raise ValueError("Inference outcome identity differs from its reservation.")
                    item_updates = [{
                        "observation_id": observation_id,
                        "item_id": str(outcome["item_id"]),
                        "input_sha256": str(outcome["input_sha256"]),
                        "status": str(outcome["status"]),
                        "detail": json_ready(outcome.get("detail") or {}),
                    } for observation_id, outcome in outcomes.items()]
                    cursor.execute(
                        f"""UPDATE {self.schema}.classification_inference_batch_items item
                            SET status=outcome.status, detail=outcome.detail, completed_at=NOW()
                            FROM jsonb_to_recordset(%s::jsonb) AS outcome(
                                observation_id uuid, item_id text, input_sha256 text,
                                status text, detail jsonb
                            )
                            WHERE item.batch_id=%s
                              AND item.versioned_observation_id=outcome.observation_id
                              AND item.item_id=outcome.item_id
                              AND item.input_sha256=outcome.input_sha256
                              AND item.status <> 'succeeded'""",
                        (json.dumps(item_updates), batch["id"]),
                    )
                    evidence_rows = [
                        self._evidence_row(str(observation_id), outcome["evidence"])
                        for observation_id, outcome in outcomes.items()
                        if outcome.get("evidence") is not None
                    ]
                    if evidence_rows:
                        self._insert_evidence_batch(
                            cursor, project_id=project_id,
                            inference_run_id=inference_run_id, rows=evidence_rows,
                        )
                    failed = sum(str(row["status"]) == "failed" for row in normalized)
                    cursor.execute(
                        f"""UPDATE {self.schema}.classification_inference_batches
                            SET status=%s, error_detail=%s, completed_at=NOW()
                            WHERE id=%s RETURNING *""",
                        ("failed" if failed else "complete",
                         f"{failed} Oracle item(s) failed" if failed else None, batch["id"]),
                    )
                    batch = cursor.fetchone()
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return batch

    def complete_zero_checkpoint(
        self, *, project_id: str, inference_run_id: str, checkpoint_id: str,
        worker_id: str | None = None, lease_token: str | None = None,
    ) -> dict[str, Any]:
        request_id = f"recipe-zero:{checkpoint_id}"
        with self.repository.connect() as connection:
            try:
                with connection.cursor() as cursor:
                    cursor.execute(
                        f"""SELECT job_id FROM {self.schema}.classification_inference_runs
                            WHERE id = %s AND project_id = %s FOR UPDATE""",
                        (inference_run_id, project_id),
                    )
                    run = cursor.fetchone()
                    if run is None:
                        raise KeyError(inference_run_id)
                    self._assert_claim(cursor, job_id=str(run["job_id"]), project_id=project_id,
                                       worker_id=worker_id, lease_token=lease_token)
                    cursor.execute(
                        f"""SELECT * FROM {self.schema}.classification_inference_batches
                            WHERE inference_run_id = %s AND request_id = %s FOR UPDATE""",
                        (inference_run_id, request_id),
                    )
                    batch = cursor.fetchone()
                    if batch is None:
                        cursor.execute(
                            f"""SELECT coalesce(max(batch_index), -1) + 1 AS next_index
                                FROM {self.schema}.classification_inference_batches
                                WHERE inference_run_id = %s""", (inference_run_id,),
                        )
                        index = int(cursor.fetchone()["next_index"])
                        cursor.execute(
                            f"""INSERT INTO {self.schema}.classification_inference_batches
                                (project_id, inference_run_id, request_id, batch_index, status,
                                 recipe_checkpoint_id, completed_at)
                                VALUES (%s,%s,%s,%s,'complete',%s,NOW()) RETURNING *""",
                            (project_id, inference_run_id, request_id, index, checkpoint_id),
                        )
                        batch = cursor.fetchone()
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return batch

    def checkpoint_status(
        self, *, project_id: str, checkpoint_id: str,
        inference_run_id: str | None = None,
    ) -> dict[str, Any]:
        return self.checkpoint_statuses(
            project_id=project_id, checkpoint_ids=[checkpoint_id], inference_run_id=inference_run_id,
        )[checkpoint_id]

    def checkpoint_statuses(
        self, *, project_id: str, checkpoint_ids: Sequence[str],
        inference_run_id: str | None = None,
    ) -> dict[str, dict[str, Any]]:
        if not checkpoint_ids:
            return {}
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute("SET LOCAL jit = off")
            cursor.execute(
                f"""SELECT checkpoint.id AS checkpoint_id, job.stage AS job_stage,
                           marker.generation_id, marker.eligible, marker.observation_count, counts.*
                    FROM {self.schema}.processing_recipe_checkpoints checkpoint
                    JOIN {self.schema}.processing_jobs job
                      ON job.id=checkpoint.job_id AND job.project_id=checkpoint.project_id
                    LEFT JOIN {self.schema}.recipe_observation_projection_checkpoints marker
                      ON marker.checkpoint_id=checkpoint.id AND marker.project_id=checkpoint.project_id
                    CROSS JOIN LATERAL (
                           WITH checkpoint_items AS (
                               -- New grouped requests carry checkpoint provenance on
                               -- each item.  Drive that path from the checkpoint index
                               -- instead of joining every batch in a large run and
                               -- filtering the result through an OR predicate.
                               SELECT item.*
                               FROM {self.schema}.classification_inference_batch_items item
                               WHERE item.project_id = checkpoint.project_id
                                 AND item.recipe_checkpoint_id = checkpoint.id
                                 AND (%s::uuid IS NULL OR item.inference_run_id = %s::uuid)
                               UNION ALL
                               -- Pre-0072 and single-checkpoint ledgers may retain
                               -- provenance only on the batch.  NULL is required here
                               -- so a backfilled item cannot be counted twice.
                               SELECT item.*
                               FROM {self.schema}.classification_inference_batches batch
                               JOIN {self.schema}.classification_inference_batch_items item
                                 ON item.batch_id = batch.id
                                AND item.project_id = batch.project_id
                                AND item.recipe_checkpoint_id IS NULL
                               WHERE batch.project_id = checkpoint.project_id
                                 AND batch.recipe_checkpoint_id = checkpoint.id
                                 AND (%s::uuid IS NULL OR batch.inference_run_id = %s::uuid)
                           ), item_counts AS (
                               SELECT count(DISTINCT item.versioned_observation_id)
                                   FILTER (WHERE item.status = 'succeeded')::bigint AS succeeded,
                               count(DISTINCT item.versioned_observation_id)
                                   FILTER (WHERE item.status = 'failed' AND NOT EXISTS (
                                       SELECT 1 FROM {self.schema}.classification_inference_batch_items won
                                       WHERE won.inference_run_id = item.inference_run_id
                                         AND won.versioned_observation_id = item.versioned_observation_id
                                         AND won.status = 'succeeded'
                                   ))::bigint AS failed,
                               count(DISTINCT item.versioned_observation_id)
                                   FILTER (WHERE item.status = 'reserved' AND NOT EXISTS (
                                       SELECT 1 FROM {self.schema}.classification_inference_batch_items won
                                       WHERE won.inference_run_id = item.inference_run_id
                                         AND won.versioned_observation_id = item.versioned_observation_id
                                         AND won.status = 'succeeded'
                                   ))::bigint AS reserved,
                               count(DISTINCT evidence.versioned_observation_id)::bigint AS evidence_count,
                               min(item.inference_run_id::text) AS inference_run_id
                               FROM checkpoint_items item
                               LEFT JOIN {self.schema}.classification_evidence evidence
                                 ON evidence.inference_run_id = item.inference_run_id
                                AND evidence.versioned_observation_id = item.versioned_observation_id
                           ), zero_counts AS (
                               SELECT count(*)::bigint AS zero_markers,
                                      min(batch.inference_run_id::text) AS inference_run_id
                               FROM {self.schema}.classification_inference_batches batch
                               WHERE batch.project_id = checkpoint.project_id
                                 AND batch.recipe_checkpoint_id = checkpoint.id
                                 AND batch.status = 'complete'
                                 AND (%s::uuid IS NULL OR batch.inference_run_id = %s::uuid)
                                 AND NOT EXISTS (
                                     SELECT 1
                                     FROM {self.schema}.classification_inference_batch_items item
                                     WHERE item.batch_id = batch.id
                                 )
                           )
                           SELECT item_counts.succeeded, item_counts.failed,
                                  item_counts.reserved, item_counts.evidence_count,
                                  zero_counts.zero_markers,
                                  COALESCE(item_counts.inference_run_id,
                                           zero_counts.inference_run_id) AS inference_run_id
                           FROM item_counts CROSS JOIN zero_counts
                    ) counts
                    WHERE checkpoint.project_id=%s AND checkpoint.id=ANY(%s::uuid[])""",
                (inference_run_id, inference_run_id, inference_run_id, inference_run_id,
                 inference_run_id, inference_run_id, project_id, list(checkpoint_ids)),
            )
            rows = {str(row["checkpoint_id"]): row for row in cursor}
        statuses = {}
        for checkpoint_id in checkpoint_ids:
            counts = rows[checkpoint_id]
            if str(counts["job_stage"]) != RECIPE_JOB_STAGE:
                raise ValueError("ML evidence requires a preset recipe checkpoint.")
            if counts["eligible"] is not True or counts["generation_id"] is None:
                raise ValueError("Recipe checkpoint must be projected into Review before ML evidence.")
            expected = int(counts["observation_count"])
            succeeded = int(counts.get("succeeded") or 0)
            failed = int(counts.get("failed") or 0)
            reserved = int(counts.get("reserved") or 0)
            evidence_count = int(counts.get("evidence_count") or 0)
            zero = int(counts.get("zero_markers") or 0)
            complete = (
                zero == 1 if expected == 0
                else succeeded == expected and evidence_count == expected and not failed and not reserved
            )
            statuses[checkpoint_id] = {
                "checkpoint_id": checkpoint_id,
                "inference_run_id": counts.get("inference_run_id"),
                "expected": expected,
                "succeeded": succeeded,
                "failed": failed,
                "reserved": reserved,
                "evidence_count": evidence_count,
                "completed_zero": expected == 0 and zero == 1,
                "complete": complete,
            }
        return statuses

    def complete_run(
        self, *, project_id: str, job_id: str, metadata: Mapping[str, Any],
        worker_id: str | None = None, lease_token: str | None = None,
    ) -> dict[str, Any]:
        with self.repository.connect() as connection:
            try:
                with connection.cursor() as cursor:
                    self._assert_claim(cursor, job_id=job_id, project_id=project_id,
                                       worker_id=worker_id, lease_token=lease_token)
                    cursor.execute(
                        f"""UPDATE {self.schema}.classification_inference_runs
                            SET status = 'complete', metadata = metadata || %s::jsonb,
                                completed_at = COALESCE(completed_at, NOW())
                            WHERE project_id = %s AND job_id = %s
                              AND oracle_artifact_id IS NOT NULL
                            RETURNING *""",
                        (json.dumps(json_ready(metadata)), project_id, job_id),
                    )
                    row = cursor.fetchone()
                    if row is None:
                        raise KeyError(job_id)
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return row

    def assert_job_complete_in_transaction(
        self, cursor, job: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Prove the enabled ML stage at the caller's finalization boundary."""
        project_id, job_id = str(job["project_id"]), str(job["id"])
        preset = dict(((job.get("payload") or {}).get("registered_preset_recipe") or {}).get("preset") or {})
        stage = dict((preset.get("settings") or {}).get("ml_evidence") or {"enabled": False})
        if not stage.get("enabled"):
            return {"enabled": False, "complete": True}
        cursor.execute(
            f"""SELECT producer_job_id, generation_id, evidence_run_id
                FROM {self.schema}.recipe_analysis_reuse_consumers
                WHERE project_id=%s AND consumer_job_id=%s FOR SHARE""",
            (project_id, job_id),
        )
        reuse = cursor.fetchone()
        frozen_reuse = ((job.get("payload") or {}).get("registered_preset_recipe") or {}).get("reuse") or {}
        if frozen_reuse.get("mode") != "ml_only":
            # A retained prefix is an input to NEW downstream ROI records.
            # Its producer's observations are not this inference population.
            reuse = None
        cursor.execute(
            f"""SELECT * FROM {self.schema}.classification_inference_runs
                WHERE project_id=%s
                  AND ((%s::uuid IS NULL AND job_id=%s) OR id=%s::uuid)
                  AND oracle_artifact_id IS NOT NULL
                FOR SHARE""",
            (project_id, None if reuse is None else reuse.get("evidence_run_id"), job_id,
             None if reuse is None else reuse.get("evidence_run_id")),
        )
        runs = list(cursor.fetchall())
        if len(runs) != 1:
            raise ValueError("Enabled ML evidence requires exactly one pinned inference run.")
        run = runs[0]
        if (
            run.get("status") != "complete"
            or run.get("oracle_artifact_id") != stage.get("model_ref")
            or run.get("oracle_artifact_fingerprint_sha256") != stage.get("model_fingerprint_sha256")
        ):
            raise ValueError("Pinned ML inference run is missing, incomplete, or drifted.")
        parameters = dict(run.get("parameters") or {})
        if reuse is None or reuse.get("evidence_run_id") is None:
            provenance_matches = (
                parameters.get("preset_revision_id") == preset.get("preset_revision_id")
                and parameters.get("recipe_hash") == preset.get("config_hash")
            )
        else:
            provenance_matches = True
        if (
            not provenance_matches
            or parameters.get("model_ref") != stage.get("model_ref")
            or parameters.get("model_fingerprint_sha256") != stage.get("model_fingerprint_sha256")
        ):
            raise ValueError("ML inference provenance differs from the frozen preset job.")
        checkpoint_job_id = str(reuse["producer_job_id"]) if reuse else job_id
        cursor.execute(
            f"""SELECT count(*)::bigint AS checkpoint_count
                FROM {self.schema}.processing_recipe_checkpoints
                WHERE project_id=%s AND job_id=%s""", (project_id, checkpoint_job_id),
        )
        checkpoint_count = int(cursor.fetchone()["checkpoint_count"])
        if checkpoint_count == 0:
            evidence = dict((run.get("metadata") or {}).get("recipe_ml_evidence") or {})
            proof = dict(evidence.get("result_proof") or {})
            if not (
                evidence.get("complete") is True
                and evidence.get("completed_zero") is True
                and proof.get("completion") == "completed_with_warning_no_valid_outputs"
                and proof.get("valid_output_population") == 0
                and proof.get("frame_count") == 0
                and proof.get("product_count") == 0
                and proof.get("warnings")
            ):
                raise ValueError("Zero-output ML completion has no explicit durable result proof.")
            return {"enabled": True, "complete": True, "completed_zero_job": True,
                    "inference_run_id": str(run["id"]), "checkpoint_count": 0,
                    "observation_count": 0}
        cursor.execute(
            f"""SELECT checkpoint.id,
                       marker.observation_count,
                       count(DISTINCT item.versioned_observation_id)
                           FILTER (WHERE item.status='succeeded') AS succeeded,
                       count(DISTINCT evidence.versioned_observation_id) AS evidence_count,
                       count(DISTINCT batch.id)
                           FILTER (WHERE batch.status='complete' AND item.id IS NULL) AS zero_markers
                FROM {self.schema}.processing_recipe_checkpoints checkpoint
                LEFT JOIN {self.schema}.recipe_observation_projection_checkpoints marker
                  ON marker.checkpoint_id=checkpoint.id AND marker.project_id=checkpoint.project_id
                LEFT JOIN {self.schema}.classification_inference_batches batch
                  ON batch.project_id=checkpoint.project_id AND batch.inference_run_id=%s
                LEFT JOIN {self.schema}.classification_inference_batch_items item
                  ON item.batch_id=batch.id
                 AND COALESCE(item.recipe_checkpoint_id,batch.recipe_checkpoint_id)=checkpoint.id
                LEFT JOIN {self.schema}.classification_evidence evidence
                  ON evidence.inference_run_id=item.inference_run_id
                 AND evidence.versioned_observation_id=item.versioned_observation_id
                WHERE checkpoint.project_id=%s AND checkpoint.job_id=%s
                GROUP BY checkpoint.id, marker.observation_count
                ORDER BY checkpoint.id""",
            (run["id"], project_id, checkpoint_job_id),
        )
        rows = list(cursor.fetchall())
        if len(rows) != checkpoint_count:
            raise ValueError("ML evidence checkpoint coverage is incomplete.")
        for row in rows:
            expected = row.get("observation_count")
            if expected is None:
                raise ValueError("ML evidence requires every recipe checkpoint in Review.")
            expected = int(expected)
            if expected == 0:
                if int(row.get("zero_markers") or 0) != 1:
                    raise ValueError("Zero-ROI checkpoint has no durable ML completion marker.")
            elif (
                int(row.get("succeeded") or 0) != expected
                or int(row.get("evidence_count") or 0) != expected
            ):
                raise ValueError("ML evidence does not cover the exact checkpoint observation population.")
        return {"enabled": True, "complete": True, "completed_zero_job": False,
                "inference_run_id": str(run["id"]), "checkpoint_count": checkpoint_count,
                "observation_count": sum(int(row["observation_count"]) for row in rows)}

    @staticmethod
    def _evidence_row(observation_id: str, evidence: Mapping[str, Any]) -> dict[str, Any]:
        """Serialize the immutable evidence fields used by both ledger paths."""
        decision = dict(evidence.get("decision") or {})
        probabilities = list(evidence.get("probabilities") or [])
        probability_values = sorted(
            [float(row.get("probability", row.get("score", 0.0))) for row in probabilities
             if isinstance(row, Mapping)], reverse=True,
        )
        confidence = None if decision.get("abstained") else (
            probability_values[0] if probability_values else None
        )
        margin = (
            probability_values[0] - probability_values[1] if len(probability_values) > 1
            else confidence
        )
        prototype = dict((evidence.get("evidence") or {}).get("prototype") or {})
        prototype_class = prototype.get("predicted_class")
        prototype_similarity = prototype.get("nearest_similarity")
        if prototype_similarity is None and prototype_class is not None:
            prototype_similarity = dict(prototype.get("similarities") or {}).get(str(prototype_class))
        return json_ready({
            "observation_id": observation_id,
            "predicted_class": decision.get("class_index"),
            "predicted_label_name": decision.get("label_name") or decision.get("label"),
            "confidence": confidence,
            "probability_margin": margin,
            "prototype_class": prototype_class,
            "prototype_similarity": prototype_similarity,
            "prototype_margin": prototype.get("similarity_margin"),
            "probabilities": probabilities,
            "evidence_packet": {
                "decision": evidence.get("decision"),
                "recipe_product_sha256": evidence.get("recipe_product_sha256"),
                "evidence": evidence.get("evidence"),
                "clustering_evidence": evidence.get("clustering_evidence"),
                "embedding": evidence.get("embedding"),
            },
            "oracle_result": evidence.get("oracle_result") or {},
        })

    def _insert_evidence_batch(
        self, cursor, *, project_id: str, inference_run_id: str,
        rows: Sequence[Mapping[str, Any]],
    ) -> None:
        """Insert a request's evidence using one mapping lookup and one insert."""
        cursor.execute(
            f"""WITH input AS (
                    SELECT * FROM jsonb_to_recordset(%s::jsonb) AS value(
                        observation_id uuid, predicted_class integer, predicted_label_name text,
                        confidence double precision, probability_margin double precision,
                        prototype_class integer, prototype_similarity double precision,
                        prototype_margin double precision, probabilities jsonb,
                        evidence_packet jsonb, oracle_result jsonb
                    )
                ), artifact AS (
                    SELECT model_artifact_id FROM {self.schema}.classification_inference_runs
                    WHERE id=%s AND project_id=%s
                )
                INSERT INTO {self.schema}.classification_evidence
                    (project_id, refined_detection_id, versioned_observation_id, inference_run_id,
                     predicted_label_id, predicted_class_index, predicted_label_name, confidence,
                     probability_margin, prototype_class_index, prototype_similarity, prototype_margin,
                     probabilities, evidence_packet, oracle_result)
                SELECT %s,NULL,input.observation_id,%s,mapping.project_label_id,
                       input.predicted_class,input.predicted_label_name,input.confidence,
                       input.probability_margin,input.prototype_class,input.prototype_similarity,
                       input.prototype_margin,input.probabilities,input.evidence_packet,input.oracle_result
                FROM input
                LEFT JOIN artifact ON true
                LEFT JOIN {self.schema}.model_class_mappings mapping
                  ON mapping.model_artifact_id=artifact.model_artifact_id
                 AND mapping.class_index=input.predicted_class
                ON CONFLICT (inference_run_id, versioned_observation_id)
                    WHERE versioned_observation_id IS NOT NULL DO NOTHING""",
            (json.dumps(list(rows)), inference_run_id, project_id, project_id, inference_run_id),
        )

    def _insert_evidence(
        self, cursor, *, project_id: str, inference_run_id: str,
        observation_id: str, evidence: Mapping[str, Any],
    ) -> None:
        decision = dict(evidence.get("decision") or {})
        probabilities = list(evidence.get("probabilities") or [])
        probability_values = sorted(
            [float(row.get("probability", row.get("score", 0.0))) for row in probabilities
             if isinstance(row, Mapping)], reverse=True,
        )
        # An abstention is deliberately not presented or filtered as a
        # confident primary decision, even when the model reports a top score.
        confidence = None if decision.get("abstained") else (probability_values[0] if probability_values else None)
        margin = (
            probability_values[0] - probability_values[1] if len(probability_values) > 1
            else confidence
        )
        prototype = dict((evidence.get("evidence") or {}).get("prototype") or {})
        predicted_class = decision.get("class_index")
        prototype_class = prototype.get("predicted_class")
        prototype_similarity = prototype.get("nearest_similarity")
        if prototype_similarity is None and prototype_class is not None:
            prototype_similarity = dict(prototype.get("similarities") or {}).get(str(prototype_class))
        cursor.execute(
            f"""SELECT mapping.project_label_id
                FROM {self.schema}.classification_inference_runs run
                JOIN {self.schema}.model_class_mappings mapping
                  ON mapping.model_artifact_id = run.model_artifact_id
                WHERE run.id = %s AND mapping.class_index = %s""",
            (inference_run_id, predicted_class),
        )
        label = cursor.fetchone()
        cursor.execute(
            f"""INSERT INTO {self.schema}.classification_evidence
                (project_id, refined_detection_id, versioned_observation_id, inference_run_id,
                 predicted_label_id, predicted_class_index, predicted_label_name, confidence, probability_margin,
                 prototype_class_index, prototype_similarity, prototype_margin,
                 probabilities, evidence_packet, oracle_result)
                VALUES (%s,NULL,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s::jsonb)
                ON CONFLICT (inference_run_id, versioned_observation_id)
                    WHERE versioned_observation_id IS NOT NULL DO NOTHING""",
            (
                project_id, observation_id, inference_run_id, None if label is None else label["project_label_id"],
                predicted_class, decision.get("label_name") or decision.get("label"), confidence, margin,
                prototype_class, prototype_similarity, prototype.get("similarity_margin"),
                json.dumps(json_ready(probabilities)),
                json.dumps(json_ready({
                    "decision": evidence.get("decision"),
                    "recipe_product_sha256": evidence.get("recipe_product_sha256"),
                    "evidence": evidence.get("evidence"),
                    "clustering_evidence": evidence.get("clustering_evidence"),
                    "embedding": evidence.get("embedding"),
                })),
                json.dumps(json_ready(evidence.get("oracle_result") or {})),
            ),
        )

    def _assert_claim(
        self, cursor, *, job_id: str, project_id: str,
        worker_id: str | None, lease_token: str | None,
    ) -> None:
        if (worker_id is None) != (lease_token is None):
            raise ValueError("worker_id and lease_token must be supplied together.")
        if worker_id is not None:
            # Legacy inline evidence is fenced by its SEGMENT recipe claim;
            # independent handoff evidence is fenced by its CLASSIFY child.
            # Resolve the durable job stage instead of borrowing producer
            # authority for the latter.
            cursor.execute(
                f"SELECT stage FROM {self.schema}.processing_jobs "
                "WHERE id=%s AND project_id=%s", (job_id, project_id),
            )
            job = cursor.fetchone()
            if job is None:
                raise KeyError(job_id)
            self.repository._assert_refinement_publication_claim(
                cursor, job_id=job_id, project_id=project_id,
                worker_id=worker_id, lease_token=str(UUID(str(lease_token))),
                stage=str(job["stage"]),
            )
