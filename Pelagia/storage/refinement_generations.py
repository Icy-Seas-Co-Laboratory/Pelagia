"""Immutable persistence for versioned ROI-refinement outputs.

The processing-run submission service owns creation of a generation and its
frozen input rows. This repository reads those inputs and lets a worker publish
the resulting scientific products under its durable job lease.
"""

from __future__ import annotations

from .blob_store import project_hot_store

import json
import math
import sys
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any, Sequence
from uuid import UUID

from ..domain import DetectionRecord
from ..processing.roi_codec import roi_plane_index
from ..utils.serialization import json_ready
from .observation_visibility import visible_observation_sql
from .postgres import PostgresRepository
from .preset_ml_result_spool import restore_raw_results


VERSIONED_REFINEMENT_STAGE = "versioned_roi_refinement"

# Keep the Review geometry predicates, bounds probe and migration expressions
# textually aligned so the PostgreSQL planner can match expression indexes.
_BBOX_AREA_SQL = "rois.bbox_w::double precision * rois.bbox_h::double precision"
_ASPECT_RATIO_SQL = "rois.bbox_w::double precision / NULLIF(rois.bbox_h, 0)::double precision"
_BBOX_GEOMETRY_PRESENT_SQL = "rois.bbox_w > 0 AND rois.bbox_h > 0"
_SQRT_FLOAT_LIMIT = math.sqrt(sys.float_info.max)


@dataclass(frozen=True, slots=True)
class PreparedRefinementOutput:
    """Payload-addressed output retained without its potentially large bytes."""

    candidate_id: UUID
    record: DetectionRecord
    roi_payload_bytes: int | None
    mask_payload_bytes: int | None


def _uuid(value: UUID | str, *, name: str) -> UUID:
    try:
        return UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a UUID.") from exc


