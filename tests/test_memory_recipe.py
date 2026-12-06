from __future__ import annotations

import weakref
from types import SimpleNamespace

import numpy as np
import pytest

from Pelagia.config import CoreConfig
from Pelagia.processing.detection_candidate import SegmentFrameIntermediates, segment_frame
from Pelagia.processing.frame_model import FrameData
from Pelagia.processing.frame_preprocess import (
    preprocess_frame_for_segmentation,
    preprocess_frame_in_memory,
)
from Pelagia.processing.ingest_background import finalize_mean_flatfield_profile
from Pelagia.processing.memory_recipe import (
    InMemoryCorrectionArtifacts,
    InMemoryRecipeError,
    execute_in_memory_recipe,
    memory_recipe_capabilities,
)
from Pelagia.processing.detection_refinement import (
    RoiRefinementPrediction,
    _crop_detection_roi_from_frame,
    refinement_measurements,
)
from Pelagia.services.processing_presets import normalize_preset_settings
from Pelagia.services.explorer_preview_worker import _RenderBudget, _refinement_view


def _context():
    return SimpleNamespace(config=CoreConfig())


def _settings(*, refinement: dict | None = None) -> dict:
    requested = {
        "preprocessing": {
            "correction_mode": "none", "crop_enabled": False, "apply_mask": False,
        },
        "segmentation": {
            "threshold_method": "manual", "manual_threshold": 100,
            "mask_augmentation_enabled": False,
            "roi_assembly_method": "connected_components",
            "roi_assembly_connectivity": 8,
            "min_area": 1, "min_width": 1, "min_height": 1, "padding": 2,
        },
    }
    if refinement is not None:
        requested["roi_refinement"] = refinement
    return normalize_preset_settings(requested, _context())


def _image() -> np.ndarray:
    image = np.zeros((32, 40), dtype=np.uint8)
    image[8:18, 11:25] = 200
    return image


def test_in_memory_recipe_uses_exact_production_segmentation_and_does_not_mutate_source():
    settings = _settings()
    source = _image()
    before = source.copy()
    result = execute_in_memory_recipe(
        source, settings,
        source_metadata={"source_foreground_polarity": "bright", "filename": "fixture.png"},
        max_candidates=10,
    )

    production_capture = SegmentFrameIntermediates()
    frame = FrameData(
        sourcePath="memory://comparison", filename="fixture.png", frameNumber=0,
        data=source.copy(), metadata={
            "frame_id": "memory-preview-frame", "run_id": "memory-preview-run",
            "asset_id": "memory-preview-asset", "frame_index": 0,
            "source_foreground_polarity": "bright",
        },
    )
    production = segment_frame(
        frame, apply_preprocessing=True, encode_payloads=False, max_detections=11,
        intermediates=production_capture,
        context=SimpleNamespace(config=SimpleNamespace(processing=CoreConfig().processing)),
        **{
            key: settings["preprocessing"].get(key)
            for key in (
                "apply_mask", "crop_enabled", "crop_x", "crop_y", "crop_w", "crop_h",
                "min_field_value", "max_field_value",
            )
        },
        **settings["segmentation"],
    )

    assert np.array_equal(source, before)
    assert np.array_equal(result.threshold_mask, production_capture.threshold_mask)
    assert np.array_equal(result.augmented_mask, production_capture.augmented_mask)
    assert [(item.bbox_x, item.bbox_y, item.bbox_w, item.bbox_h) for item in result.candidates] == [
        (item.bbox_x, item.bbox_y, item.bbox_w, item.bbox_h) for item in production
    ]
    assert result.stage_counts == production_capture.stage_counts
    assert result.effective_preprocessing["intensity_inverted"] is False


