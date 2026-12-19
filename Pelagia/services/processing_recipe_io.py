"""Frozen, scoped durable execution for an in-memory frame processing recipe."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from typing import Any, Callable, Mapping

import numpy as np

from ..processing.memory_recipe import InMemoryCorrectionArtifacts, execute_in_memory_recipe
from ..processing.detection_refinement import refinement_measurements
from ..processing.codec_registry import normalize_image_encoding
from ..processing.frame_codec import decode_array_payload
from ..processing.roi_codec import ROI_IMAGE_FORMAT, ROI_MASK_FORMAT, pack_roi, roi_plane_format
from ..storage.processing_recipe_products import ProcessingRecipeProductRepository
from .scientific_array_io import DEFAULT_MAX_PAYLOAD_BYTES, ProjectArrayStoragePolicy, ScientificArrayIOError, StoredArray, read_array, write_arrays
from .processing_presets import normalize_preset_settings


MANIFEST_VERSION = "pelagia-frame-recipe-io-v1"


class ProcessingRecipeIOError(ValueError):
    """A frozen recipe cannot safely be planned, resumed, or executed."""


def plan_frame_recipe(
    context: Any,
    project_id: str,
    frame_id: str,
    settings: Mapping[str, Any],
    storage_overrides: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Freeze a project-scoped source binding and codec policy for one frame."""
    record = _frame_record(context, project_id, frame_id)
    policy = ProjectArrayStoragePolicy.from_context(context, project_id, overrides=storage_overrides)
    source = _descriptor_from_record(record, "payload")
    source_store = _source_store(context, project_id)
    # Legacy rows commonly do not carry a payload digest. Bootstrap it once at
    # planning time; retries use the frozen digest and never reload settings.
    source = _with_payload_hash(source_store, source, metadata=record.metadata)
    normalized_settings = _json_object(normalize_preset_settings(settings, context), "settings")
    raw_snapshot = _record_snapshot(record)
    corrections = _plan_corrections(record, source_store, normalized_settings)
    input_binding = {
        "frame_id": str(record.id), "asset_id": str(record.asset_id), "run_id": str(record.run_id),
        "payload_ref": source.payload_ref, "encoding": source.encoding, "format": source.format,
        "dtype": str(record.payload_dtype), "shape": list(source.shape), "source_metadata": dict(record.metadata or {}),
    }
    manifest: dict[str, Any] = {
        "version": MANIFEST_VERSION,
        "project_id": str(project_id),
        "frame_id": str(record.id),
        "settings": normalized_settings,
        # This descriptor is the immutable content binding (including SHA),
        # distinct from the database identity submitted to the publication
        # repository below.
        "source_binding": source.as_dict(),
        "input_binding": input_binding,
        "frame_snapshot": raw_snapshot,
        "storage_policy": policy.as_dict(),
        "corrections": corrections,
    }
    manifest["recipe_hash"] = _recipe_hash(manifest)
    return manifest


