"""Storage-free execution of Pelagia's production scientific functions."""

from __future__ import annotations

import time
from copy import deepcopy
from dataclasses import dataclass, field, fields
from types import SimpleNamespace
from typing import Any, Literal, Mapping

import numpy as np

from ..domain import DetectionRecord
from .array_records import ArrayBackedDetectionRecord
from .defaults import default_processing_config
from .detection_candidate import SegmentFrameIntermediates, segment_frame_in_memory
from .detection_refinement import (
    DetectionRefinementResult,
    RoiRefinementOptions,
    identity_refine_detections,
    refine_detections,
)
from .frame_model import FrameData
from .frame_preprocess import preprocess_frame_in_memory
from .heuristic_refinement import (
    HEURISTIC_EDGE_METHOD_NAME,
    HeuristicEdgeRefinementBackend,
    HeuristicEdgeRefinementParameters,
)
from .heuristic_refinement_v2 import (
    HEURISTIC_V2_METHOD_NAME,
    HeuristicV2RefinementBackend,
    HeuristicV2RefinementParameters,
)
from .heuristic_refinement_v2b import (
    HEURISTIC_V2B_METHOD_NAME,
    HeuristicV2bRefinementBackend,
)
from .heuristic_refinement_v3 import (
    HEURISTIC_V3_METHOD_NAME,
    HeuristicV3RefinementBackend,
    HeuristicV3RefinementParameters,
)


class InMemoryRecipeError(ValueError):
    """The exact requested recipe cannot execute from the supplied arrays."""


@dataclass(frozen=True, slots=True)
class InMemoryCorrectionArtifacts:
    background: np.ndarray | None = None
    flatfield_profile: np.ndarray | None = None
    flatfield_axis: int | None = None


@dataclass(slots=True)
class InMemoryRecipeResult:
    source: np.ndarray | None
    preprocessed: np.ndarray
    effective_preprocessing: dict[str, Any]
    threshold_mask: np.ndarray | None = None
    augmented_mask: np.ndarray | None = None
    candidates: list[ArrayBackedDetectionRecord] = field(default_factory=list)
    refinements: list[DetectionRefinementResult] = field(default_factory=list)
    stage_counts: dict[str, int] = field(default_factory=dict)
    stage_durations_ms: dict[str, float] = field(default_factory=dict)
    stages_run: list[str] = field(default_factory=list)
    array_bytes: int = 0


def memory_recipe_capabilities(
    settings: Mapping[str, Any], *, correction_artifacts_bound: bool = False,
    mask_artifact_bound: bool = False, oracle_backend_bound: bool = False,
) -> list[dict[str, Any]]:
    """Report exact execution support without consulting machine configuration."""
    stages: list[dict[str, Any]] = []
    preprocessing = settings.get("preprocessing")
    if isinstance(preprocessing, Mapping):
        mode = preprocessing.get("correction_mode")
        correction_supported = mode == "none" or correction_artifacts_bound
        mask_supported = not bool(preprocessing.get("apply_mask")) or mask_artifact_bound
        supported = correction_supported and mask_supported
        if not correction_supported:
            reason = f"{mode} needs an explicitly bound correction artifact."
        elif not mask_supported:
            reason = "Mask preprocessing needs an explicitly bound mask artifact."
        else:
            reason = None
        stages.append({
            "stage": "preprocessing", "supported": supported,
            "reason": reason,
        })
    if "segmentation" in settings:
        stages.append({"stage": "segmentation", "supported": True, "reason": None})
    if "roi_refinement" in settings:
        if "segmentation" not in settings:
            stages.append({
                "stage": "roi_refinement", "supported": False,
                "reason": "ROI refinement requires segmentation candidates in this recipe.",
            })
        else:
            refinement = settings.get("roi_refinement")
            method = refinement.get("method") if isinstance(refinement, Mapping) else None
            supported = method in {
                "identity", HEURISTIC_EDGE_METHOD_NAME, HEURISTIC_V2_METHOD_NAME,
                HEURISTIC_V2B_METHOD_NAME,
                HEURISTIC_V3_METHOD_NAME,
            } or (method == "oracle" and oracle_backend_bound)
            stages.append({
                "stage": "roi_refinement", "supported": supported,
                "reason": None if supported else (
                    "Oracle refinement needs an explicitly bound sealed model backend."
                    if method == "oracle" else f"Unsupported ROI refinement method {method!r}."
                ),
            })
    return stages