def test_registered_execution_can_omit_source_without_changing_scientific_outputs():
    source = _image()
    source[23:29, 30:37] = 220
    before = source.copy()
    settings = _settings()

    default = execute_in_memory_recipe(
        source,
        settings,
        source_metadata={"source_foreground_polarity": "bright"},
    )
    compact = execute_in_memory_recipe(
        source,
        settings,
        source_metadata={"source_foreground_polarity": "bright"},
        return_source=False,
    )

    assert isinstance(default.source, np.ndarray)
    assert default.source.flags.writeable
    assert not np.shares_memory(default.source, source)
    assert compact.source is None
    assert compact.array_bytes == default.array_bytes - default.source.nbytes
    np.testing.assert_array_equal(source, before)
    np.testing.assert_array_equal(default.preprocessed, compact.preprocessed)
    np.testing.assert_array_equal(default.threshold_mask, compact.threshold_mask)
    np.testing.assert_array_equal(default.augmented_mask, compact.augmented_mask)
    assert default.stage_counts == compact.stage_counts
    assert [
        (item.bbox_x, item.bbox_y, item.bbox_w, item.bbox_h)
        for item in default.candidates
    ] == [
        (item.bbox_x, item.bbox_y, item.bbox_w, item.bbox_h)
        for item in compact.candidates
    ]
    for default_candidate, compact_candidate in zip(
        default.candidates, compact.candidates, strict=True,
    ):
        np.testing.assert_array_equal(
            default_candidate.transient_roi, compact_candidate.transient_roi,
        )
        np.testing.assert_array_equal(
            default_candidate.transient_mask, compact_candidate.transient_mask,
        )

    # A compact resident segmentation remains reusable. The default call still
    # restores the historical source-bearing result from the supplied input.
    reused = execute_in_memory_recipe(
        source,
        settings,
        source_metadata={"source_foreground_polarity": "bright"},
        reuse_segmentation=compact,
    )
    assert isinstance(reused.source, np.ndarray)
    np.testing.assert_array_equal(reused.source, source)


def test_expanding_refinements_share_one_read_only_processed_frame(monkeypatch):
    source = _image()
    source[23:29, 30:37] = 220
    before = source.copy()
    loaded_snapshots: list[np.ndarray] = []

    def inspect_shared_loader(
        detections, *, backend, frame_loader, options, method, all_candidate_seeds,
    ):
        assert len(detections) == 2
        assert frame_loader is not None
        for detection in detections:
            first = frame_loader(detection.frame_id)
            second = frame_loader(detection.frame_id)
            loaded_snapshots.extend((first, second))
            assert first is second
            assert not first.flags.writeable

            # The refinement consumer owns each crop and can mutate it without
            # changing the shared full-frame expansion source.
            crop = _crop_detection_roi_from_frame(detection, first)
            assert crop.flags.writeable
            expected = first[
                detection.crop_bbox_y:detection.crop_bbox_y + detection.crop_bbox_h,
                detection.crop_bbox_x:detection.crop_bbox_x + detection.crop_bbox_w,
            ].copy()
            crop[:] = 0
            np.testing.assert_array_equal(
                first[
                    detection.crop_bbox_y:detection.crop_bbox_y + detection.crop_bbox_h,
                    detection.crop_bbox_x:detection.crop_bbox_x + detection.crop_bbox_w,
                ],
                expected,
            )
        with pytest.raises(ValueError, match="read-only"):
            loaded_snapshots[0][0, 0] = 255
        return []

    monkeypatch.setattr(
        "Pelagia.processing.memory_recipe.refine_detections",
        inspect_shared_loader,
    )
    settings = _settings(refinement={
        "method": "heuristic_v2", "allow_frame_expansion": True,
    })
    result = execute_in_memory_recipe(
        source,
        settings,
        source_metadata={"source_foreground_polarity": "bright"},
        return_source=False,
    )

    assert len(loaded_snapshots) == 4
    assert all(snapshot is loaded_snapshots[0] for snapshot in loaded_snapshots)
    np.testing.assert_array_equal(loaded_snapshots[0], before)
    np.testing.assert_array_equal(source, before)
    assert result.source is None


def test_compact_execution_releases_independent_source_before_segmentation(monkeypatch):
    from Pelagia.processing import memory_recipe

    source_refs: list[weakref.ReferenceType[np.ndarray]] = []
    observed_at_segmentation: list[bool] = []
    real_preprocess = memory_recipe.preprocess_frame_in_memory
    real_segment = memory_recipe.segment_frame_in_memory

    def observe_preprocess(frame, **kwargs):
        source_refs.append(weakref.ref(frame.data))
        return real_preprocess(frame, **kwargs)

    def observe_segmentation(*args, **kwargs):
        observed_at_segmentation.append(source_refs[0]() is None)
        return real_segment(*args, **kwargs)

    monkeypatch.setattr(memory_recipe, "preprocess_frame_in_memory", observe_preprocess)
    monkeypatch.setattr(memory_recipe, "segment_frame_in_memory", observe_segmentation)
    execute_in_memory_recipe(
        _image(),
        _settings(),
        # Inversion creates a processed allocation independent of the source.
        source_metadata={"source_foreground_polarity": "dark"},
        return_source=False,
    )

    assert observed_at_segmentation == [True]