def execute_frame_recipe(
    context: Any,
    project_id: str,
    manifest: Mapping[str, Any],
    job: Mapping[str, Any],
    checkpoint: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Execute exactly a frozen manifest and publish its complete product set."""
    frozen = _validate_manifest(project_id, manifest)
    policy = ProjectArrayStoragePolicy.from_dict(frozen["storage_policy"])
    if policy.project_id != str(project_id):
        raise ProcessingRecipeIOError("Frozen storage policy belongs to a different project.")
    worker_id = job.get("_worker_id", job.get("worker_id"))
    lease_token = job.get("_lease_token", job.get("lease_token"))
    job_id = job.get("id")
    if not worker_id or not lease_token or not job_id:
        raise ProcessingRecipeIOError("A claimed job with _worker_id and _lease_token is required.")
    repository = getattr(context, "repository", None)
    if repository is None:
        raise ProcessingRecipeIOError("A project-scoped repository is required.")
    _assert_active_claim(repository, project_id, job_id, str(worker_id), lease_token)
    products_repo = ProcessingRecipeProductRepository(repository)
    unit_key = f"frame:{frozen['frame_id']}"
    existing = products_repo.get_for_job_unit(job_id, unit_key, project_id=project_id)
    if existing is not None:
        if existing["recipe_hash"] != frozen["recipe_hash"]:
            raise ProcessingRecipeIOError("Existing recipe checkpoint has a different frozen recipe hash.")
        return existing

    record = _frame_record(context, project_id, frozen["frame_id"])
    if _record_snapshot(record) != frozen["frame_snapshot"]:
        raise ProcessingRecipeIOError("Frozen source frame record changed before recipe execution.")
    source_store = _source_store(context, project_id)
    source = read_array(source_store, StoredArray.from_dict(frozen["source_binding"]), trusted_metadata=True)
    corrections = _execute_corrections(record, source_store, frozen["corrections"])
    if checkpoint:
        checkpoint("before_recipe_execute")
    source_metadata = {**frozen["input_binding"]["source_metadata"], "frame_id": str(record.id), "run_id": str(record.run_id), "asset_id": str(record.asset_id), "frame_index": int(record.frame_index), "bbox_x": int(record.bbox_x), "bbox_y": int(record.bbox_y)}
    result = execute_in_memory_recipe(
        source, frozen["settings"], source_metadata=source_metadata,
        correction_artifacts=corrections,
    )
    output_store = getattr(repository, "hot_store", None) or getattr(context, "hot_storage", None)
    if output_store is None:
        raise ProcessingRecipeIOError("A hot output store is required for recipe products.")
    products = _stage_products(output_store, result, policy, checkpoint)
    metadata = {
        "settings": frozen["settings"],
        "source_sha256": frozen["source_binding"]["sha256"],
        "effective_preprocessing": _json_object(result.effective_preprocessing, "effective_preprocessing"),
        "counts": _json_object(result.stage_counts, "stage_counts"),
        "stages": list(result.stages_run),
        "recipe_manifest": frozen,
    }
    if checkpoint:
        checkpoint("before_recipe_publish")
    return products_repo.publish(
        project_id=project_id, job_id=job_id, worker_id=str(worker_id), lease_token=lease_token,
        unit_key=unit_key, recipe_hash=frozen["recipe_hash"], input_binding=frozen["input_binding"],
        storage_policy=policy.as_dict(), products=products, result_metadata=metadata,
    )


def read_recipe_product(context: Any, project_id: str, checkpoint_id: str, product_key: str) -> np.ndarray:
    repository = getattr(context, "repository", None)
    if repository is None:
        raise ProcessingRecipeIOError("A repository is required to read recipe products.")
    product = ProcessingRecipeProductRepository(repository).get_product(checkpoint_id, product_key, project_id=project_id)
    if product is None:
        raise KeyError(product_key)
    store = getattr(repository, "hot_store", None) or getattr(context, "hot_storage", None)
    if store is None:
        raise ProcessingRecipeIOError("A hot output store is required to read recipe products.")
    return read_array(store, StoredArray.from_dict(product["descriptor"]), trusted_metadata=True)


def migrate_frame_recipe_input(context: Any, project_id: str, frame_id: str) -> dict[str, Any]:
    """Explicitly add typed provenance to a legacy source frame without rewriting it.

    This is intentionally not called by planning: operators choose when a
    legacy byte stream becomes a typed processing input.
    """
    record = _frame_record(context, project_id, frame_id)
    if record.payload_ref and record.payload_encoding and record.payload_format and record.payload_dtype and record.payload_shape:
        return {"frame_id": str(record.id), "migrated": False, "reason": "already_typed"}
    ref = record.payload_ref or record.kvstore_hash
    if not ref:
        raise ProcessingRecipeIOError("Legacy frame has no scoped source payload reference.")
    metadata = dict(record.metadata or {})
    declared_encoding = metadata.get("kvstore_encoding")
    payload = bytes(_source_store(context, project_id).get_store(ref))
    if len(payload) > DEFAULT_MAX_PAYLOAD_BYTES:
        raise ProcessingRecipeIOError("Legacy frame payload exceeds migration admission limit.")
    if declared_encoding is None:
        if payload.startswith(b"\x89PNG\r\n\x1a\n"):
            declared_encoding = "png"
        elif payload.startswith(b"\xff\xd8"):
            declared_encoding = "jpg"
        else:
            raise ProcessingRecipeIOError("Legacy frame has no declared codec and no safely recognized PNG/JPEG header.")
    encoding = normalize_image_encoding(declared_encoding)
    format_name = {"png": "png", "jpg": "jpg", "jxl": "jxl", "jxs": "jxs", "raw": "raw_ndarray_c_order", "zstd": "zstd_ndarray_c_order"}[encoding]
    known_dtype, known_shape = metadata.get("dtype"), metadata.get("shape")
    if not known_dtype or not known_shape:
        if encoding != "png" or len(payload) < 26 or payload[:8] != b"\x89PNG\r\n\x1a\n" or payload[12:16] != b"IHDR":
            raise ProcessingRecipeIOError("Legacy frame migration requires explicit dtype and shape metadata for bounded decoding.")
        width, height, depth, color_type = int.from_bytes(payload[16:20], "big"), int.from_bytes(payload[20:24], "big"), payload[24], payload[25]
        channels = {0: 1, 2: 3, 4: 2, 6: 4}.get(color_type)
        if depth not in {8, 16} or channels is None or width < 1 or height < 1:
            raise ProcessingRecipeIOError("Legacy PNG header cannot provide a bounded supported array shape.")
        known_dtype = "|u1" if depth == 8 else "<u2"
        known_shape = [height, width] if channels == 1 else [height, width, channels]
    try:
        descriptor = StoredArray(
            str(ref), encoding, format_name, str(known_dtype), tuple(int(item) for item in known_shape),
            int(np.dtype(known_dtype).itemsize * np.prod(known_shape)), hashlib.sha256(payload).hexdigest(),
            payload_byte_count=len(payload),
        )
        decoded = read_array(_source_store(context, project_id), descriptor, trusted_metadata=True)
    except Exception as exc:
        raise ProcessingRecipeIOError(f"Legacy frame payload cannot be decoded for typed migration: {exc}") from exc
    value = np.ascontiguousarray(decoded)
    desired = {"payload_ref": str(ref), "payload_encoding": encoding, "payload_format": format_name, "payload_dtype": value.dtype.str, "payload_shape": list(value.shape)}
    repository = getattr(context, "repository", None)
    with repository.connect() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT frames.kvstore_hash, frames.payload_ref, frames.payload_encoding, frames.payload_format,
                           frames.payload_dtype, frames.payload_shape, frames.metadata
                    FROM {repository.schema}.frames frames
                    JOIN {repository.schema}.raw_assets asset ON asset.id = frames.asset_id
                    WHERE frames.id = %s AND asset.project_id = %s FOR UPDATE OF frames""",
                (frame_id, project_id),
            )
            current = cursor.fetchone()
            if current is None:
                raise ProcessingRecipeIOError("Frame is unavailable in this project.")
            if current["kvstore_hash"] != record.kvstore_hash or current["payload_ref"] != record.payload_ref or dict(current["metadata"] or {}) != dict(record.metadata or {}):
                raise ProcessingRecipeIOError("Legacy frame source binding changed during typed migration.")
            for key, expected in desired.items():
                actual = current[key]
                if key == "payload_dtype" and actual not in (None, ""):
                    matches = np.dtype(actual) == np.dtype(expected)
                else:
                    matches = (list(actual) if key == "payload_shape" and actual not in (None, "") else actual) == expected
                if actual not in (None, [], "") and not matches:
                    raise ProcessingRecipeIOError(f"Legacy frame typed field {key} conflicts with decoded source.")
            current_metadata = dict(current["metadata"] or {})
            prior_hash = current_metadata.get("payload_sha256")
            digest = hashlib.sha256(payload).hexdigest()
            if prior_hash not in (None, digest):
                raise ProcessingRecipeIOError("Legacy frame payload_sha256 conflicts with scoped source bytes.")
            current_metadata.setdefault("payload_sha256", digest)
            prior_count = current_metadata.get("payload_byte_count")
            if prior_count not in (None, len(payload)):
                raise ProcessingRecipeIOError("Legacy frame payload_byte_count conflicts with scoped source bytes.")
            current_metadata.setdefault("payload_byte_count", len(payload))
            cursor.execute(
                f"""UPDATE {repository.schema}.frames SET
                        payload_ref = COALESCE(payload_ref, %s), payload_encoding = COALESCE(payload_encoding, %s),
                        payload_format = COALESCE(payload_format, %s), payload_dtype = COALESCE(payload_dtype, %s),
                        payload_shape = CASE WHEN payload_shape = '[]'::jsonb THEN %s::jsonb ELSE payload_shape END,
                        metadata = %s::jsonb
                    WHERE id = %s RETURNING *""",
                (desired["payload_ref"], desired["payload_encoding"], desired["payload_format"], desired["payload_dtype"], json.dumps(desired["payload_shape"]), json.dumps(current_metadata, sort_keys=True), frame_id),
            )
            updated = cursor.fetchone()
        connection.commit()
    return {"frame_id": str(frame_id), "migrated": True, "payload_sha256": digest, "frame": dict(updated)}