def execute_in_memory_recipe(
    source: np.ndarray,
    settings: Mapping[str, Any],
    *,
    source_metadata: Mapping[str, Any],
    correction_artifacts: InMemoryCorrectionArtifacts | None = None,
    mask: np.ndarray | None = None,
    max_candidates: int | None = None,
    max_total_bytes: int | None = None,
    roi_refinement_backend: Any = None,
    target_stage: Literal["preprocessing", "segmentation", "roi_refinement"] | None = None,
    reuse_preprocessing: InMemoryRecipeResult | None = None,
    reuse_segmentation: InMemoryRecipeResult | None = None,
    return_source: bool = True,
) -> InMemoryRecipeResult:
    """Execute production array functions, optionally reusing exact upstream output.

    Reuse inputs are trusted only after their scientific operation keys have been
    matched by the caller.  Arrays are copied at this boundary so a downstream
    operation or response consumer cannot mutate a resident upstream artifact.
    Registered production execution may set ``return_source=False`` after it has
    durably handled the immutable input; the default preserves the Explorer and
    public in-memory result contract.
    """
    original = np.asarray(source)
    if max_candidates is not None and (
        isinstance(max_candidates, bool) or int(max_candidates) < 1
    ):
        raise InMemoryRecipeError("max_candidates must be >= 1.")
    if original.ndim not in {2, 3} or original.size == 0:
        raise InMemoryRecipeError("source must be a non-empty 2D or 3D image array.")
    if original.dtype.kind not in {"u", "i", "f"}:
        raise InMemoryRecipeError(f"Unsupported source dtype {original.dtype}.")
    immutable_source = np.array(original, copy=True, order="C")
    immutable_source.flags.writeable = False
    del original
    del source
    if max_total_bytes is not None and immutable_source.nbytes > max_total_bytes:
        raise InMemoryRecipeError("Source array exceeds the in-memory recipe byte budget.")

    metadata = dict(source_metadata)
    polarity = metadata.get("source_foreground_polarity")
    if polarity not in {"dark", "bright"}:
        raise InMemoryRecipeError("source_foreground_polarity must be 'dark' or 'bright'.")
    preprocessing = _mapping(settings.get("preprocessing"), "settings.preprocessing")
    mode = preprocessing.get("correction_mode")
    if mode not in {"none", "mean_background", "flatfield_profile"}:
        raise InMemoryRecipeError("An explicit correction_mode is required.")
    correction_window_size = preprocessing.get("correction_window_size", 1)
    if (
        isinstance(correction_window_size, bool)
        or not isinstance(correction_window_size, int)
        or correction_window_size < 1
    ):
        raise InMemoryRecipeError("correction_window_size must be a positive integer.")
    artifacts = correction_artifacts or InMemoryCorrectionArtifacts()
    background, profile, axis = _corrections(mode, artifacts, immutable_source.shape[:2])
    apply_mask = bool(preprocessing.get("apply_mask", False))
    if apply_mask != (mask is not None):
        raise InMemoryRecipeError(
            "apply_mask must be true exactly when an explicit mask artifact is supplied."
        )

    metadata.update({
        "frame_id": str(metadata.get("frame_id") or "memory-preview-frame"),
        "run_id": str(metadata.get("run_id") or "memory-preview-run"),
        "asset_id": str(metadata.get("asset_id") or "memory-preview-asset"),
        "frame_index": int(metadata.get("frame_index") or 0),
        "correction_window_size": correction_window_size,
    })
    if profile is not None:
        metadata["flatfield_profile"] = profile
        metadata["flatfield_metadata"] = {"flatfield_axis": axis}
    frame = FrameData(
        sourcePath="memory://source", filename=str(metadata.get("filename") or "source"),
        frameNumber=int(metadata["frame_index"]), data=immutable_source,
        bbox_x=int(metadata.get("bbox_x") or 0), bbox_y=int(metadata.get("bbox_y") or 0),
        mask=None if mask is None else np.array(mask, copy=True, order="C"),
        bkg=background, metadata=metadata,
    )
    segmentation_settings = (
        _mapping(settings["segmentation"], "settings.segmentation")
        if "segmentation" in settings else {}
    )
    context = _isolated_context(preprocessing, segmentation_settings)
    if "roi_refinement" in settings and "segmentation" not in settings:
        raise InMemoryRecipeError("ROI refinement requires segmentation candidates.")
    configured_target = (
        "roi_refinement" if "roi_refinement" in settings else
        "segmentation" if "segmentation" in settings else "preprocessing"
    )
    resolved_target = target_stage or configured_target
    order = {"preprocessing": 0, "segmentation": 1, "roi_refinement": 2}
    if resolved_target not in order:
        raise InMemoryRecipeError(f"Unsupported target stage {resolved_target!r}.")
    if order[resolved_target] > order[configured_target]:
        raise InMemoryRecipeError(
            f"Target stage {resolved_target!r} is not configured by this recipe."
        )

    if reuse_segmentation is not None:
        if resolved_target == "preprocessing":
            raise InMemoryRecipeError("Segmentation reuse is invalid for a preprocessing target.")
        result = _copy_recipe_result(
            reuse_segmentation,
            include_refinements=False,
            fallback_source=immutable_source,
            return_source=return_source,
        )
        if resolved_target == "roi_refinement":
            refinement_started = time.perf_counter()
            result.refinements = _refine(
                result.candidates,
                _mapping(settings["roi_refinement"], "settings.roi_refinement"),
                result.preprocessed,
                crop_active=_has_partial_frame_context(result.effective_preprocessing),
                bound_backend=roi_refinement_backend,
            )
            result.stage_counts["refined_detection_count"] = len(result.refinements)
            result.stage_durations_ms["roi_refinement"] = round(
                (time.perf_counter() - refinement_started) * 1000, 3,
            )
            result.stages_run.append("roi_refinement")
        _enforce_result_budget(result, max_total_bytes)
        return result

    preprocessing_ms = 0.0
    if reuse_preprocessing is not None:
        processed = _processed_frame_from_reuse(frame, reuse_preprocessing)
    else:
        started = time.perf_counter()
        processed = preprocess_frame_in_memory(
            frame, context=context, **_preprocessing_kwargs(preprocessing)
        )
        preprocessing_ms = (time.perf_counter() - started) * 1000

    # Corrections, masking, cropping, and inversion normally allocate an
    # independent processed array. Production callers that do not return the
    # source can release our immutable source snapshot before segmentation. If
    # preprocessing is a no-op, the processed frame aliases that snapshot and
    # remains its sole necessary owner until downstream work finishes.
    if (
        not return_source
        and not np.shares_memory(np.asarray(processed.read()), immutable_source)
    ):
        frame.clear_data()
        immutable_source = None

    if resolved_target == "preprocessing":
        return _result_without_segmentation(
            immutable_source,
            processed,
            max_total_bytes,
            return_source=return_source,
            preprocessing_ms=(
                reuse_preprocessing.stage_durations_ms.get("preprocessing", 0.0)
                if reuse_preprocessing is not None else preprocessing_ms
            ),
        )

    capture = SegmentFrameIntermediates()
    records = segment_frame_in_memory(
        processed, apply_preprocessing=False, encode_payloads=False,
        max_detections=None if max_candidates is None else max_candidates + 1,
        intermediates=capture, context=context,
        **segmentation_settings,
    )
    if max_candidates is not None and len(records) > max_candidates:
        raise InMemoryRecipeError(
            f"Recipe produced more than the {max_candidates} candidate preview limit."
        )
    if capture.processed_frame is None or capture.gray is None:
        raise RuntimeError("Production segmentation did not expose its intermediates.")
    candidates = records
    refinements = []
    refinement_ms = None
    if resolved_target == "roi_refinement":
        refinement_started = time.perf_counter()
        refinements = _refine(
            candidates, _mapping(settings["roi_refinement"], "settings.roi_refinement"),
            np.asarray(capture.processed_frame.read()),
            crop_active=_has_partial_frame_context(_effective_preprocessing(capture.processed_frame)),
            bound_backend=roi_refinement_backend,
        )
        refinement_ms = (time.perf_counter() - refinement_started) * 1000
    stage_counts = dict(capture.stage_counts)
    stage_durations_ms = dict(capture.stage_durations_ms)
    stage_durations_ms["preprocessing"] = round(
        reuse_preprocessing.stage_durations_ms.get("preprocessing", 0.0)
        if reuse_preprocessing is not None else preprocessing_ms,
        3,
    )
    if refinement_ms is not None:
        stage_counts["refined_detection_count"] = len(refinements)
        stage_durations_ms["roi_refinement"] = round(refinement_ms, 3)
    result = InMemoryRecipeResult(
        source=_retained_source(immutable_source, return_source=return_source),
        preprocessed=np.array(capture.gray, copy=True, order="C"),
        effective_preprocessing=_effective_preprocessing(capture.processed_frame),
        threshold_mask=np.array(capture.threshold_mask, copy=True, order="C"),
        augmented_mask=np.array(capture.augmented_mask, copy=True, order="C"),
        candidates=candidates, refinements=refinements,
        stage_counts=stage_counts,
        stage_durations_ms=stage_durations_ms,
        stages_run=["preprocessing", "segmentation"] + (
            ["roi_refinement"] if resolved_target == "roi_refinement" else []
        ),
    )
    _enforce_result_budget(result, max_total_bytes)
    return result


