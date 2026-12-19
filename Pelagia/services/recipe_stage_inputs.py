"""Load immutable recipe products as inputs for a later compatible stage.

This is intentionally conservative: a missing descriptor or incomplete candidate
pair is an error, not a reason to silently recompute or substitute pixels.
"""

from __future__ import annotations

from typing import Any, Literal, Mapping

import numpy as np

from ..domain import DetectionRecord
from ..processing.array_records import ArrayBackedDetectionRecord
from ..processing.memory_recipe import InMemoryRecipeResult
from ..storage.processing_recipe_products import ProcessingRecipeProductRepository
from .scientific_array_io import StoredArray, read_array, read_roi_pair


class RecipeStageInputError(ValueError):
    """A durable product set cannot faithfully resume a processing stage."""


def load_checkpoint_prefix(
    context: Any, project_id: str, checkpoint_id: str | Mapping[str, Any],
    stage: Literal["preprocessing", "segmentation", "roi_refinement"],
) -> InMemoryRecipeResult:
    """Read an immutable prefix without decoding an original video/source file.

    The returned arrays are private copies from the recorded payloads.  It is
    suitable as ``reuse_preprocessing`` or ``reuse_segmentation`` for the
    production in-memory recipe.  Refinement products are deliberately not
    reconstructed as a mutable refinement result: callers that need exactly the
    final population should reference its immutable Review observations instead.
    """
    repository = getattr(context, "repository", None)
    if repository is None:
        raise RecipeStageInputError("A project-scoped repository is required.")
    checkpoint = (
        dict(checkpoint_id) if isinstance(checkpoint_id, Mapping)
        else ProcessingRecipeProductRepository(repository).get(checkpoint_id, project_id=project_id)
    )
    if checkpoint is None:
        raise RecipeStageInputError("Recipe checkpoint is unavailable in this project.")
    products = {str(row["product_key"]): row for row in checkpoint["products"]}
    source = _source_array(context, project_id, checkpoint)
    preprocessed = _array(context, project_id, products.get("preprocessed"), "preprocessed")
    metadata = dict(checkpoint.get("result_metadata") or {})
    effective = dict(metadata.get("effective_preprocessing") or {})
    if stage == "preprocessing":
        return InMemoryRecipeResult(
            source=source,
            preprocessed=preprocessed, effective_preprocessing=effective,
            stage_counts=dict(metadata.get("counts") or {}),
            stages_run=["preprocessing"],
        )
    # Full-frame masks were retained by legacy checkpoints but are not inputs
    # to refinement.  Treat them as optional so ROI-only v2 checkpoints can
    # be reused without reconstructing a whole-frame preview intermediate.
    threshold = _optional_array(context, project_id, products.get("threshold_mask"), "threshold_mask")
    augmented = _optional_array(context, project_id, products.get("augmented_mask"), "augmented_mask")
    candidates = _candidates(context, project_id, products, checkpoint)
    result = InMemoryRecipeResult(
        source=source, preprocessed=preprocessed,
        effective_preprocessing=effective, threshold_mask=threshold,
        augmented_mask=augmented, candidates=candidates,
        stage_counts=dict(metadata.get("counts") or {}), stages_run=["preprocessing", "segmentation"],
    )
    if stage == "roi_refinement":
        # The caller may use candidate products to run a new refinement.  Exact
        # existing refined products are intentionally exposed through Review,
        # avoiding a fabricated mutable result whose seed relationship is lost.
        return result
    return result


def product_keys_for_stage(stage: Literal["preprocessing", "segmentation", "roi_refinement"], products: Mapping[str, Any]) -> set[str]:
    """Return immutable product keys needed to continue at ``stage``.

    Refinement continuation needs segmentation candidates; exact refined outputs
    are not copied into a new checkpoint unless the reuse planner elects full
    population reuse.
    """
    keys = {"preprocessed"}
    if stage in {"segmentation", "roi_refinement"}:
        keys.update(key for key in products if key.startswith("candidate/"))
    return keys


def _array(context: Any, project_id: str, product: Mapping[str, Any] | None, name: str) -> np.ndarray:
    if product is None:
        raise RecipeStageInputError(f"Reusable checkpoint is missing {name}.")
    scoped = context.for_project(project_id) if hasattr(context, "for_project") else context
    store = getattr(scoped, "hot_storage", None) or getattr(getattr(context, "repository", None), "hot_store", None)
    if store is None:
        raise RecipeStageInputError("Hot scientific array storage is unavailable.")
    try:
        return read_array(store, StoredArray.from_dict(dict(product["descriptor"])), trusted_metadata=True)
    except Exception as exc:
        raise RecipeStageInputError(f"Reusable {name} payload is unavailable or invalid: {exc}") from exc


def _optional_array(
    context: Any, project_id: str, product: Mapping[str, Any] | None, name: str,
) -> np.ndarray | None:
    return None if product is None else _array(context, project_id, product, name)