def _stage_products(
    store: Any, result: Any, policy: ProjectArrayStoragePolicy,
    checkpoint: Callable[[str], None] | None,
    *, reused_products: Mapping[str, Mapping[str, Any]] | None = None,
    canonical_roi_payloads: dict[int, bytes] | None = None,
    canonical_roi_payload_max_bytes: int = 32 * 1024 * 1024,
) -> list[dict[str, Any]]:
    output: list[dict[str, Any] | None] = []
    pending: list[tuple[tuple[int, ...], np.ndarray, str, int | None, tuple[np.ndarray, np.ndarray] | None]] = []
    if canonical_roi_payload_max_bytes < 0:
        raise ProcessingRecipeIOError("Canonical ROI payload budget cannot be negative.")

    def add(
        key: str, role: str, value: np.ndarray, array_role: str,
        metadata: Mapping[str, Any], *, canonical_roi_index: int | None = None,
    ) -> None:
        retained = (reused_products or {}).get(key)
        if retained is not None:
            if retained["role"] != role:
                raise ProcessingRecipeIOError("Reused product has a different scientific role.")
            output.append({"product_key": key, "role": role,
                           "descriptor": dict(retained["descriptor"]),
                           "metadata": dict(retained["metadata"])})
            return
        pending.append(((len(output),), value, array_role, canonical_roi_index, None))
        output.append({"product_key": key, "role": role, "descriptor": None, "metadata": _json_object(metadata, key)})

    def add_roi_pair(
        key: str,
        image: np.ndarray,
        mask: np.ndarray,
        image_role: str,
        mask_role: str,
        metadata: Mapping[str, Any],
        *,
        canonical_roi_index: int | None = None,
    ) -> None:
        """Stage a matched ROI/mask pair as one physical payload when enabled.

        Product rows remain independently addressable logical views.  Their
        descriptors share the physical object's identity while retaining the
        plane's two-dimensional dtype and shape.
        """
        image_key, mask_key = f"{key}/image", f"{key}/mask"
        retained_image = (reused_products or {}).get(image_key)
        retained_mask = (reused_products or {}).get(mask_key)
        if (retained_image is None) != (retained_mask is None):
            raise ProcessingRecipeIOError(
                f"Reusable ROI pair {key!r} has only one retained plane."
            )
        if retained_image is not None and retained_mask is not None:
            if retained_image["role"] != image_role or retained_mask["role"] != mask_role:
                raise ProcessingRecipeIOError("Reused product has a different scientific role.")
            output.extend((
                {"product_key": image_key, "role": image_role,
                 "descriptor": dict(retained_image["descriptor"]), "metadata": dict(retained_image["metadata"])},
                {"product_key": mask_key, "role": mask_role,
                 "descriptor": dict(retained_mask["descriptor"]), "metadata": dict(retained_mask["metadata"])},
            ))
            return
        if not policy.packed_roi:
            add(image_key, image_role, image, "roi", metadata,
                canonical_roi_index=canonical_roi_index)
            add(mask_key, mask_role, mask, "mask", metadata)
            return
        image_index, mask_index = len(output), len(output) + 1
        output.extend((
            {"product_key": image_key, "role": image_role, "descriptor": None,
             "metadata": _json_object(metadata, image_key)},
            {"product_key": mask_key, "role": mask_role, "descriptor": None,
             "metadata": _json_object(metadata, mask_key)},
        ))
        pending.append((
            (image_index, mask_index), image, "roi_pair", canonical_roi_index,
            (np.asarray(image), np.asarray(mask)),
        ))
    origin = result.effective_preprocessing.get("origin_in_source_pixels")
    stage_metadata = {"stage": "preprocessing", "origin_in_source_pixels": origin}
    add("preprocessed", "preprocessed_frame", result.preprocessed, "frame", stage_metadata)
    # Full-frame segmentation masks are preview intermediates.  New durable
    # checkpoints retain candidate ROI image/mask pairs instead, which are the
    # only segmentation outputs needed to resume refinement.  Legacy frozen
    # policies retain these rows so a retry of an older manifest preserves its
    # original publication contract.
    if policy.retains_full_frame_masks:
        if result.threshold_mask is not None:
            add("threshold_mask", "threshold_mask", result.threshold_mask, "mask", {"stage": "segmentation", "origin_in_source_pixels": origin})
        if result.augmented_mask is not None:
            add("augmented_mask", "augmented_mask", result.augmented_mask, "mask", {"stage": "segmentation", "origin_in_source_pixels": origin})
    for candidate in result.candidates:
        key = f"candidate/{candidate.roi_index}"
        geometry = _candidate_metadata(candidate)
        add_roi_pair(
            key, candidate.transient_roi, candidate.transient_mask,
            "candidate_roi_image", "candidate_roi_mask", geometry,
        )
    for index, refinement in enumerate(result.refinements):
        seed = refinement.candidate_detection.id
        key = f"refined/{index}"
        metadata = {**refinement_measurements(refinement), "method": refinement.method, "seed_id": None if seed is None else str(seed), "seed_roi_index": int(refinement.candidate_detection.roi_index), "frame_id": str(refinement.candidate_detection.frame_id), "coordinate_origin": "frame", "refinement_metadata": dict(refinement.metadata or {})}
        add_roi_pair(
            key, refinement.roi, refinement.refined_mask,
            "refined_roi_image", "refined_roi_mask", metadata,
            canonical_roi_index=index,
        )
    pending_iterator = iter(pending)
    retained_bytes = 0

    def retain_encoded(descriptor: StoredArray, payload: bytes) -> None:
        nonlocal retained_bytes
        try:
            _product_indexes, _value, _array_role, roi_index, _logical_planes = next(pending_iterator)
        except StopIteration as exc:  # Defensive against a nonconforming writer callback.
            raise ProcessingRecipeIOError("Scientific product storage acknowledged too many payloads.") from exc
        if (
            canonical_roi_payloads is not None and roi_index is not None
            and _array_role != "roi_pair"
            and len(payload) <= canonical_roi_payload_max_bytes
            and retained_bytes + len(payload) <= canonical_roi_payload_max_bytes
        ):
            canonical_roi_payloads[roi_index] = payload
            retained_bytes += len(payload)

    descriptors = write_arrays(
        store,
        ((pack_roi(*planes) if planes is not None else value, array_role)
         for _indexes, value, array_role, _roi_index, planes in pending),
        policy=policy,
        checkpoint=checkpoint,
        on_encoded=retain_encoded,
    )
    if len(descriptors) != len(pending):  # Defensive: preserve positional product identity.
        raise ProcessingRecipeIOError("Scientific product storage returned an incorrect descriptor batch.")
    for (indexes, _value, array_role, _roi_index, logical_planes), descriptor in zip(pending, descriptors, strict=True):
        if array_role == "roi_pair":
            image_product, mask_product = (output[index] for index in indexes)
            assert image_product is not None and mask_product is not None
            assert logical_planes is not None
            image, mask = logical_planes
            image_product["descriptor"] = replace(
                descriptor, format=roi_plane_format(ROI_IMAGE_FORMAT, descriptor.dtype, image.dtype),
                dtype=image.dtype.str, shape=tuple(image.shape), byte_count=image.nbytes,
            ).as_dict()
            mask_product["descriptor"] = replace(
                descriptor, format=roi_plane_format(ROI_MASK_FORMAT, descriptor.dtype, mask.dtype),
                dtype=mask.dtype.str, shape=tuple(mask.shape), byte_count=mask.nbytes,
            ).as_dict()
            continue
        product = output[indexes[0]]
        assert product is not None
        product["descriptor"] = descriptor.as_dict()
    return [product for product in output if product is not None]


