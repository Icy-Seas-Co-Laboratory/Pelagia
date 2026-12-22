"""Transactional project asset sealing, analysis publication, and thaw fencing."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator, Mapping, Sequence
from typing import Any
from uuid import UUID, uuid4

from .postgres import PostgresRepository, json_ready


SCIENTIFIC_JOB_STAGES = (
    "ingest_run", "io_import", "io_upload", "registry_load", "registry_generate",
    "telemetry_import", "extract_frames", "background_frames", "preprocess_frames",
    "segment", "roi_refinement", "versioned_roi_refinement", "roi_continuity",
    "classify", "publish", "train_model",
)
FINALIZABLE_ASSET_KINDS = ("video", "image", "image_sequence")


class ProjectFinalizationConflict(ValueError):
    """A lifecycle revision or idempotency boundary no longer matches."""


class ProjectFinalizationNotReady(ValueError):
    """Project assets cannot yet be sealed."""


def _uuid(value: UUID | str, *, name: str) -> UUID:
    try:
        return UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a UUID.") from exc


def _canonical(value: Mapping[str, Any]) -> tuple[dict[str, Any], str]:
    normalized = json_ready(dict(value))
    serialized = json.dumps(normalized, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return normalized, hashlib.sha256(
        b"pelagia-project-finalization:v1\0" + serialized.encode("utf-8")
    ).hexdigest()


def _worker_application_name(finalization_id: UUID, lifecycle_revision: int) -> str:
    return f"pelagia:finalize:{finalization_id}:r{lifecycle_revision}"


class ProjectFinalizationRepository:
    """Own the durable lifecycle boundary; callers never infer it from jobs."""

    def __init__(self, repository: PostgresRepository) -> None:
        self.repository = repository
        self.schema = repository.schema

    def _ensure_lifecycle(self, cursor, project_id: UUID) -> dict[str, Any]:
        cursor.execute(
            f"""INSERT INTO {self.schema}.project_asset_lifecycle (project_id)
            VALUES (%s) ON CONFLICT (project_id) DO NOTHING""",
            (project_id,),
        )
        cursor.execute(
            f"SELECT * FROM {self.schema}.project_asset_lifecycle WHERE project_id = %s FOR UPDATE",
            (project_id,),
        )
        row = cursor.fetchone()
        if row is None:
            raise KeyError("Project was not found.")
        return row

    def _ml_evidence_readiness(self, cursor, project_id: UUID) -> dict[str, Any]:
        """Assess the whole Production ROI population against one model identity.

        Historical evidence is retained. It does not disqualify a project when
        one immutable model artifact has completed evidence for every ROI.
        """
        cursor.execute(
            f"""WITH population AS MATERIALIZED (
                SELECT rois.id, rois.asset_id, rois.project_id, rois.metadata->>'recipe_checkpoint_id' AS checkpoint_id
                FROM {self.schema}.versioned_refined_rois rois
                LEFT JOIN {self.schema}.raw_assets asset
                  ON asset.id = rois.asset_id AND asset.project_id = rois.project_id
                LEFT JOIN LATERAL (
                    SELECT revision.generation_id
                    FROM {self.schema}.preferred_refinement_revisions revision
                    WHERE revision.project_id = rois.project_id
                      AND revision.asset_id = rois.asset_id
                    ORDER BY revision.revision DESC LIMIT 1
                ) preferred ON true
                WHERE rois.project_id = %s
                  AND ((rois.import_generation_id IS NULL
                        AND preferred.generation_id = rois.generation_id
                        AND asset.kind::text = ANY(%s::text[])
                        AND NOT (asset.metadata ? 'asset_archive'))
                       OR (rois.import_generation_id IS NOT NULL AND EXISTS (
                           SELECT 1 FROM {self.schema}.roi_interchange_generations imported
                           WHERE imported.id = rois.import_generation_id
                             AND imported.project_id = rois.project_id
                             AND imported.completed_at IS NOT NULL)))
            ), population_counts AS (
                SELECT count(*)::bigint AS observation_count,
                       count(DISTINCT asset_id)::bigint AS observation_asset_count
                FROM population
            ), evidence_counts AS (
                SELECT count(evidence.id)::bigint AS evidence_count,
                       count(DISTINCT evidence.inference_run_id)::bigint AS evidence_run_count
                FROM population
                JOIN {self.schema}.classification_evidence evidence
                  ON evidence.project_id = %s
                 AND evidence.versioned_observation_id = population.id
            ), completed_work AS (
                SELECT EXISTS (
                    SELECT 1 FROM population
                    JOIN {self.schema}.classification_inference_batch_items item
                      ON item.project_id = %s AND item.versioned_observation_id = population.id
                     AND item.status = 'succeeded' AND item.completed_at IS NOT NULL
                    JOIN {self.schema}.classification_inference_runs run
                      ON run.id = item.inference_run_id AND run.project_id = item.project_id
                     AND run.status = 'complete' AND run.completed_at IS NOT NULL
                ) OR EXISTS (
                    SELECT 1 FROM population
                    JOIN {self.schema}.preset_ml_handoff_units unit
                      ON unit.project_id = population.project_id AND unit.checkpoint_id::text = population.checkpoint_id
                     AND unit.claim_group_id IS NOT NULL AND unit.status = 'complete' AND unit.observation_count > 0
                    JOIN {self.schema}.classification_inference_runs run
                      ON run.id = unit.inference_run_id AND run.project_id = unit.project_id
                     AND run.status = 'complete' AND run.completed_at IS NOT NULL
                ) AS exists
            ), artifact_coverage AS (
                SELECT run.model_artifact_id,
                       count(DISTINCT population.id)::bigint AS covered_observation_count
                FROM population
                JOIN {self.schema}.classification_evidence evidence
                  ON evidence.project_id = %s
                 AND evidence.versioned_observation_id = population.id
                JOIN {self.schema}.classification_inference_runs run
                  ON run.id = evidence.inference_run_id
                 AND run.project_id = %s
                 AND run.status = 'complete'
                 AND run.completed_at IS NOT NULL
                JOIN {self.schema}.model_artifacts artifact
                  ON artifact.id = run.model_artifact_id
                 AND artifact.project_id = run.project_id
                 AND artifact.task = run.evidence_kind
                 AND artifact.artifact_fingerprint IS NOT NULL
                 AND (run.oracle_artifact_fingerprint_sha256 IS NULL
                      OR run.oracle_artifact_fingerprint_sha256 = artifact.artifact_fingerprint)
                WHERE evidence.ml_claim_id IS NOT NULL OR EXISTS (
                    SELECT 1
                    FROM {self.schema}.classification_inference_batch_items item
                    WHERE item.project_id = run.project_id
                      AND item.inference_run_id = run.id
                      AND item.versioned_observation_id = population.id
                      AND item.status = 'succeeded'
                      AND item.completed_at IS NOT NULL
                )
                GROUP BY run.model_artifact_id
            ), best_artifact AS (
                SELECT model_artifact_id, covered_observation_count
                FROM artifact_coverage
                ORDER BY covered_observation_count DESC, model_artifact_id
                LIMIT 1
            )
            SELECT population_counts.*, evidence_counts.*,
                   completed_work.exists AS has_completed_work,
                   (SELECT count(*)::bigint FROM artifact_coverage)
                       AS eligible_model_source_count,
                   best_artifact.model_artifact_id,
                   coalesce(best_artifact.covered_observation_count, 0)::bigint
                       AS covered_observation_count
            FROM population_counts CROSS JOIN evidence_counts
            CROSS JOIN completed_work
            LEFT JOIN best_artifact ON true""",
            (
                project_id, list(FINALIZABLE_ASSET_KINDS), project_id,
                project_id, project_id, project_id,
            ),
        )
        row = cursor.fetchone()
        observation_count = int(row["observation_count"])
        evidence_count = int(row["evidence_count"])
        covered = int(row["covered_observation_count"])
        missing = max(0, observation_count - covered)
        if evidence_count == 0 and not row["has_completed_work"]:
            status = "none"
            ready = True
            reason = "No ML evidence is recorded."
        elif observation_count > 0 and covered == observation_count:
            status = "complete"
            ready = True
            reason = (
                f"Completed evidence from one model covers all {observation_count} ROIs."
            )
        else:
            status = "incomplete"
            ready = False
            reason = (
                f"ML evidence is incomplete: {covered}/{observation_count} ROIs "
                f"covered by one model; {missing} missing."
            )
        return {
            "observation_count": observation_count,
            "observation_asset_count": int(row["observation_asset_count"]),
            "evidence_count": evidence_count,
            "evidence_run_count": int(row["evidence_run_count"]),
            "ml_evidence_status": status,
            "ml_evidence_ready": ready,
            "ml_evidence_model_source_id": row["model_artifact_id"],
            "ml_evidence_covered_observation_count": covered,
            "ml_evidence_missing_observation_count": missing,
            "ml_evidence_eligible_model_source_count": int(
                row["eligible_model_source_count"]
            ),
            "ml_evidence_reason": reason,
        }

    def preview(self, *, project_id: UUID | str) -> dict[str, Any]:
        project = _uuid(project_id, name="project_id")
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT lifecycle.*, finalization.status AS finalization_status,
                           finalization.observation_count, finalization.asset_count,
                           finalization.evidence_count, finalization.job_id
                FROM {self.schema}.project_asset_lifecycle lifecycle
                LEFT JOIN {self.schema}.project_finalizations finalization
                  ON finalization.id = lifecycle.active_finalization_id
                 AND finalization.project_id = lifecycle.project_id
                WHERE lifecycle.project_id = %s""",
                (project,),
            )
            lifecycle = cursor.fetchone()
            if lifecycle is None:
                cursor.execute(
                    f"SELECT id FROM {self.schema}.projects WHERE id = %s", (project,),
                )
                if cursor.fetchone() is None:
                    raise KeyError("Project was not found.")
                lifecycle = {"project_id": project, "revision": 0, "state": "open",
                             "active_finalization_id": None, "updated_at": None}
            cursor.execute(
                f"""WITH eligible AS (
                    SELECT asset.id, asset.filename, asset.kind::text AS kind,
                           preferred.generation_id
                    FROM {self.schema}.raw_assets asset
                    LEFT JOIN LATERAL (
                        SELECT revision.generation_id
                        FROM {self.schema}.preferred_refinement_revisions revision
                        JOIN {self.schema}.refinement_generations generation
                          ON generation.id = revision.generation_id
                         AND generation.project_id = revision.project_id
                         AND generation.completed_at IS NOT NULL
                        WHERE revision.project_id = asset.project_id
                          AND revision.asset_id = asset.id
                        ORDER BY revision.revision DESC LIMIT 1
                    ) preferred ON true
                    WHERE asset.project_id = %s
                      AND asset.kind::text = ANY(%s::text[])
                      AND NOT (asset.metadata ? 'asset_archive')
                )
                SELECT count(*)::bigint AS eligible_asset_count,
                       count(generation_id)::bigint AS ready_asset_count,
                       coalesce(jsonb_agg(jsonb_build_object(
                           'asset_id', id, 'filename', filename, 'kind', kind
                       ) ORDER BY filename) FILTER (WHERE generation_id IS NULL), '[]'::jsonb)
                           AS missing_preferred_assets
                FROM eligible""",
                (project, list(FINALIZABLE_ASSET_KINDS)),
            )
            assets = cursor.fetchone()
            cursor.execute(
                f"""SELECT count(*)::bigint AS active_job_count,
                           coalesce(jsonb_agg(jsonb_build_object(
                               'id', id, 'stage', stage, 'status', status,
                               'summary', summary
                           ) ORDER BY created_at), '[]'::jsonb) AS active_jobs
                FROM {self.schema}.processing_jobs
                WHERE project_id = %s
                  AND status IN ('queued', 'leased', 'working', 'paused')
                  AND stage::text = ANY(%s::text[])""",
                (project, list(SCIENTIFIC_JOB_STAGES)),
            )
            jobs = cursor.fetchone()
            population = self._ml_evidence_readiness(cursor, project)
        ready = (
            lifecycle["state"] == "open"
            and int(assets["ready_asset_count"]) == int(assets["eligible_asset_count"])
            and int(population["observation_count"]) > 0
            and int(jobs["active_job_count"]) == 0
            and bool(population["ml_evidence_ready"])
        )
        return {
            "lifecycle": lifecycle,
            **assets,
            **jobs,
            **population,
            "ready_to_finalize": ready,
            "unsupported_asset_kinds": ["interchange", "telemetry"],
            "scope": "Production-preferred local generations plus completed direct-ROI imports",
        }

    def seal(
        self, *, project_id: UUID | str, request_id: UUID | str,
        expected_revision: int, requested_by_user_id: str | None,
        requested_by_username: str, recipes: Mapping[str, Any],
    ) -> tuple[dict[str, Any], str]:
        project = _uuid(project_id, name="project_id")
        request = _uuid(request_id, name="request_id")
        normalized_recipes, request_digest = _canonical(recipes)
        with self.repository.connect() as connection:
            with connection.cursor() as cursor:
                lifecycle = self._ensure_lifecycle(cursor, project)
                cursor.execute(
                    f"SELECT * FROM {self.schema}.project_finalizations "
                    "WHERE project_id = %s AND request_id = %s FOR UPDATE",
                    (project, request),
                )
                existing = cursor.fetchone()
                if existing is not None:
                    if (existing.get("manifest") or {}).get("request_digest") != request_digest:
                        raise ProjectFinalizationConflict(
                            "request_id was already used with different finalization recipes."
                        )
                    connection.commit()
                    return existing, "existing"
                if lifecycle["state"] != "open" or lifecycle["active_finalization_id"] is not None:
                    raise ProjectFinalizationConflict("Project assets are already finalized or changing lifecycle.")
                if int(lifecycle["revision"]) != int(expected_revision):
                    raise ProjectFinalizationConflict("Project asset lifecycle changed; refresh the finalization preview.")
                cursor.execute(
                    f"""SELECT id, stage::text AS stage, status::text AS status
                    FROM {self.schema}.processing_jobs
                    WHERE project_id = %s
                      AND status IN ('queued', 'leased', 'working', 'paused')
                      AND stage::text = ANY(%s::text[]) FOR UPDATE""",
                    (project, list(SCIENTIFIC_JOB_STAGES)),
                )
                active_jobs = cursor.fetchall()
                if active_jobs:
                    raise ProjectFinalizationNotReady(
                        f"{len(active_jobs)} scientific processing job(s) must finish or be cancelled first."
                    )
                cursor.execute(
                    f"""WITH eligible AS (
                        SELECT asset.id
                        FROM {self.schema}.raw_assets asset
                        WHERE asset.project_id = %s
                          AND asset.kind::text = ANY(%s::text[])
                          AND NOT (asset.metadata ? 'asset_archive')
                    ), ready AS (
                        SELECT eligible.id, preferred.generation_id
                        FROM eligible
                        LEFT JOIN LATERAL (
                            SELECT revision.generation_id
                            FROM {self.schema}.preferred_refinement_revisions revision
                            JOIN {self.schema}.refinement_generations generation
                              ON generation.id = revision.generation_id
                             AND generation.project_id = revision.project_id
                             AND generation.completed_at IS NOT NULL
                            WHERE revision.project_id = %s AND revision.asset_id = eligible.id
                            ORDER BY revision.revision DESC LIMIT 1
                        ) preferred ON true
                    ) SELECT count(*)::bigint AS total,
                             count(generation_id)::bigint AS ready FROM ready""",
                    (project, list(FINALIZABLE_ASSET_KINDS), project),
                )
                readiness = cursor.fetchone()
                if int(readiness["ready"]) != int(readiness["total"]):
                    raise ProjectFinalizationNotReady(
                        "Every active image/video asset requires a completed Production-preferred generation."
                    )
                ml_readiness = self._ml_evidence_readiness(cursor, project)
                if int(ml_readiness["observation_count"]) == 0:
                    raise ProjectFinalizationNotReady(
                        "No completed Production ROI population is available."
                    )
                if not ml_readiness["ml_evidence_ready"]:
                    raise ProjectFinalizationNotReady(ml_readiness["ml_evidence_reason"])
                revision = int(lifecycle["revision"]) + 1
                manifest = {
                    "schema": "pelagia.project-finalization.v1",
                    "request_digest": request_digest,
                    "recipes": normalized_recipes,
                    "scope": {
                        "population": "production",
                        "asset_kinds": list(FINALIZABLE_ASSET_KINDS),
                        "exclude_archived_assets": True,
                    },
                    "ml_evidence_policy": {
                        key: (str(value) if isinstance(value, UUID) else value)
                        for key, value in ml_readiness.items()
                        if key.startswith("ml_evidence_")
                    },
                }
                cursor.execute(
                    f"""INSERT INTO {self.schema}.project_finalizations
                    (project_id, request_id, lifecycle_revision, status, manifest,
                     requested_by_user_id, requested_by_username)
                    VALUES (%s, %s, %s, 'sealing', %s::jsonb, %s, %s) RETURNING *""",
                    (project, request, revision, json.dumps(manifest),
                     requested_by_user_id, requested_by_username),
                )
                finalization = cursor.fetchone()
                cursor.execute(
                    f"""UPDATE {self.schema}.project_asset_lifecycle
                    SET revision = %s, state = 'sealing', active_finalization_id = %s,
                        updated_at = NOW()
                    WHERE project_id = %s RETURNING *""",
                    (revision, finalization["id"], project),
                )
                payload = {
                    "finalization_id": str(finalization["id"]),
                    "lifecycle_revision": revision,
                    "operation": "project_finalization_seal_and_postprocess",
                }
                job = self.repository.create_job(
                    "feature_space_analysis", project_id=str(project), payload=payload,
                    max_attempts=1, summary="Seal and postprocess finalized project assets",
                    submitted_by_user_id=requested_by_user_id,
                    submitted_by_username=requested_by_username,
                    idempotency_key=f"project-finalization:{finalization['id']}:r{revision}",
                    _connection=connection,
                )
                cursor.execute(
                    f"""UPDATE {self.schema}.project_finalizations
                    SET job_id = %s, updated_at = NOW()
                    WHERE id = %s AND project_id = %s AND status = 'sealing'
                    RETURNING *""",
                    (job["id"], finalization["id"], project),
                )
                finalization = cursor.fetchone()
            connection.commit()
        return finalization, "created"

    def capture_snapshot(
        self, finalization_id: UUID | str, *, project_id: UUID | str,
        lifecycle_revision: int,
    ) -> dict[str, Any]:
        """Capture one repeatable-read population in the durable worker.

        Submission has already moved the lifecycle out of ``open``. The shared
        lifecycle lock below fences thaw for the whole capture transaction, and
        the transaction snapshot gives annotations and scientific evidence one
        explicit as-of boundary without holding an HTTP request open.
        """
        finalization = _uuid(finalization_id, name="finalization_id")
        project = _uuid(project_id, name="project_id")
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            cursor.execute(
                "SELECT set_config('application_name', %s, true)",
                (_worker_application_name(finalization, lifecycle_revision),),
            )
            cursor.execute(
                f"SELECT * FROM {self.schema}.project_asset_lifecycle "
                "WHERE project_id = %s FOR SHARE",
                (project,),
            )
            lifecycle = cursor.fetchone()
            if (
                lifecycle is None or lifecycle["state"] not in {"sealing", "postprocessing"}
                or lifecycle["active_finalization_id"] != finalization
                or int(lifecycle["revision"]) != int(lifecycle_revision)
            ):
                raise ProjectFinalizationConflict("Finalization sealing was fenced by a lifecycle change.")
            cursor.execute(
                f"SELECT * FROM {self.schema}.project_finalizations "
                "WHERE id = %s AND project_id = %s FOR UPDATE",
                (finalization, project),
            )
            row = cursor.fetchone()
            if row is None:
                raise KeyError("Finalization was not found.")
            if row["status"] == "postprocessing":
                connection.commit()
                return row
            if row["status"] != "sealing":
                raise ProjectFinalizationConflict("Finalization is no longer accepting a snapshot.")
            ml_readiness = self._ml_evidence_readiness(cursor, project)
            if not ml_readiness["ml_evidence_ready"]:
                raise ProjectFinalizationNotReady(ml_readiness["ml_evidence_reason"])
            cursor.execute("SELECT transaction_timestamp() AS captured_at")
            captured_at = cursor.fetchone()["captured_at"]
            cursor.execute(
                f"""INSERT INTO {self.schema}.project_finalization_observations
                (finalization_id, project_id, position, observation_id, generation_id,
                 asset_id, scientific_snapshot, annotation_id, annotation_snapshot)
                SELECT %s, rois.project_id,
                       row_number() OVER (ORDER BY rois.created_at, rois.id) - 1,
                       rois.id, rois.generation_id, rois.asset_id,
                       jsonb_build_object(
                           'observation_id', rois.id, 'generation_id', rois.generation_id,
                           'asset_id', rois.asset_id, 'frame_id', rois.frame_id,
                           'import_generation_id', rois.import_generation_id,
                           'input_candidate_id', {self.schema}.refinement_candidate_identity(rois.input_candidate_id, rois.metadata),
                           'roi_index', rois.roi_index,
                           'bbox', jsonb_build_array(rois.bbox_x, rois.bbox_y, rois.bbox_w, rois.bbox_h),
                           'area', rois.area, 'perimeter', rois.perimeter,
                           'major_axis_length', rois.major_axis_length,
                           'minor_axis_length', rois.minor_axis_length,
                           'mean_gray_value', rois.mean_gray_value,
                           'refinement_method', rois.refinement_method,
                           'roi_payload_ref', rois.roi_payload_ref,
                           'mask_payload_ref', rois.mask_payload_ref,
                           'created_at', rois.created_at
                       ), annotation.id,
                       CASE WHEN annotation.id IS NULL THEN NULL ELSE jsonb_build_object(
                           'id', annotation.id, 'label_id', annotation.label_id,
                           'label_snapshot', annotation.label_snapshot,
                           'status', annotation.status, 'created_at', annotation.created_at
                       ) END
                FROM {self.schema}.versioned_refined_rois rois
                LEFT JOIN {self.schema}.raw_assets asset
                  ON asset.id = rois.asset_id AND asset.project_id = rois.project_id
                LEFT JOIN LATERAL (
                    SELECT revision.generation_id
                    FROM {self.schema}.preferred_refinement_revisions revision
                    WHERE revision.project_id = rois.project_id
                      AND revision.asset_id = rois.asset_id
                    ORDER BY revision.revision DESC LIMIT 1
                ) preferred ON true
                LEFT JOIN {self.schema}.roi_label_annotations annotation
                  ON annotation.project_id = rois.project_id
                 AND annotation.versioned_observation_id = rois.id
                 AND annotation.is_current
                WHERE rois.project_id = %s
                  AND ((rois.import_generation_id IS NULL
                        AND preferred.generation_id = rois.generation_id
                        AND asset.kind::text = ANY(%s::text[])
                        AND NOT (asset.metadata ? 'asset_archive'))
                       OR (rois.import_generation_id IS NOT NULL AND EXISTS (
                           SELECT 1 FROM {self.schema}.roi_interchange_generations imported
                           WHERE imported.id = rois.import_generation_id
                             AND imported.project_id = rois.project_id
                             AND imported.completed_at IS NOT NULL)))""",
                (finalization, project, list(FINALIZABLE_ASSET_KINDS)),
            )
            observation_count = cursor.rowcount
            if observation_count <= 0:
                raise ProjectFinalizationNotReady(
                    "Production-preferred generations contain no observations."
                )
            cursor.execute(
                f"""INSERT INTO {self.schema}.project_finalization_evidence
                (finalization_id, project_id, observation_id, evidence_id,
                 inference_run_id, evidence_snapshot)
                SELECT %s, evidence.project_id, evidence.versioned_observation_id,
                       evidence.id, evidence.inference_run_id,
                       jsonb_build_object(
                           'evidence_id', evidence.id,
                           'inference_run_id', evidence.inference_run_id,
                           'predicted_label_id', evidence.predicted_label_id,
                           'predicted_class_index', evidence.predicted_class_index,
                           'predicted_label_name', evidence.predicted_label_name,
                           'confidence', coalesce(evidence.ml_confidence_real::double precision, evidence.confidence),
                           'prototype_class_index', evidence.prototype_class_index,
                           'prototype_similarity', coalesce(evidence.ml_prototype_similarity_real::double precision, evidence.prototype_similarity),
                           'embedding_payload_ref', evidence.embedding_payload_ref,
                           'embedding_dtype', evidence.embedding_dtype,
                           'embedding_shape', evidence.embedding_shape,
                           'embedding_sha256', evidence.embedding_sha256,
                           'model_artifact_id', run.model_artifact_id,
                           'evidence_kind', run.evidence_kind,
                           'artifact_task', artifact.task,
                           'run_completed_at', run.completed_at,
                           'created_at', evidence.created_at
                       )
                FROM {self.schema}.classification_evidence evidence
                JOIN {self.schema}.project_finalization_observations observation
                  ON observation.finalization_id = %s
                 AND observation.project_id = evidence.project_id
                 AND observation.observation_id = evidence.versioned_observation_id
                JOIN {self.schema}.classification_inference_runs run
                  ON run.id = evidence.inference_run_id
                 AND run.project_id = evidence.project_id
                 AND run.status = 'complete'
                LEFT JOIN {self.schema}.model_artifacts artifact
                  ON artifact.id = run.model_artifact_id
                 AND artifact.project_id = run.project_id""",
                (finalization, finalization),
            )
            evidence_count = cursor.rowcount
            cursor.execute(
                f"""SELECT coalesce(jsonb_agg(source.snapshot ORDER BY source.inference_run_id),
                                          '[]'::jsonb) AS evidence_sources
                FROM (
                    SELECT run.id AS inference_run_id,
                           jsonb_build_object(
                               'inference_run_id', run.id,
                               'model_artifact_id', run.model_artifact_id,
                               'evidence_kind', run.evidence_kind,
                               'model_source_eligible', artifact.id IS NOT NULL
                                   AND artifact.task = run.evidence_kind,
                               'model_selector', run.model_selector,
                               'parameters', run.parameters,
                               'metadata', run.metadata,
                               'created_at', run.created_at,
                               'completed_at', run.completed_at,
                               'oracle_artifact_id', artifact.artifact_id,
                               'artifact_fingerprint', artifact.artifact_fingerprint,
                               'task', artifact.task,
                               'architecture', artifact.architecture,
                               'contract_version', artifact.contract_version,
                               'artifact_metadata', artifact.metadata,
                               'evidence_count', count(frozen.evidence_id),
                               'embedding_count', count(*) FILTER (WHERE
                                   frozen.evidence_snapshot ->> 'embedding_payload_ref' IS NOT NULL)
                           ) AS snapshot
                    FROM {self.schema}.project_finalization_evidence frozen
                    JOIN {self.schema}.classification_inference_runs run
                      ON run.id=frozen.inference_run_id AND run.project_id=frozen.project_id
                    LEFT JOIN {self.schema}.model_artifacts artifact
                      ON artifact.id=run.model_artifact_id AND artifact.project_id=run.project_id
                    WHERE frozen.finalization_id=%s AND frozen.project_id=%s
                    GROUP BY run.id, artifact.id
                ) source""",
                (finalization, project),
            )
            evidence_sources = cursor.fetchone()["evidence_sources"]
            cursor.execute(
                f"SELECT count(DISTINCT asset_id)::bigint AS asset_count "
                f"FROM {self.schema}.project_finalization_observations WHERE finalization_id = %s",
                (finalization,),
            )
            asset_count = int(cursor.fetchone()["asset_count"])
            recipes = dict((row.get("manifest") or {}).get("recipes") or {})
            geometry_recipe = recipes.get("geometry_pca")
            if bool(geometry_recipe):
                cursor.execute(
                    f"""INSERT INTO {self.schema}.project_analysis_products
                    (finalization_id, project_id, product_key, kind, status, manifest)
                    VALUES (%s, %s, 'geometry_pca', 'geometry_pca', 'queued', %s::jsonb)""",
                    (finalization, project, json.dumps({
                        "requested": True,
                        **(geometry_recipe if isinstance(geometry_recipe, dict) else {}),
                    })),
                )
            model_recipe = recipes.get("model_embedding_artifacts")
            model_recipe = model_recipe if isinstance(model_recipe, dict) else {}
            model_sources: list[dict[str, Any]] = []
            if bool(model_recipe.get("enabled", False)):
                by_artifact: dict[str, dict[str, Any]] = {}
                for source in evidence_sources:
                    artifact_id = source.get("model_artifact_id")
                    if (
                        artifact_id is None
                        or not bool(source.get("model_source_eligible"))
                        or int(source.get("embedding_count") or 0) <= 0
                    ):
                        continue
                    key = str(artifact_id)
                    aggregate = by_artifact.setdefault(key, {
                        "model_source_id": key,
                        "external_artifact_id": source.get("oracle_artifact_id"),
                        "artifact_fingerprint": source.get("artifact_fingerprint"),
                        "task": source.get("task"),
                        "architecture": source.get("architecture"),
                        "contract_version": source.get("contract_version"),
                        "frozen_embedding_count_upper_bound": 0,
                        "contributing_runs": [],
                    })
                    aggregate["frozen_embedding_count_upper_bound"] += int(source.get("embedding_count") or 0)
                    aggregate["contributing_runs"].append({
                        "inference_run_id": source.get("inference_run_id"),
                        "model_selector": source.get("model_selector"),
                        "parameters": source.get("parameters") or {},
                        "metadata": source.get("metadata") or {},
                        "created_at": source.get("created_at"),
                        "completed_at": source.get("completed_at"),
                        "embedding_count": int(source.get("embedding_count") or 0),
                    })
                model_sources = list(by_artifact.values())
                configured = dict(model_recipe.get("config") or {})
                config = {
                    "dimensions": 32,
                    "pca_sample_count": int(configured.get("pca_sample_count", 10_000)),
                    "neighbors": int(configured.get("neighbors", 15)),
                    "seed": int(configured.get("seed", 42)),
                }
                if (
                    not 33 <= config["pca_sample_count"] <= 1_000_000
                    or not 1 <= config["neighbors"] <= 1_024
                    or not 0 <= config["seed"] <= 2_147_483_647
                ):
                    raise ValueError("Invalid frozen model postprocessing configuration.")
                for source in model_sources:
                    source_id = source["model_source_id"]
                    base_manifest = {
                        "requested": True,
                        "schema": "pelagia.model-embedding-artifact-request.v1",
                        "selection_policy": "latest_completed_evidence_per_observation",
                        "lifecycle_revision": lifecycle_revision,
                        "config": config,
                        **source,
                    }
                    for kind in ("model_embedding_pca", "model_neighbor_graph"):
                        product_manifest = dict(base_manifest)
                        product_manifest["artifact"] = (
                            {
                                "schema": "pelagia.embedding-pca-batches.v1",
                                "dimensions": 32,
                                "ids": "uuid-bytes",
                                "coordinates": "float32",
                            }
                            if kind == "model_embedding_pca"
                            else {
                                "schema": "pelagia.neighbor-adjacency-batches.v1",
                                "metric": "euclidean",
                                "space": "32d_projection",
                                "ids": "uuid-bytes",
                                "neighbor_ids": "uuid-bytes",
                                "stores_distances": False,
                            }
                        )
                        cursor.execute(
                            f"""INSERT INTO {self.schema}.project_analysis_products
                            (finalization_id, project_id, product_key, kind, status, manifest)
                            VALUES (%s, %s, %s, %s, 'queued', %s::jsonb)""",
                            (finalization, project, f"{kind}:{source_id}", kind,
                             json.dumps(json_ready(product_manifest))),
                        )
            if recipes.get("embedding_umap_hdbscan", True):
                embedding_sources = [
                    source for source in evidence_sources
                    if int(source.get("embedding_count") or 0) > 0
                ]
                if not embedding_sources:
                    embedding_sources = [{"inference_run_id": None, "evidence_count": 0,
                                          "embedding_count": 0}]
                for source in embedding_sources:
                    run_id = source.get("inference_run_id")
                    product_key = f"embedding_umap_hdbscan:{run_id or 'none'}"
                    product_manifest = {
                        "requested": True,
                        "selection_policy": "one_product_per_frozen_inference_run",
                        "inference_run_id": run_id,
                        "frozen_evidence_count": int(source.get("evidence_count") or 0),
                        "frozen_embedding_count": int(source.get("embedding_count") or 0),
                        "model_artifact_id": source.get("model_artifact_id"),
                        "model_selector": source.get("model_selector"),
                    }
                    cursor.execute(
                        f"""INSERT INTO {self.schema}.project_analysis_products
                        (finalization_id, project_id, product_key, kind, status, manifest)
                        VALUES (%s, %s, %s, 'embedding_umap_hdbscan', 'queued', %s::jsonb)""",
                        (finalization, project, product_key, json.dumps(product_manifest)),
                    )
            manifest = dict(row.get("manifest") or {})
            manifest.update({
                "snapshot": {
                    "isolation": "repeatable_read",
                    "captured_at": captured_at,
                    "annotation_semantics": "current assertions visible at captured_at",
                },
                "evidence_sources": evidence_sources,
                "model_embedding_sources": model_sources,
                "model_embedding_artifacts": {
                    "enabled": bool(model_recipe.get("enabled", False)),
                    "status": "queued" if model_sources else "unavailable",
                    "reason": None if model_sources else "No frozen immutable model source has embedding evidence.",
                },
            })
            cursor.execute(
                f"""UPDATE {self.schema}.project_finalizations
                SET status = 'postprocessing', observation_count = %s,
                    asset_count = %s, evidence_count = %s, sealed_at = %s,
                    manifest = %s::jsonb, updated_at = NOW()
                WHERE id = %s AND project_id = %s AND lifecycle_revision = %s
                  AND status = 'sealing' RETURNING *""",
                (observation_count, asset_count, evidence_count, captured_at,
                 json.dumps(json_ready(manifest)), finalization, project, lifecycle_revision),
            )
            row = cursor.fetchone()
            cursor.execute(
                f"""UPDATE {self.schema}.project_asset_lifecycle
                SET state = 'postprocessing', updated_at = NOW()
                WHERE project_id = %s AND revision = %s
                  AND active_finalization_id = %s AND state = 'sealing'""",
                (project, lifecycle_revision, finalization),
            )
            if row is None or cursor.rowcount != 1:
                raise ProjectFinalizationConflict("Finalization was fenced before snapshot publication.")
        connection.commit()
        return row

    def get_current(self, *, project_id: UUID | str) -> dict[str, Any] | None:
        project = _uuid(project_id, name="project_id")
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT lifecycle.project_id AS lifecycle_project_id,
                           lifecycle.state, lifecycle.revision,
                           lifecycle.active_finalization_id,
                           lifecycle.updated_at AS lifecycle_updated_at,
                           finalization.*
                FROM {self.schema}.project_asset_lifecycle lifecycle
                LEFT JOIN {self.schema}.project_finalizations finalization
                  ON finalization.id = lifecycle.active_finalization_id
                 AND finalization.project_id = lifecycle.project_id
                WHERE lifecycle.project_id = %s""", (project,),
            )
            return cursor.fetchone()

    def get(self, finalization_id: UUID | str, *, project_id: UUID | str) -> dict[str, Any] | None:
        finalization = _uuid(finalization_id, name="finalization_id")
        project = _uuid(project_id, name="project_id")
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"SELECT * FROM {self.schema}.project_finalizations WHERE id = %s AND project_id = %s",
                (finalization, project),
            )
            return cursor.fetchone()

    def list_products(self, finalization_id: UUID | str, *, project_id: UUID | str) -> list[dict[str, Any]] | None:
        if self.get(finalization_id, project_id=project_id) is None:
            return None
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT * FROM {self.schema}.project_analysis_products
                WHERE finalization_id = %s AND project_id = %s ORDER BY product_key""",
                (_uuid(finalization_id, name="finalization_id"), _uuid(project_id, name="project_id")),
            )
            return cursor.fetchall()

    def list_points(
        self, product_id: UUID | str, *, project_id: UUID | str,
        after_observation_id: UUID | str | None, limit: int,
    ) -> list[dict[str, Any]] | None:
        if not 1 <= limit <= 2001:
            raise ValueError("limit must be between 1 and 2001.")
        product = _uuid(product_id, name="product_id")
        project = _uuid(project_id, name="project_id")
        after = None if after_observation_id is None else _uuid(after_observation_id, name="after_observation_id")
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"SELECT id FROM {self.schema}.project_analysis_products WHERE id = %s AND project_id = %s",
                (product, project),
            )
            if cursor.fetchone() is None:
                return None
            cursor.execute(
                f"""SELECT observation_id, coordinates, cluster_label, membership_strength
                FROM {self.schema}.project_analysis_points
                WHERE product_id = %s AND project_id = %s
                  AND (%s::uuid IS NULL OR observation_id > %s::uuid)
                ORDER BY observation_id LIMIT %s""",
                (product, project, after, after, limit),
            )
            return cursor.fetchall()

    def list_artifact_batches(
        self, product_id: UUID | str, *, project_id: UUID | str,
    ) -> list[dict[str, Any]] | None:
        product = _uuid(product_id, name="product_id")
        project = _uuid(project_id, name="project_id")
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"SELECT id FROM {self.schema}.project_analysis_products WHERE id=%s AND project_id=%s",
                (product, project),
            )
            if cursor.fetchone() is None:
                return None
            cursor.execute(
                f"""SELECT id,ordinal,payload_ref,format,dtype,shape,item_count,
                           byte_count,sha256,metadata,created_at
                    FROM {self.schema}.project_analysis_artifact_batches
                    WHERE product_id=%s AND project_id=%s ORDER BY ordinal""",
                (product, project),
            )
            return cursor.fetchall()

    def get_artifact_batch(
        self, product_id: UUID | str, *, project_id: UUID | str, ordinal: int,
    ) -> dict[str, Any] | None:
        if isinstance(ordinal, bool) or not isinstance(ordinal, int) or ordinal < 0:
            raise ValueError("ordinal must be a nonnegative integer.")
        product = _uuid(product_id, name="product_id")
        project = _uuid(project_id, name="project_id")
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT batch.id,batch.ordinal,batch.payload_ref,batch.format,
                           batch.dtype,batch.shape,batch.item_count,batch.byte_count,
                           batch.sha256,batch.metadata,batch.created_at
                    FROM {self.schema}.project_analysis_artifact_batches batch
                    JOIN {self.schema}.project_analysis_products product
                      ON product.id=batch.product_id
                     AND product.finalization_id=batch.finalization_id
                     AND product.project_id=batch.project_id
                    WHERE product.id=%s AND product.project_id=%s
                      AND batch.ordinal=%s""",
                (product, project, ordinal),
            )
            return cursor.fetchone()

    def thaw(
        self, finalization_id: UUID | str, *, project_id: UUID | str,
        request_id: UUID | str, expected_revision: int,
    ) -> tuple[dict[str, Any], str]:
        finalization = _uuid(finalization_id, name="finalization_id")
        project = _uuid(project_id, name="project_id")
        thaw_request = _uuid(request_id, name="request_id")
        with self.repository.connect() as connection, connection.cursor() as cursor:
            # Every finalization connection sets this unguessable, revision-bound
            # application name before taking a shared lifecycle lock. Cancelling
            # it first prevents thaw from waiting behind a 100M-row snapshot or
            # point publication. A worker that has not yet acquired the lock is
            # fenced by the lifecycle update below.
            cursor.execute(
                f"SELECT lifecycle_revision FROM {self.schema}.project_finalizations "
                "WHERE id = %s AND project_id = %s",
                (finalization, project),
            )
            cancellation_target = cursor.fetchone()
            if cancellation_target is not None:
                cursor.execute(
                    "SELECT pg_cancel_backend(pid) FROM pg_stat_activity "
                    "WHERE pid <> pg_backend_pid() AND application_name = %s",
                    (_worker_application_name(
                        finalization, int(cancellation_target["lifecycle_revision"])
                    ),),
                )
            lifecycle = self._ensure_lifecycle(cursor, project)
            cursor.execute(
                f"SELECT * FROM {self.schema}.project_finalizations WHERE id = %s AND project_id = %s FOR UPDATE",
                (finalization, project),
            )
            row = cursor.fetchone()
            if row is None:
                raise KeyError("Finalization was not found.")
            existing_thaw = str((row.get("manifest") or {}).get("thaw_request_id") or "")
            if row["status"] == "archived" and existing_thaw == str(thaw_request):
                connection.commit()
                return row, "existing"
            if lifecycle["active_finalization_id"] != finalization:
                raise ProjectFinalizationConflict("This finalization is not active.")
            if int(lifecycle["revision"]) != int(expected_revision):
                raise ProjectFinalizationConflict("Project asset lifecycle changed; refresh before thawing.")
            cursor.execute(
                f"""UPDATE {self.schema}.project_asset_lifecycle
                SET state = 'thawing', revision = revision + 1, updated_at = NOW()
                WHERE project_id = %s RETURNING revision""", (project,),
            )
            new_revision = int(cursor.fetchone()["revision"])
            if row.get("job_id"):
                cursor.execute(
                    f"""UPDATE {self.schema}.processing_jobs
                    SET status = 'cancelled', lease_expires_at = NULL, worker_id = NULL,
                        lease_token = NULL, control_reason = 'Project assets thawed',
                        finished_at = NOW(), updated_at = NOW()
                    WHERE id = %s AND project_id = %s
                      AND status IN ('queued', 'leased', 'working', 'paused')""",
                    (row["job_id"], project),
                )
            cursor.execute(
                f"""UPDATE {self.schema}.project_analysis_products
                SET status = 'archived', archived_at = NOW()
                WHERE finalization_id = %s AND project_id = %s AND status <> 'archived'""",
                (finalization, project),
            )
            cursor.execute(
                f"""UPDATE {self.schema}.project_finalizations
                SET status = 'archived', archived_at = NOW(), updated_at = NOW(),
                    manifest = manifest || %s::jsonb
                WHERE id = %s AND project_id = %s RETURNING *""",
                (json.dumps({"thaw_request_id": str(thaw_request), "thawed_lifecycle_revision": new_revision}),
                 finalization, project),
            )
            row = cursor.fetchone()
            cursor.execute(
                f"""UPDATE {self.schema}.project_asset_lifecycle
                SET state = 'open', active_finalization_id = NULL, updated_at = NOW()
                WHERE project_id = %s AND revision = %s AND active_finalization_id = %s""",
                (project, new_revision, finalization),
            )
            if cursor.rowcount != 1:
                raise ProjectFinalizationConflict("Project lifecycle changed while thawing.")
        connection.commit()
        return row, "thawed"

    def retry(
        self, finalization_id: UUID | str, *, project_id: UUID | str,
        request_id: UUID | str, expected_revision: int,
        requested_by_user_id: str | None, requested_by_username: str,
    ) -> tuple[dict[str, Any], str]:
        """Queue a new attempt for a failed, still-sealed lifecycle revision."""
        finalization = _uuid(finalization_id, name="finalization_id")
        project = _uuid(project_id, name="project_id")
        retry_request = _uuid(request_id, name="request_id")
        with self.repository.connect() as connection, connection.cursor() as cursor:
            lifecycle = self._ensure_lifecycle(cursor, project)
            cursor.execute(
                f"SELECT * FROM {self.schema}.project_finalizations "
                "WHERE id = %s AND project_id = %s FOR UPDATE",
                (finalization, project),
            )
            row = cursor.fetchone()
            if row is None:
                raise KeyError("Finalization was not found.")
            previous_request = str((row.get("manifest") or {}).get("retry_request_id") or "")
            if previous_request == str(retry_request):
                connection.commit()
                return row, "existing"
            if (
                lifecycle["active_finalization_id"] != finalization
                or lifecycle["state"] not in {"sealing", "postprocessing"}
                or int(lifecycle["revision"]) != int(expected_revision)
                or int(row["lifecycle_revision"]) != int(expected_revision)
            ):
                raise ProjectFinalizationConflict(
                    "Finalization retry was fenced by a lifecycle change; refresh its status."
                )
            if row["status"] != "failed":
                raise ProjectFinalizationConflict("Only a failed active finalization can be retried.")
            job = self.repository.create_job(
                "feature_space_analysis", project_id=str(project),
                payload={
                    "finalization_id": str(finalization),
                    "lifecycle_revision": int(expected_revision),
                    "operation": "project_finalization_postprocessing",
                },
                max_attempts=1, summary="Retry finalized project postprocessing",
                submitted_by_user_id=requested_by_user_id,
                submitted_by_username=requested_by_username,
                idempotency_key=f"project-finalization:{finalization}:retry:{retry_request}",
                _connection=connection,
            )
            resume_status = "postprocessing" if row.get("sealed_at") is not None else "sealing"
            if lifecycle["state"] != resume_status:
                raise ProjectFinalizationConflict(
                    "Finalization retry state does not match its durable snapshot boundary."
                )
            cursor.execute(
                f"""UPDATE {self.schema}.project_analysis_products
                SET status = 'queued', completed_at = NULL,
                    manifest = manifest - 'error'
                WHERE finalization_id = %s AND project_id = %s AND status = 'failed'""",
                (finalization, project),
            )
            cursor.execute(
                f"""UPDATE {self.schema}.project_finalizations
                SET status = %s, job_id = %s, failure_message = NULL,
                    manifest = manifest || %s::jsonb, updated_at = NOW()
                WHERE id = %s AND project_id = %s AND status = 'failed'
                RETURNING *""",
                (resume_status, job["id"], json.dumps({"retry_request_id": str(retry_request)}),
                 finalization, project),
            )
            row = cursor.fetchone()
            if row is None:
                raise ProjectFinalizationConflict("Finalization changed before retry was queued.")
        connection.commit()
        return row, "created"

    def begin_analysis(
        self, finalization_id: UUID | str, *, project_id: UUID | str, lifecycle_revision: int,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        finalization = _uuid(finalization_id, name="finalization_id")
        project = _uuid(project_id, name="project_id")
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"SELECT * FROM {self.schema}.project_asset_lifecycle WHERE project_id = %s FOR SHARE",
                (project,),
            )
            lifecycle = cursor.fetchone()
            if (
                lifecycle is None or lifecycle["state"] != "postprocessing"
                or lifecycle["active_finalization_id"] != finalization
                or int(lifecycle["revision"]) != int(lifecycle_revision)
            ):
                raise ProjectFinalizationConflict("Finalization analysis was fenced by a lifecycle change.")
            cursor.execute(
                f"""SELECT * FROM {self.schema}.project_finalizations
                WHERE id = %s AND project_id = %s AND status = 'postprocessing' FOR UPDATE""",
                (finalization, project),
            )
            row = cursor.fetchone()
            if row is None:
                raise ProjectFinalizationConflict("Finalization is no longer accepting analysis products.")
            cursor.execute(
                f"""UPDATE {self.schema}.project_analysis_products
                SET status = 'working'
                WHERE finalization_id = %s AND project_id = %s AND status = 'queued'""",
                (finalization, project),
            )
            cursor.execute(
                f"SELECT * FROM {self.schema}.project_analysis_products WHERE finalization_id = %s ORDER BY product_key",
                (finalization,),
            )
            products = cursor.fetchall()
        connection.commit()
        return row, products

    def geometry_statistics(self, finalization_id: UUID | str, *, project_id: UUID | str) -> dict[str, Any]:
        fields = (
            "bbox_w", "bbox_h", "area", "perimeter",
            "major_axis_length", "minor_axis_length", "mean_gray_value",
        )
        expressions = []
        for field in fields:
            expressions.extend([
                f"avg(rois.{field}) AS {field}_mean",
                f"stddev_pop(rois.{field}) AS {field}_stddev",
                f"count(rois.{field})::bigint AS {field}_count",
            ])
        with self.repository.connect() as connection, connection.cursor() as cursor:
            geometry = " OR ".join(f"rois.{field} IS NOT NULL" for field in fields)
            cursor.execute(
                f"""SELECT count(*)::bigint AS total,
                       count(*) FILTER (WHERE {geometry})::bigint AS geometry_eligible_count, {', '.join(expressions)}
                FROM {self.schema}.project_finalization_observations frozen
                JOIN {self.schema}.versioned_refined_rois rois
                  ON rois.id = frozen.observation_id AND rois.project_id = frozen.project_id
                WHERE frozen.finalization_id = %s AND frozen.project_id = %s""",
                (_uuid(finalization_id, name="finalization_id"), _uuid(project_id, name="project_id")),
            )
            return cursor.fetchone()

    def standardized_covariance(
        self, finalization_id: UUID | str, *, project_id: UUID | str,
        fields: Sequence[str], means: Mapping[str, float], stddevs: Mapping[str, float],
    ) -> list[list[float]]:
        terms = []
        params: list[Any] = []
        for left in fields:
            row = []
            for right in fields:
                row.append(
                    f"avg(((coalesce(rois.{left}, %s) - %s) / %s) * "
                    f"((coalesce(rois.{right}, %s) - %s) / %s))"
                )
                params.extend([means[left], means[left], stddevs[left], means[right], means[right], stddevs[right]])
            terms.append(row)
        flat = [item for row in terms for item in row]
        geometry = " OR ".join(f"rois.{field} IS NOT NULL" for field in fields)
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT {', '.join(f'{term} AS c{index}' for index, term in enumerate(flat))}
                FROM {self.schema}.project_finalization_observations frozen
                JOIN {self.schema}.versioned_refined_rois rois
                  ON rois.id = frozen.observation_id AND rois.project_id = frozen.project_id
                WHERE frozen.finalization_id = %s AND frozen.project_id = %s AND ({geometry})""",
                [*params, _uuid(finalization_id, name="finalization_id"), _uuid(project_id, name="project_id")],
            )
            values = cursor.fetchone()
        size = len(fields)
        return [[float(values[f"c{row * size + column}"] or 0.0) for column in range(size)] for row in range(size)]

    def publish_geometry_pca(
        self, product_id: UUID | str, *, project_id: UUID | str, finalization_id: UUID | str,
        lifecycle_revision: int, fields: Sequence[str], means: Mapping[str, float],
        stddevs: Mapping[str, float], components: Sequence[Sequence[float]], manifest: Mapping[str, Any],
    ) -> dict[str, Any]:
        product = _uuid(product_id, name="product_id")
        project = _uuid(project_id, name="project_id")
        finalization = _uuid(finalization_id, name="finalization_id")
        coordinates = []
        params: list[Any] = []
        for component in components:
            terms = []
            for field, weight in zip(fields, component):
                terms.append(f"(((coalesce(rois.{field}, %s) - %s) / %s) * %s)")
                params.extend([means[field], means[field], stddevs[field], float(weight)])
            coordinates.append(" + ".join(terms))
        with self.repository.connect() as connection, connection.cursor() as cursor:
            geometry = " OR ".join(f"rois.{field} IS NOT NULL" for field in fields)
            cursor.execute(
                "SELECT set_config('application_name', %s, true)",
                (_worker_application_name(finalization, lifecycle_revision),),
            )
            self._assert_publishable(cursor, project, finalization, lifecycle_revision)
            cursor.execute(
                f"SELECT status FROM {self.schema}.project_analysis_products WHERE id = %s AND project_id = %s FOR UPDATE",
                (product, project),
            )
            current = cursor.fetchone()
            if current is None:
                raise KeyError("Analysis product was not found.")
            if current["status"] == "ready":
                return current
            cursor.execute(
                f"""INSERT INTO {self.schema}.project_analysis_points
                (product_id, finalization_id, project_id, observation_id, coordinates)
                SELECT %s, %s, frozen.project_id, frozen.observation_id,
                       ARRAY[{', '.join(coordinates)}]::double precision[]
                FROM {self.schema}.project_finalization_observations frozen
                JOIN {self.schema}.versioned_refined_rois rois
                  ON rois.id = frozen.observation_id AND rois.project_id = frozen.project_id
                WHERE frozen.finalization_id = %s AND frozen.project_id = %s AND ({geometry})""",
                [product, finalization, *params, finalization, project],
            )
            count = cursor.rowcount
            cursor.execute(
                f"""UPDATE {self.schema}.project_analysis_products
                SET status = 'ready', manifest = %s::jsonb, point_count = %s,
                    completed_at = NOW()
                WHERE id = %s AND project_id = %s RETURNING *""",
                (json.dumps(json_ready(dict(manifest))), count, product, project),
            )
            row = cursor.fetchone()
        connection.commit()
        return row

    def embedding_rows(
        self, finalization_id: UUID | str, *, project_id: UUID | str,
        inference_run_id: UUID | str | None, limit: int,
    ) -> tuple[str | None, list[dict[str, Any]], int, int]:
        finalization = _uuid(finalization_id, name="finalization_id")
        project = _uuid(project_id, name="project_id")
        source_run = (
            None if inference_run_id is None
            else _uuid(inference_run_id, name="inference_run_id")
        )
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT count(*)::bigint AS all_count,
                           count(*) FILTER (WHERE inference_run_id = %s)::bigint AS source_count
                FROM {self.schema}.project_finalization_evidence
                WHERE finalization_id = %s AND project_id = %s
                  AND evidence_snapshot ->> 'embedding_payload_ref' IS NOT NULL""",
                (source_run, finalization, project),
            )
            counts = cursor.fetchone()
            total = int(counts["source_count"] or 0)
            excluded = int(counts["all_count"] or 0) - total
            if source_run is None:
                return None, [], 0, excluded
            cursor.execute(
                f"""SELECT observation_id, evidence_snapshot
                FROM {self.schema}.project_finalization_evidence
                WHERE finalization_id = %s AND project_id = %s AND inference_run_id = %s
                  AND evidence_snapshot ->> 'embedding_payload_ref' IS NOT NULL
                ORDER BY observation_id LIMIT %s""",
                (finalization, project, source_run, limit),
            )
            return str(source_run), cursor.fetchall(), total, excluded

    def iter_model_embedding_rows(
        self, finalization_id: UUID | str, *, project_id: UUID | str,
        model_source_id: UUID | str, batch_size: int = 4_096,
    ) -> Iterator[list[dict[str, Any]]]:
        """Stream one latest frozen embedding per observation for one artifact."""
        if isinstance(batch_size, bool) or not isinstance(batch_size, int) or not 1 <= batch_size <= 100_000:
            raise ValueError("batch_size must be between 1 and 100,000.")
        finalization = _uuid(finalization_id, name="finalization_id")
        project = _uuid(project_id, name="project_id")
        model_source = _uuid(model_source_id, name="model_source_id")
        cursor_name = f"pelagia_model_embeddings_{uuid4().hex}"
        with self.repository.connect() as connection, connection.cursor(name=cursor_name) as cursor:
            cursor.execute(
                f"""SELECT observation.observation_id,
                           chosen.evidence_id, chosen.inference_run_id,
                           chosen.evidence_snapshot->>'embedding_payload_ref' AS embedding_payload_ref,
                           chosen.evidence_snapshot->>'embedding_dtype' AS embedding_dtype,
                           chosen.evidence_snapshot->'embedding_shape' AS embedding_shape,
                           chosen.evidence_snapshot->>'embedding_sha256' AS embedding_sha256
                    FROM {self.schema}.project_finalization_observations observation
                    JOIN LATERAL (
                        SELECT frozen.evidence_id, frozen.inference_run_id,
                               frozen.evidence_snapshot
                        FROM {self.schema}.project_finalization_evidence frozen
                        JOIN {self.schema}.classification_inference_runs run
                          ON run.id=frozen.inference_run_id AND run.project_id=frozen.project_id
                        JOIN {self.schema}.model_artifacts artifact
                          ON artifact.id=run.model_artifact_id
                         AND artifact.project_id=run.project_id
                         AND artifact.task=run.evidence_kind
                        WHERE frozen.finalization_id=observation.finalization_id
                          AND frozen.project_id=observation.project_id
                          AND frozen.observation_id=observation.observation_id
                          AND coalesce(
                              nullif(frozen.evidence_snapshot->>'model_artifact_id', '')::uuid,
                              artifact.id
                          )=%s
                          AND coalesce(
                              frozen.evidence_snapshot->>'artifact_task'
                                  = frozen.evidence_snapshot->>'evidence_kind',
                              artifact.task=run.evidence_kind
                          )
                          AND frozen.evidence_snapshot->>'embedding_payload_ref' IS NOT NULL
                        ORDER BY coalesce(
                                   (frozen.evidence_snapshot->>'run_completed_at')::timestamptz,
                                   run.completed_at,
                                   (frozen.evidence_snapshot->>'created_at')::timestamptz) DESC,
                                 (frozen.evidence_snapshot->>'created_at')::timestamptz DESC,
                                 run.id DESC, frozen.evidence_id DESC
                        LIMIT 1
                    ) chosen ON true
                    WHERE observation.finalization_id=%s AND observation.project_id=%s
                    ORDER BY observation.observation_id""",
                (model_source, finalization, project),
            )
            while True:
                rows = cursor.fetchmany(batch_size)
                if not rows:
                    break
                yield rows

    def publish_analysis_artifact(
        self, product_id: UUID | str, *, project_id: UUID | str,
        finalization_id: UUID | str, lifecycle_revision: int,
        batches: Sequence[Mapping[str, Any]], point_count: int,
        manifest: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Atomically publish O(batch-count) blob references for one product."""
        product = _uuid(product_id, name="product_id")
        project = _uuid(project_id, name="project_id")
        finalization = _uuid(finalization_id, name="finalization_id")
        if isinstance(point_count, bool) or not isinstance(point_count, int) or point_count < 0:
            raise ValueError("point_count must be a nonnegative integer.")
        normalized: list[tuple[Any, ...]] = []
        for expected_ordinal, batch in enumerate(batches):
            ordinal = int(batch.get("ordinal", expected_ordinal))
            if ordinal != expected_ordinal:
                raise ValueError("Artifact batch ordinals must be contiguous from zero.")
            sha256 = str(batch.get("sha256") or "")
            if len(sha256) != 64 or any(char not in "0123456789abcdef" for char in sha256):
                raise ValueError("Artifact batch sha256 must be lowercase hexadecimal.")
            item_count = int(batch.get("item_count", 0))
            byte_count = int(batch.get("byte_count", 0))
            if item_count < 0 or byte_count < 0:
                raise ValueError("Artifact batch counts must be nonnegative.")
            normalized.append((
                product, finalization, project, ordinal, str(batch["payload_ref"]),
                str(batch["format"]), batch.get("dtype"),
                json.dumps(json_ready(batch.get("shape"))), item_count, byte_count,
                sha256, json.dumps(json_ready(dict(batch.get("metadata") or {}))),
            ))
        if sum(row[8] for row in normalized) != point_count:
            raise ValueError("Artifact batch item counts must equal point_count.")
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT set_config('application_name', %s, true)",
                (_worker_application_name(finalization, lifecycle_revision),),
            )
            self._assert_publishable(cursor, project, finalization, lifecycle_revision)
            cursor.execute(
                f"SELECT * FROM {self.schema}.project_analysis_products WHERE id=%s AND project_id=%s FOR UPDATE",
                (product, project),
            )
            current = cursor.fetchone()
            if current is None:
                raise KeyError("Analysis product was not found.")
            if current["finalization_id"] != finalization:
                raise ProjectFinalizationConflict("Analysis product belongs to another finalization.")
            if current["kind"] not in {"model_embedding_pca", "model_neighbor_graph"}:
                raise ValueError("Analysis product does not accept batched artifacts.")
            if current["status"] == "ready":
                connection.commit()
                return current
            if current["status"] not in {"queued", "working"}:
                raise ProjectFinalizationConflict("Analysis product is no longer publishable.")
            cursor.executemany(
                f"""INSERT INTO {self.schema}.project_analysis_artifact_batches
                (product_id,finalization_id,project_id,ordinal,payload_ref,format,dtype,
                 shape,item_count,byte_count,sha256,metadata)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s::jsonb)""",
                normalized,
            )
            cursor.execute(
                f"""UPDATE {self.schema}.project_analysis_products
                SET status='ready', manifest=%s::jsonb, point_count=%s, completed_at=NOW()
                WHERE id=%s AND project_id=%s RETURNING *""",
                (json.dumps(json_ready(dict(manifest))), point_count, product, project),
            )
            published = cursor.fetchone()
        connection.commit()
        return published

    def publish_embedding_analysis(
        self, product_id: UUID | str, *, project_id: UUID | str, finalization_id: UUID | str,
        lifecycle_revision: int, points: Sequence[Mapping[str, Any]], manifest: Mapping[str, Any],
    ) -> dict[str, Any]:
        product = _uuid(product_id, name="product_id")
        project = _uuid(project_id, name="project_id")
        finalization = _uuid(finalization_id, name="finalization_id")
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT set_config('application_name', %s, true)",
                (_worker_application_name(finalization, lifecycle_revision),),
            )
            self._assert_publishable(cursor, project, finalization, lifecycle_revision)
            cursor.execute(
                f"SELECT status FROM {self.schema}.project_analysis_products WHERE id = %s AND project_id = %s FOR UPDATE",
                (product, project),
            )
            current = cursor.fetchone()
            if current is None:
                raise KeyError("Analysis product was not found.")
            if current["status"] == "ready":
                return current
            cursor.executemany(
                f"""INSERT INTO {self.schema}.project_analysis_points
                (product_id, finalization_id, project_id, observation_id, coordinates,
                 cluster_label, membership_strength)
                VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                [(product, finalization, project, row["observation_id"], list(row["coordinates"]),
                  row.get("cluster_label"), row.get("membership_strength")) for row in points],
            )
            cursor.execute(
                f"""UPDATE {self.schema}.project_analysis_products
                SET status = 'ready', manifest = %s::jsonb, point_count = %s,
                    completed_at = NOW()
                WHERE id = %s AND project_id = %s RETURNING *""",
                (json.dumps(json_ready(dict(manifest))), len(points), product, project),
            )
            row = cursor.fetchone()
        connection.commit()
        return row

    def mark_product_unavailable(
        self, product_id: UUID | str, *, project_id: UUID | str, finalization_id: UUID | str,
        lifecycle_revision: int, manifest: Mapping[str, Any],
    ) -> dict[str, Any]:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT set_config('application_name', %s, true)",
                (_worker_application_name(
                    _uuid(finalization_id, name="finalization_id"), lifecycle_revision
                ),),
            )
            self._assert_publishable(
                cursor, _uuid(project_id, name="project_id"),
                _uuid(finalization_id, name="finalization_id"), lifecycle_revision,
            )
            cursor.execute(
                f"""UPDATE {self.schema}.project_analysis_products
                SET status = 'unavailable', manifest = %s::jsonb, completed_at = NOW()
                WHERE id = %s AND project_id = %s AND status IN ('queued', 'working') RETURNING *""",
                (json.dumps(json_ready(dict(manifest))), _uuid(product_id, name="product_id"),
                 _uuid(project_id, name="project_id")),
            )
            row = cursor.fetchone()
        connection.commit()
        if row is None:
            raise ProjectFinalizationConflict("Analysis product is no longer publishable.")
        return row

    def complete_analysis(
        self, finalization_id: UUID | str, *, project_id: UUID | str, lifecycle_revision: int,
    ) -> dict[str, Any]:
        finalization = _uuid(finalization_id, name="finalization_id")
        project = _uuid(project_id, name="project_id")
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT set_config('application_name', %s, true)",
                (_worker_application_name(finalization, lifecycle_revision),),
            )
            self._assert_publishable(cursor, project, finalization, lifecycle_revision)
            cursor.execute(
                f"""SELECT
                           bool_or(product_key = 'geometry_pca' AND (
                               product.status = 'ready' OR (
                                   product.status = 'unavailable'
                                   AND product.manifest->>'geometry_eligible_count' = '0'
                                   AND product.manifest->>'scope' = 'unavailable'
                               )
                           )) AS geometry_ready,
                           count(*) FILTER (
                               WHERE product.status IN ('queued', 'working', 'failed')
                           ) AS unfinished,
                           CASE
                             WHEN jsonb_typeof(finalization.manifest->'recipes'->'geometry_pca') = 'object'
                               THEN coalesce((finalization.manifest #>> '{{recipes,geometry_pca,required}}')::boolean, false)
                             WHEN jsonb_typeof(finalization.manifest->'recipes'->'geometry_pca') = 'boolean'
                               THEN (finalization.manifest #>> '{{recipes,geometry_pca}}')::boolean
                             ELSE false
                           END AS geometry_required
                    FROM {self.schema}.project_finalizations finalization
                    LEFT JOIN {self.schema}.project_analysis_products product
                      ON product.finalization_id=finalization.id
                     AND product.project_id=finalization.project_id
                    WHERE finalization.id = %s AND finalization.project_id = %s
                    GROUP BY finalization.id""",
                (finalization, project),
            )
            status = cursor.fetchone()
            if (
                (bool(status["geometry_required"]) and not bool(status["geometry_ready"]))
                or int(status["unfinished"]) != 0
            ):
                raise ProjectFinalizationNotReady("Required postprocessing products are not ready.")
            cursor.execute(
                f"""UPDATE {self.schema}.project_finalizations
                SET status = 'ready', ready_at = NOW(), updated_at = NOW()
                WHERE id = %s AND project_id = %s AND status = 'postprocessing' RETURNING *""",
                (finalization, project),
            )
            row = cursor.fetchone()
            cursor.execute(
                f"""UPDATE {self.schema}.project_asset_lifecycle
                SET state = 'finalized', updated_at = NOW()
                WHERE project_id = %s AND revision = %s
                  AND active_finalization_id = %s AND state = 'postprocessing'""",
                (project, lifecycle_revision, finalization),
            )
            if row is None or cursor.rowcount != 1:
                raise ProjectFinalizationConflict("Finalization was fenced before publication.")
        connection.commit()
        return row

    def fail_analysis(
        self, finalization_id: UUID | str, *, project_id: UUID | str,
        lifecycle_revision: int, message: str,
    ) -> None:
        finalization = _uuid(finalization_id, name="finalization_id")
        project = _uuid(project_id, name="project_id")
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""UPDATE {self.schema}.project_finalizations
                SET status = 'failed', failure_message = %s, updated_at = NOW()
                WHERE id = %s AND project_id = %s AND lifecycle_revision = %s
                  AND status IN ('sealing', 'postprocessing')""",
                (message[:2000], finalization, project, lifecycle_revision),
            )
            cursor.execute(
                f"""UPDATE {self.schema}.project_analysis_products
                SET status = 'failed', manifest = manifest || %s::jsonb, completed_at = NOW()
                WHERE finalization_id = %s AND project_id = %s
                  AND status IN ('queued', 'working')""",
                (json.dumps({"error": message[:2000]}), finalization, project),
            )
        connection.commit()

    def _assert_publishable(self, cursor, project: UUID, finalization: UUID, lifecycle_revision: int) -> None:
        cursor.execute(
            f"""SELECT 1 FROM {self.schema}.project_asset_lifecycle lifecycle
            JOIN {self.schema}.project_finalizations finalization
              ON finalization.id = lifecycle.active_finalization_id
             AND finalization.project_id = lifecycle.project_id
            WHERE lifecycle.project_id = %s AND lifecycle.revision = %s
              AND lifecycle.state = 'postprocessing'
              AND lifecycle.active_finalization_id = %s
              AND finalization.status = 'postprocessing' FOR SHARE""",
            (project, lifecycle_revision, finalization),
        )
        if cursor.fetchone() is None:
            raise ProjectFinalizationConflict("Finalization analysis was fenced by a lifecycle change.")