def _mapping(value: Any, name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise InMemoryRecipeError(f"{name} must be an object.")
    return dict(value)


def _isolated_context(
    preprocessing: Mapping[str, Any], segmentation: Mapping[str, Any],
) -> Any:
    processing = deepcopy(default_processing_config())
    # Registered polarity remains authoritative inside production preprocessing.
    processing.preprocessing.invert_intensity = bool(
        preprocessing.get("invert_intensity", processing.preprocessing.invert_intensity)
    )
    for key in ("apply_mask", "crop_enabled", "crop_x", "crop_y", "crop_w", "crop_h"):
        if key in preprocessing:
            setattr(processing.preprocessing, key, preprocessing[key])
    if "min_field_value" in preprocessing:
        processing.preprocessing.background_min_field_value = preprocessing["min_field_value"]
        processing.flatfield.flatfield_min_field_value = preprocessing["min_field_value"]
    if "max_field_value" in preprocessing:
        processing.preprocessing.background_max_field_value = preprocessing["max_field_value"]
        processing.flatfield.flatfield_max_field_value = preprocessing["max_field_value"]

    # ``None`` remains meaningful in a normalized revision. Copy every modeled
    # field into an isolated config so legacy helper fallbacks cannot import a
    # machine-local or future packaged default into this frozen execution.
    for key, value in segmentation.items():
        for group in (
            processing.thresholding, processing.mask_augmentation, processing.roi_filter,
        ):
            if hasattr(group, key):
                setattr(group, key, value)
    if "mask_augmentation_enabled" in segmentation:
        processing.mask_augmentation.enabled = segmentation["mask_augmentation_enabled"]
    if "mask_augmentation_steps" in segmentation:
        processing.mask_augmentation.steps = list(segmentation["mask_augmentation_steps"])
    if "roi_assembly_method" in segmentation:
        processing.roi_assembly.method = segmentation["roi_assembly_method"]
    if "roi_assembly_connectivity" in segmentation:
        processing.roi_assembly.connectivity = segmentation["roi_assembly_connectivity"]
    if "padding" in segmentation:
        processing.roi_recording.padding = segmentation["padding"]
    return SimpleNamespace(config=SimpleNamespace(processing=processing))


def _preprocessing_kwargs(settings: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: settings.get(key)
        for key in (
            "apply_mask", "crop_enabled", "crop_x", "crop_y", "crop_w", "crop_h",
            "min_field_value", "max_field_value",
        )
    }


def _corrections(
    mode: str, artifacts: InMemoryCorrectionArtifacts, source_shape: tuple[int, int],
) -> tuple[np.ndarray | None, np.ndarray | None, int | None]:
    background, profile = artifacts.background, artifacts.flatfield_profile
    if mode == "none":
        if background is not None or profile is not None:
            raise InMemoryRecipeError("correction_mode=none cannot consume correction artifacts.")
        return None, None, None
    if mode == "mean_background":
        if background is None or profile is not None:
            raise InMemoryRecipeError("mean_background requires exactly one background array.")
        resolved = np.array(background, copy=True, order="C")
        if resolved.shape[:2] != source_shape:
            raise InMemoryRecipeError("Background and source spatial shapes must match.")
        return resolved, None, None
    if profile is None or background is not None or artifacts.flatfield_axis not in {0, 1}:
        raise InMemoryRecipeError(
            "flatfield_profile requires exactly one profile and an axis of 0 or 1."
        )
    resolved_profile = np.array(profile, copy=True, order="C")
    expected = source_shape[1] if artifacts.flatfield_axis == 0 else source_shape[0]
    if resolved_profile.ndim != 1 or resolved_profile.shape[0] != expected:
        raise InMemoryRecipeError("Flat-field profile length does not match its source axis.")
    return None, resolved_profile, int(artifacts.flatfield_axis)


def _effective_preprocessing(frame: FrameData) -> dict[str, Any]:
    metadata = frame.metadata or {}
    return {
        "origin_in_source_pixels": {"x": int(frame.bbox_x), "y": int(frame.bbox_y)},
        **{key: deepcopy(metadata.get(key)) for key in (
            "preprocessing_steps", "crop_bbox", "correction_kind", "frame_mask_applied",
            "intensity_inverted", "foreground_polarity", "min_field_value", "max_field_value",
            "correction_window_size",
        )},
    }


def _has_partial_frame_context(preprocessing: Mapping[str, Any]) -> bool:
    origin = preprocessing.get("origin_in_source_pixels") or {}
    return preprocessing.get("crop_bbox") is not None or bool(origin.get("x") or origin.get("y"))


def _result_without_segmentation(
    source: np.ndarray | None,
    processed: FrameData,
    max_total_bytes: int | None,
    *,
    preprocessing_ms: float,
    return_source: bool,
) -> InMemoryRecipeResult:
    result = InMemoryRecipeResult(
        source=_retained_source(source, return_source=return_source),
        preprocessed=np.array(processed.read(), copy=True, order="C"),
        effective_preprocessing=_effective_preprocessing(processed),
        stage_durations_ms={"preprocessing": round(preprocessing_ms, 3)},
        stages_run=["preprocessing"],
    )
    _enforce_result_budget(result, max_total_bytes)
    return result


def _retained_source(
    source: np.ndarray | None, *, return_source: bool,
) -> np.ndarray | None:
    if not return_source:
        return None
    if source is None:
        raise RuntimeError("The source snapshot was released before it was retained.")
    return np.array(source, copy=True, order="C")


def _processed_frame_from_reuse(
    source_frame: FrameData, reuse: InMemoryRecipeResult,
) -> FrameData:
    """Rebuild a private production frame from an immutable preprocessing hit."""
    effective = deepcopy(reuse.effective_preprocessing)
    crop_bbox = effective.get("crop_bbox")
    origin = effective.get("origin_in_source_pixels")
    origin_x = int(origin["x"]) if origin is not None else int(crop_bbox[0]) if crop_bbox is not None else int(source_frame.bbox_x)
    origin_y = int(origin["y"]) if origin is not None else int(crop_bbox[1]) if crop_bbox is not None else int(source_frame.bbox_y)
    metadata = dict(source_frame.metadata or {})
    metadata.update(effective)
    return FrameData(
        sourcePath=source_frame.sourcePath,
        filename=source_frame.filename,
        frameNumber=source_frame.frameNumber,
        data=np.array(reuse.preprocessed, copy=True, order="C"),
        width=int(reuse.preprocessed.shape[1]),
        height=int(reuse.preprocessed.shape[0]),
        bbox_x=origin_x,
        bbox_y=origin_y,
        parent_frame_id=source_frame.parent_frame_id,
        metadata=metadata,
    )


def _copy_recipe_result(
    source: InMemoryRecipeResult,
    *,
    include_refinements: bool,
    fallback_source: np.ndarray,
    return_source: bool,
) -> InMemoryRecipeResult:
    """Copy a resident result so reuse never exposes mutable cached arrays."""
    result = InMemoryRecipeResult(
        source=(
            np.array(
                source.source if source.source is not None else fallback_source,
                copy=True,
                order="C",
            )
            if return_source else None
        ),
        preprocessed=np.array(source.preprocessed, copy=True, order="C"),
        effective_preprocessing=deepcopy(source.effective_preprocessing),
        threshold_mask=(
            None if source.threshold_mask is None
            else np.array(source.threshold_mask, copy=True, order="C")
        ),
        augmented_mask=(
            None if source.augmented_mask is None
            else np.array(source.augmented_mask, copy=True, order="C")
        ),
        candidates=deepcopy(source.candidates),
        refinements=deepcopy(source.refinements) if include_refinements else [],
        stage_counts=deepcopy(source.stage_counts),
        stage_durations_ms=deepcopy(source.stage_durations_ms),
        stages_run=[stage for stage in source.stages_run if include_refinements or stage != "roi_refinement"],
    )
    if not include_refinements:
        result.stage_counts.pop("refined_detection_count", None)
        result.stage_durations_ms.pop("roi_refinement", None)
    return result


def _refine(
    detections: list[ArrayBackedDetectionRecord], settings: Mapping[str, Any],
    processed: np.ndarray, *, crop_active: bool,
    bound_backend: Any = None,
) -> list[DetectionRefinementResult]:
    method = str(settings.get("method") or "").strip().lower()
    if not method:
        raise InMemoryRecipeError("ROI refinement requires an explicit method.")
    option_names = {item.name for item in fields(RoiRefinementOptions)} - {
        "tile_size", "overlap_fraction", "output_threshold", "batch_size", "encoding",
    }
    options = RoiRefinementOptions(**{
        key: settings[key] for key in option_names if key in settings
    })
    allow_expansion = bool(settings.get("allow_frame_expansion", True))
    if allow_expansion and crop_active:
        raise InMemoryRecipeError(
            "ROI frame expansion cannot run after preprocessing crop or with a partial-frame origin because pixels outside "
            "the exact processed crop are unavailable. Disable expansion or remove the crop."
        )
    frame_loader = None
    if allow_expansion:
        immutable_processed = np.array(processed, copy=True, order="C")
        immutable_processed.flags.writeable = False

        def frame_loader(_frame_id: str) -> np.ndarray:
            return immutable_processed

    if method == "identity":
        return identity_refine_detections(detections, frame_loader=frame_loader, options=options)
    if method == "oracle":
        if bound_backend is None:
            raise InMemoryRecipeError(
                "Oracle refinement needs an explicitly bound sealed model backend."
            )
        backend = bound_backend
    elif bound_backend is not None:
        raise InMemoryRecipeError("A bound refinement backend is only valid for Oracle refinement.")
    elif method == HEURISTIC_EDGE_METHOD_NAME:
        backend = HeuristicEdgeRefinementBackend(HeuristicEdgeRefinementParameters(
            gradient_percentile=float(settings["heuristic_gradient_percentile"]),
            axis_exclusion_degrees=float(settings["heuristic_axis_exclusion_degrees"]),
            max_growth_pixels=int(settings["heuristic_max_growth_pixels"]),
        ))
    elif method in {HEURISTIC_V2_METHOD_NAME, HEURISTIC_V2B_METHOD_NAME}:
        parameters = HeuristicV2RefinementParameters(
            max_growth_pixels=int(settings["v2_max_growth_pixels"]),
            threshold_step=float(settings["v2_threshold_step"]),
            minimum_foreground_intensity=settings.get("v2_minimum_foreground_intensity"),
            minimum_boundary_coverage=float(settings["v2_minimum_boundary_coverage"]),
            stable_area_growth_ratio=float(settings["v2_stable_area_growth_ratio"]),
        )
        backend = (
            HeuristicV2RefinementBackend(parameters)
            if method == HEURISTIC_V2_METHOD_NAME
            else HeuristicV2bRefinementBackend(parameters)
        )
    elif method == HEURISTIC_V3_METHOD_NAME:
        backend = HeuristicV3RefinementBackend(HeuristicV3RefinementParameters(
            max_growth_pixels=int(settings["v3_max_growth_pixels"]),
            foreground_fraction=float(settings["v3_foreground_fraction"]),
            intensity_weight=float(settings["v3_intensity_weight"]),
            boundary_weight=float(settings["v3_boundary_weight"]),
            growth_penalty=float(settings["v3_growth_penalty"]),
            gradient_sigma=settings.get("v3_gradient_sigma"),
            max_graph_pixels=int(settings["v3_max_graph_pixels"]),
        ))
    else:
        raise InMemoryRecipeError(f"Unsupported ROI refinement method {method!r}.")
    return refine_detections(
        detections, backend=backend, frame_loader=frame_loader, options=options,
        method=backend.method_name, all_candidate_seeds=detections,
    )


def _enforce_result_budget(result: InMemoryRecipeResult, limit: int | None) -> None:
    arrays: list[np.ndarray | None] = [
        result.source, result.preprocessed, result.threshold_mask, result.augmented_mask,
    ]
    for candidate in result.candidates:
        arrays.extend((candidate.transient_roi, candidate.transient_mask))
    for refinement in result.refinements:
        arrays.extend((
            getattr(refinement.candidate_detection, "transient_roi", None),
            getattr(refinement.candidate_detection, "transient_mask", None),
            refinement.roi,
            refinement.candidate_mask,
            refinement.refined_mask,
        ))
        for tile in refinement.tiles:
            arrays.extend((tile.image, tile.mask))
    # Candidate records are shared with their corresponding refinement results;
    # count each retained ndarray object once while still counting independent
    # production copies used by successive pipeline stages.
    unique = {id(array): array for array in arrays if array is not None}
    result.array_bytes = sum(array.nbytes for array in unique.values())
    if limit is not None and result.array_bytes > limit:
        raise InMemoryRecipeError(
            f"Recipe result uses {result.array_bytes} array bytes, exceeding the {limit} byte budget."
        )