def _geometry(record: Any) -> dict[str, Any]:
    return {"bbox": [int(record.bbox_x), int(record.bbox_y), int(record.bbox_w), int(record.bbox_h)], "coordinate_origin": "frame"}


def _candidate_metadata(record: Any) -> dict[str, Any]:
    metadata = {
        **_geometry(record),
        "crop_bbox": [int(getattr(record, f"crop_bbox_{axis}") if getattr(record, f"crop_bbox_{axis}") is not None else getattr(record, f"bbox_{axis}")) for axis in ("x", "y", "w", "h")],
        "frame_id": str(record.frame_id), "roi_index": int(record.roi_index),
    }
    metadata["measurements"] = {key: getattr(record, key) for key in (
        "area", "perimeter", "major_axis_length", "minor_axis_length", "min_gray_value", "mean_gray_value",
        "centroid_x", "centroid_y", "major_axis_center_x", "major_axis_center_y",
        "major_axis_orientation_degrees", "major_axis_direction_degrees",
    )}
    transient = {"roi_storage_policy", "roi_payload", "roi_payload_ref", "roi_encoding", "roi_format", "roi_dtype", "roi_shape", "mask_payload", "mask_payload_ref", "mask_encoding", "mask_format", "mask_dtype", "mask_shape", "payloads_encoded", "roi_payload_stored", "mask_payload_stored", "stage_durations_ms"}
    metadata["record_metadata"] = {key: value for key, value in dict(record.metadata or {}).items() if key not in transient and not isinstance(value, np.ndarray)}
    return metadata


