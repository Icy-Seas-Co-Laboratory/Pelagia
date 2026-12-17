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
                    checkpoint = self._hydrate(cursor, existing)
                    connection.commit()
                    return checkpoint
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
                        json.dumps(result, sort_keys=True), len(normalized_products),
                    ),
                )
                checkpoint_row = cursor.fetchone()
                self._insert_products(
                    cursor, project=project, checkpoint_id=checkpoint_id,
                    products=normalized_products,
                )
                checkpoint = self._hydrate(cursor, checkpoint_row)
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
        records = [
            {
                "id": str(uuid5(checkpoint_id, product["product_key"])),
                "project_id": str(project),
                "checkpoint_id": str(checkpoint_id),
                "product_key": product["product_key"],
                "role": product["role"],
                "descriptor_json": json.dumps(product["descriptor"], sort_keys=True),
                "metadata_json": json.dumps(product["metadata"], sort_keys=True),
            }
            for product in products
        ]
        for batch in self._product_insert_batches(records):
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
            cursor.execute(f"""SELECT id, product_key, role, descriptor, metadata
                FROM {self.repository.schema}.processing_recipe_products
                WHERE project_id = %s AND checkpoint_id = %s AND product_key > %s
                  AND (%s::text IS NULL OR role = %s)
                ORDER BY product_key LIMIT %s""", (project_id, checkpoint_id, after_key, role, role, limit))
            return cursor.fetchall()

    def get_product(self, checkpoint_id: str, product_key: str, *, project_id: str) -> dict[str, Any] | None:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(f"""SELECT id, product_key, role, descriptor, metadata
                FROM {self.repository.schema}.processing_recipe_products
                WHERE project_id = %s AND checkpoint_id = %s AND product_key = %s""", (project_id, checkpoint_id, product_key))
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
        self, job_id: UUID | str, unit_key: str, *, project_id: UUID | str,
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
            return None if row is None else self._hydrate(cursor, row)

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
            f"""SELECT * FROM {self.repository.schema}.processing_recipe_products
            WHERE checkpoint_id = %s AND project_id = %s ORDER BY product_key""",
            (checkpoint["id"], checkpoint["project_id"]),
        )
        products = cursor.fetchall()
        if len(products) != int(checkpoint["product_count"]):
            raise RuntimeError("Processing recipe checkpoint has an incomplete product set.")
        return {**dict(checkpoint), "products": products}
