"""Durable, project-scoped frozen observation membership."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Any, Callable
from uuid import UUID

from .postgres import PostgresRepository, json_ready
from .refinement_generations import RefinementGenerationRepository


class ScientificSelectionConflict(ValueError):
    """A request identifier was reused with a different frozen intent."""


class ScientificSelectionCancelled(RuntimeError):
    """The durable freeze request was cancelled before snapshot publication."""


def _uuid(value: UUID | str, *, name: str) -> UUID:
    try:
        return UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a UUID.") from exc


def _canonical(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise ValueError("selection scope must contain finite JSON values.")
        return value
    if isinstance(value, Mapping):
        if not all(isinstance(key, str) for key in value):
            raise ValueError("selection scope object keys must be strings.")
        return {key: _canonical(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_canonical(item) for item in value]
    raise ValueError("selection scope must contain JSON values.")


def _intent(scope: Mapping[str, Any], mode: str, ids: Sequence[UUID], excluded: Sequence[UUID]) -> tuple[str, str]:
    canonical = _canonical(scope)
    payload = {"scope": canonical, "mode": mode, "observation_ids": [str(item) for item in ids], "exclude_ids": [str(item) for item in excluded]}
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return serialized, hashlib.sha256(b"pelagia-scientific-selection:v1\0" + serialized.encode()).hexdigest()


class ScientificSelectionRepository:
    """Materialize query membership in PostgreSQL instead of browser memory."""

    def __init__(self, repository: PostgresRepository) -> None:
        self.repository = repository

    def _freeze_history_in_cursor(self, cursor: Any, *, selection_id: UUID, project_id: UUID) -> None:
        """Snapshot complete visible histories without treating scientific time as commit time."""
        cursor.execute(f"""INSERT INTO {self.repository.schema}.scientific_selection_observation_history
            (selection_id,project_id,observation_id,kind,position,record_id,record_snapshot)
            SELECT selection_id,project_id,observation_id,kind,position,record_id,record_snapshot
            FROM (
              SELECT member.selection_id,member.project_id,member.observation_id,'annotation'::text AS kind,
                     row_number() OVER (PARTITION BY member.observation_id ORDER BY row.created_at,row.id)-1 AS position,
                     row.id AS record_id,to_jsonb(row) AS record_snapshot
                FROM {self.repository.schema}.scientific_selection_observations member
                JOIN {self.repository.schema}.roi_label_annotations row
                  ON row.project_id=member.project_id AND row.versioned_observation_id=member.observation_id
               WHERE member.selection_id=%s AND member.project_id=%s
              UNION ALL
              SELECT member.selection_id,member.project_id,member.observation_id,'review',
                     row_number() OVER (PARTITION BY member.observation_id ORDER BY row.created_at,row.id)-1,
                     row.id,to_jsonb(row)
                FROM {self.repository.schema}.scientific_selection_observations member
                JOIN {self.repository.schema}.observation_review_assertions row
                  ON row.project_id=member.project_id AND row.versioned_observation_id=member.observation_id
               WHERE member.selection_id=%s AND member.project_id=%s
              UNION ALL
              SELECT member.selection_id,member.project_id,member.observation_id,'tag',
                     row_number() OVER (PARTITION BY member.observation_id ORDER BY row.created_at,row.id)-1,
                     row.id,to_jsonb(row) || jsonb_build_object(
                       'concept',to_jsonb(concept),'parent_concept',to_jsonb(parent_concept))
                FROM {self.repository.schema}.scientific_selection_observations member
                JOIN {self.repository.schema}.observation_tag_assertions row
                  ON row.project_id=member.project_id AND row.versioned_observation_id=member.observation_id
                JOIN {self.repository.schema}.vocabulary_concepts concept
                  ON concept.id=row.concept_id AND concept.project_id=row.project_id
                LEFT JOIN {self.repository.schema}.vocabulary_concepts parent_concept
                  ON parent_concept.id=concept.parent_concept_id AND parent_concept.project_id=concept.project_id
               WHERE member.selection_id=%s AND member.project_id=%s
              UNION ALL
              SELECT member.selection_id,member.project_id,member.observation_id,'evidence',
                     row_number() OVER (PARTITION BY member.observation_id ORDER BY row.created_at,row.id)-1,
                     row.id,to_jsonb(row) || jsonb_build_object(
                       'inference_run',to_jsonb(run),'model_artifact',to_jsonb(artifact))
                FROM {self.repository.schema}.scientific_selection_observations member
                JOIN {self.repository.schema}.classification_evidence row
                  ON row.project_id=member.project_id AND row.versioned_observation_id=member.observation_id
                JOIN {self.repository.schema}.classification_inference_runs run
                  ON run.id=row.inference_run_id AND run.project_id=row.project_id
                LEFT JOIN {self.repository.schema}.model_artifacts artifact
                  ON artifact.id=run.model_artifact_id AND artifact.project_id=run.project_id
               WHERE member.selection_id=%s AND member.project_id=%s
            ) snapshot
            ON CONFLICT DO NOTHING""", (
                selection_id,project_id,selection_id,project_id,
                selection_id,project_id,selection_id,project_id,
            ))
        cursor.execute(f"""UPDATE {self.repository.schema}.scientific_selection_observations member
            SET history_snapshot_version='pelagia.frozen-roi-history.v1',
                payload_snapshot=jsonb_build_object(
                  'schema','pelagia.frozen-roi-payloads.v1',
                  'roi_payload_ref',rois.roi_payload_ref,
                  'mask_payload_ref',rois.mask_payload_ref,
                  'candidate_mask_payload_ref',coalesce(imported_candidate.payload_ref,local_candidate.descriptor->>'payload_ref'),
                  'recipe_product_descriptors',coalesce(
                    rois.metadata->'recipe_product_descriptors',
                    CASE WHEN recipe_roi.id IS NOT NULL AND recipe_mask.id IS NOT NULL
                              AND recipe_roi.checkpoint_id=recipe_mask.checkpoint_id
                              AND recipe_roi.checkpoint_id::text=rois.metadata->>'recipe_checkpoint_id'
                         THEN jsonb_build_object('roi',recipe_roi.descriptor,'mask',recipe_mask.descriptor)
                         ELSE '{{}}'::jsonb END))
            FROM {self.repository.schema}.versioned_refined_rois rois
            LEFT JOIN {self.repository.schema}.roi_interchange_items imported
              ON imported.observation_id=rois.id AND imported.project_id=rois.project_id
            LEFT JOIN {self.repository.schema}.roi_interchange_payloads imported_candidate
              ON imported_candidate.import_id=imported.import_id
             AND imported_candidate.project_id=imported.project_id
             AND imported_candidate.source_asset_id=imported.source_candidate_mask_asset_id
            LEFT JOIN LATERAL (
                SELECT {self.repository.schema}.refinement_candidate_mask_descriptor(
                    rois.project_id, rois.generation_id, rois.input_candidate_id, rois.metadata
                ) AS descriptor
            ) local_candidate ON true
            LEFT JOIN {self.repository.schema}.processing_recipe_logical_products recipe_roi
              ON recipe_roi.project_id=rois.project_id
             AND recipe_roi.id=CASE
               WHEN rois.metadata #>> '{{recipe_product_ids,roi}}' ~*
                    '^[0-9a-f]{{8}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{12}}$'
               THEN (rois.metadata #>> '{{recipe_product_ids,roi}}')::uuid END
            LEFT JOIN {self.repository.schema}.processing_recipe_logical_products recipe_mask
              ON recipe_mask.project_id=rois.project_id
             AND recipe_mask.id=CASE
               WHEN rois.metadata #>> '{{recipe_product_ids,mask}}' ~*
                    '^[0-9a-f]{{8}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{12}}$'
               THEN (rois.metadata #>> '{{recipe_product_ids,mask}}')::uuid END
            WHERE member.selection_id=%s AND member.project_id=%s
              AND rois.id=member.observation_id AND rois.project_id=member.project_id""", (selection_id, project_id))
        cursor.execute(f"""INSERT INTO {self.repository.schema}.scientific_selection_source_extension_records
            (selection_id,project_id,import_id,position,record_sha256)
            SELECT DISTINCT member.selection_id,member.project_id,source.import_id,record.position,
                   encode(digest(record.record::text,'sha256'),'hex')
              FROM {self.repository.schema}.scientific_selection_observations member
              JOIN {self.repository.schema}.roi_interchange_items source
                ON source.observation_id=member.observation_id AND source.project_id=member.project_id
              JOIN {self.repository.schema}.roi_interchange_extension_records record
                ON record.import_id=source.import_id AND record.project_id=source.project_id
               AND (record.graph_scope='dataset' OR record.source_item_id=source.source_item_id OR (
                 record.graph_scope='opaque_unscoped' AND NOT EXISTS (
                   SELECT 1 FROM {self.repository.schema}.roi_interchange_items cohort
                   WHERE cohort.import_id=source.import_id AND cohort.project_id=source.project_id
                     AND NOT EXISTS (
                       SELECT 1 FROM {self.repository.schema}.scientific_selection_observations selected
                       JOIN {self.repository.schema}.roi_interchange_items selected_source
                         ON selected_source.observation_id=selected.observation_id
                        AND selected_source.project_id=selected.project_id
                       WHERE selected.selection_id=member.selection_id
                         AND selected_source.import_id=cohort.import_id
                         AND selected_source.source_item_id=cohort.source_item_id))))
             WHERE member.selection_id=%s AND member.project_id=%s
            ON CONFLICT DO NOTHING""", (selection_id, project_id))
        cursor.execute(f"""INSERT INTO {self.repository.schema}.scientific_selection_source_payloads
            (selection_id,project_id,import_id,source_asset_id,payload_sha256)
            SELECT DISTINCT member.selection_id,member.project_id,source.import_id,payload.source_asset_id,
                   payload.payload_sha256
              FROM {self.repository.schema}.scientific_selection_observations member
              JOIN {self.repository.schema}.roi_interchange_items source
                ON source.observation_id=member.observation_id AND source.project_id=member.project_id
              JOIN {self.repository.schema}.roi_interchange_payloads payload
                ON payload.import_id=source.import_id AND payload.project_id=source.project_id
               AND (payload.graph_scope='dataset' OR payload.source_item_id=source.source_item_id OR (
                 payload.graph_scope='opaque_unscoped' AND NOT EXISTS (
                   SELECT 1 FROM {self.repository.schema}.roi_interchange_items cohort
                   WHERE cohort.import_id=source.import_id AND cohort.project_id=source.project_id
                     AND NOT EXISTS (
                       SELECT 1 FROM {self.repository.schema}.scientific_selection_observations selected
                       JOIN {self.repository.schema}.roi_interchange_items selected_source
                         ON selected_source.observation_id=selected.observation_id
                        AND selected_source.project_id=selected.project_id
                       WHERE selected.selection_id=member.selection_id
                         AND selected_source.import_id=cohort.import_id
                         AND selected_source.source_item_id=cohort.source_item_id))))
             WHERE member.selection_id=%s AND member.project_id=%s
            ON CONFLICT DO NOTHING""", (selection_id, project_id))

    def queue_freeze(self, *, project_id: UUID | str, owner_user_id: UUID | str | None, request_id: UUID | str, request: Mapping[str, Any]) -> dict[str, Any]:
        project = _uuid(project_id, name="project_id")
        owner = None if owner_user_id is None else _uuid(owner_user_id, name="owner_user_id")
        identifier = _uuid(request_id, name="request_id")
        serialized = json.dumps(_canonical(request), sort_keys=True, separators=(",", ":"), allow_nan=False)
        digest = hashlib.sha256(b"pelagia-selection-freeze:v1\0" + serialized.encode()).hexdigest()
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(f"""INSERT INTO {self.repository.schema}.scientific_selection_freeze_requests
                (project_id, owner_user_id, request_id, request, request_digest, status)
                VALUES (%s,%s,%s,%s::jsonb,%s,'queued') ON CONFLICT (project_id, owner_user_id, request_id) DO NOTHING RETURNING *""", (project, owner, identifier, serialized, digest))
            row = cursor.fetchone()
            if row is None:
                cursor.execute(f"SELECT * FROM {self.repository.schema}.scientific_selection_freeze_requests WHERE project_id=%s AND owner_user_id IS NOT DISTINCT FROM %s::uuid AND request_id=%s", (project, owner, identifier)); row=cursor.fetchone()
                if row is None or row["request_digest"] != digest: raise ScientificSelectionConflict("request_id was already used with different selection intent.")
            connection.commit(); return row

    def freeze_observations(
        self, *, project_id: UUID | str, owner_user_id: UUID | str | None, request_id: UUID | str,
        scope: Mapping[str, Any], observation_ids: Sequence[UUID | str] | None = None,
        exclude_ids: Sequence[UUID | str] | None = None, interactive: bool = True,
        on_backend_registered: Callable[[int, Any], None] | None = None,
        before_commit: Callable[[Any, dict[str, Any]], None] | None = None,
        before_history_snapshot: Callable[[], None] | None = None,
        backend_application_name: str | None = None,
    ) -> dict[str, Any]:
        project = _uuid(project_id, name="project_id")
        owner = None if owner_user_id is None else _uuid(owner_user_id, name="owner_user_id")
        request = _uuid(request_id, name="request_id")
        ids = sorted({_uuid(item, name="observation_ids item") for item in observation_ids or []}, key=str)
        excluded = sorted({_uuid(item, name="exclude_ids item") for item in exclude_ids or []}, key=str)
        if set(ids) & set(excluded):
            raise ValueError("observation_ids and exclude_ids must not overlap.")
        mode = "explicit" if observation_ids is not None else "matching"
        if mode == "explicit" and not ids:
            raise ValueError("observation_ids must contain at least one observation.")
        serialized, digest = _intent(scope, mode, ids, excluded)
        scope_json = json.dumps(_canonical(scope), sort_keys=True, separators=(",", ":"), allow_nan=False)
        excluded_json = json.dumps([str(item) for item in excluded], separators=(",", ":"))
        with self.repository.connect() as connection:
            with connection.cursor() as cursor:
                if on_backend_registered is not None:
                    if backend_application_name is None:
                        raise ValueError("A durable freeze backend requires an application name.")
                    cursor.execute(
                        "SELECT set_config('application_name', %s, false)",
                        (backend_application_name,),
                    )
                    cursor.execute(
                        """SELECT activity.pid, activity.backend_start
                        FROM pg_stat_activity activity
                        WHERE activity.pid = pg_backend_pid()"""
                    )
                    backend = cursor.fetchone()
                    if backend is None:  # pragma: no cover - PostgreSQL always exposes its own backend
                        raise RuntimeError("Selection freeze backend identity is unavailable.")
                    on_backend_registered(int(backend["pid"]), backend["backend_start"])
                    # Publish the actual backend identity before establishing
                    # the repeatable-read snapshot used by the freeze itself.
                    connection.commit()
                # Membership, histories, mutable catalog definitions, and
                # imported-source ledgers share one visibility boundary.
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                # Interactive selection freezes must fail clearly rather than
                # monopolize a request worker while a future job path is built.
                if interactive:
                    cursor.execute("SET LOCAL statement_timeout = '5s'")
                analysis_product_id = scope.get("analysis_product_id")
                if analysis_product_id is not None:
                    # Hold the active lifecycle revision through membership
                    # materialization. A concurrent thaw either waits for this
                    # exact snapshot to commit or wins first and makes the
                    # queued request fail; archived points are never silently
                    # re-evaluated as a live Review scope.
                    cursor.execute(
                        f"""SELECT product.id
                        FROM {self.repository.schema}.project_analysis_products product
                        JOIN {self.repository.schema}.project_finalizations finalization
                          ON finalization.id=product.finalization_id
                         AND finalization.project_id=product.project_id
                        JOIN {self.repository.schema}.project_asset_lifecycle lifecycle
                          ON lifecycle.project_id=product.project_id
                        WHERE product.id=%s AND product.project_id=%s
                          AND product.status='ready' AND finalization.status='ready'
                          AND lifecycle.state='finalized'
                          AND lifecycle.active_finalization_id=finalization.id
                        FOR SHARE OF product, finalization, lifecycle""",
                        (analysis_product_id, project),
                    )
                    if cursor.fetchone() is None:
                        raise ValueError(
                            "The analysis product is no longer active for this project."
                        )
                cursor.execute(
                    f"""INSERT INTO {self.repository.schema}.scientific_selections
                    (project_id, owner_user_id, request_id, entity_type, scope, requested_excluded_observation_ids,
                     requested_exclusion_count, scope_digest, selection_mode)
                    VALUES (%s, %s, %s, 'observation', %s::jsonb, %s::jsonb, %s, %s, %s)
                    ON CONFLICT (project_id, owner_user_id, request_id) DO NOTHING RETURNING id""",
                    (project, owner, request, scope_json, excluded_json, len(excluded), digest, mode),
                )
                created = cursor.fetchone()
                if created is None:
                    cursor.execute(f"""SELECT * FROM {self.repository.schema}.scientific_selections
                        WHERE project_id = %s AND owner_user_id IS NOT DISTINCT FROM %s::uuid AND request_id = %s FOR UPDATE""", (project, owner, request))
                    existing = cursor.fetchone()
                    if existing is None or existing["scope_digest"] != digest:
                        raise ScientificSelectionConflict("request_id was already used with different selection intent.")
                    if before_commit is not None:
                        before_commit(cursor, existing)
                    connection.commit()
                    return existing
                selection_id = created["id"]
                provenance: dict[str, Any] = {
                    "schema": "pelagia.scientific-selection-provenance.v1",
                }
                evidence_run_id = scope.get("evidence_source_run_id") or scope.get("inference_run_id")
                if evidence_run_id is not None:
                    cursor.execute(
                        f"""SELECT run.id AS inference_run_id, run.model_artifact_id,
                               run.model_selector, run.parameters, run.metadata AS run_metadata,
                               run.created_at, run.completed_at,
                               artifact.artifact_id AS oracle_artifact_id,
                               artifact.artifact_fingerprint, artifact.task,
                               artifact.architecture, artifact.contract_version,
                               artifact.metadata AS artifact_metadata
                        FROM {self.repository.schema}.classification_inference_runs run
                        LEFT JOIN {self.repository.schema}.model_artifacts artifact
                          ON artifact.id=run.model_artifact_id
                         AND artifact.project_id=run.project_id
                        WHERE run.id=%s AND run.project_id=%s""",
                        (evidence_run_id, project),
                    )
                    evidence_source = cursor.fetchone()
                    if evidence_source is None:
                        raise ValueError("The selected evidence source is unavailable in this project.")
                    provenance["evidence_source"] = json_ready(evidence_source)
                model_source_id = scope.get("model_source_id")
                if model_source_id is not None:
                    cursor.execute(
                        f"""SELECT artifact.id AS model_source_id,
                                   artifact.artifact_id AS oracle_artifact_id,
                                   artifact.artifact_fingerprint, artifact.task,
                                   artifact.architecture, artifact.contract_version,
                                   artifact.metadata AS artifact_metadata,
                                   coalesce(jsonb_agg(jsonb_build_object(
                                       'inference_run_id', run.id,
                                       'model_selector', run.model_selector,
                                       'parameters', run.parameters,
                                       'metadata', run.metadata,
                                       'created_at', run.created_at,
                                       'completed_at', run.completed_at
                                   ) ORDER BY coalesce(run.completed_at, run.created_at), run.id)
                                   FILTER (WHERE run.id IS NOT NULL), '[]'::jsonb) AS inference_runs
                            FROM {self.repository.schema}.model_artifacts artifact
                            LEFT JOIN {self.repository.schema}.classification_inference_runs run
                              ON run.model_artifact_id=artifact.id
                             AND run.project_id=artifact.project_id
                             AND run.evidence_kind=artifact.task
                             AND run.status='complete'
                            WHERE artifact.id=%s AND artifact.project_id=%s
                            GROUP BY artifact.id""",
                        (model_source_id, project),
                    )
                    model_source = cursor.fetchone()
                    if model_source is None:
                        raise ValueError("The selected model source is unavailable in this project.")
                    provenance["model_source"] = json_ready(model_source)
                if analysis_product_id is not None:
                    cursor.execute(
                        f"""SELECT product.id AS analysis_product_id, product.kind,
                               product.product_key, product.manifest AS product_manifest,
                               product.finalization_id,
                               finalization.lifecycle_revision,
                               finalization.manifest AS finalization_manifest
                        FROM {self.repository.schema}.project_analysis_products product
                        JOIN {self.repository.schema}.project_finalizations finalization
                          ON finalization.id=product.finalization_id
                         AND finalization.project_id=product.project_id
                        WHERE product.id=%s AND product.project_id=%s""",
                        (analysis_product_id, project),
                    )
                    analysis_source = cursor.fetchone()
                    if analysis_source is None:
                        raise ValueError("The selected analysis source is unavailable in this project.")
                    provenance["analysis_source"] = json_ready(analysis_source)
                cursor.execute(
                    f"""UPDATE {self.repository.schema}.scientific_selections
                    SET provenance_snapshot=%s::jsonb WHERE id=%s""",
                    (json.dumps(json_ready(provenance), sort_keys=True), selection_id),
                )
                generations = RefinementGenerationRepository(self.repository)
                if excluded:
                    cursor.execute(
                        f"SELECT count(*) AS count FROM {self.repository.schema}.versioned_refined_rois "
                        f"WHERE project_id = %s AND id = ANY(%s::uuid[]) AND (import_generation_id IS NULL OR EXISTS (SELECT 1 FROM {self.repository.schema}.roi_interchange_generations imported WHERE imported.id=versioned_refined_rois.import_generation_id AND imported.project_id=versioned_refined_rois.project_id AND imported.completed_at IS NOT NULL))", (project, excluded),
                    )
                    if cursor.fetchone()["count"] != len(excluded):
                        raise ValueError("One or more excluded observations are unavailable in this project.")
                if mode == "explicit":
                    cursor.execute(
                        f"""WITH boundary AS (
                          UPDATE {self.repository.schema}.scientific_selections
                          SET created_at = statement_timestamp() WHERE id = %s RETURNING id
                        )
                        INSERT INTO {self.repository.schema}.scientific_selection_observations
                        (selection_id, project_id, position, observation_id, generation_id,
                         annotation_id, annotation_snapshot, review_id, review_snapshot,
                         tag_assertion_ids, tag_assertion_snapshots, collection_membership_snapshot)
                        SELECT boundary.id, rois.project_id, row_number() OVER (ORDER BY rois.id) - 1, rois.id, rois.generation_id,
                               annotation.id, CASE WHEN annotation.id IS NOT NULL THEN jsonb_build_object(
                                 'id', annotation.id, 'label_id', annotation.label_id,
                                 'label_snapshot', annotation.label_snapshot,
                                 'label_name', coalesce(
                                   annotation.label_snapshot ->> 'display_name',
                                   annotation.label_snapshot ->> 'name',
                                   label.display_name, label.name),
                                 'status', annotation.status,
                                 'actor_user_id', annotation.actor_user_id, 'actor_username', annotation.actor_username,
                                 'method', annotation.method, 'parent_annotation_id', annotation.parent_annotation_id,
                                 'notes', annotation.notes, 'created_at', annotation.created_at) END,
                               review.id, CASE WHEN review.id IS NOT NULL THEN jsonb_build_object(
                                 'id', review.id, 'status', review.status,
                                 'actor_user_id', review.actor_user_id,
                                 'actor_username', review.actor_username,
                                 'parent_review_id', review.parent_review_id,
                                 'created_at', review.created_at) END,
                               coalesce(tags.assertion_ids, '[]'::jsonb),
                               coalesce(tags.assertion_snapshots, '[]'::jsonb),
                               coalesce(collections.memberships, '[]'::jsonb)
                        FROM {self.repository.schema}.versioned_refined_rois rois CROSS JOIN boundary
                        LEFT JOIN {self.repository.schema}.raw_assets asset
                          ON asset.id = rois.asset_id AND asset.project_id = rois.project_id
                        LEFT JOIN {self.repository.schema}.roi_label_annotations annotation
                          ON annotation.project_id = rois.project_id AND annotation.versioned_observation_id = rois.id AND annotation.is_current
                        LEFT JOIN {self.repository.schema}.classification_labels label
                          ON label.project_id = annotation.project_id AND label.id = annotation.label_id
                        LEFT JOIN {self.repository.schema}.observation_review_assertions review
                          ON review.project_id = rois.project_id AND review.versioned_observation_id = rois.id AND review.is_current
                        LEFT JOIN LATERAL (
                          SELECT jsonb_agg(tag.id ORDER BY tag.id) AS assertion_ids,
                                 jsonb_agg(jsonb_build_object(
                                   'id', tag.id, 'concept_id', tag.concept_id,
                                   'stable_concept_id', concept.stable_concept_id,
                                   'kind', concept.kind, 'name', concept.name,
                                   'display_name', concept.display_name,
                                   'actor_user_id', tag.actor_user_id,
                                   'actor_username', tag.actor_username,
                                   'parent_assertion_id', tag.parent_assertion_id,
                                   'operation_id', tag.operation_id,
                                   'created_at', tag.created_at
                                 ) ORDER BY tag.id) AS assertion_snapshots
                          FROM {self.repository.schema}.observation_tag_assertions tag
                          JOIN {self.repository.schema}.vocabulary_concepts concept
                            ON concept.id=tag.concept_id AND concept.project_id=tag.project_id
                          WHERE tag.project_id=rois.project_id
                            AND tag.versioned_observation_id=rois.id AND tag.is_current
                        ) tags ON true
                        LEFT JOIN LATERAL (
                          SELECT jsonb_agg(to_jsonb(member) || jsonb_build_object('name', catalog.name)
                            ORDER BY catalog.id) AS memberships
                          FROM {self.repository.schema}.review_collection_members member
                          JOIN {self.repository.schema}.review_collections catalog
                            ON catalog.id = member.collection_id AND catalog.project_id = member.project_id
                          WHERE member.project_id = rois.project_id AND member.versioned_observation_id = rois.id
                        ) collections ON true
                        WHERE rois.project_id = %s AND rois.id = ANY(%s::uuid[]) AND NOT rois.id = ANY(%s::uuid[])
                          AND (rois.import_generation_id IS NULL OR EXISTS (
                            SELECT 1 FROM {self.repository.schema}.roi_interchange_generations imported
                            WHERE imported.id=rois.import_generation_id AND imported.project_id=rois.project_id
                              AND imported.completed_at IS NOT NULL))""",
                        (selection_id, project, ids, excluded),
                    )
                    if cursor.rowcount != len(ids):
                        raise ValueError("One or more observations are unavailable in this project.")
                else:
                    source, conditions, params = generations._observation_scope(
                        project, scope.get("generation_id"), scope.get("run_id"), scope.get("asset_id"), scope.get("search"),
                        label_id=scope.get("label_id"), annotation_state=scope.get("annotation_state", "any"),
                        population=scope.get("population", "production"),
                        inference_run_id=scope.get("inference_run_id"),
                        evidence_source_run_id=scope.get("evidence_source_run_id"),
                        model_source_id=scope.get("model_source_id"),
                        plot_filters=scope.get("plot_filters", ()),
                        review_state=scope.get("review_state", "any"),
                        tag_ids_any=scope.get("tag_ids_any", ()),
                        tag_ids_all=scope.get("tag_ids_all", ()),
                        tag_ids_none=scope.get("tag_ids_none", ()),
                        evidence_state=scope.get("evidence_state", "any"),
                        confidence_min=scope.get("confidence_min"), confidence_max=scope.get("confidence_max"),
                        prototype_similarity_min=scope.get("prototype_similarity_min"),
                        prototype_similarity_max=scope.get("prototype_similarity_max"),
                        evidence_disagreement=bool(scope.get("evidence_disagreement", False)),
                        analysis_product_id=scope.get("analysis_product_id"),
                        analysis_cluster_labels=scope.get("analysis_cluster_labels", ()),
                        collection_id=scope.get("collection_id"),
                    )
                    method = scope.get("method")
                    if method:
                        conditions.append("rois.refinement_method = %s")
                        params.append(method)
                    cursor.execute(
                        f"""WITH boundary AS (
                          UPDATE {self.repository.schema}.scientific_selections
                          SET created_at = statement_timestamp() WHERE id = %s RETURNING id
                        )
                        INSERT INTO {self.repository.schema}.scientific_selection_observations
                        (selection_id, project_id, position, observation_id, generation_id,
                         annotation_id, annotation_snapshot, review_id, review_snapshot,
                         tag_assertion_ids, tag_assertion_snapshots, collection_membership_snapshot)
                        SELECT boundary.id, rois.project_id, row_number() OVER (ORDER BY rois.created_at, rois.id) - 1,
                               rois.id, rois.generation_id, annotation.id, CASE WHEN annotation.id IS NOT NULL THEN jsonb_build_object(
                                 'id', annotation.id, 'label_id', annotation.label_id,
                                 'label_snapshot', annotation.label_snapshot,
                                 'label_name', coalesce(
                                   annotation.label_snapshot ->> 'display_name',
                                   annotation.label_snapshot ->> 'name',
                                   label.display_name, label.name),
                                 'status', annotation.status,
                                 'actor_user_id', annotation.actor_user_id, 'actor_username', annotation.actor_username,
                                 'method', annotation.method, 'parent_annotation_id', annotation.parent_annotation_id,
                                 'notes', annotation.notes, 'created_at', annotation.created_at) END,
                               review.id, CASE WHEN review.id IS NOT NULL THEN jsonb_build_object(
                                 'id', review.id, 'status', review.status,
                                 'actor_user_id', review.actor_user_id,
                                 'actor_username', review.actor_username,
                                 'parent_review_id', review.parent_review_id,
                                 'created_at', review.created_at) END,
                               coalesce(tags.assertion_ids, '[]'::jsonb),
                               coalesce(tags.assertion_snapshots, '[]'::jsonb),
                               coalesce(collections.memberships, '[]'::jsonb)
                        FROM {source} CROSS JOIN boundary
                        LEFT JOIN {self.repository.schema}.raw_assets asset
                          ON asset.id = rois.asset_id AND asset.project_id = rois.project_id
                        LEFT JOIN {self.repository.schema}.roi_label_annotations annotation
                          ON annotation.project_id = rois.project_id AND annotation.versioned_observation_id = rois.id AND annotation.is_current
                        LEFT JOIN {self.repository.schema}.classification_labels label
                          ON label.project_id = annotation.project_id AND label.id = annotation.label_id
                        LEFT JOIN {self.repository.schema}.observation_review_assertions review
                          ON review.project_id = rois.project_id AND review.versioned_observation_id = rois.id AND review.is_current
                        LEFT JOIN LATERAL (
                          SELECT jsonb_agg(tag.id ORDER BY tag.id) AS assertion_ids,
                                 jsonb_agg(jsonb_build_object(
                                   'id', tag.id, 'concept_id', tag.concept_id,
                                   'stable_concept_id', concept.stable_concept_id,
                                   'kind', concept.kind, 'name', concept.name,
                                   'display_name', concept.display_name,
                                   'actor_user_id', tag.actor_user_id,
                                   'actor_username', tag.actor_username,
                                   'parent_assertion_id', tag.parent_assertion_id,
                                   'operation_id', tag.operation_id,
                                   'created_at', tag.created_at
                                 ) ORDER BY tag.id) AS assertion_snapshots
                          FROM {self.repository.schema}.observation_tag_assertions tag
                          JOIN {self.repository.schema}.vocabulary_concepts concept
                            ON concept.id=tag.concept_id AND concept.project_id=tag.project_id
                          WHERE tag.project_id=rois.project_id
                            AND tag.versioned_observation_id=rois.id AND tag.is_current
                        ) tags ON true
                        LEFT JOIN LATERAL (
                          SELECT jsonb_agg(to_jsonb(member) || jsonb_build_object('name', catalog.name)
                            ORDER BY catalog.id) AS memberships
                          FROM {self.repository.schema}.review_collection_members member
                          JOIN {self.repository.schema}.review_collections catalog
                            ON catalog.id = member.collection_id AND catalog.project_id = member.project_id
                          WHERE member.project_id = rois.project_id AND member.versioned_observation_id = rois.id
                        ) collections ON true
                        WHERE {' AND '.join(conditions)} AND NOT rois.id = ANY(%s::uuid[])""",
                        [selection_id, *params, excluded],
                    )
                if before_history_snapshot is not None:
                    before_history_snapshot()
                self._freeze_history_in_cursor(cursor, selection_id=selection_id, project_id=project)
                cursor.execute(f"""UPDATE {self.repository.schema}.scientific_selections SET member_count =
                    (SELECT count(*) FROM {self.repository.schema}.scientific_selection_observations WHERE selection_id = %s)
                    WHERE id = %s RETURNING *""", (selection_id, selection_id))
                row = cursor.fetchone()
                if before_commit is not None:
                    before_commit(cursor, row)
            connection.commit()
        return row

    def get(self, selection_id: UUID | str, *, project_id: UUID | str, owner_user_id: UUID | str | None) -> dict[str, Any] | None:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(f"""SELECT * FROM {self.repository.schema}.scientific_selections
                WHERE id = %s AND project_id = %s AND owner_user_id IS NOT DISTINCT FROM %s::uuid""", (_uuid(selection_id, name="selection_id"), _uuid(project_id, name="project_id"), None if owner_user_id is None else _uuid(owner_user_id, name="owner_user_id")))
            return cursor.fetchone()

    def list(self, *, project_id: UUID | str, owner_user_id: UUID | str | None, after_id: UUID | str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        if not 1 <= limit <= 101:
            raise ValueError("limit must be between 1 and 101.")
        after = None if after_id is None else _uuid(after_id, name="after_id")
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(f"""SELECT * FROM {self.repository.schema}.scientific_selections
                WHERE project_id = %s AND owner_user_id IS NOT DISTINCT FROM %s::uuid AND (%s::uuid IS NULL OR id < %s::uuid)
                ORDER BY id DESC LIMIT %s""", (_uuid(project_id, name="project_id"), None if owner_user_id is None else _uuid(owner_user_id, name="owner_user_id"), after, after, limit))
            return cursor.fetchall()

    def list_items(self, selection_id: UUID | str, *, project_id: UUID | str, owner_user_id: UUID | str | None, after_position: int | None, limit: int) -> list[dict[str, Any]] | None:
        selection = self.get(selection_id, project_id=project_id, owner_user_id=owner_user_id)
        if selection is None:
            return None
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(f"""SELECT position, observation_id, generation_id,
                       annotation_id, annotation_snapshot, review_id, review_snapshot,
                       tag_assertion_ids, tag_assertion_snapshots, collection_membership_snapshot,
                       history_snapshot_version, payload_snapshot
                FROM {self.repository.schema}.scientific_selection_observations
                WHERE selection_id = %s AND project_id = %s AND (%s::bigint IS NULL OR position > %s)
                ORDER BY position LIMIT %s""", (selection["id"], _uuid(project_id, name="project_id"), after_position, after_position, limit))
            return cursor.fetchall()