def _source_array(context: Any, project_id: str, checkpoint: Mapping[str, Any]) -> np.ndarray:
    """Read the recorded raw frame, never a preprocessed stand-in.

    The frame row is the immutable input descriptor for registered-asset work.
    Its payload digest must agree with the checkpoint input binding when one was
    recorded.  This protects crop geometry, original-frame display, and the
    per-frame decoded-input provenance of a resumed downstream stage.
    """
    binding = dict(checkpoint.get("input_binding") or {})
    frame_id = binding.get("frame_id")
    repository = getattr(context, "repository", None)
    if not isinstance(frame_id, str) or not frame_id or repository is None:
        raise RecipeStageInputError("Reusable checkpoint has no immutable source frame binding.")
    frame = repository.get_frame(frame_id, project_id=project_id)
    if frame is None:
        raise RecipeStageInputError("Reusable source frame is unavailable in this project.")
    metadata = dict(frame.get("metadata") or {})
    expected_hash = (dict(binding.get("source_metadata") or {}).get("payload_sha256"))
    recorded_hash = metadata.get("payload_sha256")
    if not isinstance(expected_hash, str) or not expected_hash:
        raise RecipeStageInputError("Reusable checkpoint lacks its source payload hash.")
    if recorded_hash != expected_hash:
        raise RecipeStageInputError("Reusable source frame payload hash no longer matches its checkpoint.")
    fields = ("payload_ref", "payload_encoding", "payload_format", "payload_dtype", "payload_shape")
    if not all(frame.get(field) not in (None, "", []) for field in fields):
        raise RecipeStageInputError("Reusable source frame lacks a typed payload descriptor.")
    scoped = context.for_project(project_id) if hasattr(context, "for_project") else context
    store = getattr(scoped, "kvstore", None) or getattr(context, "kvstore", None)
    if store is None:
        raise RecipeStageInputError("Source scientific array storage is unavailable.")
    try:
        descriptor = StoredArray(
            payload_ref=str(frame["payload_ref"]), encoding=str(frame["payload_encoding"]),
            format=str(frame["payload_format"]), dtype=str(frame["payload_dtype"]),
            shape=tuple(int(value) for value in frame["payload_shape"]),
            byte_count=int(np.dtype(frame["payload_dtype"]).itemsize * np.prod(frame["payload_shape"])),
            sha256=expected_hash, payload_byte_count=int(metadata.get("payload_byte_count") or 0),
        )
        return read_array(store, descriptor, trusted_metadata=True)
    except Exception as exc:
        raise RecipeStageInputError(f"Reusable source frame payload is unavailable or invalid: {exc}") from exc


def _candidates(context: Any, project_id: str, products: Mapping[str, Mapping[str, Any]], checkpoint: Mapping[str, Any]) -> list[ArrayBackedDetectionRecord]:
    result: list[ArrayBackedDetectionRecord] = []
    candidate_indexes = sorted({
        int(key.split("/")[1]) for key in products
        if key.startswith("candidate/") and key.endswith("/image")
    })
    binding = dict(checkpoint.get("input_binding") or {})
    scoped = context.for_project(project_id) if hasattr(context, "for_project") else context
    store = getattr(scoped, "hot_storage", None) or getattr(getattr(context, "repository", None), "hot_store", None)
    if candidate_indexes and store is None:
        raise RecipeStageInputError("Hot scientific array storage is unavailable.")
    for index in candidate_indexes:
        image = products.get(f"candidate/{index}/image")
        mask = products.get(f"candidate/{index}/mask")
        if image is None or mask is None:
            raise RecipeStageInputError(f"Reusable candidate {index} is incomplete.")
        metadata = dict(image.get("metadata") or {})
        geometry = list(metadata.get("bbox") or [])
        crop = list(metadata.get("crop_bbox") or [])
        measures = dict(metadata.get("measurements") or {})
        if len(geometry) != 4 or len(crop) != 4:
            raise RecipeStageInputError(f"Reusable candidate {index} lacks recorded geometry.")
        record = ArrayBackedDetectionRecord(**{
            "run_id": str(binding["run_id"]), "frame_id": str(binding["frame_id"]),
            "roi_index": index, "bbox_x": int(geometry[0]), "bbox_y": int(geometry[1]),
            "bbox_w": int(geometry[2]), "bbox_h": int(geometry[3]),
            "crop_bbox_x": int(crop[0]), "crop_bbox_y": int(crop[1]),
            "crop_bbox_w": int(crop[2]), "crop_bbox_h": int(crop[3]),
            "area": float(measures.get("area") or 0), "perimeter": float(measures.get("perimeter") or 0),
            "major_axis_length": float(measures.get("major_axis_length") or 0),
            "minor_axis_length": float(measures.get("minor_axis_length") or 0),
            "min_gray_value": int(measures.get("min_gray_value") or 0),
            "mean_gray_value": float(measures.get("mean_gray_value") or 0),
            "centroid_x": measures.get("centroid_x"), "centroid_y": measures.get("centroid_y"),
            "major_axis_center_x": measures.get("major_axis_center_x"),
            "major_axis_center_y": measures.get("major_axis_center_y"),
            "major_axis_orientation_degrees": measures.get("major_axis_orientation_degrees"),
            "major_axis_direction_degrees": measures.get("major_axis_direction_degrees"),
            "roi_payload": None, "mask_payload": None,
            "metadata": dict(metadata.get("record_metadata") or {}),
        })
        try:
            record.transient_roi, record.transient_mask = read_roi_pair(
                store, StoredArray.from_dict(image["descriptor"]), StoredArray.from_dict(mask["descriptor"]),
                trusted_metadata=True,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise RecipeStageInputError(f"Reusable candidate {index} payloads are unavailable or invalid: {exc}") from exc
        result.append(record)
    return result