class RefinementGenerationRepository:
    """Read frozen inputs and atomically publish immutable refinement outputs."""

    def __init__(self, repository: PostgresRepository) -> None:
        self.repository = repository

    def get(self, generation_id: UUID | str, *, project_id: UUID | str) -> dict[str, Any] | None:
        generation = _uuid(generation_id, name="generation_id")
        project = _uuid(project_id, name="project_id")
        with self.repository.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""SELECT generations.*, jobs.status AS job_status
                    FROM {self.repository.schema}.refinement_generations generations
                    LEFT JOIN {self.repository.schema}.processing_jobs jobs
                      ON jobs.id = generations.job_id AND jobs.project_id = generations.project_id
                    WHERE generations.id = %s AND generations.project_id = %s""",
                    (generation, project),
                )
                row = cursor.fetchone()
                if row is not None:
                    return row
                cursor.execute(
                    f"""SELECT generation.*, NULL::uuid AS asset_id,
                        NULL::uuid AS processing_run_id, jobs.status AS job_status
                    FROM {self.repository.schema}.roi_interchange_generations generation
                    LEFT JOIN {self.repository.schema}.processing_jobs jobs
                      ON jobs.id = generation.job_id AND jobs.project_id = generation.project_id
                    WHERE generation.id = %s AND generation.project_id = %s""",
                    (generation, project),
                )
                return cursor.fetchone()

    def list_for_run(self, run_id: UUID | str, *, project_id: UUID | str) -> list[dict[str, Any]]:
        run = _uuid(run_id, name="processing_run_id")
        project = _uuid(project_id, name="project_id")
        with self.repository.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""SELECT generations.*, jobs.status AS job_status
                    FROM {self.repository.schema}.refinement_generations generations
                    JOIN {self.repository.schema}.refinement_run_results results
                      ON results.generation_id = generations.id
                     AND results.project_id = generations.project_id
                    LEFT JOIN {self.repository.schema}.processing_jobs jobs
                      ON jobs.id = generations.job_id AND jobs.project_id = generations.project_id
                    WHERE results.processing_run_id = %s AND results.project_id = %s
                    ORDER BY generations.created_at, generations.id""",
                    (run, project),
                )
                return cursor.fetchall()

    def get_input_rows(
        self,
        generation_id: UUID | str,
        *,
        project_id: UUID | str,
        job_id: UUID | str | None = None,
    ) -> list[dict[str, Any]]:
        generation = _uuid(generation_id, name="generation_id")
        project = _uuid(project_id, name="project_id")
        job = None if job_id is None else _uuid(job_id, name="job_id")
        with self.repository.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""SELECT inputs.*
                    FROM {self.repository.schema}.refinement_generation_inputs inputs
                    JOIN {self.repository.schema}.refinement_generations generations
                      ON generations.id = inputs.generation_id
                     AND generations.project_id = inputs.project_id
                    WHERE inputs.generation_id = %s AND inputs.project_id = %s
                      AND (%s::uuid IS NULL OR generations.job_id = %s::uuid)
                    ORDER BY inputs.frame_id, inputs.candidate_id""",
                    (generation, project, job, job),
                )
                rows = cursor.fetchall()
        expanded = []
        for row in rows:
            record = dict(row["record"])
            record.update(
                id=str(row["candidate_id"]),
                frame_id=str(row["frame_id"]),
                roi_payload=None,
                mask_payload=None,
                roi_payload_ref=row["roi_payload_ref"],
                mask_payload_ref=row.get("mask_payload_ref"),
            )
            expanded.append({**row, "record": record})
        return expanded

    def publish(
        self,
        *,
        generation_id: UUID | str,
        project_id: UUID | str,
        job_id: UUID | str,
        worker_id: str,
        lease_token: UUID | str,
        outputs: Sequence[tuple[UUID | str, DetectionRecord]],
    ) -> list[UUID]:
        """Publish payload-backed products only while the job lease is current."""
        generation = _uuid(generation_id, name="generation_id")
        project = _uuid(project_id, name="project_id")
        job = _uuid(job_id, name="job_id")
        lease = _uuid(lease_token, name="lease_token")
        normalized = [(_uuid(candidate_id, name="candidate_id"), output) for candidate_id, output in outputs]
        identities = [(candidate_id, int(output.roi_index)) for candidate_id, output in normalized]
        if len(set(identities)) != len(identities):
            raise ValueError("Each output candidate and ROI index must be unique.")

        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT completed_at FROM {self.repository.schema}.refinement_generations
                WHERE id = %s AND project_id = %s AND job_id = %s""",
                (generation, project, job),
            )
            expected = cursor.fetchone()
            if expected is None:
                raise ValueError("Generation is unavailable for this refinement job.")
            if expected["completed_at"] is not None:
                return self._published_ids(cursor, generation, project, identities)

        prepared = self.prepare_outputs(normalized, project_id=project)
        return self.publish_prepared(
            generation_id=generation,
            project_id=project,
            job_id=job,
            worker_id=worker_id,
            lease_token=lease,
            outputs=prepared,
        )

    def prepare_outputs(
        self,
        outputs: Sequence[tuple[UUID | str, DetectionRecord]],
        *, project_id: UUID | str,
    ) -> list[PreparedRefinementOutput]:
        """Store and verify one bounded output batch, then release its bytes."""
        normalized = [(_uuid(candidate_id, name="candidate_id"), output) for candidate_id, output in outputs]
        sizes = [
            (
                None if output.roi_payload is None else len(output.roi_payload),
                None if output.mask_payload is None else len(output.mask_payload),
            )
            for _, output in normalized
        ]
        stored = self._store_payloads(normalized, project_hot_store(self.repository, str(project_id)))
        return [
            PreparedRefinementOutput(
                candidate_id=candidate_id,
                record=replace(output, roi_payload=None, mask_payload=None),
                roi_payload_bytes=roi_bytes,
                mask_payload_bytes=mask_bytes,
            )
            for (candidate_id, output), (roi_bytes, mask_bytes) in zip(stored, sizes, strict=True)
        ]

    def publish_prepared(
        self,
        *,
        generation_id: UUID | str,
        project_id: UUID | str,
        job_id: UUID | str,
        worker_id: str,
        lease_token: UUID | str,
        outputs: Sequence[PreparedRefinementOutput],
    ) -> list[UUID]:
        """Atomically publish a complete set of already payload-addressed rows."""
        generation = _uuid(generation_id, name="generation_id")
        project = _uuid(project_id, name="project_id")
        job = _uuid(job_id, name="job_id")
        lease = _uuid(lease_token, name="lease_token")
        normalized = [
            replace(output, candidate_id=_uuid(output.candidate_id, name="candidate_id"))
            for output in outputs
        ]
        if any(output.record.roi_payload is not None or output.record.mask_payload is not None for output in normalized):
            raise ValueError("Prepared refinement outputs must not retain payload bytes.")
        identities = [
            (output.candidate_id, int(output.record.roi_index)) for output in normalized
        ]
        if len(set(identities)) != len(identities):
            raise ValueError("Each output candidate and ROI index must be unique.")

        with self.repository.connect() as connection:
            with connection.cursor() as cursor:
                self.repository._assert_refinement_publication_claim(
                    cursor,
                    job_id=str(job),
                    project_id=str(project),
                    worker_id=worker_id,
                    lease_token=str(lease),
                    stage=VERSIONED_REFINEMENT_STAGE,
                )
                cursor.execute(
                    f"""SELECT asset_id, job_id, completed_at
                    FROM {self.repository.schema}.refinement_generations
                    WHERE id = %s AND project_id = %s FOR NO KEY UPDATE""",
                    (generation, project),
                )
                generation_row = cursor.fetchone()
                if generation_row is None or generation_row["job_id"] != job:
                    raise ValueError("Generation is unavailable for this refinement job.")
                if generation_row["completed_at"] is not None:
                    return self._published_ids(cursor, generation, project, identities)
                cursor.execute(
                    f"""SELECT candidate_id, record
                    FROM {self.repository.schema}.refinement_generation_inputs
                    WHERE generation_id = %s AND project_id = %s FOR KEY SHARE""",
                    (generation, project),
                )
                inputs = {row["candidate_id"]: row for row in cursor.fetchall()}
                output_candidates = {output.candidate_id for output in normalized}
                if output_candidates != set(inputs) or len(normalized) != len(inputs):
                    raise ValueError(
                        "Identity refinement publication requires exactly one output for every frozen input."
                    )
                for prepared in normalized:
                    candidate_id, output = prepared.candidate_id, prepared.record
                    input_record = dict(inputs[candidate_id]["record"])
                    if str(input_record["frame_id"]) != str(output.frame_id) or str(input_record["run_id"]) != str(output.run_id):
                        raise ValueError("Output frame or acquisition run differs from the frozen input.")
                    if int(input_record["roi_index"]) != int(output.roi_index):
                        raise ValueError("Output ROI index differs from the frozen identity input.")
                for prepared in normalized:
                    candidate_id, output = prepared.candidate_id, prepared.record
                    cursor.execute(
                        self._insert_sql(),
                        self._output_parameters(
                            generation, project, generation_row["asset_id"], candidate_id, output,
                            roi_payload_bytes=prepared.roi_payload_bytes,
                            mask_payload_bytes=prepared.mask_payload_bytes,
                        ),
                    )
                published = self._published_ids(cursor, generation, project, identities)
                cursor.execute(
                    f"""UPDATE {self.repository.schema}.refinement_generations
                    SET completed_at = COALESCE(completed_at, NOW())
                    WHERE id = %s AND project_id = %s""",
                    (generation, project),
                )
            connection.commit()
        return published

    def get_output(
        self, output_id: UUID | str, *, project_id: UUID | str, include_context: bool = False,
        inference_run_id: UUID | str | None = None, model_source_id: UUID | str | None = None,
    ) -> dict[str, Any] | None:
        output = _uuid(output_id, name="output_id")
        project = _uuid(project_id, name="project_id")
        schema = self.repository.schema
        columns = f"""rois.*,
            {schema}.refinement_candidate_identity(rois.input_candidate_id, rois.metadata) AS candidate_detection_id,
            {self._model_evidence_projection(detail=include_context)}"""
        joins = self._model_evidence_join(inference_run_id, model_source_id)
        if include_context:
            columns += f", coalesce(asset.filename, rois.metadata->>'source_filename', rois.metadata->>'external_item_id', 'Imported ROI') AS asset_filename, {self._current_annotation_projection()}"
            columns += ", latest_model_evidence.ml_claim_id, latest_model_evidence.oracle_result AS archived_result"
            joins += f""" LEFT JOIN {schema}.raw_assets AS asset
                ON asset.id = rois.asset_id AND asset.project_id = rois.project_id
                {self._current_annotation_joins()}"""
        with self.repository.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"SELECT {columns} FROM {schema}.versioned_refined_rois AS rois {joins} "
                    f"WHERE rois.id = %s AND rois.project_id = %s AND {visible_observation_sql(schema)}",
                    [*self._model_evidence_source_params(inference_run_id, model_source_id), output, project],
                )
                row = cursor.fetchone()
                if row is not None and include_context:
                    reference = row.pop("archived_result")
                    claim_id = row.pop("ml_claim_id")
                    historical_archive = (
                        reference.get("pelagia_historical_raw_archive")
                        if isinstance(reference, Mapping)
                        else None
                    )
                    if row["model_evidence"] and (claim_id or isinstance(historical_archive, Mapping)):
                        evidence = row["model_evidence"]
                        archived = {"oracle_result": reference, "ml_claim_id": claim_id,
                                    "inference_run_id": evidence["inference_run_id"]}
                        restore_raw_results(cursor, schema, str(project), [archived])
                        evidence["probabilities"] = archived["probabilities"]
                        full_packet = archived.get("evidence_packet")
                        full_evidence = (
                            full_packet.get("evidence", full_packet)
                            if isinstance(full_packet, Mapping)
                            else None
                        )
                        if (
                            isinstance(full_evidence, Mapping)
                            and ("prototype" in full_evidence or "knn" in full_evidence)
                        ):
                            evidence["evidence"] = dict(full_evidence)
                        # Gallery results carry just the prototype summary. The detail
                        # view can restore the complete vector from the archived output.
                        summary = (evidence.get("evidence") or {}).get("prototype")
                        raw = (archived["oracle_result"].get("output") or {}).get("prototype_similarity")
                        if isinstance(summary, dict) and isinstance(raw, dict) and "similarities" in raw:
                            summary.setdefault("similarities", raw["similarities"])
                if row is not None:
                    self._hydrate_recipe_product_descriptors(cursor, project, [row])
        return row

    def list_outputs(
        self,
        generation_id: UUID | str,
        *,
        project_id: UUID | str,
        after_id: UUID | str | None = None,
        limit: int = 100,
        include_recipe_seeds: bool = False,
    ) -> list[dict[str, Any]]:
        generation = _uuid(generation_id, name="generation_id")
        project = _uuid(project_id, name="project_id")
        after = None if after_id is None else _uuid(after_id, name="after_id")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 250:
            raise ValueError("limit must be between 1 and 250.")
        seed_columns = ""
        if include_recipe_seeds:
            seed_columns = f"""
                {self.repository.schema}.recipe_seed_descriptor(rois.project_id, rois.metadata, 'roi') AS seed_roi,
                {self.repository.schema}.recipe_seed_descriptor(rois.project_id, rois.metadata, 'mask') AS seed_mask,
            """
        with self.repository.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""SELECT rois.id, rois.project_id, rois.generation_id, rois.asset_id,
                               rois.input_candidate_id, rois.import_generation_id,
                               {self.repository.schema}.refinement_candidate_identity(rois.input_candidate_id, rois.metadata) AS candidate_detection_id,
                               rois.acquisition_run_id, rois.frame_id, rois.roi_index,
                               rois.bbox_x, rois.bbox_y, rois.bbox_w, rois.bbox_h,
                               rois.crop_bbox_x, rois.crop_bbox_y, rois.crop_bbox_w, rois.crop_bbox_h,
                               rois.area, rois.perimeter, rois.major_axis_length, rois.minor_axis_length,
                               rois.centroid_x, rois.centroid_y, rois.major_axis_center_x, rois.major_axis_center_y,
                               rois.major_axis_orientation_degrees, rois.major_axis_direction_degrees,
                               rois.min_gray_value, rois.mean_gray_value, rois.roi_payload_ref, rois.mask_payload_ref,
                               rois.roi_payload_bytes, rois.mask_payload_bytes, rois.roi_encoding, rois.roi_format,
                               rois.roi_dtype, rois.roi_shape, rois.mask_encoding, rois.mask_format, rois.mask_dtype,
                               rois.mask_shape, rois.refinement_method, rois.metadata, rois.created_at,
                               {seed_columns}
                               {self._model_evidence_projection()}
                    FROM {self.repository.schema}.versioned_refined_rois rois
                    {self._model_evidence_join()}
                    WHERE rois.generation_id = %s AND rois.project_id = %s
                      AND {visible_observation_sql(self.repository.schema)}
                      AND (%s::uuid IS NULL OR rois.id > %s::uuid)
                    ORDER BY rois.id LIMIT %s""",
                    (*self._model_evidence_source_params(None, None), generation, project, after, after, limit),
                )
                rows = cursor.fetchall()
                self._hydrate_recipe_product_descriptors(cursor, project, rows)
                return rows

    def _hydrate_recipe_product_descriptors(
        self, cursor, project_id: UUID, outputs: Sequence[dict[str, Any]],
    ) -> None:
        """Restore compacted legacy projection metadata from immutable products.

        Projection metadata stores product IDs rather than a second copy of
        product descriptors and refinement result metadata. This read-time
        adapter keeps detailed-output callers compatible while leaving broad
        Review result paths free of product joins and large JSON response
        fields.
        """
        requested: dict[
            UUID,
            tuple[UUID | None, str | None, list[tuple[dict[str, Any], str, bool, bool]]],
        ] = {}
        for output in outputs:
            metadata = output.get("metadata")
            if not isinstance(metadata, Mapping):
                continue
            ids = metadata.get("recipe_product_ids")
            keys = metadata.get("recipe_product_keys")
            if not isinstance(ids, Mapping):
                continue
            descriptors = metadata.get("recipe_product_descriptors")
            checkpoint = metadata.get("recipe_checkpoint_id")
            try:
                checkpoint_id = None if checkpoint is None else UUID(str(checkpoint))
            except (TypeError, ValueError):
                continue
            for kind in ("roi", "mask"):
                needs_descriptor = not (
                    isinstance(descriptors, Mapping) and isinstance(descriptors.get(kind), Mapping)
                )
                # This used to be copied from the refined ROI product into
                # every observation. Its absence marks the compact form;
                # retain any historical value verbatim rather than replacing it.
                needs_result_metadata = kind == "roi" and "recipe_result_metadata" not in metadata
                if not needs_descriptor and not needs_result_metadata:
                    continue
                try:
                    product_id = UUID(str(ids[kind]))
                except (KeyError, TypeError, ValueError):
                    continue
                product_key = keys.get(kind) if isinstance(keys, Mapping) else None
                if product_key is not None and not isinstance(product_key, str):
                    continue
                expected_checkpoint, expected_key, targets = requested.setdefault(
                    product_id, (checkpoint_id, product_key, []),
                )
                if expected_checkpoint != checkpoint_id or expected_key != product_key:
                    continue
                targets.append((output, kind, needs_descriptor, needs_result_metadata))
        if not requested:
            return
        cursor.execute(
            f"""SELECT id, checkpoint_id, product_key, descriptor, metadata
                FROM {self.repository.schema}.processing_recipe_logical_products
                WHERE project_id = %s AND id = ANY(%s::uuid[])""",
            (project_id, list(requested)),
        )
        products = {row["id"]: row for row in cursor.fetchall()}
        for product_id, (checkpoint_id, expected_key, targets) in requested.items():
            product = products.get(product_id)
            if (
                product is None
                or (checkpoint_id is not None and product["checkpoint_id"] != checkpoint_id)
                or (expected_key is not None and product["product_key"] != expected_key)
            ):
                continue
            for output, kind, needs_descriptor, needs_result_metadata in targets:
                if needs_descriptor and not isinstance(product["descriptor"], Mapping):
                    continue
                metadata = dict(output["metadata"])
                if needs_descriptor:
                    descriptors = dict(metadata.get("recipe_product_descriptors") or {})
                    descriptors[kind] = dict(product["descriptor"])
                    metadata["recipe_product_descriptors"] = descriptors
                if needs_result_metadata:
                    product_metadata = product.get("metadata")
                    refinement_metadata = (
                        product_metadata.get("refinement_metadata")
                        if isinstance(product_metadata, Mapping)
                        else None
                    )
                    metadata["recipe_result_metadata"] = (
                        dict(refinement_metadata)
                        if isinstance(refinement_metadata, Mapping)
                        else {}
                    )
                output["metadata"] = metadata

    def query_outputs(
        self,
        *,
        project_id: UUID | str,
        generation_id: UUID | str | None = None,
        run_id: UUID | str | None = None,
        inference_run_id: UUID | str | None = None,
        asset_id: UUID | str | None = None,
        search: str | None = None,
        method: str | None = None,
        label_id: UUID | None = None,
        annotation_state: str = "any",
        population: str = "production",
        sort: str = "recorded",
        direction: str | None = None,
        random_seed: int = 0,
        after: tuple[Any, UUID] | None = None,
        evidence_source_run_id: UUID | str | None = None,
        model_source_id: UUID | str | None = None,
        plot_filters: Sequence[dict[str, Any]] = (),
        review_state: str = "any",
        tag_ids_any: Sequence[UUID] = (), tag_ids_all: Sequence[UUID] = (), tag_ids_none: Sequence[UUID] = (),
        evidence_state: str = "any", confidence_min: float | None = None, confidence_max: float | None = None,
        prototype_similarity_min: float | None = None, prototype_similarity_max: float | None = None,
        evidence_disagreement: bool = False,
        analysis_product_id: UUID | str | None = None, analysis_cluster_labels: Sequence[int] = (),
        collection_id: UUID | str | None = None,
        candidate_observation_ids: Sequence[UUID | str] = (),
        limit: int = 100,
        statement_timeout_ms: int | None = None,
        area_window: bool = False,
    ) -> list[dict[str, Any]]:
        """List exact historical, preferred Production, or completed retained results.

        The caller validates the scope itself. Retained scope preserves every
        completed generation; it never infers or mutates a Production preference.
        """
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 251:
            raise ValueError("limit must be between 1 and 251.")
        if sort not in {"recorded", "area", "image_area", "source", "method", "annotation", "ml_label", "ml_confidence", "prototype_similarity", "random"}:
            raise ValueError("Unknown observation sort.")
        if direction is None:
            direction = "desc" if sort in {"area", "image_area"} else "asc"
        if direction not in {"asc", "desc"}:
            raise ValueError("Unknown observation direction.")
        if isinstance(random_seed, bool) or not isinstance(random_seed, int) or not 0 <= random_seed <= 2_147_483_647:
            raise ValueError("random_seed must be between 0 and 2,147,483,647.")
        selected_run_id = self._resolve_exact_evidence_run(inference_run_id, evidence_source_run_id)
        source, conditions, params = self._observation_scope(
            project_id, generation_id, run_id, asset_id, search,
            label_id=label_id, annotation_state=annotation_state, population=population,
            inference_run_id=inference_run_id, plot_filters=plot_filters,
            review_state=review_state, tag_ids_any=tag_ids_any, tag_ids_all=tag_ids_all, tag_ids_none=tag_ids_none,
            evidence_state=evidence_state, confidence_min=confidence_min, confidence_max=confidence_max,
            prototype_similarity_min=prototype_similarity_min, prototype_similarity_max=prototype_similarity_max,
            evidence_disagreement=evidence_disagreement, evidence_source_run_id=selected_run_id,
            model_source_id=model_source_id,
            analysis_product_id=analysis_product_id, analysis_cluster_labels=analysis_cluster_labels, collection_id=collection_id,
        )
        if method:
            conditions.append("rois.refinement_method = %s")
            params.append(method)
        if candidate_observation_ids:
            conditions.append("rois.id = ANY(%s::uuid[])")
            params.append([_uuid(value, name="candidate_observation_id") for value in candidate_observation_ids])

        # A raster's canvas is deliberately distinct from the object's mask
        # area.  Keep this expression aligned with ``_observation_view``: a
        # valid raster extent has two spatial integer dimensions, optionally
        # followed by a channel dimension. Invalid/missing legacy shapes sort
        # after known sizes. Bound integer lengths before multiplying so invalid
        # legacy values cannot overflow the SQL sort key.
        image_area_expression = """CASE
            WHEN jsonb_typeof(rois.roi_shape) <> 'array' THEN NULL
            WHEN jsonb_array_length(rois.roi_shape) NOT IN (2, 3) THEN NULL
            WHEN jsonb_typeof(rois.roi_shape -> 0) <> 'number'
              OR jsonb_typeof(rois.roi_shape -> 1) <> 'number' THEN NULL
            WHEN jsonb_array_length(rois.roi_shape) = 3 AND (
                jsonb_typeof(rois.roi_shape -> 2) <> 'number'
                OR (rois.roi_shape ->> 2) !~ '^[1-9][0-9]*$'
            ) THEN NULL
            WHEN (rois.roi_shape ->> 0) !~ '^[1-9][0-9]{0,8}$'
              OR (rois.roi_shape ->> 1) !~ '^[1-9][0-9]{0,8}$' THEN NULL
            ELSE (rois.roi_shape ->> 0)::bigint * (rois.roi_shape ->> 1)::bigint
        END"""
        sort_expressions = {
            "recorded": "rois.created_at",
            "area": "rois.area",
            "image_area": image_area_expression,
            "source": "coalesce(asset.filename, rois.metadata->>'source_filename', rois.metadata->>'external_item_id', 'Imported ROI')",
            "method": "rois.refinement_method",
            "annotation": "coalesce(current_label.display_name, current_label.name)",
            "ml_label": "coalesce(latest_model_evidence.evidence_packet->'decision'->>'label', latest_model_evidence.oracle_result #>> '{output,primary_decision,label}')",
            "ml_confidence": "CASE WHEN coalesce((latest_model_evidence.evidence_packet->'decision'->>'abstained')::boolean, false) THEN NULL ELSE coalesce((latest_model_evidence.evidence_packet->'decision'->>'probability')::double precision, latest_model_evidence.confidence) END",
            "prototype_similarity": "coalesce(latest_model_evidence.prototype_similarity, NULLIF(latest_model_evidence.evidence_packet #>> '{evidence,prototype,nearest_similarity}', '')::double precision)",
        }
        if sort == "random":
            # Handled below as two bounded index range scans (tail then wrap).
            # A CASE ring ORDER BY would force a full-scope sort at 1M+ rows.
            pivot = (random_seed * 1_103_515_245 + 12_345) % 2_147_483_647
            if after is not None:
                phase, key = after[0]
                if phase not in {0, 1} or not isinstance(key, int):
                    raise ValueError("Invalid random observation cursor.")
            order = ""
            order_params = []
        else:
            expression = sort_expressions[sort]
            operator = ">" if direction == "asc" else "<"
            # NULL values always remain after meaningful values, irrespective of
            # direction.  Cursor membership is represented by the explicit null
            # flag and UUID rather than relying on SQL NULL tuple semantics.
            if after is not None:
                value, output_id = after
                if value is None:
                    conditions.append(f"({expression} IS NULL AND rois.id {operator} %s)")
                    params.append(output_id)
                else:
                    conditions.append(
                        f"({expression} IS NULL OR {expression} {operator} %s OR ({expression} = %s AND rois.id {operator} %s))"
                    )
                    params.extend([value, value, output_id])
            order = f"{expression} {direction.upper()} NULLS LAST, rois.id {direction.upper()}"
            order_params = []

        select_sql = f"""SELECT rois.id, rois.project_id, rois.generation_id, rois.asset_id,
                           coalesce(asset.filename, rois.metadata->>'source_filename', rois.metadata->>'external_item_id', 'Imported ROI') AS asset_filename,
                           {self.repository.schema}.refinement_candidate_identity(rois.input_candidate_id, rois.metadata) AS candidate_detection_id, rois.frame_id,
                           rois.roi_index, rois.bbox_x, rois.bbox_y, rois.bbox_w, rois.bbox_h,
                           rois.crop_bbox_x, rois.crop_bbox_y, rois.crop_bbox_w, rois.crop_bbox_h,
                           rois.area, rois.roi_shape, rois.refinement_method, rois.created_at,
                           {image_area_expression if sort == "image_area" else "NULL"} AS image_sort_area,
                           rois.import_generation_id, rois.mask_payload_ref,
                           CASE WHEN rois.import_generation_id IS NOT NULL THEN jsonb_strip_nulls(jsonb_build_object(
                             'source_filename', rois.metadata->'source_filename',
                             'external_item_id', rois.metadata->'external_item_id',
                             'source_import_id', rois.metadata->'source_import_id',
                             'availability', rois.metadata->'availability',
                             'mask_derivation', rois.metadata->'mask_derivation'
                           )) ELSE '{{}}'::jsonb END AS metadata,
                           rois.review_shuffle_key,
                           {self._current_annotation_projection()},
                           {self._current_review_projection()},
                           {self._current_tag_projection()},
                           coalesce(latest_model_evidence.evidence_packet->'decision'->>'label',
                                    latest_model_evidence.oracle_result #>> '{{output,primary_decision,label}}') AS model_sort_label,
                           CASE WHEN coalesce((latest_model_evidence.evidence_packet->'decision'->>'abstained')::boolean, false)
                                THEN NULL ELSE coalesce((latest_model_evidence.evidence_packet->'decision'->>'probability')::double precision,
                                                        latest_model_evidence.confidence) END AS model_sort_confidence,
                           coalesce(latest_model_evidence.prototype_similarity,
                                    NULLIF(latest_model_evidence.evidence_packet #>> '{{evidence,prototype,nearest_similarity}}', '')::double precision) AS model_sort_prototype_similarity,
                           {self._model_evidence_projection()}
                    FROM __SOURCE__
                    LEFT JOIN {self.repository.schema}.raw_assets AS asset
                      ON asset.id = rois.asset_id AND asset.project_id = rois.project_id
                    {self._current_annotation_joins()}
                    {self._current_review_join()}
                    {self._current_tag_join()}
                    {self._model_evidence_join(selected_run_id, model_source_id)}
                    WHERE __WHERE__
                    ORDER BY __ORDER__ LIMIT %s"""
        with self.repository.connect() as connection, connection.cursor() as cursor:
            if statement_timeout_ms is not None:
                cursor.execute("SELECT set_config('statement_timeout', %s, true)", (str(statement_timeout_ms),))
            if sort in {"area", "recorded"}:
                # Resolve the page before loading per-ROI annotations, tags or
                # inference evidence.  This is especially important for the
                # normal recorded Review order: a broad project must not run
                # those per-ROI sidecar lookups before LIMIT, or a populated
                # ML-evidence view can time out and appear empty.
                # Scope filters retain their own membership subqueries.
                schema = self.repository.schema
                asset_join = f"""LEFT JOIN {schema}.raw_assets AS asset
                    ON asset.id = rois.asset_id AND asset.project_id = rois.project_id"""
                window_sql = ""
                window_params = []
                if area_window:
                    # Keep fallbacks bounded before applying expensive filters.
                    # An ascending scan reverses the existing project-area index.
                    project = _uuid(project_id, name="project_id")
                    if after is not None and after[0] is None:
                        cursor_condition = "area IS NULL AND id " + (">" if direction == "asc" else "<") + " %s"
                        window_params = [project, after[1]]
                    elif after is not None:
                        cursor_condition = "area " + (">=" if direction == "asc" else "<=") + " %s"
                        window_params = [project, after[0]]
                    else:
                        cursor_condition = "area IS NOT NULL"
                        window_params = [project]
                    index_order = "area ASC NULLS FIRST, id DESC" if direction == "asc" else "area DESC NULLS LAST, id ASC"
                    window_sql = f"""candidate_window AS MATERIALIZED (
                        SELECT id, area FROM {schema}.versioned_refined_rois
                        WHERE project_id = %s AND {cursor_condition}
                        ORDER BY {index_order} LIMIT 2048
                    ), """
                    source += " JOIN candidate_window ON candidate_window.id = rois.id"
                page_sql = f"""WITH {window_sql}page AS MATERIALIZED (
                    SELECT rois.id, rois.project_id FROM {source} {asset_join}
                    WHERE {' AND '.join(conditions)}
                    ORDER BY {order} LIMIT %s
                )"""
                hydration_source = f"""{schema}.versioned_refined_rois AS rois
                    JOIN page ON page.id = rois.id AND page.project_id = rois.project_id"""
                hydration = select_sql.replace("__SOURCE__", hydration_source)
                if area_window:
                    edge = "max" if direction == "asc" else "min"
                    hydration = hydration.replace(
                        "SELECT rois.id,",
                        f"SELECT (SELECT {edge}(area) FROM candidate_window) AS area_window_edge, rois.id,",
                        1,
                    )
                cursor.execute(
                    page_sql + hydration.replace("__WHERE__", "true").replace("__ORDER__", order),
                    [*window_params, *params, limit,
                     *self._model_evidence_source_params(selected_run_id, model_source_id), limit],
                )
                return cursor.fetchall()
            if sort == "random":
                descending = direction == "desc"
                # For asc, start at pivot and wrap to the low key range. For
                # desc, start below pivot and wrap to the high range. Each arm
                # is a simple btree range with UUID tie-breaking.
                first_operator, second_operator = ("<", ">=") if descending else (">=", "<")
                scan_direction = "DESC" if descending else "ASC"
                requested_phase = after[0][0] if after is not None else 0
                requested_key = after[0][1] if after is not None else None
                requested_id = after[1] if after is not None else None

                def scan(phase: int, limit_value: int) -> list[dict[str, Any]]:
                    operator = first_operator if phase == 0 else second_operator
                    predicates = [*conditions, f"rois.review_shuffle_key {operator} %s"]
                    arguments = [*params, pivot]
                    if phase == requested_phase and requested_key is not None:
                        key_operator = "<" if descending else ">"
                        predicates.append(
                            f"(rois.review_shuffle_key {key_operator} %s OR (rois.review_shuffle_key = %s AND rois.id {key_operator} %s))"
                        )
                        arguments.extend([requested_key, requested_key, requested_id])
                    sql = select_sql.replace("__SOURCE__", source).replace("__WHERE__", " AND ".join(predicates)).replace(
                        "__ORDER__", f"rois.review_shuffle_key {scan_direction}, rois.id {scan_direction}",
                    )
                    cursor.execute(
                        sql,
                        self._model_evidence_params(
                            arguments, inference_run_id=selected_run_id, model_source_id=model_source_id,
                            generation_id=generation_id, run_id=run_id, population=population,
                            analysis_product_id=analysis_product_id,
                        ) + [limit_value],
                    )
                    return cursor.fetchall()

                rows = scan(requested_phase, limit)
                if len(rows) < limit and requested_phase == 0:
                    # Once phase 0 is exhausted, wrap exactly once; a phase-1
                    # cursor never returns to phase 0.
                    saved_phase = requested_phase
                    requested_phase = 1
                    requested_key = None
                    requested_id = None
                    rows.extend(scan(1, limit - len(rows)))
                    requested_phase = saved_phase
                return rows
            cursor.execute(
                select_sql.replace("__SOURCE__", source).replace("__WHERE__", " AND ".join(conditions)).replace("__ORDER__", order),
                self._model_evidence_params(
                    params, inference_run_id=selected_run_id, model_source_id=model_source_id,
                    generation_id=generation_id, run_id=run_id, population=population,
                    analysis_product_id=analysis_product_id,
                ) + order_params + [limit],
            )
            return cursor.fetchall()

    def evidence_candidate_observation_ids(
        self,
        *,
        project_id: UUID | str,
        inference_run_id: UUID | str | None = None,
        model_source_id: UUID | str | None = None,
        limit: int = 1_024,
        statement_timeout_ms: int | None = None,
    ) -> list[UUID]:
        """Return a bounded, immediately-readable evidence candidate set.

        This is deliberately not a replacement for the exact Review query. It
        is an emergency browse fallback when a broad evidence-filtered page
        exhausts its UI deadline: IDs come directly from the durable evidence
        ledger's project index, and the caller re-applies the full Review scope
        before showing them.  It never supplies a cursor or an exact count.
        """
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 10_000:
            raise ValueError("candidate limit must be between 1 and 10,000.")
        project = _uuid(project_id, name="project_id")
        run = None if inference_run_id is None else _uuid(inference_run_id, name="inference_run_id")
        source = None if model_source_id is None else _uuid(model_source_id, name="model_source_id")
        schema = self.repository.schema
        conditions = [
            "evidence.project_id = %s",
            "evidence.versioned_observation_id IS NOT NULL",
            "evidence.ml_claim_id IS NOT NULL",
        ]
        params: list[Any] = [project]
        joins = ""
        if run is not None:
            conditions.append("evidence.inference_run_id = %s")
            params.append(run)
        if source is not None:
            joins = f"""JOIN {schema}.classification_inference_runs AS inference
                          ON inference.id = evidence.inference_run_id
                         AND inference.project_id = evidence.project_id
                        JOIN {schema}.model_artifacts AS artifact
                          ON artifact.id = inference.model_artifact_id
                         AND artifact.project_id = inference.project_id
                         AND artifact.task = inference.evidence_kind"""
            conditions.append("artifact.id = %s")
            params.append(source)
        with self.repository.connect() as connection, connection.cursor() as cursor:
            if statement_timeout_ms is not None:
                cursor.execute("SELECT set_config('statement_timeout', %s, true)", (str(statement_timeout_ms),))
            cursor.execute(
                f"""SELECT evidence.versioned_observation_id
                    FROM {schema}.classification_evidence AS evidence
                    {joins}
                    WHERE {' AND '.join(conditions)}
                    LIMIT %s""",
                [*params, limit],
            )
            # Repeated inference runs can legitimately cover one observation.
            # Preserve the cheap indexed fetch while removing duplicates before
            # the exact scope query below.
            return list(dict.fromkeys(row["versioned_observation_id"] for row in cursor.fetchall()))

    def production_roi_count(self, *, project_id: UUID | str) -> int:
        """Count the unfiltered Production population on explicit request."""
        source, conditions, params = self._observation_scope(project_id, None, None, None, None)
        with self.repository.connect() as connection:
            row = connection.execute(
                f"""SELECT count(*) AS total FROM {source}
                    LEFT JOIN {self.repository.schema}.raw_assets AS asset
                      ON asset.id = rois.asset_id AND asset.project_id = rois.project_id
                    WHERE {' AND '.join(conditions)}""",
                params,
            ).fetchone()
        return int(row["total"])

    def query_output_count_bounded(
        self,
        *,
        project_id: UUID | str,
        generation_id: UUID | str | None = None,
        run_id: UUID | str | None = None,
        inference_run_id: UUID | str | None = None,
        asset_id: UUID | str | None = None,
        search: str | None = None,
        method: str | None = None,
        label_id: UUID | None = None,
        annotation_state: str = "any",
        population: str = "production",
        plot_filters: Sequence[dict[str, Any]] = (),
        review_state: str = "any",
        tag_ids_any: Sequence[UUID] = (), tag_ids_all: Sequence[UUID] = (), tag_ids_none: Sequence[UUID] = (),
        evidence_state: str = "any", confidence_min: float | None = None, confidence_max: float | None = None,
        prototype_similarity_min: float | None = None, prototype_similarity_max: float | None = None,
        evidence_disagreement: bool = False, evidence_source_run_id: UUID | str | None = None,
        model_source_id: UUID | str | None = None,
        analysis_product_id: UUID | str | None = None, analysis_cluster_labels: Sequence[int] = (),
        collection_id: UUID | str | None = None,
        cap: int = 10_000,
        statement_timeout_ms: int | None = None,
    ) -> tuple[int, str]:
        """Return an exact small count or a truthful lower bound without COUNT(*).

        Page navigation must not turn a 100M-ROI browse request into an unbounded
        aggregate.  Clients can show ``10,000+`` and request a durable exact
        summary once that separate service exists.
        """
        if isinstance(cap, bool) or not isinstance(cap, int) or not 1 <= cap <= 100_000:
            raise ValueError("count cap must be between 1 and 100,000.")
        selected_run_id = self._resolve_exact_evidence_run(inference_run_id, evidence_source_run_id)
        source, conditions, params = self._observation_scope(
            project_id, generation_id, run_id, asset_id, search,
            label_id=label_id, annotation_state=annotation_state, population=population,
            inference_run_id=inference_run_id, plot_filters=plot_filters,
            review_state=review_state, tag_ids_any=tag_ids_any, tag_ids_all=tag_ids_all, tag_ids_none=tag_ids_none,
            evidence_state=evidence_state, confidence_min=confidence_min, confidence_max=confidence_max,
            prototype_similarity_min=prototype_similarity_min, prototype_similarity_max=prototype_similarity_max,
            evidence_disagreement=evidence_disagreement, evidence_source_run_id=selected_run_id,
            model_source_id=model_source_id,
            analysis_product_id=analysis_product_id, analysis_cluster_labels=analysis_cluster_labels, collection_id=collection_id,
        )
        if method:
            conditions.append("rois.refinement_method = %s")
            params.append(method)
        with self.repository.connect() as connection, connection.cursor() as cursor:
            if statement_timeout_ms is not None:
                cursor.execute("SELECT set_config('statement_timeout', %s, true)", (str(statement_timeout_ms),))
            cursor.execute(
                f"""SELECT 1 FROM {source}
                    LEFT JOIN {self.repository.schema}.raw_assets AS asset
                      ON asset.id = rois.asset_id AND asset.project_id = rois.project_id
                    WHERE {' AND '.join(conditions)} LIMIT %s""",
                [*params, cap + 1],
            )
            count = len(cursor.fetchall())
        return (count, "exact") if count <= cap else (cap, "at_least")

    def geometry_bounds(
        self,
        *,
        project_id: UUID | str,
        generation_id: UUID | str | None = None,
        run_id: UUID | str | None = None,
        inference_run_id: UUID | str | None = None,
        asset_id: UUID | str | None = None,
        search: str | None = None,
        method: str | None = None,
        label_id: UUID | None = None,
        annotation_state: str = "any",
        population: str = "production",
        plot_filters: Sequence[dict[str, Any]] = (),
        review_state: str = "any",
        tag_ids_any: Sequence[UUID] = (), tag_ids_all: Sequence[UUID] = (), tag_ids_none: Sequence[UUID] = (),
        evidence_state: str = "any", confidence_min: float | None = None, confidence_max: float | None = None,
        prototype_similarity_min: float | None = None, prototype_similarity_max: float | None = None,
        evidence_disagreement: bool = False, evidence_source_run_id: UUID | str | None = None,
        model_source_id: UUID | str | None = None,
        analysis_product_id: UUID | str | None = None, analysis_cluster_labels: Sequence[int] = (),
        collection_id: UUID | str | None = None,
    ) -> dict[str, dict[str, float | None]]:
        """Return exact raw-unit domains for Review's geometry range controls."""
        selected_run_id = self._resolve_exact_evidence_run(inference_run_id, evidence_source_run_id)
        source, conditions, params = self._observation_scope(
            project_id, generation_id, run_id, asset_id, search,
            label_id=label_id, annotation_state=annotation_state, population=population,
            inference_run_id=inference_run_id, plot_filters=plot_filters,
            review_state=review_state, tag_ids_any=tag_ids_any, tag_ids_all=tag_ids_all,
            tag_ids_none=tag_ids_none, evidence_state=evidence_state,
            confidence_min=confidence_min, confidence_max=confidence_max,
            prototype_similarity_min=prototype_similarity_min,
            prototype_similarity_max=prototype_similarity_max,
            evidence_disagreement=evidence_disagreement,
            evidence_source_run_id=selected_run_id, model_source_id=model_source_id,
            analysis_product_id=analysis_product_id,
            analysis_cluster_labels=analysis_cluster_labels, collection_id=collection_id,
        )
        # Six ordered index probes avoid a full aggregate scan for broad project
        # scopes. Extra scope predicates can require filtering after the index
        # probe, while exact generation, run, asset and collection scopes keep
        # their normal membership semantics. A repeatable-read transaction
        # makes the six extrema one coherent Review snapshot.
        with self.repository.connect() as connection:
            connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            def endpoint(expression: str, direction: str, predicate: str | None = None) -> float | None:
                geometry_predicate = f" AND ({predicate})" if predicate else ""
                row = connection.execute(
                    f"""SELECT {expression} AS value FROM {source}
                        LEFT JOIN {self.repository.schema}.raw_assets AS asset
                          ON asset.id = rois.asset_id AND asset.project_id = rois.project_id
                        WHERE {' AND '.join(conditions)} AND ({expression}) IS NOT NULL{geometry_predicate}
                        ORDER BY {expression} {direction} LIMIT 1""",
                    params,
                ).fetchone()
                return None if row is None else float(row["value"])
            def bounds(expression: str, predicate: str | None = None) -> dict[str, float | None]:
                return {"minimum": endpoint(expression, "ASC", predicate), "maximum": endpoint(expression, "DESC", predicate)}
            return {
                "bbox_area": bounds(_BBOX_AREA_SQL, _BBOX_GEOMETRY_PRESENT_SQL),
                "aspect_ratio": bounds(_ASPECT_RATIO_SQL, _BBOX_GEOMETRY_PRESENT_SQL),
                "contour_area": bounds("rois.area"),
            }

    def taxonomy_facets_bounded(
        self,
        *,
        project_id: UUID | str,
        generation_id: UUID | str | None = None,
        run_id: UUID | str | None = None,
        inference_run_id: UUID | str | None = None,
        asset_id: UUID | str | None = None,
        search: str | None = None,
        method: str | None = None,
        annotation_state: str = "any",
        population: str = "production",
        plot_filters: Sequence[dict[str, Any]] = (),
        review_state: str = "any",
        tag_ids_any: Sequence[UUID] = (), tag_ids_all: Sequence[UUID] = (), tag_ids_none: Sequence[UUID] = (),
        evidence_state: str = "any", confidence_min: float | None = None, confidence_max: float | None = None,
        prototype_similarity_min: float | None = None, prototype_similarity_max: float | None = None,
        evidence_disagreement: bool = False, evidence_source_run_id: UUID | str | None = None,
        model_source_id: UUID | str | None = None,
        analysis_product_id: UUID | str | None = None, analysis_cluster_labels: Sequence[int] = (),
        collection_id: UUID | str | None = None,
        cap: int = 10_000,
    ) -> tuple[list[dict[str, Any]], int, str]:
        """Return bounded label facets for the whole scope, excluding label itself.

        Facets deliberately do not apply ``label_id``.  This keeps every label
        selectable when the current query already has a human-label filter.
        Counts are exact only for a bounded cohort; otherwise they are useful
        lower bounds and callers must surface that qualification.
        """
        if isinstance(cap, bool) or not isinstance(cap, int) or not 1 <= cap <= 100_000:
            raise ValueError("facet cap must be between 1 and 100,000.")
        project = _uuid(project_id, name="project_id")
        selected_run_id = self._resolve_exact_evidence_run(inference_run_id, evidence_source_run_id)
        source, conditions, params = self._observation_scope(
            project, generation_id, run_id, asset_id, search,
            # Self-exclusion: label_id is intentionally omitted.
            annotation_state=annotation_state, population=population,
            inference_run_id=inference_run_id, plot_filters=plot_filters,
            review_state=review_state, tag_ids_any=tag_ids_any, tag_ids_all=tag_ids_all, tag_ids_none=tag_ids_none,
            evidence_state=evidence_state, confidence_min=confidence_min, confidence_max=confidence_max,
            prototype_similarity_min=prototype_similarity_min, prototype_similarity_max=prototype_similarity_max,
            evidence_disagreement=evidence_disagreement, evidence_source_run_id=selected_run_id,
            model_source_id=model_source_id,
            analysis_product_id=analysis_product_id, analysis_cluster_labels=analysis_cluster_labels, collection_id=collection_id,
        )
        if method:
            conditions.append("rois.refinement_method = %s")
            params.append(method)
        schema = self.repository.schema
        selected_evidence_parts = [
            "(run.model_artifact_id IS NULL OR source_artifact.id IS NOT NULL)",
        ]
        evidence_params: list[Any] = []
        if selected_run_id is not None:
            selected_evidence_parts.append("evidence.inference_run_id = %s")
            evidence_params.append(selected_run_id)
        if model_source_id is not None:
            selected_evidence_parts.append("source_artifact.id = %s")
            evidence_params.append(_uuid(model_source_id, name="model_source_id"))
        selected_evidence = " AND " + " AND ".join(selected_evidence_parts)
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""WITH limited AS MATERIALIZED (
                        SELECT rois.id, rois.project_id
                        FROM {source}
                        LEFT JOIN {schema}.raw_assets AS asset
                          ON asset.id = rois.asset_id AND asset.project_id = rois.project_id
                        WHERE {' AND '.join(conditions)}
                        LIMIT %s
                    ),
                    scope_meta AS (SELECT count(*)::integer AS matching_count FROM limited),
                    human AS (
                        SELECT annotation.label_id,
                               count(*) FILTER (WHERE review.status = 'verified')::integer AS verified_count,
                               count(*) FILTER (WHERE review.status IS DISTINCT FROM 'verified')::integer AS unverified_count
                        FROM limited
                        JOIN {schema}.roi_label_annotations AS annotation
                          ON annotation.project_id = limited.project_id
                         AND annotation.versioned_observation_id = limited.id AND annotation.is_current
                        LEFT JOIN {schema}.observation_review_assertions AS review
                          ON review.project_id = limited.project_id
                         AND review.versioned_observation_id = limited.id AND review.is_current
                        GROUP BY annotation.label_id
                    ),
                    model AS (
                        SELECT evidence.predicted_label_id AS label_id, count(*)::integer AS ml_count
                        FROM limited
                        JOIN LATERAL (
                            SELECT coalesce(evidence.predicted_label_id, class_mapping.project_label_id) AS predicted_label_id
                            FROM {schema}.classification_evidence AS evidence
                            JOIN {schema}.classification_inference_runs AS run
                              ON run.id = evidence.inference_run_id
                             AND run.project_id = evidence.project_id
                            LEFT JOIN {schema}.model_artifacts AS source_artifact
                              ON source_artifact.id = run.model_artifact_id
                             AND source_artifact.project_id = run.project_id
                             AND source_artifact.task = run.evidence_kind
                            LEFT JOIN {schema}.model_class_mappings AS class_mapping
                              ON class_mapping.model_artifact_id = source_artifact.id
                             AND class_mapping.class_index = evidence.predicted_class_index
                            LEFT JOIN {schema}.classification_inference_batch_items AS item
                              ON item.inference_run_id = evidence.inference_run_id
                             AND item.project_id = evidence.project_id
                             AND item.versioned_observation_id = evidence.versioned_observation_id
                             AND item.status = 'succeeded'
                            WHERE evidence.project_id = limited.project_id
                              AND (evidence.ml_claim_id IS NOT NULL OR item.id IS NOT NULL)
                              AND evidence.versioned_observation_id = limited.id
                              {selected_evidence}
                            ORDER BY coalesce(run.completed_at, evidence.created_at) DESC,
                                     evidence.created_at DESC, run.id DESC, evidence.id DESC
                            LIMIT 1
                        ) AS evidence ON evidence.predicted_label_id IS NOT NULL
                        GROUP BY evidence.predicted_label_id
                    ),
                    keys AS (SELECT label_id FROM human UNION SELECT label_id FROM model)
                    SELECT label.id AS label_id, coalesce(label.display_name, label.name) AS label_name,
                           coalesce(human.verified_count, 0) AS verified_count,
                           coalesce(human.unverified_count, 0) AS unverified_count,
                           coalesce(model.ml_count, 0) AS ml_count,
                           scope_meta.matching_count
                    FROM scope_meta
                    LEFT JOIN keys ON true
                    LEFT JOIN {schema}.classification_labels AS label
                      ON label.id = keys.label_id AND label.project_id = %s
                    LEFT JOIN human ON human.label_id = keys.label_id
                    LEFT JOIN model ON model.label_id = keys.label_id
                    ORDER BY coalesce(label.display_name, label.name), label.id""",
                [*params, cap + 1, *evidence_params, project],
            )
            rows = cursor.fetchall()
        matching_count = 0 if not rows else int(rows[0]["matching_count"])
        facets = [row for row in rows if row["label_id"] is not None]
        if matching_count <= cap:
            return facets, matching_count, "exact"
        return facets, cap, "at_least"

    def list_output_methods(
        self,
        *,
        project_id: UUID | str,
        generation_id: UUID | str | None = None,
        run_id: UUID | str | None = None,
        inference_run_id: UUID | str | None = None,
        asset_id: UUID | str | None = None,
        search: str | None = None,
        label_id: UUID | None = None,
        annotation_state: str = "any",
        population: str = "production",
        plot_filters: Sequence[dict[str, Any]] = (),
        review_state: str = "any",
        tag_ids_any: Sequence[UUID] = (), tag_ids_all: Sequence[UUID] = (), tag_ids_none: Sequence[UUID] = (),
        evidence_state: str = "any", confidence_min: float | None = None, confidence_max: float | None = None,
        prototype_similarity_min: float | None = None, prototype_similarity_max: float | None = None,
        evidence_disagreement: bool = False, evidence_source_run_id: UUID | str | None = None,
        model_source_id: UUID | str | None = None,
        analysis_product_id: UUID | str | None = None, analysis_cluster_labels: Sequence[int] = (),
        collection_id: UUID | str | None = None,
        statement_timeout_ms: int | None = None,
    ) -> list[str]:
        """Return bounded method suggestions; choosing a method still filters the full scope."""
        selected_run_id = self._resolve_exact_evidence_run(inference_run_id, evidence_source_run_id)
        source, conditions, params = self._observation_scope(
            project_id, generation_id, run_id, asset_id, search,
            label_id=label_id, annotation_state=annotation_state, population=population,
            inference_run_id=inference_run_id, plot_filters=plot_filters,
            review_state=review_state, tag_ids_any=tag_ids_any, tag_ids_all=tag_ids_all, tag_ids_none=tag_ids_none,
            evidence_state=evidence_state, confidence_min=confidence_min, confidence_max=confidence_max,
            prototype_similarity_min=prototype_similarity_min, prototype_similarity_max=prototype_similarity_max,
            evidence_disagreement=evidence_disagreement, evidence_source_run_id=selected_run_id,
            model_source_id=model_source_id,
            analysis_product_id=analysis_product_id, analysis_cluster_labels=analysis_cluster_labels, collection_id=collection_id,
        )
        with self.repository.connect() as connection, connection.cursor() as cursor:
            if statement_timeout_ms is not None:
                cursor.execute("SELECT set_config('statement_timeout', %s, true)", (str(statement_timeout_ms),))
            cursor.execute(
                f"""SELECT DISTINCT limited.refinement_method FROM (
                    SELECT rois.refinement_method FROM {source}
                    LEFT JOIN {self.repository.schema}.raw_assets AS asset
                      ON asset.id = rois.asset_id AND asset.project_id = rois.project_id
                    WHERE {' AND '.join(conditions)} LIMIT 10001
                    ) AS limited ORDER BY limited.refinement_method""",
                params,
            )
            return [row["refinement_method"] for row in cursor.fetchall()]

    def list_model_inference_runs(
        self,
        *,
        project_id: UUID | str,
        generation_id: UUID | str | None = None,
        run_id: UUID | str | None = None,
        asset_id: UUID | str | None = None,
        search: str | None = None,
        method: str | None = None,
        label_id: UUID | None = None,
        annotation_state: str = "any",
        population: str = "production",
    ) -> list[dict[str, Any]]:
        """Return runs with successful stored evidence in the exact Review scope."""
        source, conditions, params = self._observation_scope(
            project_id, generation_id, run_id, asset_id, search,
            label_id=label_id, annotation_state=annotation_state, population=population,
        )
        if method:
            conditions.append("rois.refinement_method = %s")
            params.append(method)
        schema = self.repository.schema
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT inference.id, inference.model_selector AS model_ref,
                           inference.oracle_artifact_fingerprint_sha256 AS model_fingerprint_sha256,
                           inference.evidence_kind AS model_task, inference.status,
                           max(evidence.created_at) AS created_at,
                           count(DISTINCT rois.id)::integer AS observation_count
                    FROM {source}
                    LEFT JOIN {schema}.raw_assets AS asset
                      ON asset.id = rois.asset_id AND asset.project_id = rois.project_id
                    JOIN {schema}.classification_evidence AS evidence
                      ON evidence.project_id = rois.project_id
                     AND evidence.versioned_observation_id = rois.id
                    JOIN {schema}.classification_inference_runs AS inference
                      ON inference.id = evidence.inference_run_id
                     AND inference.project_id = evidence.project_id
                    LEFT JOIN {schema}.classification_inference_batch_items AS item
                      ON item.inference_run_id = evidence.inference_run_id
                     AND item.project_id = evidence.project_id
                     AND item.versioned_observation_id = evidence.versioned_observation_id
                     AND item.status = 'succeeded'
                    WHERE {' AND '.join(conditions)}
                      AND (evidence.ml_claim_id IS NOT NULL OR item.id IS NOT NULL)
                    GROUP BY inference.id, inference.model_selector,
                             inference.oracle_artifact_fingerprint_sha256,
                             inference.evidence_kind, inference.status
                    ORDER BY max(evidence.created_at) DESC, inference.id""",
                params,
            )
            return cursor.fetchall()

    def list_model_sources(
        self,
        *,
        project_id: UUID | str,
        generation_id: UUID | str | None = None,
        run_id: UUID | str | None = None,
        asset_id: UUID | str | None = None,
        search: str | None = None,
        method: str | None = None,
        label_id: UUID | None = None,
        annotation_state: str = "any",
        population: str = "production",
        include_coverage: bool = False,
    ) -> list[dict[str, Any]]:
        """Return immutable model artifacts with successful stored evidence.

        A source is the registered artifact identity, not an execution.  Runs
        lacking ``model_artifact_id`` are intentionally absent: without an
        immutable identity they can only be inspected through the historical
        run catalog and must never be merged by selector text or aliases.

        The normal picker is project-level and deliberately does not scan the
        ROI population. Exact scope coverage is an explicit audit operation;
        callers must opt into its potentially expensive distinct aggregate.
        """
        project = _uuid(project_id, name="project_id")
        schema = self.repository.schema
        if not include_coverage:
            with self.repository.connect() as connection, connection.cursor() as cursor:
                cursor.execute(
                    f"""SELECT artifact.id,
                               artifact.artifact_id AS external_artifact_id,
                               artifact.artifact_fingerprint AS model_fingerprint_sha256,
                               artifact.task AS model_task,
                               artifact.contract_version,
                               (array_agg(inference.model_selector ORDER BY
                                    coalesce(inference.completed_at, inference.created_at) DESC,
                                    inference.id DESC))[1] AS model_ref,
                               array_agg(DISTINCT inference.model_selector
                                         ORDER BY inference.model_selector) AS model_refs,
                               max(coalesce(inference.completed_at, inference.created_at)) AS latest_evidence_at,
                               NULL::integer AS observation_count,
                               count(*)::integer AS run_count,
                               'unknown'::text AS count_status
                        FROM {schema}.classification_inference_runs AS inference
                        JOIN {schema}.model_artifacts AS artifact
                          ON artifact.id = inference.model_artifact_id
                         AND artifact.project_id = inference.project_id
                         AND artifact.task = inference.evidence_kind
                        WHERE inference.project_id = %s
                          AND EXISTS (
                              SELECT 1
                              FROM {schema}.classification_evidence AS evidence
                              LEFT JOIN {schema}.classification_inference_batch_items AS item
                                ON item.inference_run_id = evidence.inference_run_id
                               AND item.project_id = evidence.project_id
                               AND item.versioned_observation_id = evidence.versioned_observation_id
                               AND item.status = 'succeeded'
                              WHERE evidence.project_id = inference.project_id
                                AND (evidence.ml_claim_id IS NOT NULL OR item.id IS NOT NULL)
                                AND evidence.inference_run_id = inference.id
                              LIMIT 1
                          )
                        GROUP BY artifact.id, artifact.artifact_id,
                                 artifact.artifact_fingerprint, artifact.task,
                                 artifact.contract_version
                        ORDER BY max(coalesce(inference.completed_at, inference.created_at)) DESC,
                                 artifact.id""",
                    (project,),
                )
                return cursor.fetchall()

        source, conditions, params = self._observation_scope(
            project, generation_id, run_id, asset_id, search,
            label_id=label_id, annotation_state=annotation_state, population=population,
        )
        if method:
            conditions.append("rois.refinement_method = %s")
            params.append(method)
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT artifact.id,
                           artifact.artifact_id AS external_artifact_id,
                           artifact.artifact_fingerprint AS model_fingerprint_sha256,
                           artifact.task AS model_task,
                           artifact.contract_version,
                           (array_agg(inference.model_selector ORDER BY
                                coalesce(inference.completed_at, evidence.created_at) DESC,
                                evidence.created_at DESC, inference.id DESC))[1] AS model_ref,
                           array_agg(DISTINCT inference.model_selector
                                     ORDER BY inference.model_selector) AS model_refs,
                           max(evidence.created_at) AS latest_evidence_at,
                           count(DISTINCT rois.id)::integer AS observation_count,
                           count(DISTINCT inference.id)::integer AS run_count,
                           'exact'::text AS count_status
                    FROM {source}
                    LEFT JOIN {schema}.raw_assets AS asset
                      ON asset.id = rois.asset_id AND asset.project_id = rois.project_id
                    JOIN {schema}.classification_evidence AS evidence
                      ON evidence.project_id = rois.project_id
                     AND evidence.versioned_observation_id = rois.id
                    JOIN {schema}.classification_inference_runs AS inference
                      ON inference.id = evidence.inference_run_id
                     AND inference.project_id = evidence.project_id
                    JOIN {schema}.model_artifacts AS artifact
                      ON artifact.id = inference.model_artifact_id
                     AND artifact.project_id = inference.project_id
                     AND artifact.task = inference.evidence_kind
                    LEFT JOIN {schema}.classification_inference_batch_items AS item
                      ON item.inference_run_id = evidence.inference_run_id
                     AND item.project_id = evidence.project_id
                     AND item.versioned_observation_id = evidence.versioned_observation_id
                     AND item.status = 'succeeded'
                    WHERE {' AND '.join(conditions)}
                      AND (evidence.ml_claim_id IS NOT NULL OR item.id IS NOT NULL)
                    GROUP BY artifact.id, artifact.artifact_id,
                             artifact.artifact_fingerprint, artifact.task,
                             artifact.contract_version
                    ORDER BY max(evidence.created_at) DESC, artifact.id""",
                params,
            )
            return cursor.fetchall()

    def analysis_rows(
        self,
        *,
        project_id: UUID | str,
        generation_id: UUID | str | None = None,
        run_id: UUID | str | None = None,
        inference_run_id: UUID | str | None = None,
        asset_id: UUID | str | None = None,
        search: str | None = None,
        method: str | None = None,
        label_id: UUID | None = None,
        annotation_state: str = "any",
        population: str = "production",
        sample_seed: int = 0,
        plot_filters: Sequence[dict[str, Any]] = (),
        review_state: str = "any",
        tag_ids_any: Sequence[UUID] = (), tag_ids_all: Sequence[UUID] = (), tag_ids_none: Sequence[UUID] = (),
        evidence_state: str = "any", confidence_min: float | None = None, confidence_max: float | None = None,
        prototype_similarity_min: float | None = None, prototype_similarity_max: float | None = None,
        evidence_disagreement: bool = False, evidence_source_run_id: UUID | str | None = None,
        model_source_id: UUID | str | None = None,
        analysis_product_id: UUID | str | None = None, analysis_cluster_labels: Sequence[int] = (),
        collection_id: UUID | str | None = None,
        limit: int = 2_000,
        include_count_status: bool = False,
    ) -> tuple[int, list[dict[str, Any]]] | tuple[int, str, list[dict[str, Any]]]:
        """Return a stable index-seek sample and a bounded scope count.

        The server owns the sample ordering so a scatter plot never implies that
        a browser-loaded gallery page is its complete scientific cohort.
        """
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 10_000:
            raise ValueError("analysis sample limit must be between 1 and 10,000.")
        selected_run_id = self._resolve_exact_evidence_run(inference_run_id, evidence_source_run_id)
        source, conditions, params = self._observation_scope(
            project_id, generation_id, run_id, asset_id, search,
            label_id=label_id, annotation_state=annotation_state, population=population,
            inference_run_id=inference_run_id, plot_filters=plot_filters,
            review_state=review_state, tag_ids_any=tag_ids_any, tag_ids_all=tag_ids_all, tag_ids_none=tag_ids_none,
            evidence_state=evidence_state, confidence_min=confidence_min, confidence_max=confidence_max,
            prototype_similarity_min=prototype_similarity_min, prototype_similarity_max=prototype_similarity_max,
            evidence_disagreement=evidence_disagreement, evidence_source_run_id=selected_run_id,
            model_source_id=model_source_id,
            analysis_product_id=analysis_product_id, analysis_cluster_labels=analysis_cluster_labels, collection_id=collection_id,
        )
        if method:
            conditions.append("rois.refinement_method = %s")
            params.append(method)
        analysis_projection = (
            "analysis_point.coordinates AS analysis_coordinates, analysis_point.cluster_label"
            if analysis_product_id is not None
            else "NULL::double precision[] AS analysis_coordinates, NULL::integer AS cluster_label"
        )
        # Keep plotting bounded at large scale: a window count and md5 ordering
        # both require visiting the entire selected cohort.  The generated
        # shuffle key is indexed and the seeded pivot makes the sample stable.
        pivot = (sample_seed * 1_103_515_245 + 12_345) % 2_147_483_647
        select = f"""SELECT rois.id, rois.asset_id, coalesce(asset.filename, rois.metadata->>'source_filename', rois.metadata->>'external_item_id', 'Imported ROI') AS asset_filename,
                           rois.area, rois.perimeter, rois.major_axis_length,
                           rois.minor_axis_length, rois.bbox_w, rois.bbox_h,
                           rois.crop_bbox_w, rois.crop_bbox_h, rois.centroid_x,
                           rois.centroid_y, rois.mean_gray_value, {analysis_projection}
                    FROM {source}
                    LEFT JOIN {self.repository.schema}.raw_assets AS asset
                      ON asset.id = rois.asset_id AND asset.project_id = rois.project_id
                    WHERE {{where}}
                    ORDER BY rois.review_shuffle_key, rois.id LIMIT %s"""
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT 1 FROM {source}
                    LEFT JOIN {self.repository.schema}.raw_assets AS asset
                      ON asset.id = rois.asset_id AND asset.project_id = rois.project_id
                    WHERE {' AND '.join(conditions)} LIMIT %s""",
                [*params, 10_001],
            )
            matched = len(cursor.fetchall())
            cursor.execute(select.format(where=" AND ".join([*conditions, "rois.review_shuffle_key >= %s"])), [*params, pivot, limit])
            rows = cursor.fetchall()
            if len(rows) < limit:
                cursor.execute(
                    select.format(where=" AND ".join([*conditions, "rois.review_shuffle_key < %s"])),
                    [*params, pivot, limit - len(rows)],
                )
                rows.extend(cursor.fetchall())
        total, count_status = (matched, "exact") if matched <= 10_000 else (10_000, "at_least")
        if include_count_status:
            return total, count_status, rows
        return total, rows

    def _current_annotation_joins(self) -> str:
        schema = self.repository.schema
        return f"""LEFT JOIN {schema}.roi_label_annotations AS current_annotation
                      ON current_annotation.project_id = rois.project_id
                      AND current_annotation.versioned_observation_id = rois.id
                      AND current_annotation.is_current
                    LEFT JOIN {schema}.classification_labels AS current_label
                      ON current_label.id = current_annotation.label_id
                      AND current_label.project_id = current_annotation.project_id"""

    @staticmethod
    def _current_annotation_projection() -> str:
        return """CASE WHEN current_label.id IS NOT NULL THEN jsonb_build_object(
            'id', current_annotation.id,
            'label_id', current_label.id,
            'label_name', coalesce(current_label.display_name, current_label.name),
            'status', current_annotation.status, 'actor_username', current_annotation.actor_username,
            'created_at', current_annotation.created_at
        ) END AS current_annotation"""

    def _current_review_join(self) -> str:
        schema = self.repository.schema
        return f"""LEFT JOIN {schema}.observation_review_assertions AS current_review
                      ON current_review.project_id = rois.project_id
                     AND current_review.versioned_observation_id = rois.id
                     AND current_review.is_current"""

    @staticmethod
    def _current_review_projection() -> str:
        return """CASE WHEN current_review.id IS NOT NULL THEN jsonb_build_object(
            'id', current_review.id, 'status', current_review.status,
            'actor_username', current_review.actor_username, 'created_at', current_review.created_at
        ) END AS review_decision"""

    def _current_tag_join(self) -> str:
        schema = self.repository.schema
        return f"""LEFT JOIN LATERAL (
            SELECT coalesce(jsonb_agg(jsonb_build_object(
                'id', concept.id, 'name', coalesce(concept.display_name, concept.name), 'kind', concept.kind
            ) ORDER BY coalesce(concept.display_name, concept.name), concept.id), '[]'::jsonb) AS tags
            FROM {schema}.observation_tag_assertions AS tag
            JOIN {schema}.vocabulary_concepts AS concept
              ON concept.id = tag.concept_id AND concept.project_id = tag.project_id
            WHERE tag.project_id = rois.project_id
              AND tag.versioned_observation_id = rois.id AND tag.is_current
        ) AS current_tags ON true"""

    @staticmethod
    def _current_tag_projection() -> str:
        return "current_tags.tags AS tags"

    def _model_evidence_join(
        self,
        inference_run_id: UUID | str | None = None,
        model_source_id: UUID | str | None = None,
    ) -> str:
        schema = self.repository.schema
        return f"""LEFT JOIN LATERAL (
            SELECT evidence.id, evidence.inference_run_id, evidence.probabilities, evidence.ml_claim_id,
                   evidence.evidence_packet, evidence.oracle_result, evidence.created_at,
                   coalesce(evidence.ml_confidence_real::double precision, evidence.confidence) AS confidence,
                   coalesce(evidence.ml_prototype_similarity_real::double precision,
                            evidence.prototype_similarity) AS prototype_similarity,
                   run.status AS inference_status, run.model_artifact_id, run.model_selector,
                   run.oracle_artifact_fingerprint_sha256, run.evidence_kind,
                   run.parameters AS inference_parameters,
                   coalesce(item.input_sha256,evidence.oracle_result->>'input_sha256') AS input_sha256
            FROM {schema}.classification_evidence evidence
            JOIN {schema}.classification_inference_runs run
              ON run.id = evidence.inference_run_id AND run.project_id = evidence.project_id
            LEFT JOIN {schema}.model_artifacts source_artifact
              ON source_artifact.id = run.model_artifact_id
             AND source_artifact.project_id = run.project_id
             AND source_artifact.task = run.evidence_kind
            LEFT JOIN {schema}.classification_inference_batch_items item
              ON item.inference_run_id = evidence.inference_run_id
             AND item.project_id = evidence.project_id
             AND item.versioned_observation_id = evidence.versioned_observation_id
             AND item.status = 'succeeded'
            WHERE evidence.project_id = rois.project_id
              AND evidence.versioned_observation_id = rois.id
              AND (evidence.ml_claim_id IS NOT NULL OR item.id IS NOT NULL
                   OR evidence.oracle_result ? 'pelagia_historical_raw_archive')
              AND (run.model_artifact_id IS NULL OR source_artifact.id IS NOT NULL)
              AND (%s::uuid IS NULL OR evidence.inference_run_id = %s::uuid)
              AND (%s::uuid IS NULL OR source_artifact.id = %s::uuid)
            ORDER BY coalesce(run.completed_at, evidence.created_at) DESC,
                     evidence.created_at DESC, run.id DESC, evidence.id DESC
            LIMIT 1
        ) latest_model_evidence ON true"""

    @staticmethod
    def _model_evidence_projection(*, detail: bool = False) -> str:
        probabilities = "latest_model_evidence.probabilities" if detail else """coalesce((SELECT jsonb_agg(probability ORDER BY ordinal)
                FROM jsonb_array_elements(latest_model_evidence.probabilities) WITH ORDINALITY rows(probability, ordinal)
                WHERE ordinal <= 5
                   OR probability->>'class_index' = latest_model_evidence.evidence_packet->'decision'->>'class_index'
                   OR probability->>'class_index' = latest_model_evidence.evidence_packet #>> '{evidence,prototype,predicted_class}'
            ), '[]'::jsonb)"""
        evidence = "latest_model_evidence.evidence_packet->'evidence'" if detail else """CASE WHEN latest_model_evidence.evidence_packet->'evidence' IS NULL THEN NULL
                ELSE jsonb_strip_nulls(jsonb_build_object(
                    'prototype', CASE WHEN jsonb_typeof(latest_model_evidence.evidence_packet #> '{evidence,prototype}') = 'object'
                        THEN (latest_model_evidence.evidence_packet #> '{evidence,prototype}') - 'similarities' END,
                    'knn', CASE WHEN jsonb_typeof(latest_model_evidence.evidence_packet #> '{evidence,knn}') = 'object'
                        THEN (latest_model_evidence.evidence_packet #> '{evidence,knn}') - 'neighbors' END
                )) END"""
        return """CASE WHEN latest_model_evidence.id IS NOT NULL THEN jsonb_build_object(
            'id', latest_model_evidence.id,
            'inference_run_id', latest_model_evidence.inference_run_id,
            'model_source_id', latest_model_evidence.model_artifact_id,
            'status', 'complete',
            'inference_run_status', latest_model_evidence.inference_status,
            'model_ref', latest_model_evidence.model_selector,
            'model_fingerprint_sha256', latest_model_evidence.oracle_artifact_fingerprint_sha256,
            'model_task', latest_model_evidence.evidence_kind,
            'inference_parameters', latest_model_evidence.inference_parameters,
            'input_sha256', latest_model_evidence.input_sha256,
            'recipe_product_sha256', latest_model_evidence.evidence_packet->>'recipe_product_sha256',
            'decision', coalesce(latest_model_evidence.evidence_packet->'decision',
                                 latest_model_evidence.oracle_result #> '{output,primary_decision}', '{}'::jsonb),
            'probabilities', """ + probabilities + """,
            'evidence', """ + evidence + """,
            'clustering_evidence', latest_model_evidence.evidence_packet->'clustering_evidence',
            'embedding', latest_model_evidence.evidence_packet->'embedding',
            'created_at', latest_model_evidence.created_at
        ) END AS model_evidence"""

    def _observation_scope(
        self,
        project_id: UUID | str,
        generation_id: UUID | str | None,
        run_id: UUID | str | None,
        asset_id: UUID | str | None,
        search: str | None,
        *,
        label_id: UUID | None = None,
        annotation_state: str = "any",
        population: str = "production",
        inference_run_id: UUID | str | None = None,
        plot_filters: Sequence[dict[str, Any]] = (),
        review_state: str = "any",
        tag_ids_any: Sequence[UUID] = (), tag_ids_all: Sequence[UUID] = (), tag_ids_none: Sequence[UUID] = (),
        evidence_state: str = "any", confidence_min: float | None = None, confidence_max: float | None = None,
        prototype_similarity_min: float | None = None, prototype_similarity_max: float | None = None,
        evidence_disagreement: bool = False, evidence_source_run_id: UUID | str | None = None,
        model_source_id: UUID | str | None = None,
        analysis_product_id: UUID | str | None = None, analysis_cluster_labels: Sequence[int] = (),
        collection_id: UUID | str | None = None,
    ) -> tuple[str, list[str], list[Any]]:
        if population not in {"production", "retained"}:
            raise ValueError("Unknown observation population.")
        project = _uuid(project_id, name="project_id")
        schema = self.repository.schema
        source = f"{schema}.versioned_refined_rois AS rois"
        conditions = ["rois.project_id = %s", visible_observation_sql(schema)]
        params: list[Any] = [project]
        # The unqualified Production workspace is an active-asset view. Exact
        # asset, generation, and processing-run scopes are deliberate history
        # lookups and must remain readable after an asset is archived.
        if generation_id is None and run_id is None and asset_id is None:
            conditions.append("(asset.id IS NULL OR NOT (asset.metadata ? 'asset_archive'))")
        if collection_id is not None:
            conditions.append(f"""EXISTS (
                SELECT 1 FROM {schema}.review_collection_members collection_member
                WHERE collection_member.project_id = rois.project_id
                  AND collection_member.versioned_observation_id = rois.id
                  AND collection_member.collection_id = %s
            )""")
            params.append(_uuid(collection_id, name="collection_id"))
        if asset_id is not None:
            conditions.append("rois.asset_id = %s")
            params.append(_uuid(asset_id, name="asset_id"))
        if generation_id is not None:
            conditions.append("rois.generation_id = %s")
            params.append(_uuid(generation_id, name="generation_id"))
        elif run_id is not None:
            source += f""" JOIN {schema}.refinement_run_results AS result
                ON result.project_id = rois.project_id AND result.asset_id = rois.asset_id
                AND result.generation_id = rois.generation_id"""
            conditions.append("result.processing_run_id = %s")
            params.append(_uuid(run_id, name="run_id"))
        elif population == "retained":
            source += f""" LEFT JOIN {schema}.refinement_generations AS retained_generation
                ON retained_generation.id = rois.generation_id
                AND retained_generation.project_id = rois.project_id
                LEFT JOIN {schema}.roi_interchange_generations AS imported_generation
                ON imported_generation.id = rois.import_generation_id
                AND imported_generation.project_id = rois.project_id"""
            conditions.append("(retained_generation.completed_at IS NOT NULL OR imported_generation.completed_at IS NOT NULL)")
        else:
            # Drive Production from selected generation IDs, rather than scanning
            # every retained ROI with a preferred-or-imported row predicate.
            source += f""" JOIN (
                SELECT native.generation_id FROM (
                    SELECT DISTINCT ON (asset_id) asset_id, generation_id
                    FROM {schema}.preferred_refinement_revisions
                    WHERE project_id = %s
                    ORDER BY asset_id, revision DESC
                ) native
                UNION ALL
                SELECT imported.id AS generation_id
                FROM {schema}.roi_interchange_generations imported
                WHERE imported.project_id = %s AND imported.completed_at IS NOT NULL
            ) AS preferred ON preferred.generation_id = rois.generation_id"""
            params[0:0] = [project, project]

        if analysis_product_id is not None:
            source += f""" JOIN {schema}.project_analysis_points AS analysis_point
                ON analysis_point.project_id = rois.project_id
               AND analysis_point.observation_id = rois.id
               AND analysis_point.product_id = %s"""
            # The product placeholder is in FROM, ahead of WHERE conditions.
            # Preserve SQL placeholder order for direct queries and for the
            # evidence lateral that is appended after this source.
            params.insert(
                2 if generation_id is None and run_id is None and population == "production" else 0,
                _uuid(analysis_product_id, name="analysis_product_id"),
            )
            if analysis_cluster_labels:
                conditions.append("analysis_point.cluster_label = ANY(%s::integer[])")
                params.append(list(analysis_cluster_labels))

        if label_id is not None or annotation_state != "any":
            label_filter = "AND filter_annotation.label_id = %s" if label_id is not None else ""
            exists = "NOT EXISTS" if annotation_state == "unannotated" else "EXISTS"
            conditions.append(f"""{exists} (
                SELECT 1 FROM {schema}.roi_label_annotations AS filter_annotation
                WHERE filter_annotation.project_id = rois.project_id
                  AND filter_annotation.versioned_observation_id = rois.id
                  AND filter_annotation.is_current {label_filter}
            )""")
            if label_id is not None:
                params.append(label_id)

        if inference_run_id is not None:
            conditions.append(f"""EXISTS (
                SELECT 1 FROM {schema}.classification_evidence AS selected_evidence
                LEFT JOIN {schema}.classification_inference_batch_items AS selected_item
                  ON selected_item.inference_run_id = selected_evidence.inference_run_id
                 AND selected_item.project_id = selected_evidence.project_id
                 AND selected_item.versioned_observation_id = selected_evidence.versioned_observation_id
                 AND selected_item.status = 'succeeded'
                WHERE selected_evidence.project_id = rois.project_id
                  AND (selected_evidence.ml_claim_id IS NOT NULL OR selected_item.id IS NOT NULL)
                  AND selected_evidence.versioned_observation_id = rois.id
                  AND selected_evidence.inference_run_id = %s
            )""")
            params.append(_uuid(inference_run_id, name="inference_run_id"))

        self._append_tag_filters(conditions, params, tag_ids_any, tag_ids_all, tag_ids_none)
        self._append_review_filter(conditions, params, review_state)
        self._append_evidence_filters(
            conditions, params, evidence_source_run_id=evidence_source_run_id,
            model_source_id=model_source_id,
            evidence_state=evidence_state, confidence_min=confidence_min, confidence_max=confidence_max,
            prototype_similarity_min=prototype_similarity_min, prototype_similarity_max=prototype_similarity_max,
            evidence_disagreement=evidence_disagreement,
        )
        self._append_plot_filters(conditions, params, plot_filters)

        needle = search.strip() if search else ""
        if needle:
            matches = ["strpos(lower(coalesce(asset.filename, rois.metadata->>'source_filename', rois.metadata->>'external_item_id', 'Imported ROI')), lower(%s)) > 0",
                       "strpos(lower(rois.refinement_method), lower(%s)) > 0"]
            params.extend([needle, needle])
            try:
                identifier = UUID(needle)
            except ValueError:
                if needle.isascii() and needle.isdecimal() and len(needle) <= 10 and int(needle) <= 2_147_483_647:
                    matches.append("rois.roi_index = %s")
                    params.append(int(needle))
            else:
                matches.append("(rois.id = %s OR rois.frame_id = %s)")
                params.extend([identifier, identifier])
            conditions.append(f"({' OR '.join(matches)})")
        return source, conditions, params

    def _append_tag_filters(
        self, conditions: list[str], params: list[Any], any_ids: Sequence[UUID], all_ids: Sequence[UUID], none_ids: Sequence[UUID],
    ) -> None:
        schema = self.repository.schema
        if any_ids:
            conditions.append(f"""EXISTS (
                SELECT 1 FROM {schema}.observation_tag_assertions tag_any
                JOIN {schema}.vocabulary_concepts assigned_any
                  ON assigned_any.id = tag_any.concept_id AND assigned_any.project_id = tag_any.project_id
                JOIN {schema}.vocabulary_concepts requested_any
                  ON requested_any.project_id = tag_any.project_id
                 AND requested_any.id = ANY(%s::uuid[])
                 AND requested_any.kind = assigned_any.kind
                 AND requested_any.stable_concept_id = assigned_any.stable_concept_id
                WHERE tag_any.project_id = rois.project_id
                  AND tag_any.versioned_observation_id = rois.id AND tag_any.is_current)""")
            params.append(list(any_ids))
        if all_ids:
            # Match each requested stable identity across vocabulary revisions.
            conditions.append(f"""(SELECT count(DISTINCT requested_all.id)
                FROM {schema}.observation_tag_assertions tag_all
                JOIN {schema}.vocabulary_concepts assigned_all
                  ON assigned_all.id = tag_all.concept_id AND assigned_all.project_id = tag_all.project_id
                JOIN {schema}.vocabulary_concepts requested_all
                  ON requested_all.project_id = tag_all.project_id
                 AND requested_all.id = ANY(%s::uuid[])
                 AND requested_all.kind = assigned_all.kind
                 AND requested_all.stable_concept_id = assigned_all.stable_concept_id
                WHERE tag_all.project_id = rois.project_id
                  AND tag_all.versioned_observation_id = rois.id
                  AND tag_all.is_current) = %s""")
            params.extend([list(all_ids), len(set(all_ids))])
        if none_ids:
            conditions.append(f"""NOT EXISTS (
                SELECT 1 FROM {schema}.observation_tag_assertions tag_none
                JOIN {schema}.vocabulary_concepts assigned_none
                  ON assigned_none.id = tag_none.concept_id AND assigned_none.project_id = tag_none.project_id
                JOIN {schema}.vocabulary_concepts requested_none
                  ON requested_none.project_id = tag_none.project_id
                 AND requested_none.id = ANY(%s::uuid[])
                 AND requested_none.kind = assigned_none.kind
                 AND requested_none.stable_concept_id = assigned_none.stable_concept_id
                WHERE tag_none.project_id = rois.project_id
                  AND tag_none.versioned_observation_id = rois.id
                  AND tag_none.is_current)""")
            params.append(list(none_ids))

    def _append_review_filter(self, conditions: list[str], params: list[Any], review_state: str) -> None:
        if review_state == "any":
            return
        if review_state not in {"verified", "rejected", "needs_review", "unreviewed"}:
            raise ValueError("Unknown Review state.")
        schema = self.repository.schema
        if review_state == "unreviewed":
            conditions.append(f"""NOT EXISTS (
                SELECT 1 FROM {schema}.observation_review_assertions review
                WHERE review.project_id = rois.project_id
                  AND review.versioned_observation_id = rois.id AND review.is_current)""")
        else:
            conditions.append(f"""EXISTS (
                SELECT 1 FROM {schema}.observation_review_assertions review
                WHERE review.project_id = rois.project_id
                  AND review.versioned_observation_id = rois.id
                  AND review.is_current AND review.status = %s)""")
            params.append(review_state)

    def _append_evidence_filters(
        self, conditions: list[str], params: list[Any], *, evidence_source_run_id: UUID | str | None,
        model_source_id: UUID | str | None,
        evidence_state: str, confidence_min: float | None, confidence_max: float | None,
        prototype_similarity_min: float | None, prototype_similarity_max: float | None,
        evidence_disagreement: bool,
    ) -> None:
        if evidence_state not in {"any", "with", "without"}:
            raise ValueError("Unknown evidence state.")
        needs_evidence = evidence_state != "any" or any(
            value is not None for value in (confidence_min, confidence_max, prototype_similarity_min, prototype_similarity_max)
        ) or evidence_disagreement
        if not needs_evidence:
            return
        schema = self.repository.schema
        source_predicates: list[str] = [
            "(evidence.ml_claim_id IS NOT NULL OR item.id IS NOT NULL)",
            "(run.model_artifact_id IS NULL OR source_artifact.id IS NOT NULL)",
        ]
        source_params: list[Any] = []
        if evidence_source_run_id is not None:
            source_predicates.append("evidence.inference_run_id = %s")
            source_params.append(_uuid(evidence_source_run_id, name="evidence_source_run_id"))
        if model_source_id is not None:
            source_predicates.append("source_artifact.id = %s")
            source_params.append(_uuid(model_source_id, name="model_source_id"))
        source_clause = " AND " + " AND ".join(source_predicates)
        if evidence_state == "without":
            if any(value is not None for value in (confidence_min, confidence_max, prototype_similarity_min, prototype_similarity_max)) or evidence_disagreement:
                raise ValueError("Evidence score and disagreement filters require evidence_state 'with' or 'any'.")
            conditions.append(f"""NOT EXISTS (
                SELECT 1 FROM {schema}.classification_evidence evidence
                JOIN {schema}.classification_inference_runs run
                  ON run.id = evidence.inference_run_id AND run.project_id = evidence.project_id
                LEFT JOIN {schema}.model_artifacts source_artifact
                  ON source_artifact.id = run.model_artifact_id
                 AND source_artifact.project_id = run.project_id
                 AND source_artifact.task = run.evidence_kind
                LEFT JOIN {schema}.classification_inference_batch_items item
                  ON item.inference_run_id = evidence.inference_run_id
                 AND item.project_id = evidence.project_id
                 AND item.versioned_observation_id = evidence.versioned_observation_id AND item.status = 'succeeded'
                WHERE evidence.project_id = rois.project_id AND evidence.versioned_observation_id = rois.id {source_clause})""")
            params.extend(source_params)
            return
        predicates: list[str] = []
        params.extend(source_params)
        confidence = "coalesce(evidence.ml_confidence_real::double precision,evidence.confidence)"
        if confidence_min is not None: predicates.append(f"{confidence} >= %s"); params.append(confidence_min)
        if confidence_max is not None: predicates.append(f"{confidence} <= %s"); params.append(confidence_max)
        prototype_similarity = "coalesce(evidence.ml_prototype_similarity_real::double precision, evidence.prototype_similarity, NULLIF(evidence.evidence_packet #>> '{evidence,prototype,nearest_similarity}', '')::double precision)"
        if prototype_similarity_min is not None: predicates.append(f"{prototype_similarity} >= %s"); params.append(prototype_similarity_min)
        if prototype_similarity_max is not None: predicates.append(f"{prototype_similarity} <= %s"); params.append(prototype_similarity_max)
        if evidence_disagreement:
            predicates.append("""evidence.predicted_class_index IS NOT NULL
                AND coalesce(evidence.prototype_class_index, NULLIF(evidence.evidence_packet #>> '{evidence,prototype,predicted_class}', '')::integer) IS NOT NULL
                AND evidence.predicted_class_index <> coalesce(evidence.prototype_class_index, NULLIF(evidence.evidence_packet #>> '{evidence,prototype,predicted_class}', '')::integer)""")
        conditions.append(f"""EXISTS (
            SELECT 1 FROM (
                SELECT evidence.* FROM {schema}.classification_evidence evidence
                JOIN {schema}.classification_inference_runs run
                  ON run.id = evidence.inference_run_id AND run.project_id = evidence.project_id
                LEFT JOIN {schema}.model_artifacts source_artifact
                  ON source_artifact.id = run.model_artifact_id
                 AND source_artifact.project_id = run.project_id
                 AND source_artifact.task = run.evidence_kind
                LEFT JOIN {schema}.classification_inference_batch_items item
                  ON item.inference_run_id = evidence.inference_run_id
                 AND item.project_id = evidence.project_id
                 AND item.versioned_observation_id = evidence.versioned_observation_id AND item.status = 'succeeded'
                WHERE evidence.project_id = rois.project_id
                  AND evidence.versioned_observation_id = rois.id {source_clause}
                ORDER BY coalesce(run.completed_at, evidence.created_at) DESC,
                         evidence.created_at DESC, run.id DESC, evidence.id DESC
                LIMIT 1
            ) AS evidence
            WHERE {' AND '.join(predicates) if predicates else 'true'})""")

    @staticmethod
    def _append_plot_filters(
        conditions: list[str], params: list[Any], plot_filters: Sequence[dict[str, Any]],
    ) -> None:
        """Compile Review plot ranges into the canonical observation predicate.

        Values are expressed in the display transform domain; NULL/non-finite
        values never match a rectangle. Validation of range shape/domain happens
        at the API boundary, while this whitelist prevents column injection for
        internal consumers such as frozen selections.
        """
        columns = {
            "area_px2": "rois.area", "perimeter_px": "rois.perimeter",
            "major_axis_px": "rois.major_axis_length", "minor_axis_px": "rois.minor_axis_length",
            "bbox_width_px": "rois.bbox_w", "bbox_height_px": "rois.bbox_h",
            "crop_width_px": "rois.crop_bbox_w", "crop_height_px": "rois.crop_bbox_h",
            "bbox_area_px2": _BBOX_AREA_SQL,
            "contour_area_px2": "rois.area",
            "centroid_x_px": "rois.centroid_x", "centroid_y_px": "rois.centroid_y",
            "mean_gray_value": "rois.mean_gray_value",
            "aspect_ratio": _ASPECT_RATIO_SQL,
            "analysis_component_1": "analysis_point.coordinates[1]",
            "analysis_component_2": "analysis_point.coordinates[2]",
            "analysis_component_3": "analysis_point.coordinates[3]",
        }
        for item in plot_filters:
            axis = item.get("axis") if isinstance(item, dict) else None
            transform = item.get("transform", "linear") if isinstance(item, dict) else None
            minimum = item.get("minimum") if isinstance(item, dict) else None
            maximum = item.get("maximum") if isinstance(item, dict) else None
            column = columns.get(axis)
            if column is None or transform not in {"linear", "log10", "sqrt", "reciprocal"}:
                raise ValueError("Unknown plot filter.")
            geometry_predicate = _BBOX_GEOMETRY_PRESENT_SQL if axis in {"bbox_area_px2", "aspect_ratio"} else None
            if transform == "sqrt" and axis in {"area_px2", "contour_area_px2", "bbox_area_px2"}:
                # A sqrt-space brush is monotonic over non-negative geometry.
                # Compile it in raw units so PostgreSQL can use geometry indexes.
                if maximum is not None and float(maximum) < 0:
                    conditions.append("(false)")
                    continue
                parts = [f"({column}) IS NOT NULL", f"({column}) >= 0"]
                if geometry_predicate:
                    parts.append(f"({geometry_predicate})")
                if minimum is not None:
                    parts.append(f"({column}) >= %s")
                    params.append(RefinementGenerationRepository._sqrt_raw_bound(float(minimum)))
                if maximum is not None:
                    parts.append(f"({column}) <= %s")
                    params.append(RefinementGenerationRepository._sqrt_raw_bound(float(maximum)))
                conditions.append("(" + " AND ".join(parts) + ")")
                continue
            if transform == "linear":
                expression = f"({column})::double precision"
            elif transform == "log10":
                expression = f"CASE WHEN ({column}) > 0 THEN log(10.0, ({column})::numeric)::double precision END"
            elif transform == "sqrt":
                expression = f"CASE WHEN ({column}) >= 0 THEN sqrt(({column})::double precision) END"
            else:
                expression = f"CASE WHEN ({column}) <> 0 THEN 1.0 / ({column})::double precision END"
            parts = [f"({column}) IS NOT NULL"]
            if geometry_predicate:
                parts.append(f"({geometry_predicate})")
            if minimum is not None:
                parts.append(f"{expression} >= %s")
                params.append(minimum)
            if maximum is not None:
                parts.append(f"{expression} <= %s")
                params.append(maximum)
            conditions.append("(" + " AND ".join(parts) + ")")

    @staticmethod
    def _sqrt_raw_bound(value: float) -> float:
        if not math.isfinite(value) or abs(value) > _SQRT_FLOAT_LIMIT:
            raise ValueError("Sqrt plot bounds are too large.")
        return max(value, 0.0) ** 2

    @staticmethod
    def _resolve_exact_evidence_run(
        inference_run_id: UUID | str | None,
        evidence_source_run_id: UUID | str | None,
    ) -> UUID | None:
        membership_run = None if inference_run_id is None else _uuid(inference_run_id, name="inference_run_id")
        source_run = None if evidence_source_run_id is None else _uuid(
            evidence_source_run_id, name="evidence_source_run_id",
        )
        if membership_run is not None and source_run is not None and membership_run != source_run:
            raise ValueError("Conflicting exact inference runs were selected.")
        return source_run or membership_run

    @staticmethod
    def _model_evidence_source_params(
        inference_run_id: UUID | str | None,
        model_source_id: UUID | str | None,
    ) -> list[Any]:
        exact_run = None if inference_run_id is None else _uuid(inference_run_id, name="inference_run_id")
        model_source = None if model_source_id is None else _uuid(model_source_id, name="model_source_id")
        return [exact_run, exact_run, model_source, model_source]

    @staticmethod
    def _model_evidence_params(
        scope_params: list[Any], *, inference_run_id: UUID | str | None,
        model_source_id: UUID | str | None,
        generation_id: UUID | str | None, run_id: UUID | str | None, population: str,
        analysis_product_id: UUID | str | None = None,
    ) -> list[Any]:
        """Place lateral evidence parameters after source-level preferred-scope parameters.

        The Production source contains project placeholders for both native
        preferred generations and completed imported generations.  Keeping that parameter ahead of the lateral join
        prevents a selected evidence run from accidentally being interpreted as
        a project id.
        """
        source_parameter_count = 2 * int(
            generation_id is None and run_id is None and population == "production"
        ) + int(analysis_product_id is not None)
        return [
            *scope_params[:source_parameter_count],
            *RefinementGenerationRepository._model_evidence_source_params(
                inference_run_id, model_source_id,
            ),
            *scope_params[source_parameter_count:],
        ]

    def list_output_geometry(
        self, generation_id: UUID, *, project_id: UUID, limit: int, observation_ids: Sequence[UUID] | None = None,
    ) -> list[dict[str, Any]]:
        with self.repository.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""SELECT id, {self.repository.schema}.refinement_candidate_identity(input_candidate_id, metadata) AS candidate_detection_id, frame_id,
                               bbox_x, bbox_y, bbox_w, bbox_h, area
                    FROM {self.repository.schema}.versioned_refined_rois rois
                    WHERE generation_id = %s AND project_id = %s
                      AND {visible_observation_sql(self.repository.schema)}
                      AND (%s::uuid[] IS NULL OR id = ANY(%s::uuid[]))
                    ORDER BY id LIMIT %s""",
                    (generation_id, project_id, observation_ids, observation_ids, limit),
                )
                return cursor.fetchall()

    def count_outputs(self, generation_id: UUID, *, project_id: UUID) -> int:
        with self.repository.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""SELECT count(*) AS total FROM {self.repository.schema}.versioned_refined_rois rois
                    WHERE generation_id = %s AND project_id = %s
                      AND {visible_observation_sql(self.repository.schema)}""",
                    (generation_id, project_id),
                )
                return cursor.fetchone()["total"]

    def _published_ids(
        self, cursor, generation: UUID, project: UUID, identities: Sequence[tuple[UUID, int]],
    ) -> list[UUID]:
        cursor.execute(
            f"""SELECT input_candidate_id, roi_index, id
            FROM {self.repository.schema}.versioned_refined_rois rois
            WHERE generation_id = %s AND project_id = %s
                      AND {visible_observation_sql(self.repository.schema)}""",
            (generation, project),
        )
        published = {(row["input_candidate_id"], row["roi_index"]): row["id"] for row in cursor.fetchall()}
        if published.keys() != set(identities):
            raise ValueError("Refinement output identities differ from the generation publication.")
        return [published[identity] for identity in identities]

    def _store_payloads(
        self, outputs: Sequence[tuple[UUID, DetectionRecord]], store,
    ) -> list[tuple[UUID, DetectionRecord]]:
        payloads: list[bytes] = []
        indexes: list[tuple[int | None, int | None]] = []
        for _, output in outputs:
            roi_index = mask_index = None
            packed = roi_plane_index(output.roi_format) == 0
            if packed and (
                roi_plane_index(output.mask_format) != 1
                or output.roi_payload != output.mask_payload
                or output.roi_payload_ref != output.mask_payload_ref
            ):
                raise ValueError("Versioned packed ROI output must share its image and mask payload.")
            if output.roi_payload is not None:
                roi_index = len(payloads)
                payloads.append(bytes(output.roi_payload))
            if packed:
                mask_index = roi_index
            elif output.mask_payload is not None:
                mask_index = len(payloads)
                payloads.append(bytes(output.mask_payload))
            indexes.append((roi_index, mask_index))
        if payloads and store is None:
            raise RuntimeError("Hot object storage is not configured for ROI payloads.")
        put_many = getattr(store, "put_many", None)
        refs = list(put_many(payloads)) if payloads and callable(put_many) else [
            store.put_store(payload) for payload in payloads
        ]
        if len(refs) != len(payloads):
            raise RuntimeError("Hot object storage returned an incorrect number of references.")
        for reference, payload in zip(refs, payloads):
            if bytes(store.get_store(str(reference))) != payload:
                raise RuntimeError("Hot object storage payload verification failed.")
        stored = []
        for (candidate_id, output), (roi_index, mask_index) in zip(outputs, indexes, strict=True):
            roi_ref = refs[roi_index] if roi_index is not None else output.roi_payload_ref
            mask_ref = refs[mask_index] if mask_index is not None else output.mask_payload_ref
            if roi_ref is None:
                raise ValueError("Versioned refined output requires an ROI payload reference.")
            stored.append((candidate_id, replace(
                output,
                roi_payload_ref=str(roi_ref),
                mask_payload_ref=None if mask_ref is None else str(mask_ref),
            )))
        return stored

    def _insert_sql(self) -> str:
        return f"""INSERT INTO {self.repository.schema}.versioned_refined_rois
        (project_id, generation_id, asset_id, input_candidate_id, acquisition_run_id, frame_id,
         roi_index, bbox_x, bbox_y, bbox_w, bbox_h,
         crop_bbox_x, crop_bbox_y, crop_bbox_w, crop_bbox_h,
         area, perimeter, major_axis_length, minor_axis_length,
         centroid_x, centroid_y, major_axis_center_x, major_axis_center_y,
         major_axis_orientation_degrees, major_axis_direction_degrees,
         min_gray_value, mean_gray_value, roi_payload_ref, mask_payload_ref,
         roi_payload_bytes, mask_payload_bytes, roi_encoding, roi_format, roi_dtype, roi_shape,
         mask_encoding, mask_format, mask_dtype, mask_shape, refinement_method, metadata)
        VALUES (%s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s,
                %s, %s, %s, %s,
                %s, %s, %s, %s,
                %s, %s, %s, %s,
                %s, %s,
                %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s::jsonb,
                %s, %s, %s, %s::jsonb, %s, %s::jsonb)
        ON CONFLICT (generation_id, input_candidate_id, roi_index) DO NOTHING"""

    @staticmethod
    def _output_parameters(
        generation: UUID,
        project: UUID,
        asset_id: UUID,
        candidate_id: UUID,
        output: DetectionRecord,
        *,
        roi_payload_bytes: int | None = None,
        mask_payload_bytes: int | None = None,
    ) -> tuple[Any, ...]:
        return (
            project, generation, asset_id, candidate_id, output.run_id, output.frame_id,
            output.roi_index, output.bbox_x, output.bbox_y, output.bbox_w, output.bbox_h,
            output.crop_bbox_x, output.crop_bbox_y, output.crop_bbox_w, output.crop_bbox_h,
            output.area, output.perimeter, output.major_axis_length, output.minor_axis_length,
            output.centroid_x, output.centroid_y, output.major_axis_center_x, output.major_axis_center_y,
            output.major_axis_orientation_degrees, output.major_axis_direction_degrees,
            output.min_gray_value, output.mean_gray_value,
            output.roi_payload_ref, output.mask_payload_ref,
            roi_payload_bytes if output.roi_payload is None else len(output.roi_payload),
            mask_payload_bytes if output.mask_payload is None else len(output.mask_payload),
            output.roi_encoding, output.roi_format, output.roi_dtype,
            json.dumps(json_ready(output.roi_shape)), output.mask_encoding,
            output.mask_format, output.mask_dtype, json.dumps(json_ready(output.mask_shape)),
            str(output.metadata.get("refinement_method") or "identity"),
            json.dumps(json_ready(output.metadata)),
        )
