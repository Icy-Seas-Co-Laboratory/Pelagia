"""Project immutable recipe products into the versioned Review observation model.

The generalized recipe tables remain the authoritative product publication.  This
module adds a deterministic, idempotent compatibility projection so those exact
products can participate in generation-scoped Review, annotation, and profile
selection without decoding or rewriting payload bytes.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
from collections.abc import Mapping
from datetime import datetime
from typing import Any
from uuid import UUID, uuid5

from .processing_recipe_products import RECIPE_JOB_STAGE


PROJECTION_VERSION = "recipe-observation-projection.v1"
PRODUCTION_INITIALIZATION_REASON = "initial_recipe_publication"
_RUN_NAMESPACE = UUID("81ba1f15-b39b-5f22-994a-71af3bb7946c")
_REQUEST_NAMESPACE = UUID("7a8581d1-4288-56fa-8f96-ebf927973c41")
_GENERATION_NAMESPACE = UUID("39138fa8-2fc2-54d6-8901-ce2b76007415")
_REFINED_IMAGE = re.compile(r"^refined/([0-9]+)/image$")
_PROJECTION_BATCH_MAX_ROWS = 256
_PROJECTION_BATCH_MAX_JSON_BYTES = 1_000_000


def _backfill_cursor(job: Mapping[str, Any], project: UUID | None) -> str:
    payload = {
        "version": 1,
        "project_id": None if project is None else str(project),
        "finished_at": None if job["finished_at"] is None else job["finished_at"].isoformat(),
        "created_at": job["created_at"].isoformat(),
        "job_id": str(job["id"]),
    }
    return base64.urlsafe_b64encode(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).decode().rstrip("=")


def _decode_backfill_cursor(value: str, project: UUID | None) -> tuple[datetime | None, datetime, UUID]:
    if not isinstance(value, str) or not 1 <= len(value) <= 4096:
        raise ValueError("Invalid recipe-observation backfill cursor.")
    try:
        decoded = base64.urlsafe_b64decode(value.encode() + b"=" * (-len(value) % 4))
        payload = json.loads(decoded)
        if (
            not isinstance(payload, dict)
            or set(payload) != {"version", "project_id", "finished_at", "created_at", "job_id"}
            or payload["version"] != 1
            or payload["project_id"] != (None if project is None else str(project))
        ):
            raise ValueError
        finished = (
            None if payload["finished_at"] is None else datetime.fromisoformat(payload["finished_at"])
        )
        created = datetime.fromisoformat(payload["created_at"])
        job_id = UUID(payload["job_id"])
        if created.utcoffset() is None or (finished is not None and finished.utcoffset() is None):
            raise ValueError
    except (binascii.Error, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid recipe-observation backfill cursor.") from exc
    return finished, created, job_id


class RecipeObservationProjectionError(ValueError):
    """Recipe products cannot be represented truthfully as Review observations."""


def projected_ids(project_id: UUID | str, job_id: UUID | str) -> dict[str, UUID]:
    """Return stable compatibility identities for one project-scoped recipe job."""
    project, job = UUID(str(project_id)), UUID(str(job_id))
    key = f"{project}:{job}"
    return {
        "processing_run_id": uuid5(_RUN_NAMESPACE, key),
        "request_id": uuid5(_REQUEST_NAMESPACE, key),
        "generation_id": uuid5(_GENERATION_NAMESPACE, key),
    }


def projected_observation_id(
    project_id: UUID | str, job_id: UUID | str, checkpoint_id: UUID | str, index: int,
) -> UUID:
    """Bind a retained refined-product ordinal to its canonical Review identity."""
    if isinstance(index, bool) or not isinstance(index, int) or index < 0:
        raise ValueError("Refined product index must be nonnegative.")
    generation = projected_ids(project_id, job_id)["generation_id"]
    return uuid5(generation, f"observation:{UUID(str(checkpoint_id))}:{index}")


class RecipeObservationProjectionRepository:
    """Create and finalize the Review projection for retained recipe products."""

    def __init__(self, repository: Any) -> None:
        self.repository = repository

    def compact_projected_descriptor_metadata(
        self, *, batch_size: int = 250, project_id: UUID | str | None = None,
        observation_start: UUID | None = None, observation_last: UUID | None = None,
    ) -> dict[str, Any]:
        """Remove one verified batch of duplicate recipe descriptors.

        Canonical product descriptors are immutable and are addressed by the
        product IDs already retained in each projected observation. The SQL
        routine only compacts rows whose embedded descriptor JSON exactly
        equals both scoped canonical records, so interrupted runs are safe to
        repeat and non-recipe observations remain untouched. A worker that
        owns a range uses the returned ID to seek to the next batch.
        """
        if not 1 <= int(batch_size) <= 10_000:
            raise ValueError("batch_size must be between 1 and 10000.")
        project = None if project_id is None else UUID(str(project_id))
        ranged = observation_start is not None or observation_last is not None
        if ranged and (project is None or observation_start is None or observation_last is None):
            raise ValueError("A descriptor range requires a project and both ID bounds.")
        with self.repository.connect() as connection, connection.cursor() as cursor:
            if ranged:
                cursor.execute(
                    f"""SELECT id FROM {self.repository.schema}.compact_recipe_observation_descriptor_range(
                        %s::uuid, %s::integer, %s::uuid, %s::uuid
                    ) ORDER BY id""",
                    (project, int(batch_size), observation_start, observation_last),
                )
            else:
                cursor.execute(
                    f"""SELECT id FROM {self.repository.schema}.compact_recipe_observation_descriptors(
                        %s::uuid, %s::integer
                    )""",
                    (project, int(batch_size)),
                )
            rows = cursor.fetchall()
            connection.commit()
        result = {
            "compacted": len(rows),
            "has_more": len(rows) == int(batch_size),
        }
        if ranged:
            result["next_key"] = str(rows[-1]["id"]) if rows else None
        return result

    def compact_projected_result_metadata(
        self, *, batch_size: int = 250, project_id: UUID | str, after: UUID | str | None = None,
    ) -> dict[str, Any]:
        """Retire exact refinement metadata copies in a bounded observation page."""
        if not 1 <= int(batch_size) <= 10_000:
            raise ValueError("batch_size must be between 1 and 10000.")
        project = UUID(str(project_id))
        after_id = UUID(str(after)) if after is not None else None
        schema = self.repository.schema
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(f"LOCK TABLE {schema}.versioned_refined_rois IN ROW EXCLUSIVE MODE")
            cursor.execute(
                f"""SELECT 1 FROM {schema}.project_asset_lifecycle lifecycle
                    WHERE project_id=%s AND state='open'
                      AND NOT EXISTS (
                          SELECT 1 FROM {schema}.project_archive_fences fence WHERE fence.project_id=lifecycle.project_id
                      )
                      AND NOT EXISTS (
                          SELECT 1 FROM {schema}.project_removal_operations operation
                          WHERE operation.project_id=lifecycle.project_id
                      )
                    FOR SHARE OF lifecycle""",
                (project,),
            )
            if cursor.fetchone() is None:
                return {"compacted": 0, "has_more": False, "next_key": None}
            cursor.execute(
                f"""WITH page AS MATERIALIZED (
                    SELECT id, project_id, metadata
                    FROM {schema}.versioned_refined_rois
                    WHERE project_id=%s AND (%s::uuid IS NULL OR id>%s)
                    ORDER BY id LIMIT %s FOR UPDATE
                ), changed AS (
                    UPDATE {schema}.versioned_refined_rois observation
                    SET metadata=observation.metadata-'recipe_result_metadata'
                    FROM page
                    CROSS JOIN LATERAL (
                        -- Keep the lookup bounded to the page even when the
                        -- legacy product heap is several terabytes.
                        SELECT product.metadata
                        FROM {schema}.processing_recipe_logical_products product
                        WHERE product.project_id=page.project_id
                          AND product.id=CASE
                            WHEN page.metadata->'recipe_product_ids'->>'roi' ~*
                                 '^[0-9a-f]{{8}}(-[0-9a-f]{{4}}){{3}}-[0-9a-f]{{12}}$'
                            THEN (page.metadata->'recipe_product_ids'->>'roi')::uuid
                          END
                          AND product.checkpoint_id=CASE
                            WHEN page.metadata->>'recipe_checkpoint_id' ~*
                                 '^[0-9a-f]{{8}}(-[0-9a-f]{{4}}){{3}}-[0-9a-f]{{12}}$'
                            THEN (page.metadata->>'recipe_checkpoint_id')::uuid
                          END
                          AND product.product_key=page.metadata->'recipe_product_keys'->>'roi'
                          AND product.role='refined_roi_image'
                          AND jsonb_typeof(product.descriptor)='object'
                        LIMIT 1
                    ) product
                    WHERE observation.id=page.id AND observation.project_id=page.project_id
                      AND page.metadata->>'projection'=%s
                      AND page.metadata ? 'recipe_result_metadata'
                      AND page.metadata->'recipe_result_metadata'=
                          CASE
                            WHEN jsonb_typeof(product.metadata->'refinement_metadata')='object'
                            THEN product.metadata->'refinement_metadata'
                            ELSE '{{}}'::jsonb
                          END
                    RETURNING observation.id
                )
                SELECT (SELECT count(*) FROM changed) AS compacted,
                       (SELECT count(*) FROM page) AS scanned,
                       (SELECT id FROM page ORDER BY id DESC LIMIT 1) AS next_key""",
                (project, after_id, after_id, int(batch_size), PROJECTION_VERSION),
            )
            result = cursor.fetchone()
            connection.commit()
        return {
            "compacted": result["compacted"], "has_more": result["scanned"] == int(batch_size),
            "next_key": str(result["next_key"]) if result["next_key"] is not None else None,
        }

    def compact_projected_inputs(
        self, *, project_id: UUID | str, batch_size: int = 250, after: UUID | str | None = None,
    ) -> dict[str, Any]:
        """Replace one batch of exact historical seed copies with product references."""
        if not 1 <= batch_size <= 10_000:
            raise ValueError("batch_size must be between 1 and 10000.")
        project = UUID(str(project_id))
        after_id = UUID(str(after)) if after is not None else None
        schema = self.repository.schema
        with self.repository.connect() as connection, connection.cursor() as cursor:
            # Use the archive fence's table order so it cannot interleave
            # between the observation update and the input deletion.
            cursor.execute(f"""LOCK TABLE {schema}.refinement_generation_inputs,
                {schema}.versioned_refined_rois IN ROW EXCLUSIVE MODE""")
            cursor.execute(
                f"""WITH candidates AS MATERIALIZED (
                    SELECT observation.id, observation.generation_id, input.candidate_id,
                           input.record->'roi_index' AS seed_index,
                           image.id AS image_id, mask.id AS mask_id
                    FROM {schema}.versioned_refined_rois observation
                    JOIN {schema}.refinement_generations generation
                      ON generation.id=observation.generation_id AND generation.project_id=observation.project_id
                    JOIN {schema}.refinement_generation_inputs input
                      ON input.generation_id=observation.generation_id AND input.project_id=observation.project_id
                     AND input.candidate_id=observation.input_candidate_id
                    JOIN {schema}.processing_recipe_checkpoints checkpoint
                      ON checkpoint.project_id=observation.project_id
                     AND checkpoint.id=CASE
                       WHEN observation.metadata->>'recipe_checkpoint_id' ~*
                            '^[0-9a-f]{{8}}(-[0-9a-f]{{4}}){{3}}-[0-9a-f]{{12}}$'
                       THEN (observation.metadata->>'recipe_checkpoint_id')::uuid
                     END
                     AND checkpoint.frame_id=observation.frame_id AND checkpoint.job_id=generation.job_id
                     AND checkpoint.run_id=observation.acquisition_run_id AND checkpoint.asset_id=observation.asset_id
                    JOIN {schema}.processing_recipe_logical_products image
                      ON image.project_id=checkpoint.project_id AND image.checkpoint_id=checkpoint.id
                     AND image.product_key=input.record->>'candidate_product_key'
                     AND image.role='candidate_roi_image'
                    JOIN {schema}.processing_recipe_logical_products mask
                      ON mask.project_id=image.project_id AND mask.checkpoint_id=image.checkpoint_id
                     AND mask.product_key=left(image.product_key,-6)||'/mask'
                     AND mask.role='candidate_roi_mask'
                    JOIN {schema}.project_asset_lifecycle lifecycle
                      ON lifecycle.project_id=observation.project_id AND lifecycle.state='open'
                    WHERE observation.project_id=%s
                      AND (%s::uuid IS NULL OR observation.id>%s)
                      AND generation.completed_at IS NOT NULL
                      AND observation.metadata->>'projection'=%s
                      AND NOT observation.metadata ? 'recipe_seed_product_ids'
                      AND input.frame_id=observation.frame_id AND input.created_at=observation.created_at
                      AND input.roi_payload_ref=image.descriptor->>'payload_ref'
                      AND input.mask_payload_ref=mask.descriptor->>'payload_ref'
                      AND image.product_key='candidate/'||(input.record->>'roi_index')||'/image'
                      AND jsonb_typeof(input.record->'roi_index')='number'
                      AND input.record=jsonb_build_object(
                          'projection', observation.metadata->>'projection',
                          'frame_id', observation.frame_id::text,
                          'run_id', observation.acquisition_run_id::text,
                          'roi_index', input.record->'roi_index',
                          'source_seed_id', observation.metadata->'source_seed_id',
                          'candidate_product_key', image.product_key,
                          'candidate_descriptor', image.descriptor,
                          'candidate_mask_descriptor', mask.descriptor,
                          'lineage_anchor_uses_refined_payload', false
                      )
                      AND NOT EXISTS (
                          SELECT 1 FROM {schema}.versioned_refined_rois other
                          WHERE other.generation_id=input.generation_id
                            AND other.input_candidate_id=input.candidate_id AND other.id<>observation.id
                      )
                      AND NOT EXISTS (
                          SELECT 1 FROM {schema}.project_archive_fences fence WHERE fence.project_id=observation.project_id
                      )
                      AND NOT EXISTS (
                          SELECT 1 FROM {schema}.project_removal_operations op WHERE op.project_id=observation.project_id
                      )
                    ORDER BY observation.id LIMIT %s
                    FOR UPDATE OF observation, input
                )
                UPDATE {schema}.versioned_refined_rois observation
                SET input_candidate_id=NULL,
                    metadata=observation.metadata || jsonb_build_object(
                        'recipe_seed_product_ids', jsonb_build_object(
                            'roi', candidates.image_id, 'mask', candidates.mask_id
                        ),
                        'seed_roi_index', candidates.seed_index,
                        'recipe_legacy_input_id', candidates.candidate_id
                    )
                FROM candidates WHERE observation.id=candidates.id
                RETURNING observation.id, candidates.generation_id, candidates.candidate_id""",
                (project, after_id, after_id, PROJECTION_VERSION, batch_size),
            )
            moved = cursor.fetchall()
            if moved:
                cursor.execute(
                    f"""DELETE FROM {schema}.refinement_generation_inputs input
                    USING unnest(%s::uuid[], %s::uuid[]) AS moved(generation_id, candidate_id)
                    WHERE input.project_id=%s AND input.generation_id=moved.generation_id
                      AND input.candidate_id=moved.candidate_id""",
                    ([row["generation_id"] for row in moved], [row["candidate_id"] for row in moved], project),
                )
                if cursor.rowcount != len(moved):
                    raise RecipeObservationProjectionError("Recipe input retirement did not match its observation batch.")
            connection.commit()
        return {
            "compacted": len(moved),
            "next_key": str(max(row["id"] for row in moved)) if moved else None,
        }

    def project_checkpoint(
        self,
        *,
        project_id: UUID | str,
        checkpoint_id: UUID | str,
        worker_id: str | None = None,
        lease_token: UUID | str | None = None,
        ml_handoff_id: UUID | str | None = None,
    ) -> dict[str, Any]:
        """Project one complete checkpoint, optionally fenced by its live job lease."""
        project, checkpoint = UUID(str(project_id)), UUID(str(checkpoint_id))
        if (worker_id is None) != (lease_token is None):
            raise ValueError("worker_id and lease_token must be supplied together.")
        with self.repository.connect() as connection:
            try:
                with connection.cursor() as cursor:
                    row, job = self._locked_checkpoint(cursor, project, checkpoint)
                    if worker_id is not None:
                        self.repository._assert_refinement_publication_claim(
                            cursor,
                            job_id=str(job["id"]),
                            project_id=str(project),
                            worker_id=worker_id,
                            lease_token=str(UUID(str(lease_token))),
                            stage=RECIPE_JOB_STAGE,
                        )
                    cursor.execute(
                        f"""SELECT generation_id, eligible, observation_count
                        FROM {self.repository.schema}.recipe_observation_projection_checkpoints
                        WHERE checkpoint_id = %s AND project_id = %s""",
                        (checkpoint, project),
                    )
                    marker = cursor.fetchone()
                    if marker is not None:
                        generation = marker["generation_id"]
                        projected = int(marker["observation_count"])
                        eligible = bool(marker["eligible"])
                    elif "roi_refinement" not in (row.get("result_metadata") or {}).get("stages", []):
                        generation, projected, eligible = None, 0, False
                        cursor.execute(
                            f"""INSERT INTO {self.repository.schema}.recipe_observation_projection_checkpoints
                            (checkpoint_id, project_id, generation_id, eligible, observation_count)
                            VALUES (%s, %s, NULL, false, 0)
                            ON CONFLICT (checkpoint_id, project_id) DO NOTHING""",
                            (checkpoint, project),
                        )
                    else:
                        products = self._checkpoint_products(cursor, row)
                        generation = self._ensure_generation(cursor, project, job, row)
                        projected = self._project_products(cursor, project, generation, row, products)
                        eligible = True
                        cursor.execute(
                            f"""INSERT INTO {self.repository.schema}.recipe_observation_projection_checkpoints
                            (checkpoint_id, project_id, generation_id, eligible, observation_count)
                            VALUES (%s, %s, %s, true, %s)
                            ON CONFLICT (checkpoint_id, project_id) DO NOTHING""",
                            (checkpoint, project, generation, projected),
                        )
                    if ml_handoff_id is not None:
                        if not eligible or generation is None:
                            raise RecipeObservationProjectionError(
                                "ML evidence requires an ROI-refinement observation checkpoint."
                            )
                        from .preset_ml_handoffs import PresetMlHandoffRepository

                        PresetMlHandoffRepository(
                            self.repository
                        ).attach_checkpoint_in_transaction(
                            cursor,
                            project_id=project,
                            handoff_id=ml_handoff_id,
                            checkpoint_id=checkpoint,
                            producer_job_id=job["id"],
                            generation_id=generation,
                            observation_count=projected,
                        )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return {
            "generation_id": None if generation is None else str(generation),
            "checkpoint_id": str(checkpoint),
            "observation_count": projected,
            "eligible": eligible,
        }

    def project_job(self, *, project_id: UUID | str, job_id: UUID | str) -> dict[str, Any]:
        """Project every already-committed checkpoint for a job, including partial jobs."""
        project, job = UUID(str(project_id)), UUID(str(job_id))
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT checkpoint.id
                FROM {self.repository.schema}.processing_recipe_checkpoints checkpoint
                LEFT JOIN {self.repository.schema}.recipe_observation_projection_checkpoints marker
                  ON marker.checkpoint_id = checkpoint.id AND marker.project_id = checkpoint.project_id
                WHERE checkpoint.project_id = %s AND checkpoint.job_id = %s
                  AND marker.checkpoint_id IS NULL
                ORDER BY checkpoint.completed_at, checkpoint.id""",
                (project, job),
            )
            checkpoint_ids = [row["id"] for row in cursor.fetchall()]
        for checkpoint_id in checkpoint_ids:
            self.project_checkpoint(project_id=project, checkpoint_id=checkpoint_id)
        # Report the whole durable projection, including checkpoints completed
        # by earlier attempts, rather than just this reconciliation's delta.
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT generation_id, count(*)::bigint AS checkpoint_count,
                           coalesce(sum(observation_count), 0)::bigint AS observation_count
                FROM {self.repository.schema}.recipe_observation_projection_checkpoints marker
                JOIN {self.repository.schema}.processing_recipe_checkpoints checkpoint
                  ON checkpoint.id = marker.checkpoint_id AND checkpoint.project_id = marker.project_id
                WHERE checkpoint.project_id = %s AND checkpoint.job_id = %s
                GROUP BY generation_id ORDER BY generation_id NULLS LAST LIMIT 1""",
                (project, job),
            )
            marker = cursor.fetchone()
        generation_id = None if marker is None or marker["generation_id"] is None else str(marker["generation_id"])
        observations = int(marker["observation_count"]) if marker else 0
        checkpoint_count = int(marker["checkpoint_count"]) if marker else 0
        return {
            "job_id": str(job),
            "generation_id": generation_id,
            "checkpoint_count": checkpoint_count,
            "observation_count": observations,
        }

    def finalize_job(self, *, project_id: UUID | str, job_id: UUID | str) -> dict[str, Any]:
        """Complete a succeeded, fully projected job and initialize Production once."""
        project, job_id_value = UUID(str(project_id)), UUID(str(job_id))
        projected = self.project_job(project_id=project, job_id=job_id_value)
        with self.repository.connect() as connection:
            try:
                with connection.cursor() as cursor:
                    cursor.execute(
                        f"""SELECT * FROM {self.repository.schema}.processing_jobs
                        WHERE id = %s AND project_id = %s FOR SHARE""",
                        (job_id_value, project),
                    )
                    job = cursor.fetchone()
                    if job is None or not (job.get("payload") or {}).get("registered_preset_recipe"):
                        raise RecipeObservationProjectionError(
                            "Recipe job is unavailable in this project."
                        )
                    if str(job["status"]) != "succeeded":
                        return {
                            **projected,
                            "completed": False,
                            "preferred_initialized": False,
                            "reason": f"job_{job['status']}",
                        }
                    finalized = self.finalize_in_transaction(cursor, job)
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return {
            **projected,
            **finalized,
        }

    def finalize_in_transaction(self, cursor, job: Mapping[str, Any]) -> dict[str, Any]:
        """Validate and complete a recipe generation inside the job-success transaction."""
        project, job_id_value = UUID(str(job["project_id"])), UUID(str(job["id"]))
        if str(job["status"]) != "succeeded" or not (job.get("payload") or {}).get("registered_preset_recipe"):
            raise RecipeObservationProjectionError("Only a succeeded preset recipe job can be finalized.")
        expected_frames = (job.get("result") or {}).get("frame_count")
        if isinstance(expected_frames, bool) or not isinstance(expected_frames, int):
            raise RecipeObservationProjectionError("Succeeded recipe job has no exact frame_count result.")
        from .recipe_stage_reuse import RecipeStageReuseRepository

        reuse = RecipeStageReuseRepository(self.repository).assert_complete_in_transaction(cursor, job)
        frozen_reuse = dict(
            ((job.get("payload") or {}).get("registered_preset_recipe") or {}).get("reuse") or {}
        )
        if reuse is not None and frozen_reuse.get("mode") == "ml_only":
            result = dict(job.get("result") or {})
            if (
                expected_frames != int(reuse["frame_count"])
                or str(result.get("generation_id")) != str(reuse["generation_id"])
                or int(result.get("product_count", -1)) != int(reuse["product_count"])
            ):
                raise RecipeObservationProjectionError(
                    "Reused recipe result differs from its frozen complete population."
                )
            self._ensure_reuse_run(cursor, project, job, reuse)
            handoff = self._ml_handoff(cursor, project, job_id_value)
            if handoff is None:
                from .preset_ml_evidence import PresetMlEvidenceRepository

                evidence = PresetMlEvidenceRepository(
                    self.repository
                ).assert_job_complete_in_transaction(cursor, job)
            else:
                evidence = {"inference_run_id": handoff.get("inference_run_id")}
            return {
                "completed": True,
                "completed_at": reuse["generation_completed_at"],
                "generation_id": str(reuse["generation_id"]),
                "preferred_initialized": False,
                "reason": "reused_complete_analysis",
                "reused": True,
                "inference_run_id": evidence.get("inference_run_id"),
            }
        counts = self._completion_counts(cursor, project, job_id_value)
        if counts["checkpoint_count"] != expected_frames:
            raise RecipeObservationProjectionError(
                "Succeeded recipe job does not have one complete checkpoint per reported frame."
            )
        result = job.get("result") or {}
        # New recipe executions publish a durable, independently scheduled ML
        # handoff.  Its evidence can finish later and must not hold the CPU ROI
        # generation open.  Jobs predating migration 0072 retain the inline
        # assertion so their original frozen completion contract is unchanged.
        if self._ml_handoff(cursor, project, job_id_value) is None:
            from .preset_ml_evidence import PresetMlEvidenceRepository

            PresetMlEvidenceRepository(self.repository).assert_job_complete_in_transaction(
                cursor, job
            )
        if expected_frames == 0:
            if (
                result.get("completion") == "completed_with_warning_no_valid_outputs"
                and result.get("valid_output_population") == 0
                and result.get("product_count") == 0
                and isinstance(result.get("warnings"), list)
                and any(isinstance(value, str) and value.strip() for value in result["warnings"])
                and counts["actual_product_count"] == 0
                and counts["projected_observation_count"] == 0
            ):
                return {
                    "completed": False,
                    "preferred_initialized": False,
                    "reason": "completed_with_warning_no_valid_outputs",
                }
            raise RecipeObservationProjectionError(
                "Zero-output completion requires explicit source-coverage warnings."
            )
        cursor.execute(
            f"""SELECT checkpoint.unit_key, checkpoint.recipe_hash, checkpoint.input_binding,
                       checkpoint.result_metadata, marker.eligible, marker.generation_id,
                       marker.observation_count
            FROM {self.repository.schema}.processing_recipe_checkpoints checkpoint
            LEFT JOIN {self.repository.schema}.recipe_observation_projection_checkpoints marker
              ON marker.checkpoint_id = checkpoint.id AND marker.project_id = checkpoint.project_id
            WHERE checkpoint.project_id = %s AND checkpoint.job_id = %s ORDER BY checkpoint.unit_key""",
            (project, job_id_value),
        )
        checkpoints = cursor.fetchall()
        expected_units = {f"source-frame:{index}" for index in range(expected_frames)}
        if {row["unit_key"] for row in checkpoints} != expected_units:
            raise RecipeObservationProjectionError(
                "Succeeded recipe job checkpoint identities do not cover its exact frame range."
            )
        if not checkpoints or any(row.get("generation_id") is None for row in checkpoints):
            # Preprocessing/segmentation-only recipes are valid durable products,
            # but they are not ROI observation generations.
            if checkpoints and all(row.get("eligible") is False for row in checkpoints):
                return {
                    "completed": False,
                    "preferred_initialized": False,
                    "reason": "no_roi_refinement_stage",
                }
            raise RecipeObservationProjectionError("Recipe checkpoints are not completely projected.")
        self._validate_checkpoint_contracts(job, checkpoints)
        if counts["declared_product_count"] != counts["actual_product_count"]:
            raise RecipeObservationProjectionError("Recipe checkpoint product sets are incomplete.")
        if counts["refined_image_count"] != counts["refined_mask_count"]:
            raise RecipeObservationProjectionError("Recipe refined image/mask products are not paired.")
        if counts["refined_image_count"] != counts["projected_observation_count"]:
            raise RecipeObservationProjectionError("Recipe refined products are not completely projected.")
        identities = projected_ids(project, job_id_value)
        cursor.execute(
            f"""UPDATE {self.repository.schema}.refinement_generations
            SET completed_at = COALESCE(completed_at, %s, NOW())
            WHERE id = %s AND project_id = %s AND job_id = %s
            RETURNING asset_id, completed_at""",
            (job.get("finished_at"), identities["generation_id"], project, job_id_value),
        )
        generation = cursor.fetchone()
        if generation is None:
            raise RecipeObservationProjectionError("Recipe generation projection is missing.")
        initialized = self._initialize_production(
            cursor, project, generation["asset_id"], identities["generation_id"], job
        )
        body = dict((job.get("payload") or {}).get("registered_preset_recipe") or {})
        snapshot = dict(body.get("preset") or {})
        stage_keys = dict((checkpoints[0]["result_metadata"] or {}).get("stage_fingerprints") or {})
        # A resumed generation can span deployments. Review accepts the complete
        # population, while cross-job reuse requires uniform recorded provenance.
        if snapshot.get("stage_fingerprints") and {"source", "roi_refinement"}.issubset(stage_keys) and all(
            (row["result_metadata"] or {}).get("stage_fingerprints") == stage_keys
            for row in checkpoints
        ):
            RecipeStageReuseRepository(self.repository).index_completed_job_in_transaction(
                cursor, job, stage_keys=stage_keys,
                source_binding=dict(body.get("binding") or {}),
                storage_policy=dict(snapshot.get("storage_policy") or {}),
                generation_id=str(identities["generation_id"]), frame_count=expected_frames,
                observation_count=int(counts["projected_observation_count"]),
                product_count=int(counts["actual_product_count"]),
            )
        return {
            "completed": True,
            "completed_at": generation["completed_at"],
            "preferred_initialized": initialized,
        }

    def _ml_handoff(self, cursor, project_id: UUID, request_job_id: UUID) -> dict[str, Any] | None:
        cursor.execute(
            f"""SELECT handoff.id,handoff.status,handoff.inference_run_id,
                       handoff.producer_closed_at
                FROM {self.repository.schema}.preset_ml_handoff_requests link
                JOIN {self.repository.schema}.preset_ml_handoffs handoff
                  ON handoff.id=link.handoff_id AND handoff.project_id=link.project_id
                WHERE link.project_id=%s AND link.request_job_id=%s FOR SHARE OF handoff""",
            (project_id, request_job_id),
        )
        handoff = cursor.fetchone()
        if handoff is not None and handoff["producer_closed_at"] is None:
            raise RecipeObservationProjectionError(
                "Recipe ML handoff must be producer-closed before CPU completion."
            )
        return handoff

    def backfill(
        self,
        *,
        project_id: UUID | str | None = None,
        limit: int = 10000,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        """Project one keyset page of retained jobs in completion order."""
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 10000:
            raise ValueError("limit must be between 1 and 10,000.")
        project = None if project_id is None else UUID(str(project_id))
        after = None if cursor is None else _decode_backfill_cursor(cursor, project)
        keyset = ""
        params: list[Any] = [project, project]
        if after is not None:
            finished_at, created_at, job_id = after
            if finished_at is None:
                keyset = """AND jobs.finished_at IS NULL
                  AND (jobs.created_at, jobs.id) > (%s, %s)"""
                params.extend([created_at, job_id])
            else:
                keyset = """AND (
                  jobs.finished_at IS NULL OR (
                    jobs.finished_at IS NOT NULL
                    AND (jobs.finished_at, jobs.created_at, jobs.id) > (%s, %s, %s)
                  )
                )"""
                params.extend([finished_at, created_at, job_id])
        params.append(limit + 1)
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT DISTINCT jobs.id, jobs.project_id, jobs.status, jobs.finished_at, jobs.created_at
                FROM {self.repository.schema}.processing_jobs jobs
                JOIN {self.repository.schema}.processing_recipe_checkpoints checkpoint
                  ON checkpoint.job_id = jobs.id AND checkpoint.project_id = jobs.project_id
                WHERE jobs.payload ? 'registered_preset_recipe'
                  AND (%s::uuid IS NULL OR jobs.project_id = %s::uuid)
                  {keyset}
                ORDER BY jobs.finished_at NULLS LAST, jobs.created_at, jobs.id
                LIMIT %s""",
                params,
            )
            jobs = cursor.fetchall()
        page = jobs[:limit]
        next_cursor = _backfill_cursor(page[-1], project) if len(jobs) > limit else None
        completed = projected_jobs = 0
        failures: list[dict[str, str]] = []
        for job in page:
            try:
                if str(job["status"]) == "succeeded":
                    result = self.finalize_job(project_id=job["project_id"], job_id=job["id"])
                    completed += int(result["completed"])
                else:
                    result = self.project_job(project_id=job["project_id"], job_id=job["id"])
                projected_jobs += 1
            except Exception as exc:  # Continue so one corrupt historical job is inspectable in the report.
                failures.append({"job_id": str(job["id"]), "error": str(exc)})
        return {
            "examined_jobs": len(page),
            "projected_jobs": projected_jobs,
            "completed_jobs": completed,
            "failures": failures,
            "next_cursor": next_cursor,
        }

    def _locked_checkpoint(self, cursor, project: UUID, checkpoint: UUID):
        cursor.execute(
            f"""SELECT * FROM {self.repository.schema}.processing_recipe_checkpoints
            WHERE id = %s AND project_id = %s FOR SHARE""",
            (checkpoint, project),
        )
        row = cursor.fetchone()
        if row is None:
            raise RecipeObservationProjectionError("Recipe checkpoint is unavailable in this project.")
        cursor.execute(
            f"""SELECT * FROM {self.repository.schema}.processing_jobs
            WHERE id = %s AND project_id = %s FOR SHARE""",
            (row["job_id"], project),
        )
        job = cursor.fetchone()
        if (
            job is None
            or str(job["stage"]) != RECIPE_JOB_STAGE
            or str(job.get("asset_id")) != str(row["asset_id"])
            or str(job.get("run_id")) != str(row["run_id"])
            or not (job.get("payload") or {}).get("registered_preset_recipe")
        ):
            raise RecipeObservationProjectionError("Checkpoint does not belong to a scoped preset recipe job.")
        return row, job

    def _checkpoint_products(self, cursor, checkpoint: Mapping[str, Any]):
        # Immutable completed markers already retain the verified cardinality.
        # Retry must not deserialize every ROI descriptor for a finished frame.
        cursor.execute(
            f"""SELECT product.*
            FROM {self.repository.schema}.processing_recipe_logical_products product
            WHERE product.checkpoint_id = %s AND product.project_id = %s ORDER BY product.product_key""",
            (checkpoint["id"], checkpoint["project_id"]),
        )
        products = cursor.fetchall()
        if len(products) != int(checkpoint["product_count"]):
            raise RecipeObservationProjectionError("Recipe checkpoint has an incomplete product set.")
        return products

    def _ensure_generation(self, cursor, project: UUID, job: Mapping[str, Any], checkpoint: Mapping[str, Any]) -> UUID:
        identities = projected_ids(project, job["id"])
        body = dict((job.get("payload") or {})["registered_preset_recipe"])
        asset = dict(body.get("asset") or {})
        if (
            str(asset.get("id")) != str(checkpoint["asset_id"])
            or str(asset.get("run_id")) != str(checkpoint["run_id"])
            or str(asset.get("project_id")) != str(project)
        ):
            raise RecipeObservationProjectionError("Frozen recipe asset binding differs from its checkpoint.")
        checksum, size_bytes = asset.get("checksum"), asset.get("size_bytes")
        if not isinstance(checksum, str) or not checksum or isinstance(size_bytes, bool) or not isinstance(size_bytes, int) or size_bytes < 0:
            raise RecipeObservationProjectionError("Frozen recipe asset identity is incomplete.")
        resolved_config = {
            "projection": PROJECTION_VERSION,
            "recipe_contract": body.get("contract"),
            "preset": body.get("preset"),
            "source_binding": body.get("binding"),
            "reuse": body.get("reuse"),
        }
        config_json = json.dumps(resolved_config, sort_keys=True, separators=(",", ":"), allow_nan=False)
        config_hash = hashlib.sha256(config_json.encode()).hexdigest()
        cursor.execute(
            f"""INSERT INTO {self.repository.schema}.processing_runs
            (id, project_id, request_id, pipeline_version, resolved_config, config_hash, created_at)
            VALUES (%s, %s, %s, %s, %s::json, %s, %s)
            ON CONFLICT (id) DO NOTHING""",
            (
                identities["processing_run_id"], project, identities["request_id"],
                PROJECTION_VERSION, config_json, config_hash, job["created_at"],
            ),
        )
        cursor.execute(
            f"""INSERT INTO {self.repository.schema}.processing_run_targets
            (processing_run_id, project_id, asset_id, acquisition_run_id,
             source_checksum, source_size_bytes, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (processing_run_id, asset_id) DO NOTHING""",
            (
                identities["processing_run_id"], project, checkpoint["asset_id"], checkpoint["run_id"],
                checksum, size_bytes, checkpoint["created_at"],
            ),
        )
        fingerprint_document = {
            "projection": PROJECTION_VERSION,
            "recipe_hash": checkpoint["recipe_hash"],
            "source_checksum": checksum,
            "asset_id": str(checkpoint["asset_id"]),
        }
        fingerprint = hashlib.sha256(
            json.dumps(fingerprint_document, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        cursor.execute(
            f"""INSERT INTO {self.repository.schema}.refinement_generations
            (id, project_id, asset_id, processing_run_id, job_id, fingerprint, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (id) DO NOTHING""",
            (
                identities["generation_id"], project, checkpoint["asset_id"],
                identities["processing_run_id"], job["id"], fingerprint, job["created_at"],
            ),
        )
        cursor.execute(
            f"""SELECT job_id, asset_id, fingerprint FROM {self.repository.schema}.refinement_generations
            WHERE id = %s AND project_id = %s""",
            (identities["generation_id"], project),
        )
        existing = cursor.fetchone()
        if existing is None or existing["job_id"] != job["id"] or existing["asset_id"] != checkpoint["asset_id"] or existing["fingerprint"] != fingerprint:
            raise RecipeObservationProjectionError("Deterministic recipe generation identity conflicts with existing data.")
        cursor.execute(
            f"""INSERT INTO {self.repository.schema}.refinement_run_results
            (processing_run_id, project_id, asset_id, generation_id, created_at)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (processing_run_id, asset_id) DO NOTHING""",
            (
                identities["processing_run_id"], project, checkpoint["asset_id"],
                identities["generation_id"], checkpoint["created_at"],
            ),
        )
        return identities["generation_id"]

    def _ensure_reuse_run(
        self, cursor, project: UUID, job: Mapping[str, Any], reuse: Mapping[str, Any],
    ) -> None:
        """Record a consumer execution while retaining the producer generation."""
        identities = projected_ids(project, job["id"])
        body = dict((job.get("payload") or {})["registered_preset_recipe"])
        asset = dict(body.get("asset") or {})
        if (
            str(asset.get("id")) != str(job.get("asset_id"))
            or str(asset.get("run_id")) != str(job.get("run_id"))
            or str(asset.get("project_id")) != str(project)
        ):
            raise RecipeObservationProjectionError("Reused recipe asset identity is inconsistent.")
        checksum, size_bytes = asset.get("checksum"), asset.get("size_bytes")
        if (
            not isinstance(checksum, str) or not checksum
            or isinstance(size_bytes, bool) or not isinstance(size_bytes, int) or size_bytes < 0
        ):
            raise RecipeObservationProjectionError("Reused recipe asset identity is incomplete.")
        resolved_config = {
            "projection": PROJECTION_VERSION,
            "recipe_contract": body.get("contract"),
            "preset": body.get("preset"),
            "source_binding": body.get("binding"),
            "reuse": body.get("reuse"),
        }
        config_json = json.dumps(
            resolved_config, sort_keys=True, separators=(",", ":"), allow_nan=False,
        )
        config_hash = hashlib.sha256(config_json.encode()).hexdigest()
        cursor.execute(
            f"""INSERT INTO {self.repository.schema}.processing_runs
            (id, project_id, request_id, pipeline_version, resolved_config, config_hash, created_at)
            VALUES (%s,%s,%s,%s,%s::json,%s,%s)
            ON CONFLICT (id) DO NOTHING""",
            (identities["processing_run_id"], project, identities["request_id"],
             PROJECTION_VERSION, config_json, config_hash, job["created_at"]),
        )
        cursor.execute(
            f"""SELECT project_id, config_hash FROM {self.repository.schema}.processing_runs
            WHERE id=%s""", (identities["processing_run_id"],),
        )
        recorded = cursor.fetchone()
        if (
            recorded is None or recorded["project_id"] != project
            or recorded["config_hash"] != config_hash
        ):
            raise RecipeObservationProjectionError("Reused processing-run identity conflicts.")
        cursor.execute(
            f"""INSERT INTO {self.repository.schema}.processing_run_targets
            (processing_run_id,project_id,asset_id,acquisition_run_id,
             source_checksum,source_size_bytes,created_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (processing_run_id,asset_id) DO NOTHING""",
            (identities["processing_run_id"], project, asset["id"], asset["run_id"],
             checksum, size_bytes, job["created_at"]),
        )
        cursor.execute(
            f"""INSERT INTO {self.repository.schema}.refinement_run_results
            (processing_run_id,project_id,asset_id,generation_id,created_at)
            VALUES (%s,%s,%s,%s,%s)
            ON CONFLICT (processing_run_id,asset_id) DO NOTHING""",
            (identities["processing_run_id"], project, asset["id"], reuse["generation_id"],
             job["created_at"]),
        )

    def _project_products(
        self,
        cursor,
        project: UUID,
        generation: UUID,
        checkpoint: Mapping[str, Any],
        products: list[Mapping[str, Any]],
    ) -> int:
        by_key = {str(item["product_key"]): item for item in products}
        images: list[tuple[int, Mapping[str, Any]]] = []
        for product in products:
            match = _REFINED_IMAGE.fullmatch(str(product["product_key"]))
            if match:
                images.append((int(match.group(1)), product))
        records: list[dict[str, Any]] = []
        for index, image_product in images:
            mask_product = by_key.get(f"refined/{index}/mask")
            if mask_product is None:
                raise RecipeObservationProjectionError(
                    f"Refined product {index} has no paired mask."
                )
            records.append(
                self._observation_record(
                    project, generation, checkpoint, index, image_product, mask_product, by_key
                )
            )
        for batch in self._projection_batches(records):
            observation_json = self._batch_json(batch)
            self._insert_projected_observations(cursor, observation_json)
            self._verify_projection_batch(cursor, observation_json)
        return len(images)

    def _observation_record(
        self,
        project: UUID,
        generation: UUID,
        checkpoint: Mapping[str, Any],
        index: int,
        image_product: Mapping[str, Any],
        mask_product: Mapping[str, Any],
        by_key: Mapping[str, Mapping[str, Any]],
    ) -> dict[str, Any]:
        metadata = dict(image_product.get("metadata") or {})
        mask_metadata = dict(mask_product.get("metadata") or {})
        if metadata != mask_metadata:
            raise RecipeObservationProjectionError("Refined image and mask metadata differ.")
        image_descriptor = self._descriptor(image_product, "refined image")
        mask_descriptor = self._descriptor(mask_product, "refined mask")
        bbox = self._bbox(metadata.get("bbox"), "bbox")
        crop_bbox = self._bbox(metadata.get("crop_bbox"), "crop_bbox")
        seed_index = metadata.get("seed_roi_index")
        if isinstance(seed_index, bool) or not isinstance(seed_index, int) or seed_index < 0:
            raise RecipeObservationProjectionError("Refined product seed_roi_index is invalid.")
        candidate_image = by_key.get(f"candidate/{seed_index}/image")
        candidate_mask = by_key.get(f"candidate/{seed_index}/mask")
        observation_id = projected_observation_id(project, checkpoint["job_id"], checkpoint["id"], index)
        # The refined product owns refinement_metadata. Detailed readers
        # rehydrate its legacy observation view by product ID, rather than
        # storing that potentially large JSON object for every projection.
        observation_metadata = {
            "projection": PROJECTION_VERSION,
            "recipe_checkpoint_id": str(checkpoint["id"]),
            "recipe_hash": checkpoint["recipe_hash"],
            "recipe_product_ids": {
                "roi": str(image_product["id"]),
                "mask": str(mask_product["id"]),
            },
            "recipe_product_keys": {
                "roi": image_product["product_key"],
                "mask": mask_product["product_key"],
            },
            "recipe_seed_product_ids": {
                "roi": None if candidate_image is None else str(candidate_image["id"]),
                "mask": None if candidate_mask is None else str(candidate_mask["id"]),
            },
            "seed_roi_index": seed_index,
            "source_seed_id": metadata.get("seed_id"),
        }
        values = {
            "area": metadata.get("area"),
            "perimeter": metadata.get("perimeter"),
            "major_axis_length": metadata.get("major_axis_length"),
            "minor_axis_length": metadata.get("minor_axis_length"),
            "centroid_x": metadata.get("centroid_x"),
            "centroid_y": metadata.get("centroid_y"),
            "major_axis_center_x": metadata.get("major_axis_center_x"),
            "major_axis_center_y": metadata.get("major_axis_center_y"),
            "major_axis_orientation_degrees": metadata.get("major_axis_orientation_degrees"),
            "major_axis_direction_degrees": metadata.get("major_axis_direction_degrees"),
            "min_gray_value": metadata.get("min_gray_value"),
            "mean_gray_value": metadata.get("mean_gray_value"),
        }
        return {
            "id": str(observation_id),
            "project_id": str(project),
            "generation_id": str(generation),
            "asset_id": str(checkpoint["asset_id"]),
            "acquisition_run_id": str(checkpoint["run_id"]),
            "frame_id": str(checkpoint["frame_id"]),
            "roi_index": str(index),
            "bbox_x": str(bbox[0]), "bbox_y": str(bbox[1]),
            "bbox_w": str(bbox[2]), "bbox_h": str(bbox[3]),
            "crop_bbox_x": str(crop_bbox[0]), "crop_bbox_y": str(crop_bbox[1]),
            "crop_bbox_w": str(crop_bbox[2]), "crop_bbox_h": str(crop_bbox[3]),
            **{name: None if value is None else str(value) for name, value in values.items()},
            "roi_payload_ref": image_descriptor["payload_ref"],
            "mask_payload_ref": mask_descriptor["payload_ref"],
            "roi_payload_bytes": self._optional_text(image_descriptor.get("payload_byte_count")),
            "mask_payload_bytes": self._optional_text(mask_descriptor.get("payload_byte_count")),
            "roi_encoding": image_descriptor["encoding"],
            "roi_format": image_descriptor["format"],
            "roi_dtype": image_descriptor["dtype"],
            "roi_shape_json": json.dumps(image_descriptor["shape"]),
            "mask_encoding": mask_descriptor["encoding"],
            "mask_format": mask_descriptor["format"],
            "mask_dtype": mask_descriptor["dtype"],
            "mask_shape_json": json.dumps(mask_descriptor["shape"]),
            "refinement_method": str(metadata.get("method") or "recipe_refinement"),
            "metadata_json": json.dumps(observation_metadata, sort_keys=True),
            "created_at": checkpoint["completed_at"].isoformat(),
        }

    @staticmethod
    def _optional_text(value: Any) -> str | None:
        return None if value is None else str(value)

    @staticmethod
    def _batch_json(records: list[dict[str, Any]]) -> str:
        return json.dumps(records, separators=(",", ":"), allow_nan=False)

    def _projection_batches(
        self, records: list[dict[str, Any]],
    ) -> list[list[dict[str, Any]]]:
        """Bound statement payloads while allowing one intrinsically large ROI record."""
        batches: list[list[dict[str, Any]]] = []
        batch: list[dict[str, Any]] = []
        batch_bytes = 2  # JSON list brackets.
        for record in records:
            record_bytes = len(self._batch_json([record]).encode("utf-8"))
            if batch and (
                len(batch) >= _PROJECTION_BATCH_MAX_ROWS
                or batch_bytes + record_bytes > _PROJECTION_BATCH_MAX_JSON_BYTES
            ):
                batches.append(batch)
                batch = []
                batch_bytes = 2
            batch.append(record)
            batch_bytes += record_bytes
        if batch:
            batches.append(batch)
        return batches

    def _insert_projected_observations(self, cursor, records_json: str) -> None:
        cursor.execute(
            f"""WITH source AS (
                SELECT * FROM jsonb_to_recordset(%s::jsonb) AS row(
                    id text, project_id text, generation_id text, asset_id text,
                    acquisition_run_id text, frame_id text,
                    roi_index text, bbox_x text, bbox_y text, bbox_w text, bbox_h text,
                    crop_bbox_x text, crop_bbox_y text, crop_bbox_w text, crop_bbox_h text,
                    area text, perimeter text, major_axis_length text, minor_axis_length text,
                    centroid_x text, centroid_y text, major_axis_center_x text,
                    major_axis_center_y text, major_axis_orientation_degrees text,
                    major_axis_direction_degrees text, min_gray_value text, mean_gray_value text,
                    roi_payload_ref text, mask_payload_ref text, roi_payload_bytes text,
                    mask_payload_bytes text, roi_encoding text, roi_format text, roi_dtype text,
                    roi_shape_json text, mask_encoding text, mask_format text, mask_dtype text,
                    mask_shape_json text, refinement_method text, metadata_json text, created_at text
                )
            )
            INSERT INTO {self.repository.schema}.versioned_refined_rois
                (id, project_id, generation_id, asset_id, acquisition_run_id,
                 frame_id, roi_index, bbox_x, bbox_y, bbox_w, bbox_h,
                 crop_bbox_x, crop_bbox_y, crop_bbox_w, crop_bbox_h,
                 area, perimeter, major_axis_length, minor_axis_length,
                 centroid_x, centroid_y, major_axis_center_x, major_axis_center_y,
                 major_axis_orientation_degrees, major_axis_direction_degrees,
                 min_gray_value, mean_gray_value, roi_payload_ref, mask_payload_ref,
                 roi_payload_bytes, mask_payload_bytes, roi_encoding, roi_format, roi_dtype,
                 roi_shape, mask_encoding, mask_format, mask_dtype, mask_shape,
                 refinement_method, metadata, created_at)
            SELECT id::uuid, project_id::uuid, generation_id::uuid, asset_id::uuid,
                   acquisition_run_id::uuid, frame_id::uuid,
                   roi_index::integer, bbox_x::integer, bbox_y::integer, bbox_w::integer,
                   bbox_h::integer, crop_bbox_x::integer, crop_bbox_y::integer,
                   crop_bbox_w::integer, crop_bbox_h::integer, area::double precision,
                   perimeter::double precision, major_axis_length::double precision,
                   minor_axis_length::double precision, centroid_x::double precision,
                   centroid_y::double precision, major_axis_center_x::double precision,
                   major_axis_center_y::double precision,
                   major_axis_orientation_degrees::double precision,
                   major_axis_direction_degrees::double precision, min_gray_value::integer,
                   mean_gray_value::double precision, roi_payload_ref, mask_payload_ref,
                   roi_payload_bytes::bigint, mask_payload_bytes::bigint,
                   roi_encoding, roi_format, roi_dtype, roi_shape_json::jsonb,
                   mask_encoding, mask_format, mask_dtype, mask_shape_json::jsonb,
                   refinement_method, metadata_json::jsonb, created_at::timestamptz
            FROM source
            ON CONFLICT (id) DO NOTHING""",
            (records_json,),
        )

    def _verify_projection_batch(
        self, cursor, observation_records_json: str,
    ) -> None:
        # Retrying an immutable checkpoint is safe only when every conflict is
        # the exact row this deterministic projection would have inserted.
        cursor.execute(
            f"""WITH observation_source AS (
                SELECT * FROM jsonb_to_recordset(%s::jsonb) AS row(
                    id text, project_id text, generation_id text, asset_id text,
                    acquisition_run_id text, frame_id text,
                    roi_index text, bbox_x text, bbox_y text, bbox_w text, bbox_h text,
                    crop_bbox_x text, crop_bbox_y text, crop_bbox_w text, crop_bbox_h text,
                    area text, perimeter text, major_axis_length text, minor_axis_length text,
                    centroid_x text, centroid_y text, major_axis_center_x text,
                    major_axis_center_y text, major_axis_orientation_degrees text,
                    major_axis_direction_degrees text, min_gray_value text, mean_gray_value text,
                    roi_payload_ref text, mask_payload_ref text, roi_payload_bytes text,
                    mask_payload_bytes text, roi_encoding text, roi_format text, roi_dtype text,
                    roi_shape_json text, mask_encoding text, mask_format text, mask_dtype text,
                    mask_shape_json text, refinement_method text, metadata_json text, created_at text
                )
            ), expected_observations AS (
                SELECT id::uuid AS id, project_id::uuid AS project_id,
                       generation_id::uuid AS generation_id, asset_id::uuid AS asset_id,
                       acquisition_run_id::uuid AS acquisition_run_id, frame_id::uuid AS frame_id,
                       roi_index::integer AS roi_index, bbox_x::integer AS bbox_x,
                       bbox_y::integer AS bbox_y, bbox_w::integer AS bbox_w,
                       bbox_h::integer AS bbox_h, crop_bbox_x::integer AS crop_bbox_x,
                       crop_bbox_y::integer AS crop_bbox_y, crop_bbox_w::integer AS crop_bbox_w,
                       crop_bbox_h::integer AS crop_bbox_h, area::double precision AS area,
                       perimeter::double precision AS perimeter,
                       major_axis_length::double precision AS major_axis_length,
                       minor_axis_length::double precision AS minor_axis_length,
                       centroid_x::double precision AS centroid_x,
                       centroid_y::double precision AS centroid_y,
                       major_axis_center_x::double precision AS major_axis_center_x,
                       major_axis_center_y::double precision AS major_axis_center_y,
                       major_axis_orientation_degrees::double precision AS major_axis_orientation_degrees,
                       major_axis_direction_degrees::double precision AS major_axis_direction_degrees,
                       min_gray_value::integer AS min_gray_value,
                       mean_gray_value::double precision AS mean_gray_value,
                       roi_payload_ref, mask_payload_ref, roi_payload_bytes::bigint AS roi_payload_bytes,
                       mask_payload_bytes::bigint AS mask_payload_bytes, roi_encoding, roi_format,
                       roi_dtype, roi_shape_json::jsonb AS roi_shape, mask_encoding, mask_format,
                       mask_dtype, mask_shape_json::jsonb AS mask_shape, refinement_method,
                       metadata_json::jsonb AS metadata, created_at::timestamptz AS created_at
                FROM observation_source
            )
            SELECT
                (SELECT count(*) FROM expected_observations expected
                 LEFT JOIN {self.repository.schema}.versioned_refined_rois actual
                   ON actual.id = expected.id
                 WHERE actual.id IS NULL OR actual.input_candidate_id IS NOT NULL OR ROW(
                       actual.project_id, actual.generation_id, actual.asset_id,
                       actual.acquisition_run_id, actual.frame_id,
                       actual.roi_index, actual.bbox_x, actual.bbox_y, actual.bbox_w, actual.bbox_h,
                       actual.crop_bbox_x, actual.crop_bbox_y, actual.crop_bbox_w, actual.crop_bbox_h,
                       actual.area, actual.perimeter, actual.major_axis_length, actual.minor_axis_length,
                       actual.centroid_x, actual.centroid_y, actual.major_axis_center_x,
                       actual.major_axis_center_y, actual.major_axis_orientation_degrees,
                       actual.major_axis_direction_degrees, actual.min_gray_value, actual.mean_gray_value,
                       actual.roi_payload_ref, actual.mask_payload_ref, actual.roi_payload_bytes,
                       actual.mask_payload_bytes, actual.roi_encoding, actual.roi_format,
                       actual.roi_dtype, actual.roi_shape, actual.mask_encoding, actual.mask_format,
                       actual.mask_dtype, actual.mask_shape, actual.refinement_method,
                       actual.metadata - 'recipe_legacy_input_id', actual.created_at
                 ) IS DISTINCT FROM ROW(
                       expected.project_id, expected.generation_id, expected.asset_id,
                       expected.acquisition_run_id, expected.frame_id,
                       expected.roi_index, expected.bbox_x, expected.bbox_y, expected.bbox_w, expected.bbox_h,
                       expected.crop_bbox_x, expected.crop_bbox_y, expected.crop_bbox_w, expected.crop_bbox_h,
                       expected.area, expected.perimeter, expected.major_axis_length, expected.minor_axis_length,
                       expected.centroid_x, expected.centroid_y, expected.major_axis_center_x,
                       expected.major_axis_center_y, expected.major_axis_orientation_degrees,
                       expected.major_axis_direction_degrees, expected.min_gray_value, expected.mean_gray_value,
                       expected.roi_payload_ref, expected.mask_payload_ref, expected.roi_payload_bytes,
                       expected.mask_payload_bytes, expected.roi_encoding, expected.roi_format,
                       expected.roi_dtype, expected.roi_shape, expected.mask_encoding, expected.mask_format,
                       expected.mask_dtype, expected.mask_shape, expected.refinement_method,
                       expected.metadata, expected.created_at
                 ))::bigint AS observation_conflicts""",
            (observation_records_json,),
        )
        result = cursor.fetchone()
        if (
            result is None
            or int(result["observation_conflicts"]) != 0
        ):
            raise RecipeObservationProjectionError(
                "Deterministic recipe observation identity conflicts with existing data."
            )

    @staticmethod
    def _descriptor(product: Mapping[str, Any], name: str) -> dict[str, Any]:
        descriptor = dict(product.get("descriptor") or {})
        required = {"payload_ref", "encoding", "format", "dtype", "shape", "byte_count", "sha256"}
        if not required.issubset(descriptor):
            raise RecipeObservationProjectionError(f"{name} descriptor is incomplete.")
        return descriptor

    @staticmethod
    def _validate_checkpoint_contracts(job: Mapping[str, Any], checkpoints: list[Mapping[str, Any]]) -> None:
        body = dict((job.get("payload") or {}).get("registered_preset_recipe") or {})
        preset = dict(body.get("preset") or {})
        expected_asset = str(job["asset_id"])
        expected_run = str(job["run_id"])
        recipe_hashes = {row["recipe_hash"] for row in checkpoints}
        generations = {row["generation_id"] for row in checkpoints}
        frame_ids: set[str] = set()
        if len(recipe_hashes) != 1 or recipe_hashes != {preset.get("config_hash")}:
            raise RecipeObservationProjectionError("Recipe checkpoint hashes do not match the frozen preset.")
        if len(generations) != 1:
            raise RecipeObservationProjectionError("Recipe checkpoints do not share one generation.")
        for checkpoint in checkpoints:
            binding = dict(checkpoint.get("input_binding") or {})
            metadata = dict(checkpoint.get("result_metadata") or {})
            frame_id = str(binding.get("frame_id"))
            if (
                str(binding.get("asset_id")) != expected_asset
                or str(binding.get("run_id")) != expected_run
                or frame_id in frame_ids
            ):
                raise RecipeObservationProjectionError("Recipe checkpoint source bindings are inconsistent.")
            frame_ids.add(frame_id)
            if (
                metadata.get("preset_revision_id") != preset.get("preset_revision_id")
                or metadata.get("settings") != preset.get("settings")
                or metadata.get("source_binding") != body.get("binding")
                or "roi_refinement" not in metadata.get("stages", [])
            ):
                raise RecipeObservationProjectionError("Recipe checkpoint metadata differs from its frozen job.")
            refined_count = (metadata.get("counts") or {}).get("refined_detection_count")
            if (
                isinstance(refined_count, bool)
                or not isinstance(refined_count, int)
                or refined_count < 0
                or refined_count != checkpoint.get("observation_count")
            ):
                raise RecipeObservationProjectionError("Recipe checkpoint refined counts are inconsistent.")

    @staticmethod
    def _bbox(value: Any, name: str) -> tuple[int, int, int, int]:
        if (
            not isinstance(value, (list, tuple))
            or len(value) != 4
            or any(isinstance(item, bool) or not isinstance(item, int) for item in value)
            or value[2] < 1
            or value[3] < 1
        ):
            raise RecipeObservationProjectionError(f"Refined product {name} is invalid.")
        return tuple(value)

    def _completion_counts(self, cursor, project: UUID, job_id: UUID) -> dict[str, int]:
        cursor.execute(
            f"""WITH checkpoints AS (
                    SELECT id, project_id, product_count
                    FROM {self.repository.schema}.processing_recipe_checkpoints
                    WHERE project_id = %s AND job_id = %s
                ), products AS (
                    SELECT product.product_key
                    FROM {self.repository.schema}.processing_recipe_logical_products product
                    JOIN checkpoints checkpoint
                      ON checkpoint.id = product.checkpoint_id
                     AND checkpoint.project_id = product.project_id
                )
                SELECT (SELECT count(*) FROM checkpoints)::bigint AS checkpoint_count,
                       (SELECT coalesce(sum(product_count), 0) FROM checkpoints)::bigint AS declared_product_count,
                       count(*)::bigint AS actual_product_count,
                       count(*) FILTER (WHERE product_key ~ '^refined/[0-9]+/image$')::bigint AS refined_image_count,
                       count(*) FILTER (WHERE product_key ~ '^refined/[0-9]+/mask$')::bigint AS refined_mask_count
                FROM products""",
            (project, job_id),
        )
        row = cursor.fetchone()
        cursor.execute(
            f"""SELECT count(*)::bigint AS projected_observation_count
            FROM {self.repository.schema}.versioned_refined_rois observations
            JOIN {self.repository.schema}.refinement_generations generations
              ON generations.id = observations.generation_id AND generations.project_id = observations.project_id
            WHERE generations.project_id = %s AND generations.job_id = %s
              AND observations.metadata->>'projection' = %s""",
            (project, job_id, PROJECTION_VERSION),
        )
        return {**row, **cursor.fetchone()}

    def _initialize_production(
        self,
        cursor,
        project: UUID,
        asset_id: UUID,
        generation_id: UUID,
        job: Mapping[str, Any],
    ) -> bool:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
            (f"{self.repository.schema}:production-refinement:{project}:{asset_id}",),
        )
        cursor.execute(
            f"""SELECT 1 FROM {self.repository.schema}.preferred_refinement_revisions
            WHERE project_id = %s AND asset_id = %s LIMIT 1""",
            (project, asset_id),
        )
        if cursor.fetchone() is not None:
            return False
        cursor.execute(
            f"""INSERT INTO {self.repository.schema}.preferred_refinement_revisions
            (project_id, asset_id, revision, generation_id, promoted_by,
             promoted_by_user_id, promotion_reason, promoted_at)
            VALUES (%s, %s, 1, %s, %s, %s, %s, COALESCE(%s, NOW()))""",
            (
                project, asset_id, generation_id,
                job.get("submitted_by_username") or "Pelagia recipe publication",
                job.get("submitted_by_user_id"), PRODUCTION_INITIALIZATION_REASON,
                job.get("finished_at"),
            ),
        )
        return True