def _frame_record(context: Any, project_id: str, frame_id: str) -> Any:
    repository = getattr(context, "repository", None)
    record = repository.get_frame_record(frame_id, project_id=project_id) if repository is not None else None
    if record is None or str(record.asset_id) == "":
        raise ProcessingRecipeIOError("Frame is unavailable in this project.")
    return record


def _assert_active_claim(repository: Any, project_id: str, job_id: Any, worker_id: str, lease_token: Any) -> None:
    """Fence before CPU/blob work; publish fences again inside its transaction."""
    try:
        with repository.connect() as connection:
            with connection.cursor() as cursor:
                job = repository.get_job(str(job_id), project_id=project_id)
                if job is None:
                    raise ProcessingRecipeIOError("Processing job is unavailable in this project.")
                repository._assert_refinement_publication_claim(
                    cursor, job_id=str(job_id), project_id=str(project_id), worker_id=worker_id,
                    lease_token=str(lease_token), stage=str(job["stage"]),
                )
    except ProcessingRecipeIOError:
        raise


def _source_store(context: Any, project_id: str) -> Any:
    scoped = context.for_project(project_id) if hasattr(context, "for_project") else context
    store = getattr(scoped, "kvstore", None)
    if store is None:
        raise ProcessingRecipeIOError("A project-scoped source store is required.")
    return store