def test_in_memory_recipe_executes_ordered_mask_layers_through_production_core():
    settings = normalize_preset_settings({
        "preprocessing": {"correction_mode": "none"},
        "segmentation": {
            "threshold_method": "manual", "manual_threshold": 100,
            "mask_augmentation_layers": [
                {
                    "id": "grow-1", "operation": "dilate", "enabled": True,
                    "parameters": {"kernel_w": 3, "kernel_h": 3, "iterations": 1},
                },
                {
                    "id": "grow-2", "operation": "dilate", "enabled": False,
                    "parameters": {"kernel_w": 7, "kernel_h": 7, "iterations": 1},
                },
            ],
        },
    }, _context())
    result = execute_in_memory_recipe(
        _image(), settings,
        source_metadata={"source_foreground_polarity": "bright"},
    )

    from Pelagia.processing.mask_augmentation import augment_mask

    expected = augment_mask(
        result.threshold_mask,
        layers=settings["segmentation"]["mask_augmentation_layers"],
    )
    assert np.array_equal(result.augmented_mask, expected)
    assert np.count_nonzero(result.augmented_mask) > np.count_nonzero(result.threshold_mask)


@pytest.mark.parametrize("layer_state", ["empty", "disabled", "active"])
def test_complementary_light_and_dark_fields_produce_identical_segmentation(layer_state):
    dark_field = np.full((24, 28), 10, dtype=np.uint8)
    dark_field[8:16, 10:18] = 220
    light_field = np.iinfo(np.uint8).max - dark_field
    layers = []
    if layer_state != "empty":
        layers = [{
            "id": "grow", "operation": "dilate", "enabled": layer_state == "active",
            "parameters": {"kernel_w": 3, "kernel_h": 3, "iterations": 1},
        }]
    settings = normalize_preset_settings({
        "preprocessing": {"correction_mode": "none"},
        "segmentation": {
            "threshold_method": "manual", "manual_threshold": 100,
            "mask_augmentation_layers": layers,
            "min_area": 1, "min_width": 1, "min_height": 1,
        },
    }, _context())

    dark_result = execute_in_memory_recipe(
        dark_field, settings,
        source_metadata={"source_foreground_polarity": "bright"},
    )
    light_result = execute_in_memory_recipe(
        light_field, settings,
        source_metadata={"source_foreground_polarity": "dark"},
    )

    # The registered fact describes the foreground, not the background:
    # light-field objects are dark and invert once; dark-field objects are
    # already bright and retain their source orientation.
    assert dark_result.effective_preprocessing["intensity_inverted"] is False
    assert light_result.effective_preprocessing["intensity_inverted"] is True
    assert np.array_equal(dark_result.preprocessed, light_result.preprocessed)
    assert np.array_equal(dark_result.threshold_mask, light_result.threshold_mask)
    assert np.array_equal(dark_result.augmented_mask, light_result.augmented_mask)
    assert dark_result.stage_counts == light_result.stage_counts
    assert len(dark_result.candidates) == len(light_result.candidates) == 1
    if layer_state == "active":
        assert np.count_nonzero(dark_result.augmented_mask) > np.count_nonzero(
            dark_result.threshold_mask
        )
    else:
        assert np.array_equal(dark_result.augmented_mask, dark_result.threshold_mask)


def test_preprocessed_dark_foreground_frame_is_not_inverted_twice_during_segmentation():
    source = np.full((16, 18), 245, dtype=np.uint8)
    source[5:11, 7:13] = 35
    frame = FrameData(
        sourcePath="memory://source", filename="light-field.png", frameNumber=0,
        data=source, metadata={
            "source_foreground_polarity": "dark", "frame_id": "frame-1",
            "run_id": "run-1", "asset_id": "asset-1",
        },
    )
    processed = preprocess_frame_in_memory(frame, context=_context())
    capture = SegmentFrameIntermediates()

    segment_frame(
        processed, apply_preprocessing=False, threshold_method="manual",
        manual_threshold=100, mask_augmentation_layers=[], encode_payloads=False,
        intermediates=capture, context=_context(),
    )

    assert processed.metadata["source_foreground_polarity"] == "dark"
    assert processed.metadata["foreground_polarity"] == "bright"
    assert processed.metadata["intensity_inverted"] is True
    assert np.array_equal(capture.gray, np.iinfo(np.uint8).max - source)
    assert np.count_nonzero(capture.threshold_mask) == 36


