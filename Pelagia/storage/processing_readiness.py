"""Bounded project processing cohorts for the Process workspace."""
from __future__ import annotations

import json
from typing import Any


class ProcessingReadinessRepository:
    def __init__(self, repository: Any) -> None:
        self.repository = repository
        self.schema = repository.schema

    def assets(self, *, project_id: str, asset_ids: list[str]) -> list[dict[str, Any]]:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(f"""SELECT asset.*, preferred.generation_id AS preferred_generation_id,
                    generation.job_id AS preferred_job_id
                FROM {self.schema}.raw_assets asset
                LEFT JOIN LATERAL (
                    SELECT generation_id FROM {self.schema}.preferred_refinement_revisions
                    WHERE project_id=asset.project_id AND asset_id=asset.id ORDER BY revision DESC LIMIT 1
                ) preferred ON TRUE
                LEFT JOIN {self.schema}.refinement_generations generation
                  ON generation.id=preferred.generation_id AND generation.project_id=asset.project_id
                WHERE asset.project_id=%s AND asset.id=ANY(%s::uuid[])
                  AND NOT (asset.metadata ? 'asset_archive')""", (project_id, asset_ids))
            return cursor.fetchall()

    def summary_asset_page(
        self, *, project_id: str, limit: int, after_id: str | None = None,
    ) -> tuple[list[dict[str, Any]], bool]:
        """Return a stable, bounded population page for readiness rollups.

        Collection membership deliberately comes from ``raw_assets`` rather
        than frame status rows: readiness is an asset-level view and assets
        without decoded frames must still appear as incomplete work.
        """
        bounded_limit = min(max(1, int(limit)), 250)
        clauses = ["asset.project_id=%s", "NOT (asset.metadata ? 'asset_archive')"]
        params: list[Any] = [project_id]
        if after_id is not None:
            clauses.append("asset.id > %s::uuid")
            params.append(after_id)
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT asset.id, asset.collections
                    FROM {self.schema}.raw_assets asset
                    WHERE {' AND '.join(clauses)}
                    ORDER BY asset.id ASC
                    LIMIT %s""",
                (*params, bounded_limit + 1),
            )
            rows = cursor.fetchall()
        return rows[:bounded_limit], len(rows) > bounded_limit

    def cohorts(self, *, project_id: str, requests: list[dict[str, Any]]) -> list[dict[str, Any]]:
        # One query for the visible page. Compare computation identities rather
        # than names/revision numbers when a target recipe is selected.
        keys = """(CASE WHEN job.status='succeeded' AND job.result ? 'stage_fingerprints'
            THEN NULLIF(job.result->'stage_fingerprints', 'null'::jsonb)
            ELSE job.payload #> '{registered_preset_recipe,preset,stage_fingerprints}' END)"""
        depth = f"""CASE WHEN requested.keys IS NULL AND job.id=requested.preferred_job_id THEN 4
            WHEN {keys}->>'roi_refinement'=requested.keys->>'roi_refinement' THEN 3
            WHEN {keys}->>'segmentation'=requested.keys->>'segmentation' THEN 2
            WHEN {keys}->>'preprocessing'=requested.keys->>'preprocessing' THEN 1 ELSE 0 END"""
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(f"""WITH requested AS (
                    SELECT * FROM jsonb_to_recordset(%s::jsonb)
                      AS item(asset_id uuid, preferred_job_id uuid, preferred_generation_id uuid, keys jsonb))
                SELECT requested.asset_id, chosen.*,
                    generation.id AS generation_id, generation.completed_at AS generation_completed_at
                FROM requested LEFT JOIN LATERAL (
                    SELECT job.id AS job_id, job.status::text AS job_status,
                        job.payload->'registered_preset_recipe' AS recipe, job.progress, job.result,
                        {keys} AS stage_fingerprints, {depth} AS match_depth
                    FROM {self.schema}.processing_jobs job
                    WHERE job.project_id=%s AND job.asset_id=requested.asset_id
                      AND (job.payload ? 'registered_preset_recipe' OR job.id=requested.preferred_job_id)
                      AND (requested.keys IS NOT NULL OR requested.preferred_generation_id IS NULL
                           OR job.id=requested.preferred_job_id)
                      AND (requested.keys IS NULL OR {keys}->>'source'=requested.keys->>'source')
                    ORDER BY {depth} DESC, (requested.keys IS NOT NULL AND job.status='succeeded') DESC,
                        job.created_at DESC, job.id DESC LIMIT 1
                ) chosen ON TRUE LEFT JOIN LATERAL (
                    SELECT id, completed_at FROM {self.schema}.refinement_generations
                    WHERE project_id=%s AND asset_id=requested.asset_id
                      AND CASE WHEN requested.keys IS NULL AND requested.preferred_generation_id IS NOT NULL
                          THEN id=requested.preferred_generation_id
                          ELSE job_id=chosen.job_id OR id::text=chosen.recipe #>> '{{reuse,generation_id}}' END
                    ORDER BY completed_at DESC NULLS LAST, id LIMIT 1
                ) generation ON TRUE""", (json.dumps(requests), project_id, project_id))
            return cursor.fetchall()

    def activity(self, *, project_id: str, requests: list[dict[str, Any]]) -> list[dict[str, Any]]:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(f"""WITH requested AS (
                    SELECT * FROM jsonb_to_recordset(%s::jsonb) AS item(asset_id uuid, keys jsonb))
                SELECT DISTINCT ON (job.asset_id) job.asset_id, job.id AS job_id, job.status::text AS status,
                    job.payload #> '{{registered_preset_recipe,preset,stage_fingerprints}}' AS keys
                FROM requested JOIN {self.schema}.processing_jobs job ON job.asset_id=requested.asset_id
                WHERE job.project_id=%s AND job.payload ? 'registered_preset_recipe'
                  AND job.status IN ('queued','leased','working','paused')
                  AND (requested.keys IS NULL OR job.payload #>> '{{registered_preset_recipe,preset,stage_fingerprints,roi_refinement}}'=requested.keys->>'roi_refinement')
                ORDER BY job.asset_id, job.created_at DESC, job.id DESC""", (json.dumps(requests), project_id))
            return cursor.fetchall()

    def generations(self, *, project_id: str, asset_ids: list[str]) -> list[dict[str, Any]]:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(f"""SELECT scope.asset_id, candidate.* FROM unnest(%s::uuid[]) scope(asset_id)
                CROSS JOIN LATERAL (
                    SELECT generation.id, generation.job_id, generation.completed_at, job.status::text AS job_status,
                        job.payload #>> '{{registered_preset_recipe,preset,name}}' AS preset_name,
                        job.payload #>> '{{registered_preset_recipe,preset,preset_revision_id}}' AS preset_revision_id
                    FROM {self.schema}.refinement_generations generation
                    LEFT JOIN {self.schema}.processing_jobs job
                      ON job.id=generation.job_id AND job.project_id=generation.project_id
                    WHERE generation.project_id=%s AND generation.asset_id=scope.asset_id AND generation.completed_at IS NOT NULL
                    ORDER BY (generation.id=(SELECT generation_id FROM {self.schema}.preferred_refinement_revisions
                        WHERE project_id=generation.project_id AND asset_id=scope.asset_id ORDER BY revision DESC LIMIT 1)) DESC,
                        generation.completed_at DESC, generation.id DESC LIMIT 20
                ) candidate""", (asset_ids, project_id))
            return cursor.fetchall()

    def ml_coverage(self, *, project_id: str, requests: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Count completed evidence for one common model over each visible ROI cohort.

        Preset optionality is independent of completion. Runs of the same
        immutable artifact contribute together; duplicate evidence counts once.
        """
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(f"""WITH requested AS (
                    SELECT * FROM jsonb_to_recordset(%s::jsonb)
                    AS item(asset_id uuid, generation_id uuid, model_ref text, fingerprint text)
                ), population AS MATERIALIZED (
                    SELECT requested.asset_id, rois.id, requested.model_ref, requested.fingerprint
                    FROM requested JOIN {self.schema}.versioned_refined_rois rois
                      ON rois.generation_id=requested.generation_id
                     AND rois.asset_id=requested.asset_id AND rois.project_id=%s
                ), totals AS (
                    SELECT asset_id, count(*)::bigint AS observation_count FROM population GROUP BY asset_id
                ), coverage AS (
                    SELECT population.asset_id, artifact.id AS model_source_id,
                           artifact.artifact_id AS model_ref,
                           count(DISTINCT population.id)::bigint AS completed_observation_count
                    FROM population JOIN {self.schema}.classification_evidence evidence
                      ON evidence.versioned_observation_id=population.id AND evidence.project_id=%s
                    JOIN {self.schema}.classification_inference_runs run
                      ON run.id=evidence.inference_run_id AND run.project_id=evidence.project_id
                     AND run.status='complete'
                     AND run.completed_at IS NOT NULL
                    JOIN {self.schema}.model_artifacts artifact
                      ON artifact.id=run.model_artifact_id AND artifact.project_id=run.project_id
                     AND artifact.task=run.evidence_kind
                     AND artifact.artifact_fingerprint IS NOT NULL
                     AND (run.oracle_artifact_fingerprint_sha256 IS NULL
                          OR run.oracle_artifact_fingerprint_sha256=artifact.artifact_fingerprint)
                    WHERE (population.model_ref IS NULL OR artifact.artifact_id=population.model_ref)
                      AND (population.fingerprint IS NULL OR artifact.artifact_fingerprint=population.fingerprint)
                      AND (evidence.ml_claim_id IS NOT NULL OR EXISTS (
                          SELECT 1 FROM {self.schema}.classification_inference_batch_items item
                          WHERE item.project_id=evidence.project_id
                            AND item.inference_run_id=evidence.inference_run_id
                            AND item.versioned_observation_id=evidence.versioned_observation_id
                            AND item.status='succeeded' AND item.completed_at IS NOT NULL))
                    GROUP BY population.asset_id, artifact.id
                ) SELECT requested.asset_id, coalesce(totals.observation_count,0) AS observation_count,
                         coalesce(best.completed_observation_count,0) AS completed_observation_count,
                         best.model_source_id, best.model_ref
                  FROM requested LEFT JOIN totals USING(asset_id)
                  LEFT JOIN LATERAL (
                      SELECT * FROM coverage WHERE coverage.asset_id=requested.asset_id
                      ORDER BY completed_observation_count DESC, model_source_id LIMIT 1
                  ) best ON true""", (json.dumps(requests), project_id, project_id))
            return cursor.fetchall()