def _descriptor_from_record(record: Any, prefix: str) -> StoredArray:
    if prefix == "payload":
        ref, encoding, format_name, dtype, shape = record.payload_ref, record.payload_encoding, record.payload_format, record.payload_dtype, record.payload_shape
    else:
        ref, encoding, format_name, dtype, shape = record.background_payload_ref or record.background_kvstore_hash, record.background_payload_encoding, record.background_payload_format, record.background_payload_dtype, record.background_payload_shape
    if not all((ref, encoding, format_name, dtype, shape)):
        raise ProcessingRecipeIOError(f"Frame has an untyped legacy {prefix} payload; migrate it before generalized processing.")
    dtype_value, shape_value = np.dtype(dtype), tuple(int(item) for item in shape)
    return StoredArray(str(ref), str(encoding), str(format_name), dtype_value.str, shape_value, int(dtype_value.itemsize * np.prod(shape_value)), "0" * 64)


def _with_payload_hash(store: Any, descriptor: StoredArray, *, metadata: Mapping[str, Any] | None = None) -> StoredArray:
    metadata = metadata or {}
    known_hash = metadata.get("payload_sha256")
    known_size = metadata.get("payload_byte_count")
    if isinstance(known_hash, str) and len(known_hash) == 64 and all(char in "0123456789abcdef" for char in known_hash) and isinstance(known_size, int) and known_size >= 0:
        return StoredArray(**{**descriptor.as_dict(), "sha256": known_hash, "payload_byte_count": known_size})
    try:
        payload = bytes(store.get_store(descriptor.payload_ref))
    except Exception as exc:
        raise ProcessingRecipeIOError(f"Could not bind frame payload: {exc}") from exc
    return StoredArray(**{**descriptor.as_dict(), "sha256": hashlib.sha256(payload).hexdigest(), "payload_byte_count": len(payload)})


def _record_snapshot(record: Any) -> dict[str, Any]:
    # Correction artifacts are intentionally not source-frame identity. Their
    # selected binding is frozen separately in ``corrections`` so inactive
    # background/profile edits do not invalidate a correction_mode=none run.
    values = {key: getattr(record, key) for key in ("id", "asset_id", "run_id", "frame_index", "width", "height", "bbox_x", "bbox_y", "parent_frame_id", "payload_ref", "payload_encoding", "payload_format", "payload_dtype", "payload_shape", "metadata")}
    # FrameRecord may retain UUID instances from PostgreSQL. The snapshot is a
    # scientific binding document, so normalize it once into JSON primitives.
    return _json_object(_json_compatible(values), "frame_snapshot")


