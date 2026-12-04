"""Immutable persistence for versioned ROI-refinement outputs.

The processing-run submission service owns creation of a generation and its
frozen input rows. This repository reads those inputs and lets a worker publish
the resulting scientific products under its durable job lease.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from typing import Any, Sequence
from uuid import UUID

from ..domain import DetectionRecord
from ..utils.serialization import json_ready
from .postgres import PostgresRepository


VERSIONED_REFINEMENT_STAGE = "versioned_roi_refinement"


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

        prepared = self.prepare_outputs(normalized)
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
        stored = self._store_payloads(normalized)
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
    ) -> dict[str, Any] | None:
        output = _uuid(output_id, name="output_id")
        project = _uuid(project_id, name="project_id")
        schema = self.repository.schema
        columns = "rois.*"
        joins = ""
        if include_context:
            columns += f", asset.filename AS asset_filename, {self._current_annotation_projection()}"
            joins = f"""JOIN {schema}.raw_assets AS asset
                ON asset.id = rois.asset_id AND asset.project_id = rois.project_id
                {self._current_annotation_joins()}"""
        with self.repository.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"SELECT {columns} FROM {schema}.versioned_refined_rois AS rois {joins} "
                    "WHERE rois.id = %s AND rois.project_id = %s",
                    (output, project),
                )
                row = cursor.fetchone()
        if row is not None:
            row["candidate_detection_id"] = row["input_candidate_id"]
        return row

    def list_outputs(
        self,
        generation_id: UUID | str,
        *,
        project_id: UUID | str,
        after_id: UUID | str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        generation = _uuid(generation_id, name="generation_id")
        project = _uuid(project_id, name="project_id")
        after = None if after_id is None else _uuid(after_id, name="after_id")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 250:
            raise ValueError("limit must be between 1 and 250.")
        with self.repository.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""SELECT id, project_id, generation_id, asset_id, input_candidate_id,
                               input_candidate_id AS candidate_detection_id,
                               acquisition_run_id, frame_id, roi_index,
                               bbox_x, bbox_y, bbox_w, bbox_h,
                               crop_bbox_x, crop_bbox_y, crop_bbox_w, crop_bbox_h,
                               area, perimeter, major_axis_length, minor_axis_length,
                               centroid_x, centroid_y, major_axis_center_x, major_axis_center_y,
                               major_axis_orientation_degrees, major_axis_direction_degrees,
                               min_gray_value, mean_gray_value, roi_payload_ref, mask_payload_ref,
                               roi_payload_bytes, mask_payload_bytes, roi_encoding, roi_format,
                               roi_dtype, roi_shape, mask_encoding, mask_format, mask_dtype,
                               mask_shape, refinement_method, metadata, created_at
                    FROM {self.repository.schema}.versioned_refined_rois
                    WHERE generation_id = %s AND project_id = %s
                      AND (%s::uuid IS NULL OR id > %s::uuid)
                    ORDER BY id LIMIT %s""",
                    (generation, project, after, after, limit),
                )
                return cursor.fetchall()

    def query_outputs(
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
        sort: str = "recorded",
        after_recorded: tuple[Any, UUID] | None = None,
        after_area: tuple[float | None, UUID] | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """List immutable observations in one historical or live Production scope.

        The caller validates the scope itself.  With no generation this reads the
        latest preferred revision for each asset, rather than mixing every
        historical generation into the project-wide view.
        """
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 251:
            raise ValueError("limit must be between 1 and 251.")
        if sort not in {"recorded", "area"}:
            raise ValueError("Unknown observation sort.")
        source, conditions, params = self._observation_scope(
            project_id, generation_id, run_id, asset_id, search,
            label_id=label_id, annotation_state=annotation_state,
        )
        if method:
            conditions.append("rois.refinement_method = %s")
            params.append(method)

        if sort == "recorded":
            if after_recorded is not None:
                conditions.append("(rois.created_at, rois.id) > (%s, %s)")
                params.extend(after_recorded)
            order = "rois.created_at, rois.id"
        else:
            # A NULL area is always after a measured area. UUID makes ties stable.
            if after_area is not None:
                area, output_id = after_area
                if area is None:
                    conditions.append("(rois.area IS NULL AND rois.id > %s)")
                    params.append(output_id)
                else:
                    conditions.append(
                        "(rois.area IS NULL OR rois.area < %s OR (rois.area = %s AND rois.id > %s))"
                    )
                    params.extend([area, area, output_id])
            order = "rois.area DESC NULLS LAST, rois.id"

        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT rois.id, rois.project_id, rois.generation_id, rois.asset_id,
                           asset.filename AS asset_filename,
                           rois.input_candidate_id AS candidate_detection_id, rois.frame_id,
                           rois.roi_index, rois.bbox_x, rois.bbox_y, rois.bbox_w, rois.bbox_h,
                           rois.crop_bbox_x, rois.crop_bbox_y, rois.crop_bbox_w, rois.crop_bbox_h,
                           rois.area, rois.roi_shape, rois.refinement_method, rois.created_at,
                           {self._current_annotation_projection()}
                    FROM {source}
                    JOIN {self.repository.schema}.raw_assets AS asset
                      ON asset.id = rois.asset_id AND asset.project_id = rois.project_id
                    {self._current_annotation_joins()}
                    WHERE {' AND '.join(conditions)}
                    ORDER BY {order} LIMIT %s""",
                [*params, limit],
            )
            return cursor.fetchall()

    def list_output_methods(
        self,
        *,
        project_id: UUID | str,
        generation_id: UUID | str | None = None,
        run_id: UUID | str | None = None,
        asset_id: UUID | str | None = None,
        search: str | None = None,
        label_id: UUID | None = None,
        annotation_state: str = "any",
    ) -> list[str]:
        """Return full-scope method facets without depending on the page window."""
        source, conditions, params = self._observation_scope(
            project_id, generation_id, run_id, asset_id, search,
            label_id=label_id, annotation_state=annotation_state,
        )
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT DISTINCT rois.refinement_method
                    FROM {source}
                    JOIN {self.repository.schema}.raw_assets AS asset
                      ON asset.id = rois.asset_id AND asset.project_id = rois.project_id
                    WHERE {' AND '.join(conditions)}
                    ORDER BY rois.refinement_method""",
                params,
            )
            return [row["refinement_method"] for row in cursor.fetchall()]

    def analysis_rows(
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
        sample_seed: int = 0,
        limit: int = 2_000,
    ) -> tuple[int, list[dict[str, Any]]]:
        """Return a stable bounded sample and its full matching scope count.

        The server owns the sample ordering so a scatter plot never implies that
        a browser-loaded gallery page is its complete scientific cohort.
        """
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 10_000:
            raise ValueError("analysis sample limit must be between 1 and 10,000.")
        source, conditions, params = self._observation_scope(
            project_id, generation_id, run_id, asset_id, search,
            label_id=label_id, annotation_state=annotation_state,
        )
        if method:
            conditions.append("rois.refinement_method = %s")
            params.append(method)
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT rois.id, rois.asset_id, asset.filename AS asset_filename,
                           rois.area, rois.perimeter, rois.major_axis_length,
                           rois.minor_axis_length, rois.bbox_w, rois.bbox_h,
                           rois.crop_bbox_w, rois.crop_bbox_h, rois.centroid_x,
                           rois.centroid_y, rois.mean_gray_value,
                           count(*) OVER () AS scope_total
                    FROM {source}
                    JOIN {self.repository.schema}.raw_assets AS asset
                      ON asset.id = rois.asset_id AND asset.project_id = rois.project_id
                    WHERE {' AND '.join(conditions)}
                    ORDER BY md5(rois.id::text || %s), rois.id
                    LIMIT %s""",
                [*params, str(sample_seed), limit],
            )
            rows = cursor.fetchall()
        return (0 if not rows else int(rows[0]["scope_total"]), rows)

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
    ) -> tuple[str, list[str], list[Any]]:
        project = _uuid(project_id, name="project_id")
        schema = self.repository.schema
        source = f"{schema}.versioned_refined_rois AS rois"
        conditions = ["rois.project_id = %s"]
        params: list[Any] = [project]
        # The unqualified Production workspace is an active-asset view. Exact
        # asset, generation, and processing-run scopes are deliberate history
        # lookups and must remain readable after an asset is archived.
        if generation_id is None and run_id is None and asset_id is None:
            conditions.append("NOT (asset.metadata ? 'asset_archive')")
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
        else:
            source += f""" JOIN (
                SELECT DISTINCT ON (asset_id) asset_id, generation_id
                FROM {schema}.preferred_refinement_revisions
                WHERE project_id = %s
                ORDER BY asset_id, revision DESC
            ) AS preferred ON preferred.asset_id = rois.asset_id
                AND preferred.generation_id = rois.generation_id"""
            params.insert(0, project)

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

        needle = search.strip() if search else ""
        if needle:
            matches = ["strpos(lower(asset.filename), lower(%s)) > 0",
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

    def list_output_geometry(
        self, generation_id: UUID, *, project_id: UUID, limit: int, observation_ids: Sequence[UUID] | None = None,
    ) -> list[dict[str, Any]]:
        with self.repository.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""SELECT id, input_candidate_id AS candidate_detection_id, frame_id,
                               bbox_x, bbox_y, bbox_w, bbox_h, area
                    FROM {self.repository.schema}.versioned_refined_rois
                    WHERE generation_id = %s AND project_id = %s
                      AND (%s::uuid[] IS NULL OR id = ANY(%s::uuid[]))
                    ORDER BY id LIMIT %s""",
                    (generation_id, project_id, observation_ids, observation_ids, limit),
                )
                return cursor.fetchall()

    def count_outputs(self, generation_id: UUID, *, project_id: UUID) -> int:
        with self.repository.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""SELECT count(*) AS total FROM {self.repository.schema}.versioned_refined_rois
                    WHERE generation_id = %s AND project_id = %s""",
                    (generation_id, project_id),
                )
                return cursor.fetchone()["total"]

    def _published_ids(
        self, cursor, generation: UUID, project: UUID, identities: Sequence[tuple[UUID, int]],
    ) -> list[UUID]:
        cursor.execute(
            f"""SELECT input_candidate_id, roi_index, id
            FROM {self.repository.schema}.versioned_refined_rois
            WHERE generation_id = %s AND project_id = %s""",
            (generation, project),
        )
        published = {(row["input_candidate_id"], row["roi_index"]): row["id"] for row in cursor.fetchall()}
        if published.keys() != set(identities):
            raise ValueError("Refinement output identities differ from the generation publication.")
        return [published[identity] for identity in identities]

    def _store_payloads(
        self, outputs: Sequence[tuple[UUID, DetectionRecord]],
    ) -> list[tuple[UUID, DetectionRecord]]:
        payloads: list[bytes] = []
        for _, output in outputs:
            if output.roi_payload is not None:
                payloads.append(bytes(output.roi_payload))
            if output.mask_payload is not None:
                payloads.append(bytes(output.mask_payload))
        if payloads and self.repository.hot_store is None:
            raise RuntimeError("Hot object storage is not configured for ROI payloads.")
        put_many = getattr(self.repository.hot_store, "put_many", None)
        refs = list(put_many(payloads)) if payloads and callable(put_many) else [
            self.repository.hot_store.put_store(payload) for payload in payloads
        ]
        if len(refs) != len(payloads):
            raise RuntimeError("Hot object storage returned an incorrect number of references.")
        for reference, payload in zip(refs, payloads):
            if bytes(self.repository.hot_store.get_store(str(reference))) != payload:
                raise RuntimeError("Hot object storage payload verification failed.")
        iterator = iter(refs)
        stored = []
        for candidate_id, output in outputs:
            roi_ref = next(iterator) if output.roi_payload is not None else output.roi_payload_ref
            mask_ref = next(iterator) if output.mask_payload is not None else output.mask_payload_ref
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