def test_registered_polarity_controls_real_preprocessing_and_correction_artifacts_are_explicit():
    settings = _settings()
    source = _image()
    dark = execute_in_memory_recipe(
        source, settings, source_metadata={"source_foreground_polarity": "dark"},
    )
    assert dark.effective_preprocessing["intensity_inverted"] is True
    assert np.array_equal(dark.preprocessed, 255 - source)

    with pytest.raises(InMemoryRecipeError, match="cannot consume correction artifacts"):
        execute_in_memory_recipe(
            source, settings, source_metadata={"source_foreground_polarity": "bright"},
            correction_artifacts=InMemoryCorrectionArtifacts(background=np.ones_like(source)),
        )
    corrected = normalize_preset_settings({
        "preprocessing": {"correction_mode": "mean_background", "min_field_value": 1},
    }, _context())
    with pytest.raises(InMemoryRecipeError, match="requires exactly one background"):
        execute_in_memory_recipe(
            source, corrected, source_metadata={"source_foreground_polarity": "bright"},
        )


def test_in_memory_flatfield_matches_legacy_stored_profile_then_invert_order():
    field = np.tile(np.linspace(80, 160, 40, dtype=np.uint8), (32, 1))
    source = field.copy()
    source[8:18, 11:25] = np.maximum(source[8:18, 11:25] - 60, 1)
    profile = finalize_mean_flatfield_profile(
        np.sum(source, axis=0, dtype=np.float64),
        source_value_count=source.shape[0],
    )
    settings = normalize_preset_settings({
        "preprocessing": {
            "correction_mode": "flatfield_profile",
            "min_field_value": 20,
            "max_field_value": 255,
        },
        "segmentation": {
            "threshold_method": "manual", "manual_threshold": 100,
            "mask_augmentation_layers": [],
            "min_area": 1, "min_width": 1, "min_height": 1,
        },
    }, _context())

    memory = execute_in_memory_recipe(
        source,
        settings,
        source_metadata={"source_foreground_polarity": "dark"},
        correction_artifacts=InMemoryCorrectionArtifacts(
            flatfield_profile=profile,
            flatfield_axis=0,
        ),
    )
    stored_profile_frame = FrameData(
        sourcePath="memory://legacy",
        filename="stored-frame.jpg",
        frameNumber=1,
        data=source,
        metadata={
            "source_foreground_polarity": "dark",
            "flatfield_profile": profile,
            "flatfield_metadata": {"flatfield_axis": 0},
        },
    )
    production = preprocess_frame_for_segmentation(
        stored_profile_frame,
        min_field_value=20,
        max_field_value=255,
        context=_context(),
    )

    assert production.metadata["preprocessing_steps"] == [
        "flatfield", "invert_intensity",
    ]
    assert memory.effective_preprocessing["preprocessing_steps"] == [
        "flatfield", "invert_intensity",
    ]
    assert np.array_equal(memory.preprocessed, production.read())
    assert np.count_nonzero(memory.threshold_mask) > 0
    assert np.count_nonzero(memory.threshold_mask) < memory.threshold_mask.size


def test_preprocessing_only_recipe_reports_its_stage_timing():
    settings = normalize_preset_settings({
        "preprocessing": {"correction_mode": "none", "crop_enabled": False},
    }, _context())
    result = execute_in_memory_recipe(
        _image(), settings, source_metadata={"source_foreground_polarity": "bright"},
    )
    assert result.stages_run == ["preprocessing"]
    assert result.stage_durations_ms["preprocessing"] >= 0
    assert result.effective_preprocessing["correction_window_size"] == 1


