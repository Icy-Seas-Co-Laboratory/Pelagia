"""Immutable publication of products from one in-memory recipe work unit.

Large payloads are written and verified by the scientific array I/O service
before this repository is called.  This repository authorizes their metadata
against a frozen source-frame binding and commits the complete unit under the
current processing-job lease.  It deliberately does not promote products into
the legacy candidate/refinement projections.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID, uuid5

import numpy as np
import psycopg
from psycopg import sql

from ..domain import PipelineStage
from ..processing.roi_codec import roi_plane_dtype, roi_plane_index
from .postgres import PostgresRepository


RECIPE_JOB_STAGE = PipelineStage.SEGMENT.value
_CHECKPOINT_NAMESPACE = UUID("a8171e74-b03e-5bed-8ea0-b42454ee9b2e")
_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_FORMATS_BY_ENCODING = {
    "png": "png",
    "jpg": "jpg",
    "jxl": "jxl",
    "jxs": "jxs",
    "raw": "raw_ndarray_c_order",
    "zstd": "zstd_ndarray_c_order",
}
_DESCRIPTOR_KEYS = frozenset({
    "payload_ref",
    "encoding",
    "format",
    "dtype",
    "shape",
    "byte_count",
    "sha256",
    "quality",
    "payload_byte_count",
})
_DESCRIPTOR_REQUIRED_KEYS = frozenset({
    "payload_ref", "encoding", "format", "dtype", "shape", "byte_count", "sha256",
})
_INPUT_BINDING_KEYS = frozenset({
    "frame_id", "asset_id", "run_id", "payload_ref", "encoding", "format", "dtype",
    "shape", "source_metadata",
})
_INPUT_BINDING_REQUIRED_KEYS = _INPUT_BINDING_KEYS - {"source_metadata"}
_ROI_PLANE_KEY = re.compile(r"^(candidate|refined)/[0-9]+/(image|mask)$")
_CANDIDATE_CONTEXT_KEYS = (
    "actual_padding", "assembly_method", "bbox_coordinate_space", "candidate_generation_threshold",
    "candidate_generation_threshold_source", "candidate_limit", "candidate_limit_applied", "collections",
    "detection_stage", "foreground_polarity", "major_axis_orientation_coordinate_system",
    "major_axis_orientation_method", "mask_augmentation_layers", "mask_augmentation_steps",
    "mask_coordinate_space", "mask_kind", "padding", "processed_frame_shape", "roi_measurements",
    "source_frame_number", "source_frame_type", "stage_counts", "threshold_method",
)
_PRODUCT_INSERT_BATCH_MAX_ROWS = 256
_PRODUCT_INSERT_BATCH_MAX_JSON_BYTES = 1_000_000


class ProcessingRecipeConflict(ValueError):
    """A deterministic work-unit identity was replayed with different content."""


def _uuid(value: UUID | str, *, name: str) -> UUID:
    try:
        return UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a UUID.") from exc


def _json_value(value: Any, *, name: str) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{name} must contain only finite JSON numbers.")
        return value
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError(f"{name} object keys must be strings.")
            result[key] = _json_value(item, name=name)
        return result
    if isinstance(value, (list, tuple)):
        return [_json_value(item, name=name) for item in value]
    raise ValueError(f"{name} must contain only JSON values.")


def _json_object(value: Mapping[str, Any], *, name: str) -> dict[str, Any]:
    normalized = _json_value(value, name=name)
    if not isinstance(normalized, dict):  # pragma: no cover - guarded by the type contract
        raise ValueError(f"{name} must be a JSON object.")
    return normalized


def _bounded_text(value: Any, *, name: str, limit: int) -> str:
    text = str(value).strip()
    if not 1 <= len(text) <= limit:
        raise ValueError(f"{name} must contain between 1 and {limit} characters.")
    return text


def _shape(value: Any, *, name: str) -> list[int]:
    if not isinstance(value, (list, tuple)) or not value or len(value) > 16:
        raise ValueError(f"{name} must be a non-empty array shape with at most 16 dimensions.")
    shape: list[int] = []
    for dimension in value:
        if isinstance(dimension, bool) or not isinstance(dimension, int) or dimension < 1:
            raise ValueError(f"{name} dimensions must be positive integers.")
        shape.append(dimension)
    return shape


def _nonnegative_int(value: Any, *, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a non-negative integer.")
    return value


def _input_binding(value: Mapping[str, Any]) -> dict[str, Any]:
    binding = _json_object(value, name="input_binding")
    missing = _INPUT_BINDING_REQUIRED_KEYS - binding.keys()
    unknown = binding.keys() - _INPUT_BINDING_KEYS
    if missing or unknown:
        detail = []
        if missing:
            detail.append(f"missing {sorted(missing)}")
        if unknown:
            detail.append(f"unknown {sorted(unknown)}")
        raise ValueError(f"input_binding has invalid fields: {', '.join(detail)}.")
    for key in ("frame_id", "asset_id", "run_id"):
        binding[key] = str(_uuid(binding[key], name=f"input_binding.{key}"))
    for key in ("payload_ref", "encoding", "format", "dtype"):
        binding[key] = _bounded_text(
            binding[key], name=f"input_binding.{key}", limit=2048 if key == "payload_ref" else 128,
        )
    binding["shape"] = _shape(binding["shape"], name="input_binding.shape")
    if "source_metadata" in binding and not isinstance(binding["source_metadata"], dict):
        raise ValueError("input_binding.source_metadata must be a JSON object.")
    return binding


def _descriptor(value: Mapping[str, Any], *, product_key: str) -> dict[str, Any]:
    descriptor = _json_object(value, name=f"products[{product_key}].descriptor")
    missing = _DESCRIPTOR_REQUIRED_KEYS - descriptor.keys()
    unknown = descriptor.keys() - _DESCRIPTOR_KEYS
    if missing or unknown:
        detail = []
        if missing:
            detail.append(f"missing {sorted(missing)}")
        if unknown:
            detail.append(f"unknown {sorted(unknown)}")
        raise ValueError(f"Product descriptor has invalid fields: {', '.join(detail)}.")
    for key in ("payload_ref", "encoding", "format", "dtype"):
        descriptor[key] = _bounded_text(
            descriptor[key], name=f"products[{product_key}].descriptor.{key}",
            limit=2048 if key == "payload_ref" else 128,
        )
    plane_index = roi_plane_index(descriptor["format"])
    expected_format = _FORMATS_BY_ENCODING.get(descriptor["encoding"])
    if plane_index is None and (expected_format is None or descriptor["format"] != expected_format):
        raise ValueError(f"products[{product_key}].descriptor format does not match its codec.")
    if plane_index is not None and descriptor["encoding"] != "zstd":
        raise ValueError(f"products[{product_key}].descriptor packed ROI plane must use zstd.")
    descriptor["shape"] = _shape(
        descriptor["shape"], name=f"products[{product_key}].descriptor.shape",
    )
    descriptor["byte_count"] = _nonnegative_int(
        descriptor["byte_count"], name=f"products[{product_key}].descriptor.byte_count",
    )
    supplied_dtype = descriptor["dtype"]
    try:
        dtype = np.dtype(supplied_dtype)
    except TypeError as exc:
        raise ValueError(f"products[{product_key}].descriptor.dtype is invalid.") from exc
    if dtype.hasobject:
        raise ValueError(f"products[{product_key}].descriptor.dtype cannot contain objects.")
    if supplied_dtype != dtype.str:
        raise ValueError(f"products[{product_key}].descriptor.dtype must use NumPy dtype.str form.")
    descriptor["dtype"] = dtype.str
    if plane_index is not None:
        expected_plane = 0 if product_key.endswith("/image") else 1 if product_key.endswith("/mask") else None
        if expected_plane is None or plane_index != expected_plane or len(descriptor["shape"]) != 2:
            raise ValueError(
                f"products[{product_key}].descriptor packed ROI plane does not match its logical product."
            )
        try:
            physical_dtype = roi_plane_dtype(descriptor["format"], dtype)
        except ValueError as exc:
            raise ValueError(
                f"products[{product_key}].descriptor packed ROI plane dtype is invalid."
            ) from exc
        if physical_dtype.itemsize < dtype.itemsize:
            raise ValueError(
                f"products[{product_key}].descriptor packed ROI plane cannot represent its logical dtype."
            )
    expected_bytes = int(dtype.itemsize * math.prod(descriptor["shape"]))
    if descriptor["byte_count"] != expected_bytes:
        raise ValueError(
            f"products[{product_key}].descriptor.byte_count does not match dtype and shape."
        )
    sha256 = str(descriptor["sha256"])
    if not _SHA256_PATTERN.fullmatch(sha256):
        raise ValueError(f"products[{product_key}].descriptor.sha256 must be a SHA-256 hex digest.")
    descriptor["sha256"] = sha256
    quality = descriptor.get("quality")
    if quality is not None and (
        isinstance(quality, bool) or not isinstance(quality, int) or not 0 <= quality <= 100
    ):
        raise ValueError(f"products[{product_key}].descriptor.quality must be null or 0 through 100.")
    if descriptor.get("payload_byte_count") is not None:
        descriptor["payload_byte_count"] = _nonnegative_int(
            descriptor["payload_byte_count"],
            name=f"products[{product_key}].descriptor.payload_byte_count",
        )
    return descriptor


def _products(values: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    products: list[dict[str, Any]] = []
    descriptors: dict[str, dict[str, Any]] = {}
    for value in values:
        item = _json_object(value, name="products")
        if set(item) != {"product_key", "role", "descriptor", "metadata"}:
            raise ValueError(
                "Each product must contain exactly product_key, role, descriptor, and metadata."
            )
        product_key = _bounded_text(item["product_key"], name="product_key", limit=512)
        if product_key in descriptors:
            raise ValueError("Product keys must be unique within a recipe work unit.")
        role = _bounded_text(item["role"], name="role", limit=128)
        if not isinstance(item["descriptor"], dict) or not isinstance(item["metadata"], dict):
            raise ValueError("Product descriptor and metadata must be JSON objects.")
        descriptor = _descriptor(item["descriptor"], product_key=product_key)
        descriptors[product_key] = descriptor
        products.append({
            "product_key": product_key,
            "role": role,
            "descriptor": descriptor,
            "metadata": item["metadata"],
        })
    for key, descriptor in descriptors.items():
        index = roi_plane_index(descriptor["format"])
        if index is None:
            continue
        paired_key = f"{key.rsplit('/', 1)[0]}/{'mask' if index == 0 else 'image'}"
        paired = descriptors.get(paired_key)
        if (
            paired is None
            or roi_plane_index(paired["format"]) != 1 - index
            or any(descriptor.get(field) != paired.get(field)
                   for field in ("payload_ref", "sha256", "shape", "payload_byte_count"))
            or roi_plane_dtype(descriptor["format"], descriptor["dtype"])
            != roi_plane_dtype(paired["format"], paired["dtype"])
        ):
            raise ValueError(f"Packed recipe product {key!r} has no matching plane descriptor.")
    return sorted(products, key=lambda product: product["product_key"])


def _candidate_checkpoint_context(
    products: Sequence[Mapping[str, Any]], result: Mapping[str, Any], binding: Mapping[str, Any],
) -> dict[str, Any]:
    records = [
        product["metadata"].get("record_metadata")
        for product in products
        if product["role"] == "candidate_roi_image"
    ]
    if len(records) < 2 or any(not isinstance(record, dict) for record in records):
        return {}
    first = records[0]
    counts = result.get("counts")
    settings = result.get("settings")
    segmentation = settings.get("segmentation") if isinstance(settings, dict) else None
    segmentation = segmentation if isinstance(segmentation, dict) else {}
    derived = {
        name: segmentation[setting] for name, setting in (
            ("padding", "padding"), ("assembly_method", "roi_assembly_method"),
            ("threshold_method", "threshold_method"), ("mask_augmentation_layers", "mask_augmentation_layers"),
            ("mask_augmentation_steps", "mask_augmentation_steps"),
        )
        if setting in segmentation
    }
    if isinstance(counts, dict):
        derived["stage_counts"] = {key: value for key, value in counts.items() if key != "refined_detection_count"}
    source_metadata = binding.get("source_metadata") or {}
    derived.update({name: source_metadata[name] for name in ("collections", "source_frame_number") if name in source_metadata})
    # Compare exact JSON values so booleans and numbers stay distinct. Values
    # already available from the checkpoint need no second copy here.
    return {
        key: first[key] for key in _CANDIDATE_CONTEXT_KEYS
        if key in first and (key not in derived or json.dumps(derived[key], sort_keys=True) != json.dumps(first[key], sort_keys=True))
        and all(key in record and json.dumps(record[key], sort_keys=True) == json.dumps(first[key], sort_keys=True)
                for record in records[1:])
    }


def _publication_fingerprint(document: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        document, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(b"pelagia-processing-recipe-publication:v1\0" + encoded).hexdigest()


class ProcessingRecipeProductRepository:
    """Publish and read complete, immutable generalized-recipe work units."""

    def __init__(self, repository: PostgresRepository) -> None:
        self.repository = repository

    def publish(
        self,
        *,
        project_id: UUID | str,
        job_id: UUID | str,
        worker_id: str,
        lease_token: UUID | str,
        unit_key: str,
        recipe_hash: str,
        input_binding: Mapping[str, Any],
        storage_policy: Mapping[str, Any],
        products: Sequence[Mapping[str, Any]],
        result_metadata: Mapping[str, Any] | None = None,
        include_products: bool = True,
    ) -> dict[str, Any]:
        """Atomically register one fully staged work unit under its job lease."""
        project = _uuid(project_id, name="project_id")
        job = _uuid(job_id, name="job_id")
        lease = _uuid(lease_token, name="lease_token")
        worker = _bounded_text(worker_id, name="worker_id", limit=512)
        unit = _bounded_text(unit_key, name="unit_key", limit=512)
        recipe = _bounded_text(recipe_hash, name="recipe_hash", limit=256)
        binding = _input_binding(input_binding)
        policy = _json_object(storage_policy, name="storage_policy")
        policy_project_id = policy.get("project_id")
        if policy_project_id is None:
            raise ValueError("Frozen storage_policy must include its project_id.")
        if _uuid(policy_project_id, name="storage_policy.project_id") != project:
            raise ValueError("Frozen storage policy belongs to a different project.")
        policy["project_id"] = str(project)
        result = _json_object(result_metadata or {}, name="result_metadata")
        normalized_products = _products(products)
        checkpoint_id = uuid5(_CHECKPOINT_NAMESPACE, f"{project}:{job}:{unit}")
        document = {
            "project_id": str(project),
            "job_id": str(job),
            "unit_key": unit,
            "recipe_hash": recipe,
            "input_binding": binding,
            "storage_policy": policy,
            "products": normalized_products,
            "result_metadata": result,
        }
        fingerprint = _publication_fingerprint(document)

        with self.repository.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"SELECT stage FROM {self.repository.schema}.processing_jobs "
                    "WHERE id = %s AND project_id = %s",
                    (job, project),
                )
                job_row = cursor.fetchone()
                if job_row is None:
                    raise ValueError("Processing recipe job is unavailable in this project.")
                job_stage = str(job_row["stage"])
                if job_stage != RECIPE_JOB_STAGE:
                    raise ValueError("Generalized recipe products currently require a segment job.")
                self.repository._assert_refinement_publication_claim(
                    cursor,
                    job_id=str(job),
                    project_id=str(project),
                    worker_id=worker,
                    lease_token=str(lease),
                    stage=job_stage,
                )
                self._validate_job_and_input(
                    cursor, project_id=project, job_id=job, binding=binding,
                )
                cursor.execute(
                    f"""SELECT * FROM {self.repository.schema}.processing_recipe_checkpoints
                    WHERE id = %s AND project_id = %s FOR NO KEY UPDATE""",
                    (checkpoint_id, project),
                )
                existing = cursor.fetchone()
                if existing is not None:
                    if existing["publication_fingerprint"] != fingerprint:
                        raise ProcessingRecipeConflict(
                            "This recipe work unit was already published with different frozen inputs, "
                            "settings, policy, products, or results."
                        )
                    checkpoint = self._read_checkpoint(cursor, existing, include_products=include_products)
                    connection.commit()
                    return checkpoint
                candidate_context = _candidate_checkpoint_context(normalized_products, result, binding)
                stored_result = {**result, "candidate_metadata_context": candidate_context} if candidate_context else result
                cursor.execute(
                    f"""INSERT INTO {self.repository.schema}.processing_recipe_checkpoints
                        (id, project_id, job_id, frame_id, asset_id, run_id, unit_key, recipe_hash,
                         publication_fingerprint, input_binding, storage_policy, result_metadata,
                         product_count)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb,
                            %s::jsonb, %s)
                    RETURNING *""",
                    (
                        checkpoint_id, project, job, binding["frame_id"], binding["asset_id"],
                        binding["run_id"], unit, recipe, fingerprint,
                        json.dumps(binding, sort_keys=True), json.dumps(policy, sort_keys=True),
                        json.dumps(stored_result, sort_keys=True), len(normalized_products),
                    ),
                )
                checkpoint_row = cursor.fetchone()
                self._insert_products(
                    cursor, project=project, checkpoint_id=checkpoint_id,
                    products=normalized_products,
                )
                checkpoint = self._hydrate(cursor, checkpoint_row) if include_products else checkpoint_row
            connection.commit()
        return checkpoint

    def _insert_products(
        self,
        cursor,
        *,
        project: UUID,
        checkpoint_id: UUID,
        products: list[dict[str, Any]],
    ) -> None:
        # Keep separate logical products in the publication fingerprint and
        # checkpoint count. The mask UUID remains addressable through the image
        # row and matches the identity used by historical publications.
        products_by_key = {product["product_key"]: product for product in products}
        standalone: list[dict[str, str]] = []
        rois: list[dict[str, str]] = []
        for product in products:
            key = product["product_key"]
            plane = _ROI_PLANE_KEY.fullmatch(key)
            if plane is not None and plane[2] == "mask":
                image_key = f"{key.removesuffix('/mask')}/image"
                if image_key not in products_by_key:
                    raise ValueError(f"Recipe mask {key!r} requires an owning image.")
                continue
            record = {
                "id": str(uuid5(checkpoint_id, key)),
                "project_id": str(project),
                "checkpoint_id": str(checkpoint_id),
                "descriptor_json": json.dumps(product["descriptor"], sort_keys=True),
                "metadata_json": json.dumps(product["metadata"], sort_keys=True),
            }
            if plane is None:
                standalone.append({**record, "product_key": key, "role": product["role"]})
                continue
            stage = plane[1]
            roi_key = key.removesuffix("/image")
            mask = products_by_key.get(f"{roi_key}/mask")
            if (
                mask is None
                or product["role"] != f"{stage}_roi_image"
                or mask["role"] != f"{stage}_roi_mask"
                or record["metadata_json"] != json.dumps(mask["metadata"], sort_keys=True)
            ):
                raise ValueError(f"Recipe ROI {roi_key!r} requires an image and mask with shared metadata.")
            rois.append({
                **record,
                "roi_key": roi_key,
                "mask_id": str(uuid5(checkpoint_id, mask["product_key"])),
                "mask_descriptor_json": json.dumps(mask["descriptor"], sort_keys=True),
            })
        for batch in self._product_insert_batches(standalone):
            cursor.execute(
                f"""WITH source AS (
                    SELECT * FROM jsonb_to_recordset(%s::jsonb) AS row(
                        id text, project_id text, checkpoint_id text, product_key text,
                        role text, descriptor_json text, metadata_json text
                    )
                )
                INSERT INTO {self.repository.schema}.processing_recipe_products
                    (id, project_id, checkpoint_id, product_key, role, descriptor, metadata)
                SELECT id::uuid, project_id::uuid, checkpoint_id::uuid, product_key, role,
                       descriptor_json::jsonb, metadata_json::jsonb
                FROM source""",
                (self._product_records_json(batch),),
            )
            if cursor.rowcount != len(batch):
                raise RuntimeError("Processing recipe checkpoint has an incomplete product set.")
        for batch in self._product_insert_batches(rois):
            cursor.execute(
                f"""WITH source AS (
                    SELECT * FROM jsonb_to_recordset(%s::jsonb) AS row(
                        id text, mask_id text, project_id text, checkpoint_id text, roi_key text,
                        descriptor_json text, mask_descriptor_json text, metadata_json text
                    )
                )
                INSERT INTO {self.repository.schema}.processing_recipe_roi_products
                    (id, mask_id, project_id, checkpoint_id, roi_key,
                     image_descriptor, mask_descriptor, metadata)
                SELECT source.id::uuid, mask_id::uuid, source.project_id::uuid, source.checkpoint_id::uuid, roi_key,
                       descriptor_json::jsonb, mask_descriptor_json::jsonb,
                       CASE WHEN octet_length(compact.metadata::text) < octet_length((metadata_json::jsonb)::text)
                            THEN compact.metadata ELSE metadata_json::jsonb END
                FROM source
                JOIN {self.repository.schema}.processing_recipe_checkpoints checkpoint
                  ON checkpoint.id=source.checkpoint_id::uuid AND checkpoint.project_id=source.project_id::uuid
                CROSS JOIN LATERAL (
                    SELECT {self.repository.schema}.store_recipe_candidate_metadata(
                        metadata_json::jsonb, roi_key, checkpoint.result_metadata, checkpoint.input_binding
                    ) AS metadata OFFSET 0
                ) compact""",
                (self._product_records_json(batch),),
            )
            if cursor.rowcount != len(batch):
                raise RuntimeError("Processing recipe checkpoint has an incomplete ROI set.")

    def _insert_metadata_pairs(self, cursor, pairs: list[dict[str, str]]) -> None:
        """Insert pair metadata before members so the scoped FK is immediately valid."""
        for batch in self._product_insert_batches(pairs):
            cursor.execute(
                f"""WITH source AS (
                    SELECT * FROM jsonb_to_recordset(%s::jsonb) AS row(
                        id text, project_id text, checkpoint_id text, pair_key text,
                        metadata_json text
                    )
                )
                INSERT INTO {self.repository.schema}.processing_recipe_product_pairs
                    (id, project_id, checkpoint_id, pair_key, metadata)
                SELECT id::uuid, project_id::uuid, checkpoint_id::uuid, pair_key,
                       metadata_json::jsonb
                FROM source""",
                (self._product_records_json(batch),),
            )

    @staticmethod
    def _product_records_json(records: list[dict[str, str]]) -> str:
        return json.dumps(records, separators=(",", ":"), allow_nan=False)

    def _product_insert_batches(
        self, records: list[dict[str, str]],
    ) -> list[list[dict[str, str]]]:
        """Bound each SQL payload; one intrinsically large product remains atomic."""
        batches: list[list[dict[str, str]]] = []
        batch: list[dict[str, str]] = []
        batch_bytes = 2
        for record in records:
            record_bytes = len(self._product_records_json([record]).encode("utf-8"))
            if batch and (
                len(batch) >= _PRODUCT_INSERT_BATCH_MAX_ROWS
                or batch_bytes + record_bytes > _PRODUCT_INSERT_BATCH_MAX_JSON_BYTES
            ):
                batches.append(batch)
                batch = []
                batch_bytes = 2
            batch.append(record)
            batch_bytes += record_bytes
        if batch:
            batches.append(batch)
        return batches

    def normalize_pair_metadata(
        self, *, batch_size: int = 250, project_id: UUID | str | None = None,
        checkpoint_start: UUID | None = None, checkpoint_stop: UUID | None = None,
        after: tuple[UUID, str] | None = None,
    ) -> dict[str, Any]:
        """Losslessly normalize one bounded batch of historical ROI product pairs.

        It is deliberately an operator-invoked, resumable operation rather than
        migration SQL: installations can have terabytes of immutable product
        history, and an interrupted batch remains valid because the pair record
        is committed before both member records are compressed.
        """
        if not 1 <= int(batch_size) <= 10_000:
            raise ValueError("batch_size must be between 1 and 10000.")
        project = None if project_id is None else _uuid(project_id, name="project_id")
        ranged = checkpoint_start is not None
        if (checkpoint_stop is not None or after is not None) and not ranged:
            raise ValueError("A checkpoint range requires a start.")
        scope = "AND image.project_id = %s" if ranged else "AND (%s::uuid IS NULL OR image.project_id = %s)"
        parameters: list[Any] = [project] if ranged else [project, project]
        lock = "FOR UPDATE OF image, mask SKIP LOCKED"
        if ranged:
            if project is None:
                raise ValueError("A checkpoint range must be scoped to a project.")
            scope += " AND image.checkpoint_id >= %s"
            parameters.append(checkpoint_start)
            if checkpoint_stop is not None:
                scope += " AND image.checkpoint_id < %s"
                parameters.append(checkpoint_stop)
            if after is not None:
                scope += " AND (image.checkpoint_id, image.product_key) > (%s, %s)"
                parameters.extend(after)
            lock = "FOR UPDATE OF image, mask"
        parameters.append(int(batch_size))
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT image.id AS image_id, mask.id AS mask_id,
                           image.project_id, image.checkpoint_id,
                           left(image.product_key, length(image.product_key) - 6) AS pair_key,
                           image.metadata
                    FROM {self.repository.schema}.processing_recipe_products image
                    JOIN {self.repository.schema}.processing_recipe_products mask
                      ON mask.project_id = image.project_id
                     AND mask.checkpoint_id = image.checkpoint_id
                     AND mask.product_key = left(image.product_key, length(image.product_key) - 6) || '/mask'
                    WHERE image.pair_id IS NULL
                      AND mask.pair_id IS NULL
                      AND right(image.product_key, 6) = '/image'
                      AND image.metadata = mask.metadata
                      {scope}
                      AND NOT EXISTS (
                        SELECT 1 FROM {self.repository.schema}.project_archive_fences fence
                        WHERE fence.project_id = image.project_id
                      )
                      AND NOT EXISTS (
                        SELECT 1 FROM {self.repository.schema}.project_removal_operations operation
                        WHERE operation.project_id = image.project_id
                      )
                    ORDER BY image.checkpoint_id, image.product_key
                    LIMIT %s
                    {lock}""",
                parameters,
            )
            candidates = cursor.fetchall()
            if not candidates:
                connection.commit()
                return {"pairs": 0, "products": 0, "has_more": False, **({"next_key": None} if ranged else {})}
            pairs = [
                {
                    "id": str(uuid5(row["checkpoint_id"], f"metadata-pair:{row['pair_key']}")),
                    "project_id": str(row["project_id"]),
                    "checkpoint_id": str(row["checkpoint_id"]),
                    "pair_key": row["pair_key"],
                    "metadata_json": json.dumps(row["metadata"], sort_keys=True),
                }
                for row in candidates
            ]
            self._insert_metadata_pairs(cursor, pairs)
            members = [
                {
                    "id": str(member_id),
                    "project_id": str(row["project_id"]),
                    "checkpoint_id": str(row["checkpoint_id"]),
                    "pair_id": pair["id"],
                }
                for row, pair in zip(candidates, pairs, strict=True)
                for member_id in (row["image_id"], row["mask_id"])
            ]
            cursor.execute(
                f"""WITH source AS (
                    SELECT * FROM jsonb_to_recordset(%s::jsonb) AS row(
                        id text, project_id text, checkpoint_id text, pair_id text
                    )
                )
                UPDATE {self.repository.schema}.processing_recipe_products product
                SET pair_id = source.pair_id::uuid, metadata = '{{}}'::jsonb
                FROM source
                WHERE product.id = source.id::uuid
                  AND product.project_id = source.project_id::uuid
                  AND product.checkpoint_id = source.checkpoint_id::uuid
                  AND product.pair_id IS NULL""",
                (self._product_records_json(members),),
            )
            updated = cursor.rowcount
            if updated != len(members):
                raise RuntimeError("A recipe product pair changed during normalization.")
            connection.commit()
        result = {
            "pairs": len(candidates),
            "products": int(updated),
            "has_more": len(candidates) == int(batch_size),
        }
        if ranged:
            last = candidates[-1]
            result["next_key"] = (str(last["checkpoint_id"]), last["pair_key"] + "/image")
        return result

    def compact_candidate_pair_metadata(
        self, *, project_id: UUID | str, batch_size: int = 250, after: UUID | str | None = None,
    ) -> dict[str, Any]:
        """Factor proven candidate fields in one bounded window of historical pairs."""
        if not 1 <= batch_size <= 10_000:
            raise ValueError("batch_size must be between 1 and 10000.")
        project = _uuid(project_id, name="project_id")
        after_id = _uuid(after, name="after") if after is not None else None
        schema = self.repository.schema
        with self.repository.connect() as connection, connection.cursor() as cursor:
            # Test project admission before the indexed page seek. Joining its
            # fence checks into the page makes the planner sort the entire
            # project when it underestimates their selectivity.
            cursor.execute(f"LOCK TABLE {schema}.processing_recipe_product_pairs IN ROW EXCLUSIVE MODE")
            cursor.execute(
                f"""SELECT 1 FROM {schema}.project_asset_lifecycle lifecycle
                WHERE lifecycle.project_id=%s AND lifecycle.state='open'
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
                return {"scanned": 0, "next_key": None, "compacted": 0, "logical_bytes": 0}
            cursor.execute(
                f"""WITH page AS MATERIALIZED (
                    SELECT pair.id, pair.project_id, pair.checkpoint_id, pair.pair_key, pair.metadata
                    FROM {schema}.processing_recipe_product_pairs pair
                    WHERE pair.project_id=%s AND (%s::uuid IS NULL OR pair.id>%s)
                    ORDER BY pair.id LIMIT %s
                ), compacted AS MATERIALIZED (
                    SELECT page.id, page.metadata,
                           {schema}.store_recipe_candidate_metadata(
                               page.metadata, page.pair_key, checkpoint.result_metadata, checkpoint.input_binding
                           ) AS next_metadata
                    FROM page JOIN {schema}.processing_recipe_checkpoints checkpoint
                      ON checkpoint.project_id=page.project_id AND checkpoint.id=page.checkpoint_id
                    WHERE page.pair_key LIKE 'candidate/%%' AND NOT page.metadata ? '_pelagia_candidate_refs'
                ), changed AS (
                    UPDATE {schema}.processing_recipe_product_pairs pair SET metadata=compacted.next_metadata
                    FROM compacted
                    WHERE pair.id=compacted.id AND pair.project_id=%s AND pair.metadata=compacted.metadata
                      AND octet_length(compacted.next_metadata::text)<octet_length(compacted.metadata::text)
                    RETURNING octet_length(compacted.metadata::text)-octet_length(pair.metadata::text) AS logical_bytes
                )
                SELECT (SELECT count(*) FROM page) AS scanned,
                       (SELECT id FROM page ORDER BY id DESC LIMIT 1) AS next_key,
                       (SELECT count(*) FROM changed) AS compacted,
                       (SELECT COALESCE(sum(logical_bytes), 0) FROM changed) AS logical_bytes""",
                (project, after_id, after_id, batch_size, project),
            )
            result = cursor.fetchone()
            connection.commit()
        return {**result, "next_key": str(result["next_key"]) if result["next_key"] else None}

    def consolidate_indexes_concurrently(
        self, *, drop_legacy_indexes: bool = False, lock_timeout_ms: int = 2_000,
    ) -> dict[str, Any]:
        """Build the scoped uniqueness index outside a migration transaction.

        ``CREATE INDEX CONCURRENTLY`` is required on large live product tables,
        so this method uses a dedicated autocommit session.  The compatibility
        constraint is retained unless explicitly requested; after the new index
        is valid, its short metadata-only removal can be retried safely during a
        quiet period if the configured lock timeout expires.
        """
        if not 0 <= int(lock_timeout_ms) <= 60_000:
            raise ValueError("lock_timeout_ms must be between 0 and 60000.")
        table = sql.Identifier(self.repository.schema, "processing_recipe_products")
        scoped_index_name = "idx_processing_recipe_products_project_checkpoint_key_unique"
        scoped_index = sql.Identifier(scoped_index_name)
        legacy_index = sql.Identifier(
            self.repository.schema, "idx_processing_recipe_products_project_checkpoint",
        )
        pair_index_name = "idx_processing_recipe_products_pair"
        pair_index = sql.Identifier(pair_index_name)
        with psycopg.connect(
            self.repository.config.database.dsn,
            connect_timeout=self.repository.config.database.connect_timeout_s,
            autocommit=True,
        ) as connection, connection.cursor() as cursor:
            for index_name in (scoped_index_name, pair_index_name):
                cursor.execute(
                    """SELECT index_row.indisvalid, index_row.indisready
                       FROM pg_index index_row
                       JOIN pg_class relation ON relation.oid = index_row.indexrelid
                       JOIN pg_namespace namespace ON namespace.oid = relation.relnamespace
                       WHERE namespace.nspname = %s AND relation.relname = %s""",
                    (self.repository.schema, index_name),
                )
                state = cursor.fetchone()
                if state is not None and not (state[0] and state[1]):
                    cursor.execute(
                        sql.SQL("DROP INDEX CONCURRENTLY {}").format(
                            sql.Identifier(self.repository.schema, index_name),
                        ),
                    )
            cursor.execute(
                sql.SQL("CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS {} ON {} "
                        "(project_id, checkpoint_id, product_key)").format(scoped_index, table),
            )
            cursor.execute(
                sql.SQL("CREATE INDEX CONCURRENTLY IF NOT EXISTS {} ON {} "
                        "(project_id, checkpoint_id, pair_id) WHERE pair_id IS NOT NULL").format(
                    pair_index, table,
                ),
            )
            cursor.execute(
                """SELECT relation.relname, index_row.indisvalid, index_row.indisready
                   FROM pg_index index_row
                   JOIN pg_class relation ON relation.oid = index_row.indexrelid
                   JOIN pg_namespace namespace ON namespace.oid = relation.relnamespace
                   WHERE namespace.nspname = %s AND relation.relname = ANY(%s::text[])""",
                (self.repository.schema, [scoped_index_name, pair_index_name]),
            )
            states = {row[0]: (row[1], row[2]) for row in cursor.fetchall()}
            if any(states.get(name) != (True, True) for name in (scoped_index_name, pair_index_name)):
                raise RuntimeError("Concurrent recipe-product index build did not become valid and ready.")
            result: dict[str, Any] = {
                "scoped_unique_index": "ready", "pair_index": "ready", "legacy_dropped": False,
            }
            if not drop_legacy_indexes:
                return result
            cursor.execute("SELECT set_config('lock_timeout', %s, false)", (f"{int(lock_timeout_ms)}ms",))
            cursor.execute(
                """SELECT conname FROM pg_constraint
                   WHERE conrelid = %s::regclass AND contype = 'u'
                     AND pg_get_constraintdef(oid) LIKE 'UNIQUE (checkpoint_id, product_key)%%'""",
                (f"{self.repository.schema}.processing_recipe_products",),
            )
            constraint = cursor.fetchone()
            if constraint is not None:
                cursor.execute(
                    sql.SQL("ALTER TABLE {} DROP CONSTRAINT {}").format(
                        table, sql.Identifier(constraint[0]),
                    ),
                )
            cursor.execute(sql.SQL("DROP INDEX CONCURRENTLY IF EXISTS {}").format(legacy_index))
            result["legacy_dropped"] = True
            return result

    def list_checkpoints(self, job_id: str, *, project_id: str, after_frame: int = -1, limit: int = 20) -> list[dict[str, Any]]:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(f"""SELECT checkpoint.id, frame.frame_index, checkpoint.product_count,
                checkpoint.result_metadata->'counts' AS counts, checkpoint.completed_at
                FROM {self.repository.schema}.processing_recipe_checkpoints checkpoint
                JOIN {self.repository.schema}.frames frame ON frame.id = checkpoint.frame_id
                WHERE checkpoint.project_id = %s AND checkpoint.job_id = %s AND frame.frame_index > %s
                ORDER BY frame.frame_index LIMIT %s""", (project_id, job_id, after_frame, limit))
            return cursor.fetchall()

    def list_products(self, checkpoint_id: str, *, project_id: str, after_key: str = "", limit: int = 48, role: str | None = None) -> list[dict[str, Any]]:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(f"""SELECT product.*
                FROM {self.repository.schema}.processing_recipe_logical_products product
                WHERE product.project_id = %s AND product.checkpoint_id = %s AND product.product_key > %s
                  AND (%s::text IS NULL OR role = %s)
                ORDER BY product.product_key LIMIT %s""", (project_id, checkpoint_id, after_key, role, role, limit))
            return cursor.fetchall()

    def get_product(self, checkpoint_id: str, product_key: str, *, project_id: str) -> dict[str, Any] | None:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(f"""SELECT product.*
                FROM {self.repository.schema}.processing_recipe_logical_products product
                WHERE product.project_id = %s AND product.checkpoint_id = %s AND product.product_key = %s""", (project_id, checkpoint_id, product_key))
            return cursor.fetchone()

    def get(
        self, checkpoint_id: UUID | str, *, project_id: UUID | str,
    ) -> dict[str, Any] | None:
        checkpoint = _uuid(checkpoint_id, name="checkpoint_id")
        project = _uuid(project_id, name="project_id")
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT * FROM {self.repository.schema}.processing_recipe_checkpoints
                WHERE id = %s AND project_id = %s""",
                (checkpoint, project),
            )
            row = cursor.fetchone()
            return None if row is None else self._hydrate(cursor, row)

    def get_for_job_unit(
        self, job_id: UUID | str, unit_key: str, *, project_id: UUID | str, include_products: bool = True,
    ) -> dict[str, Any] | None:
        job = _uuid(job_id, name="job_id")
        project = _uuid(project_id, name="project_id")
        unit = _bounded_text(unit_key, name="unit_key", limit=512)
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT * FROM {self.repository.schema}.processing_recipe_checkpoints
                WHERE project_id = %s AND job_id = %s AND unit_key = %s""",
                (project, job, unit),
            )
            row = cursor.fetchone()
            return None if row is None else self._read_checkpoint(cursor, row, include_products=include_products)

    def _read_checkpoint(
        self, cursor, checkpoint: Mapping[str, Any], *, include_products: bool,
    ) -> dict[str, Any]:
        if include_products:
            return self._hydrate(cursor, checkpoint)
        cursor.execute(
            f"""SELECT count(*) AS product_count FROM {self.repository.schema}.processing_recipe_logical_products
            WHERE checkpoint_id = %s AND project_id = %s""",
            (checkpoint["id"], checkpoint["project_id"]),
        )
        if cursor.fetchone()["product_count"] != int(checkpoint["product_count"]):
            raise RuntimeError("Processing recipe checkpoint has an incomplete product set.")
        return dict(checkpoint)

    def _validate_job_and_input(
        self, cursor, *, project_id: UUID, job_id: UUID, binding: Mapping[str, Any],
    ) -> None:
        cursor.execute(
            f"""SELECT run_id, asset_id FROM {self.repository.schema}.processing_jobs
            WHERE id = %s AND project_id = %s""",
            (job_id, project_id),
        )
        job = cursor.fetchone()
        if job is None:  # The fenced claim already makes this defensive only.
            raise ValueError("Processing recipe job is unavailable in this project.")
        if job["run_id"] is not None and str(job["run_id"]) != binding["run_id"]:
            raise ValueError("Input frame run differs from the processing job run.")
        if job["asset_id"] is not None and str(job["asset_id"]) != binding["asset_id"]:
            raise ValueError("Input frame asset differs from the processing job asset.")
        cursor.execute(
            f"""SELECT frame.payload_ref, frame.payload_encoding, frame.payload_format,
                       frame.payload_dtype, frame.payload_shape, frame.metadata
                FROM {self.repository.schema}.frames AS frame
                JOIN {self.repository.schema}.raw_assets AS asset
                  ON asset.id = frame.asset_id
                WHERE frame.id = %s AND frame.asset_id = %s AND frame.run_id = %s
                  AND asset.project_id = %s
                FOR SHARE OF frame, asset""",
            (
                binding["frame_id"], binding["asset_id"], binding["run_id"], project_id,
            ),
        )
        frame = cursor.fetchone()
        if frame is None:
            raise ValueError("Frozen source frame is unavailable in this project.")
        comparisons = {
            "payload_ref": frame["payload_ref"],
            "encoding": frame["payload_encoding"],
            "format": frame["payload_format"],
            "dtype": frame["payload_dtype"],
            "shape": list(frame["payload_shape"] or []),
        }
        for key, stored in comparisons.items():
            if binding[key] != stored:
                raise ProcessingRecipeConflict(
                    f"Frozen source frame {key} no longer matches its durable frame record."
                )
        if "source_metadata" in binding and binding["source_metadata"] != dict(frame["metadata"] or {}):
            raise ProcessingRecipeConflict(
                "Frozen source frame metadata no longer matches its durable frame record."
            )

    def _hydrate(self, cursor, checkpoint: Mapping[str, Any]) -> dict[str, Any]:
        cursor.execute(
            f"""SELECT product.*
            FROM {self.repository.schema}.processing_recipe_logical_products product
            WHERE product.checkpoint_id = %s AND product.project_id = %s ORDER BY product.product_key""",
            (checkpoint["id"], checkpoint["project_id"]),
        )
        products = cursor.fetchall()
        if len(products) != int(checkpoint["product_count"]):
            raise RuntimeError("Processing recipe checkpoint has an incomplete product set.")
        return {**dict(checkpoint), "products": products}