def _plan_corrections(record: Any, store: Any, settings: Mapping[str, Any]) -> dict[str, Any]:
    mode = settings.get("preprocessing", {}).get("correction_mode")
    if mode == "none":
        return {"mode": "none"}
    if mode not in {"mean_background", "flatfield_profile"}:
        raise ProcessingRecipeIOError("Frozen preprocessing has an unsupported correction mode.")
    result: dict[str, Any] = {"background": None, "flatfield_profile": list(record.flatfield_profile or []), "flatfield_metadata": dict(record.flatfield_metadata or {})}
    if mode == "mean_background":
        result["background"] = _with_payload_hash(store, _descriptor_from_record(record, "background")).as_dict()
        result["background_metadata"] = dict(record.background_metadata or {})
        result["flatfield_profile"] = []
        result["flatfield_metadata"] = {}
    elif not result["flatfield_profile"]:
        raise ProcessingRecipeIOError("Flatfield preprocessing requires a frame-owned profile.")
    result["mode"] = mode
    return result


def _execute_corrections(record: Any, store: Any, frozen: Mapping[str, Any]) -> InMemoryCorrectionArtifacts:
    if frozen.get("mode") == "none":
        return InMemoryCorrectionArtifacts()
    if frozen.get("mode") == "flatfield_profile" and (list(record.flatfield_profile or []) != list(frozen.get("flatfield_profile") or []) or dict(record.flatfield_metadata or {}) != dict(frozen.get("flatfield_metadata") or {})):
        raise ProcessingRecipeIOError("Frozen flatfield binding changed before execution.")
    background = None
    if frozen.get("background") is not None:
        current = _descriptor_from_record(record, "background")
        stored = StoredArray.from_dict(frozen["background"])
        if current.payload_ref != stored.payload_ref or current.encoding != stored.encoding or current.format != stored.format or current.dtype != stored.dtype or current.shape != stored.shape:
            raise ProcessingRecipeIOError("Frozen background binding changed before execution.")
        if dict(record.background_metadata or {}) != dict(frozen.get("background_metadata") or {}):
            raise ProcessingRecipeIOError("Frozen background metadata changed before execution.")
        background = read_array(store, stored, trusted_metadata=True)
        from ..processing.frame_store import _fit_background_to_frame
        background = _fit_background_to_frame(background, record.payload_shape, frozen.get("background_metadata") or {})
    profile = np.asarray(frozen["flatfield_profile"]) if frozen.get("flatfield_profile") else None
    axis = frozen.get("flatfield_metadata", {}).get("flatfield_axis")
    return InMemoryCorrectionArtifacts(background=background, flatfield_profile=profile, flatfield_axis=axis)


def _validate_manifest(project_id: str, value: Mapping[str, Any]) -> dict[str, Any]:
    manifest = _json_object(value, "manifest")
    if manifest.get("version") != MANIFEST_VERSION or manifest.get("project_id") != str(project_id):
        raise ProcessingRecipeIOError("Recipe manifest version or project does not match execution scope.")
    if manifest.get("recipe_hash") != _recipe_hash({key: item for key, item in manifest.items() if key != "recipe_hash"}):
        raise ProcessingRecipeIOError("Recipe manifest hash does not match its frozen contents.")
    ProjectArrayStoragePolicy.from_dict(manifest["storage_policy"])
    StoredArray.from_dict(manifest["source_binding"])
    return manifest


def _recipe_hash(value: Mapping[str, Any]) -> str:
    document = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(MANIFEST_VERSION.encode() + b"\0" + document).hexdigest()


def _json_object(value: Mapping[str, Any], name: str) -> dict[str, Any]:
    try:
        encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
        parsed = json.loads(encoded)
    except (TypeError, ValueError) as exc:
        raise ProcessingRecipeIOError(f"{name} must be JSON-safe.") from exc
    if not isinstance(parsed, dict):
        raise ProcessingRecipeIOError(f"{name} must be an object.")
    return parsed


def _json_compatible(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Mapping):
        return {str(key): _json_compatible(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_compatible(item) for item in value]
    return str(value)