def test_incremental_recipe_reuses_upstream_without_mutation_and_matches_cold_execution():
    source = _image()
    base = _settings()
    preprocessing = execute_in_memory_recipe(
        source, base,
        source_metadata={"source_foreground_polarity": "bright"},
        target_stage="preprocessing",
    )
    segmentation = execute_in_memory_recipe(
        source, base,
        source_metadata={"source_foreground_polarity": "bright"},
        target_stage="segmentation",
        reuse_preprocessing=preprocessing,
    )
    refined_settings = _settings(refinement={
        "method": "identity", "allow_frame_expansion": False,
    })
    reused = execute_in_memory_recipe(
        source, refined_settings,
        source_metadata={"source_foreground_polarity": "bright"},
        reuse_segmentation=segmentation,
    )
    cold = execute_in_memory_recipe(
        source, refined_settings,
        source_metadata={"source_foreground_polarity": "bright"},
    )

    assert np.array_equal(reused.preprocessed, cold.preprocessed)
    assert np.array_equal(reused.threshold_mask, cold.threshold_mask)
    assert [np.count_nonzero(item.refined_mask) for item in reused.refinements] == [
        np.count_nonzero(item.refined_mask) for item in cold.refinements
    ]
    before = segmentation.preprocessed.copy()
    reused.preprocessed[:] = 0
    assert np.array_equal(segmentation.preprocessed, before)


def test_in_memory_recipe_refuses_candidate_and_byte_budget_overflow():
    source = _image()
    source[23:29, 30:37] = 220
    with pytest.raises(InMemoryRecipeError, match="candidate preview limit"):
        execute_in_memory_recipe(
            source, _settings(), source_metadata={"source_foreground_polarity": "bright"},
            max_candidates=1,
        )
    with pytest.raises(InMemoryRecipeError, match="byte budget"):
        execute_in_memory_recipe(
            source, _settings(), source_metadata={"source_foreground_polarity": "bright"},
            max_total_bytes=source.nbytes - 1,
        )


def test_cpu_refinement_uses_array_backed_production_backend_and_capabilities_are_exact():
    settings = _settings(refinement={"method": "heuristic_v2", "allow_frame_expansion": False})
    result = execute_in_memory_recipe(
        _image(), settings, source_metadata={"source_foreground_polarity": "bright"},
    )
    assert result.refinements
    assert result.refinements[0].method == "heuristic_v2"
    assert result.refinements[0].candidate_detection.roi_payload is None
    assert result.refinements[0].metadata["inference_backend"] == "pelagia_builtin"
    assert result.stage_counts["refined_detection_count"] == len(result.refinements)
    assert result.stage_durations_ms["roi_refinement"] >= 0
    assert result.array_bytes > sum(
        array.nbytes for array in (
            result.source, result.preprocessed, result.threshold_mask, result.augmented_mask,
        )
    )

    measurements = refinement_measurements(result.refinements[0])
    stored = result.refinements[0].as_detection_record(
        encoding="raw", mask_encoding="raw",
    )
    assert measurements == {
        "bbox": (stored.bbox_x, stored.bbox_y, stored.bbox_w, stored.bbox_h),
        "crop_bbox": (
            stored.crop_bbox_x, stored.crop_bbox_y,
            stored.crop_bbox_w, stored.crop_bbox_h,
        ),
        "area": stored.area,
        "perimeter": stored.perimeter,
        "major_axis_length": stored.major_axis_length,
        "minor_axis_length": stored.minor_axis_length,
        "min_gray_value": stored.min_gray_value,
        "mean_gray_value": stored.mean_gray_value,
        "centroid_x": stored.centroid_x,
        "centroid_y": stored.centroid_y,
        "major_axis_center_x": stored.major_axis_center_x,
        "major_axis_center_y": stored.major_axis_center_y,
        "major_axis_orientation_degrees": stored.major_axis_orientation_degrees,
        "major_axis_direction_degrees": stored.major_axis_direction_degrees,
    }

    capabilities = memory_recipe_capabilities(settings)
    assert all(stage["supported"] for stage in capabilities)
    v2b = _settings(refinement={"method": "heuristic_v2b", "allow_frame_expansion": False})
    assert all(stage["supported"] for stage in memory_recipe_capabilities(v2b))
    oracle = _settings(refinement={"method": "oracle", "model_ref": "sealed-model"})
    assert memory_recipe_capabilities(oracle)[-1] == {
        "stage": "roi_refinement", "supported": False,
        "reason": "Oracle refinement needs an explicitly bound sealed model backend.",
    }

    with pytest.raises(InMemoryRecipeError, match="byte budget"):
        execute_in_memory_recipe(
            _image(), settings,
            source_metadata={"source_foreground_polarity": "bright"},
            max_total_bytes=result.array_bytes - 1,
        )


