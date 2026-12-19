"""Immutable bindings for reusing complete recipe analysis."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from ..utils.serialization import json_ready
from .preset_ml_result_spool import checkpoint_evidence_sql
from .processing_recipe_products import RECIPE_JOB_STAGE, ProcessingRecipeProductRepository

REUSE_CONTRACT = "pelagia-recipe-analysis-reuse-v1"


class RecipeStageReuseRepository:
    def __init__(self, repository: Any) -> None:
        self.repository, self.schema = repository, repository.schema

    def index_completed_job_in_transaction(
        self, cursor: Any, job: Mapping[str, Any], *, stage_keys: Mapping[str, str],
        source_binding: Mapping[str, Any], storage_policy: Mapping[str, Any],
        generation_id: str, frame_count: int, observation_count: int, product_count: int,
    ) -> dict[str, Any]:
        """Index a generation only after its completion proof has succeeded."""
        if "roi_refinement" not in stage_keys:
            raise ValueError("Only a complete ROI analysis can be indexed for reuse.")
        cursor.execute(
            f"""INSERT INTO {self.schema}.recipe_analysis_reuse_index
                (project_id,producer_job_id,asset_id,generation_id,source_key,refinement_key,
                 stage_keys,source_binding,storage_policy,frame_count,observation_count,
                 product_count,completed_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s::jsonb,%s,%s,%s,
                        COALESCE(%s,NOW()))
                ON CONFLICT (project_id,producer_job_id) DO NOTHING RETURNING *""",
            (job["project_id"], job["id"], job["asset_id"], generation_id,
             stage_keys["source"], stage_keys["roi_refinement"],
             json.dumps(json_ready(dict(stage_keys)), sort_keys=True),
             json.dumps(json_ready(dict(source_binding)), sort_keys=True),
             json.dumps(json_ready(dict(storage_policy)), sort_keys=True), frame_count,
             observation_count, product_count, job.get("finished_at")),
        )
        row = cursor.fetchone()
        if row is None:
            cursor.execute(
                f"""SELECT * FROM {self.schema}.recipe_analysis_reuse_index
                    WHERE project_id=%s AND producer_job_id=%s""",
                (job["project_id"], job["id"]),
            )
            row = cursor.fetchone()
        if (
            row is None
            or str(row["asset_id"]) != str(job["asset_id"])
            or str(row["generation_id"]) != str(generation_id)
            or dict(row["stage_keys"]) != dict(stage_keys)
            or dict(row["source_binding"]) != dict(source_binding)
            or dict(row["storage_policy"]) != dict(storage_policy)
            or int(row["frame_count"]) != frame_count
            or int(row["observation_count"]) != observation_count
            or int(row["product_count"]) != product_count
        ):
            raise ValueError("Completed analysis conflicts with its reuse index.")
        return row

    def find_longest_prefix(
        self, *, project_id: str, asset_id: str, source_key: str,
        requested_keys: Mapping[str, str],
    ) -> dict[str, Any] | None:
        """Return the newest complete analysis sharing the longest requested prefix."""
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT reuse.*,
                           CASE
                             WHEN reuse.stage_keys->>'roi_refinement'=%s THEN 3
                             WHEN reuse.stage_keys->>'segmentation'=%s THEN 2
                             WHEN reuse.stage_keys->>'preprocessing'=%s THEN 1
                           END AS match_depth
                    FROM {self.schema}.recipe_analysis_reuse_index reuse
                    JOIN {self.schema}.processing_jobs job
                      ON job.id=reuse.producer_job_id AND job.project_id=reuse.project_id
                    JOIN {self.schema}.refinement_generations generation
                      ON generation.id=reuse.generation_id AND generation.project_id=reuse.project_id
                    WHERE reuse.project_id=%s AND reuse.asset_id=%s AND reuse.source_key=%s
                      AND job.status='succeeded' AND generation.completed_at IS NOT NULL
                      AND (reuse.stage_keys->>'roi_refinement'=%s
                        OR reuse.stage_keys->>'segmentation'=%s
                        OR reuse.stage_keys->>'preprocessing'=%s)
                    ORDER BY match_depth DESC, reuse.completed_at DESC,
                             reuse.producer_job_id DESC LIMIT 1""",
                (requested_keys.get("roi_refinement"), requested_keys.get("segmentation"),
                 requested_keys.get("preprocessing"), project_id, asset_id, source_key,
                 requested_keys.get("roi_refinement"), requested_keys.get("segmentation"),
                 requested_keys.get("preprocessing")),
            )
            row = cursor.fetchone()
        if row is None:
            return None
        through_stage = {3: "roi_refinement", 2: "segmentation", 1: "preprocessing"}[
            int(row["match_depth"])
        ]
        return {**row, "through_stage": through_stage}

    def reusable_evidence(
        self, *, project_id: str, producer_job_id: str, generation_id: str,
        ml_evidence_key: str,
    ) -> str | None:
        """Find a completed exact-ML run over this immutable ROI population."""
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT run.id
                    FROM {self.schema}.classification_inference_runs run
                    JOIN {self.schema}.processing_jobs evidence_job
                      ON evidence_job.id=run.job_id AND evidence_job.project_id=run.project_id
                    LEFT JOIN {self.schema}.recipe_analysis_reuse_consumers prior
                      ON prior.consumer_job_id=evidence_job.id AND prior.project_id=evidence_job.project_id
                    WHERE run.project_id=%s AND run.status='complete'
                      AND evidence_job.status='succeeded'
                      AND COALESCE(evidence_job.result->'stage_fingerprints'->>'ml_evidence',
                          evidence_job.payload->'registered_preset_recipe'->'preset'
                          ->'stage_fingerprints'->>'ml_evidence')=%s
                      AND (
                        evidence_job.id=%s OR
                        (prior.producer_job_id=%s AND prior.generation_id=%s)
                      )
                    ORDER BY run.completed_at DESC, run.id DESC LIMIT 20""",
                (project_id, ml_evidence_key, producer_job_id, producer_job_id, generation_id),
            )
            for row in cursor.fetchall():
                if self._evidence_covers(
                    cursor, project_id=project_id, producer_job_id=producer_job_id,
                    generation_id=generation_id, inference_run_id=str(row["id"]),
                ):
                    return str(row["id"])
        return None

    def bind_consumer(
        self, *, project_id: str, consumer_job_id: str, reuse: Mapping[str, Any],
        worker_id: str, lease_token: str,
    ) -> dict[str, Any]:
        if reuse.get("version") != REUSE_CONTRACT:
            raise ValueError("Unsupported recipe reuse contract.")
        with self.repository.connect() as connection:
            try:
                with connection.cursor() as cursor:
                    self.repository._assert_refinement_publication_claim(
                        cursor, job_id=consumer_job_id, project_id=project_id,
                        worker_id=worker_id, lease_token=lease_token,
                        stage=RECIPE_JOB_STAGE,
                    )
                    cursor.execute(
                        f"""SELECT * FROM {self.schema}.recipe_analysis_reuse_index
                            WHERE project_id=%s AND producer_job_id=%s FOR SHARE""",
                        (project_id, reuse["producer_job_id"]),
                    )
                    source = cursor.fetchone()
                    if source is None:
                        raise ValueError("Frozen reusable analysis is unavailable in this project.")
                    self._validate(source, reuse)
                    if reuse.get("evidence_run_id") is not None:
                        cursor.execute(
                            f"""SELECT run.id
                                FROM {self.schema}.classification_inference_runs run
                                JOIN {self.schema}.processing_jobs evidence_job
                                  ON evidence_job.id=run.job_id AND evidence_job.project_id=run.project_id
                                LEFT JOIN {self.schema}.recipe_analysis_reuse_consumers prior
                                  ON prior.consumer_job_id=evidence_job.id
                                 AND prior.project_id=evidence_job.project_id
                                WHERE run.id=%s AND run.project_id=%s AND run.status='complete'
                                  AND evidence_job.status='succeeded'
                                  AND COALESCE(evidence_job.result->'stage_fingerprints'->>'ml_evidence',
                                      evidence_job.payload->'registered_preset_recipe'->'preset'
                                      ->'stage_fingerprints'->>'ml_evidence')=%s
                                  AND (evidence_job.id=%s OR (
                                    prior.producer_job_id=%s AND prior.generation_id=%s
                                  ))""",
                            (reuse["evidence_run_id"], project_id,
                             reuse["stage_keys"].get("ml_evidence"), source["producer_job_id"],
                             source["producer_job_id"], source["generation_id"]),
                        )
                        evidence = cursor.fetchone()
                        if evidence is None or not self._evidence_covers(
                            cursor, project_id=project_id,
                            producer_job_id=str(source["producer_job_id"]),
                            generation_id=str(source["generation_id"]),
                            inference_run_id=str(evidence["id"]),
                        ):
                            raise ValueError("Frozen reusable ML evidence is incomplete or unrelated.")
                    cursor.execute(
                        f"""INSERT INTO {self.schema}.recipe_analysis_reuse_consumers
                            (project_id,consumer_job_id,producer_job_id,generation_id,evidence_run_id,
                             source_key,refinement_key,stage_keys,frame_count,observation_count,product_count)
                            VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s,%s)
                            ON CONFLICT (project_id,consumer_job_id) DO NOTHING RETURNING *""",
                        (project_id, consumer_job_id, source["producer_job_id"], source["generation_id"],
                         reuse.get("evidence_run_id"),
                         source["source_key"], source["refinement_key"],
                         json.dumps(reuse["stage_keys"], sort_keys=True), source["frame_count"],
                         source["observation_count"], source["product_count"]),
                    )
                    row = cursor.fetchone()
                    if row is None:
                        cursor.execute(
                            f"""SELECT * FROM {self.schema}.recipe_analysis_reuse_consumers
                                WHERE project_id=%s AND consumer_job_id=%s""",
                            (project_id, consumer_job_id),
                        )
                        row = cursor.fetchone()
                    self._validate(row, reuse)
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return row

    def binding(self, *, project_id: str, consumer_job_id: str) -> dict[str, Any] | None:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT * FROM {self.schema}.recipe_analysis_reuse_consumers
                    WHERE project_id=%s AND consumer_job_id=%s""",
                (project_id, consumer_job_id),
            )
            return cursor.fetchone()

    def checkpoints(self, *, project_id: str, consumer_job_id: str,
                    after_unit_key: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        binding = self.binding(project_id=project_id, consumer_job_id=consumer_job_id)
        if binding is None:
            raise ValueError("Recipe reuse consumer has no durable binding.")
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT checkpoint.*, marker.generation_id, marker.eligible,
                           marker.observation_count
                    FROM {self.schema}.processing_recipe_checkpoints checkpoint
                    JOIN {self.schema}.recipe_observation_projection_checkpoints marker
                      ON marker.checkpoint_id=checkpoint.id AND marker.project_id=checkpoint.project_id
                    WHERE checkpoint.project_id=%s AND checkpoint.job_id=%s
                      AND (%s::text IS NULL OR checkpoint.unit_key > %s)
                    ORDER BY checkpoint.unit_key LIMIT %s""",
                (project_id, binding["producer_job_id"], after_unit_key, after_unit_key,
                 max(1, min(int(limit), 1000))),
            )
            rows = list(cursor.fetchall())
            if rows:
                cursor.execute(
                    f"""SELECT {ProcessingRecipeProductRepository._product_columns()}
                        FROM {self.schema}.processing_recipe_products product
                        LEFT JOIN {self.schema}.processing_recipe_product_pairs pair
                          ON pair.id = product.pair_id
                         AND pair.project_id = product.project_id
                         AND pair.checkpoint_id = product.checkpoint_id
                        WHERE product.project_id=%s AND product.checkpoint_id=ANY(%s::uuid[])
                        ORDER BY product.checkpoint_id, product.product_key""",
                    (project_id, [row["id"] for row in rows]),
                )
                by_checkpoint: dict[str, list[dict[str, Any]]] = {}
                for product in cursor.fetchall():
                    by_checkpoint.setdefault(str(product["checkpoint_id"]), []).append(product)
                rows = [
                    {**row, "products": by_checkpoint.get(str(row["id"]), [])}
                    for row in rows
                ]
        if any(row["eligible"] is not True or row["generation_id"] != binding["generation_id"] for row in rows):
            raise ValueError("Reusable checkpoints differ from their frozen generation.")
        return rows

    def assert_complete_in_transaction(self, cursor: Any, job: Mapping[str, Any]) -> dict[str, Any] | None:
        cursor.execute(
            f"""SELECT reuse.*, producer.status AS producer_status,
                       generation.completed_at AS generation_completed_at,
                       count(DISTINCT checkpoint.id)::integer AS actual_frames,
                       coalesce(sum(marker.observation_count),0)::bigint AS actual_observations,
                       coalesce(sum(checkpoint.product_count),0)::bigint AS actual_products,
                       bool_and(marker.eligible AND marker.generation_id=reuse.generation_id) AS exact_generation
                FROM {self.schema}.recipe_analysis_reuse_consumers reuse
                JOIN {self.schema}.processing_jobs producer
                  ON producer.id=reuse.producer_job_id AND producer.project_id=reuse.project_id
                JOIN {self.schema}.refinement_generations generation
                  ON generation.id=reuse.generation_id AND generation.project_id=reuse.project_id
                JOIN {self.schema}.processing_recipe_checkpoints checkpoint
                  ON checkpoint.job_id=reuse.producer_job_id AND checkpoint.project_id=reuse.project_id
                JOIN {self.schema}.recipe_observation_projection_checkpoints marker
                  ON marker.checkpoint_id=checkpoint.id AND marker.project_id=checkpoint.project_id
                WHERE reuse.project_id=%s AND reuse.consumer_job_id=%s
                GROUP BY reuse.project_id,reuse.consumer_job_id,reuse.producer_job_id,reuse.generation_id,
                         reuse.evidence_run_id,reuse.source_key,reuse.refinement_key,reuse.stage_keys,reuse.frame_count,
                         reuse.observation_count,reuse.product_count,reuse.bound_at,
                         producer.status,generation.completed_at""",
            (job["project_id"], job["id"]),
        )
        row = cursor.fetchone()
        if row is None:
            return None
        if (row["producer_status"] != "succeeded" or row["generation_completed_at"] is None
                or row["exact_generation"] is not True or row["actual_frames"] != row["frame_count"]
                or row["actual_observations"] != row["observation_count"]
                or row["actual_products"] != row["product_count"]):
            raise ValueError("Reusable analysis population is incomplete or changed.")
        return row

    def _evidence_covers(
        self, cursor: Any, *, project_id: str, producer_job_id: str,
        generation_id: str, inference_run_id: str,
    ) -> bool:
        """Verify exact inference coverage without trusting a run status flag."""
        coverage = checkpoint_evidence_sql(
            self.schema, project="checkpoint.project_id", checkpoint="checkpoint.id", run="inference.id",
        )
        cursor.execute(
            f"""SELECT count(*)::bigint AS frame_count,
                       bool_and(marker.eligible AND marker.generation_id=%s AND CASE
                         WHEN marker.observation_count>0 THEN results.evidence_count=marker.observation_count
                         ELSE EXISTS (
                           SELECT 1 FROM {self.schema}.preset_ml_handoff_units unit
                           WHERE unit.project_id=checkpoint.project_id AND unit.checkpoint_id=checkpoint.id
                             AND unit.inference_run_id=inference.id AND unit.status='complete'
                             AND unit.observation_count=0
                         ) OR EXISTS (
                           SELECT 1 FROM {self.schema}.classification_inference_batches batch
                           WHERE batch.project_id=checkpoint.project_id AND batch.recipe_checkpoint_id=checkpoint.id
                             AND batch.inference_run_id=inference.id AND batch.status='complete'
                             AND NOT EXISTS (SELECT 1 FROM {self.schema}.classification_inference_batch_items item
                                             WHERE item.batch_id=batch.id)
                         )
                       END) AS complete
                FROM {self.schema}.processing_recipe_checkpoints checkpoint
                CROSS JOIN (SELECT %s::uuid AS id) inference
                JOIN {self.schema}.recipe_observation_projection_checkpoints marker
                  ON marker.checkpoint_id=checkpoint.id AND marker.project_id=checkpoint.project_id
                CROSS JOIN LATERAL ({coverage}) results
                WHERE checkpoint.project_id=%s AND checkpoint.job_id=%s""",
            (generation_id, inference_run_id, project_id, producer_job_id),
        )
        row = cursor.fetchone()
        return bool(row and int(row["frame_count"]) > 0 and row["complete"] is True)

    @staticmethod
    def payload(
        indexed: Mapping[str, Any], *, through_stage: str,
        requested_keys: Mapping[str, str], evidence_run_id: str | None = None,
    ) -> dict[str, Any]:
        return json_ready({
            "version": REUSE_CONTRACT,
            "mode": "ml_only" if through_stage == "roi_refinement" else "prefix",
            "through_stage": through_stage, "producer_job_id": indexed["producer_job_id"],
            "generation_id": indexed["generation_id"], "source_key": indexed["source_key"],
            "refinement_key": indexed["refinement_key"], "stage_keys": dict(requested_keys),
            "frame_count": indexed["frame_count"], "observation_count": indexed["observation_count"],
            "product_count": indexed["product_count"], "evidence_run_id": evidence_run_id,
        })

    @staticmethod
    def _validate(row: Mapping[str, Any], frozen: Mapping[str, Any]) -> None:
        for key in ("producer_job_id", "generation_id", "source_key", "refinement_key",
                    "frame_count", "observation_count", "product_count"):
            if str(row[key]) != str(frozen[key]):
                raise ValueError("Frozen reuse binding differs from indexed analysis.")
        indexed = dict(row["stage_keys"])
        requested = dict(frozen["stage_keys"])
        through_stage = str(frozen.get("through_stage") or "roi_refinement")
        required = {
            "preprocessing": ("preprocessing",),
            "segmentation": ("preprocessing", "segmentation"),
            "roi_refinement": ("preprocessing", "segmentation", "roi_refinement"),
        }.get(through_stage)
        if required is None or any(indexed.get(key) != requested.get(key) for key in required):
            raise ValueError("Frozen reusable stage keys differ from the indexed analysis.")
        if "evidence_run_id" in row and str(row.get("evidence_run_id") or "") != str(
            frozen.get("evidence_run_id") or ""
        ):
            raise ValueError("Frozen reusable evidence differs from the durable consumer binding.")