@pytest.mark.parametrize(
    ("method", "overrides", "parameter_key", "expected"),
    [
        ("heuristic_edge_v1", {"heuristic_max_growth_pixels": 7}, "max_growth_pixels", 7),
        ("heuristic_v2", {"v2_threshold_step": 3.0}, "threshold_step", 3.0),
        ("heuristic_v2b", {"v2_threshold_step": 3.0}, "threshold_step", 3.0),
        ("heuristic_v3", {"v3_growth_penalty": 0.35}, "growth_penalty", 0.35),
    ],
)
def test_cpu_refinement_adapters_forward_nondefault_parameters(
    method, overrides, parameter_key, expected,
):
    settings = _settings(refinement={
        "method": method, "allow_frame_expansion": False, **overrides,
    })
    result = execute_in_memory_recipe(
        _image(), settings, source_metadata={"source_foreground_polarity": "bright"},
    )
    assert result.refinements[0].metadata["refinement_parameters"][parameter_key] == expected


def test_cropped_refinement_expansion_is_rejected_instead_of_silently_disabled():
    requested = {
        "preprocessing": {
            "correction_mode": "none", "crop_enabled": True,
            "crop_x": 3, "crop_y": 4, "crop_w": 30, "crop_h": 24,
        },
        "segmentation": {
            "threshold_method": "manual", "manual_threshold": 100,
            "mask_augmentation_enabled": False, "min_area": 1,
            "min_width": 1, "min_height": 1, "padding": 2,
        },
        "roi_refinement": {"method": "heuristic_v2", "allow_frame_expansion": True},
    }
    with pytest.raises(InMemoryRecipeError, match="cannot run after preprocessing crop"):
        execute_in_memory_recipe(
            _image(), normalize_preset_settings(requested, _context()),
            source_metadata={"source_foreground_polarity": "bright"},
        )


def test_residual_discovery_keeps_array_contract_without_codec_round_trip(monkeypatch):
    class ShrinkingBackend:
        method_name = "oracle-shrinking-fixture"
        protects_candidate_identity = False

        def refine_batch(self, inputs):
            predictions = []
            for item in inputs:
                mask = item.candidate_mask.copy()
                mask[:, mask.shape[1] // 2:] = 0
                predictions.append(RoiRefinementPrediction(mask=mask))
            return predictions

    def forbid_encoding(*_args, **_kwargs):
        raise AssertionError("The in-memory recipe attempted an intermediate codec round trip.")

    monkeypatch.setattr("Pelagia.processing.detection_recording.encode_array_payload", forbid_encoding)
    monkeypatch.setattr("Pelagia.processing.detection_io.encode_array_payload", forbid_encoding)
    settings = _settings(refinement={
        "method": "oracle", "model_ref": "sealed-fixture", "allow_frame_expansion": False,
        "max_iterations": 1, "residual_discovery_enabled": True,
        "residual_max_iterations": 1, "residual_min_area": 1,
        "residual_min_width": 1, "residual_min_height": 1, "residual_padding": 0,
    })
    result = execute_in_memory_recipe(
        _image(), settings, source_metadata={"source_foreground_polarity": "bright"},
        roi_refinement_backend=ShrinkingBackend(),
    )
    assert len(result.refinements) >= 2
    assert any(item.metadata.get("synthetic_candidate") for item in result.refinements)
    assert all(item.candidate_detection.roi_payload is None for item in result.refinements)
    child = next(item for item in result.refinements if item.metadata.get("synthetic_candidate"))
    child_view = _refinement_view(child, budget=_RenderBudget(10 * 1024 * 1024))
    parent_id = child.metadata["split_from_candidate_detection_id"]
    assert child_view["relationships"]["split_parent_candidate_id"] == parent_id
    assert child_view["relationships"]["split_relationship_kind"] == "recorded_residual_discovery"
    parent = next(
        item for item in result.refinements
        if any(
            entry.get("candidate_detection_id") == child_view["candidate_id"]
            for entry in item.metadata.get("residual_discovery_children", [])
        )
    )
    parent_view = _refinement_view(parent, budget=_RenderBudget(10 * 1024 * 1024))
    assert child_view["candidate_id"] in parent_view["relationships"]["split_child_candidate_ids"]
