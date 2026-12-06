from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

import numpy as np
import pytest

import Pelagia.processing.heuristic_refinement_v2b as v2b_module
from Pelagia.processing.detection_refinement import RoiRefinementInput
from Pelagia.processing.heuristic_refinement_v2 import (
    HeuristicV2RefinementParameters,
    heuristic_v2_refine,
)
from Pelagia.processing.heuristic_refinement_v2b import (
    HEURISTIC_V2B_METHOD_NAME,
    HeuristicV2bRefinementBackend,
    heuristic_v2b_refine,
)


# These values report the evidence used by the decision but are not themselves
# discrete mask decisions. Optimized reductions may differ in their final
# floating-point bit without changing the selected threshold or mask.
_APPROXIMATE_AUDIT_FIELDS = {
    "baseline_score",
    "selected_score",
    "selected_boundary_median_drop",
    "selected_boundary_lower_quartile_drop",
    "selected_boundary_coverage",
    "selected_step_growth_ratio",
    "selected_stability",
    "selected_diffuse_fraction",
    "background_level",
    "background_noise_sigma",
}


def _parameters(**overrides: object) -> HeuristicV2RefinementParameters:
    values: dict[str, object] = {
        "max_growth_pixels": 12,
        "threshold_step": 2.0,
        "minimum_foreground_intensity": 5.0,
        "minimum_background_margin": 1.0,
        "minimum_boundary_coverage": 0.35,
        "minimum_score_improvement": 0.0,
    }
    values.update(overrides)
    return HeuristicV2RefinementParameters(**values)


def _assert_audits_equivalent(
    expected: dict[str, object], actual: dict[str, object]
) -> None:
    assert actual.keys() == expected.keys()
    for key, expected_value in expected.items():
        actual_value = actual[key]
        if key == "dominant_edge_angle_degrees":
            if expected_value is None:
                assert actual_value is None
            else:
                assert actual_value is not None
                # Edge orientation is axial: 0 and 180 degrees are equivalent.
                delta = abs(float(actual_value) - float(expected_value)) % 180.0
                assert min(delta, 180.0 - delta) <= 1e-6
        elif key in _APPROXIMATE_AUDIT_FIELDS:
            assert actual_value == pytest.approx(expected_value, rel=1e-6, abs=1e-6)
        else:
            # Counts, threshold choices, provenance strings, and hole ownership
            # are part of the exact compatibility contract.
            assert actual_value == expected_value, key


def _assert_parity(
    image: np.ndarray,
    seed: np.ndarray,
    *,
    competitor: np.ndarray | None = None,
    candidate_generation_threshold: float | None = None,
    parameters: HeuristicV2RefinementParameters | None = None,
) -> tuple[np.ndarray, dict[str, object]]:
    snapshots = [array.copy() for array in (image, seed)]
    if competitor is not None:
        snapshots.append(competitor.copy())

    expected_mask, expected_audit = heuristic_v2_refine(
        image,
        seed,
        competing_seed_mask=competitor,
        candidate_generation_threshold=candidate_generation_threshold,
        parameters=parameters,
    )
    actual_mask, actual_audit = heuristic_v2b_refine(
        image,
        seed,
        competing_seed_mask=competitor,
        candidate_generation_threshold=candidate_generation_threshold,
        parameters=parameters,
    )

    np.testing.assert_array_equal(actual_mask, expected_mask, strict=True)
    _assert_audits_equivalent(expected_audit, actual_audit)

    arrays = [image, seed]
    if competitor is not None:
        arrays.append(competitor)
    for array, snapshot in zip(arrays, snapshots, strict=True):
        assert array.dtype == snapshot.dtype
        assert array.shape == snapshot.shape
        assert array.tobytes() == snapshot.tobytes()
    return actual_mask, actual_audit


def test_v2b_uint16_general_integer_path_matches_v2_for_disconnected_seeds():
    image = np.full((29, 35), 4, dtype=np.uint16)
    image[3:14, 3:14] = 46
    image[6:11, 6:11] = 92
    image[15:27, 21:33] = 51
    image[19:24, 25:30] = 101
    seed = np.zeros(image.shape, dtype=np.uint8)
    seed[7:10, 7:10] = 255
    seed[20:23, 26:29] = 255

    refined, audit = _assert_parity(
        image,
        seed,
        candidate_generation_threshold=85,
        parameters=_parameters(max_growth_pixels=10),
    )

    assert np.all(refined[3:14, 3:14] == 255)
    assert np.all(refined[15:27, 21:33] == 255)
    assert audit["seed_foreground_pixels"] == 18
    assert audit["selected_threshold"] in {46.0, 51.0}


def test_v2b_uint8_histogram_fast_path_matches_v2(
    monkeypatch: pytest.MonkeyPatch,
):
    image = np.full((27, 31), 6, dtype=np.uint8)
    image[3:24, 4:27] = 37
    image[6:21, 7:24] = 58
    image[10:17, 11:20] = 103
    # Give the candidate boundaries a nonuniform drop distribution so the
    # histogram path must reproduce percentile interpolation, not just counts.
    image[6:21:2, 7] = 55
    image[6, 7:24:3] = 61
    seed = np.zeros_like(image)
    seed[12:15, 13:18] = 255

    original = v2b_module._boundary_metrics_uint8_histogram
    histogram_calls = 0

    def counted_histogram(*args: object, **kwargs: object):
        nonlocal histogram_calls
        histogram_calls += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(
        v2b_module,
        "_boundary_metrics_uint8_histogram",
        counted_histogram,
    )

    refined, audit = _assert_parity(
        image,
        seed,
        candidate_generation_threshold=90,
        parameters=_parameters(minimum_boundary_drop=2.25),
    )

    assert histogram_calls > 0
    assert np.all(refined[seed > 0] == 255)
    assert audit["thresholds_evaluated"] >= 3


def test_v2b_uint8_boundary_histogram_matches_general_fractional_quantiles():
    rng = np.random.default_rng(713)
    for _ in range(12):
        gray = rng.integers(0, 256, size=(11, 13), dtype=np.uint8).astype(np.float32)
        mask = rng.random(gray.shape) < 0.37
        mask[5, 6] = True

        histogram = v2b_module._boundary_metrics_uint8_histogram(
            gray,
            mask,
            minimum_drop=3.25,
            contrast_scale=7.75,
        )
        general = v2b_module._boundary_metrics_general(
            gray,
            mask,
            minimum_drop=3.25,
            contrast_scale=7.75,
            include_angle=False,
        )

        assert histogram.keys() == general.keys()
        for key in ("median_drop", "lower_quartile_drop", "coverage", "score"):
            assert histogram[key] == pytest.approx(general[key], rel=1e-15, abs=1e-15)
        assert histogram["dominant_angle"] is general["dominant_angle"] is None


def test_v2b_float_fallback_matches_v2_with_negative_and_nonfinite_seed_values():
    image = np.full((19, 19), -12.5, dtype=np.float32)
    image[3:16, 3:16] = 22.25
    image[6:13, 6:13] = 55.75
    seed = np.zeros(image.shape, dtype=np.uint8)
    seed[8:11, 8:11] = 255
    image[8, 8] = np.nan
    image[8, 9] = np.inf
    image[8, 10] = -np.inf

    refined, audit = _assert_parity(
        image,
        seed,
        parameters=_parameters(
            minimum_foreground_intensity=-10.0,
            threshold_step=1.75,
        ),
    )

    assert np.all(refined[seed > 0] == 255)
    assert np.isfinite(audit["starting_threshold"])


@pytest.mark.parametrize("minimum_boundary_drop", [np.nan, np.inf])
def test_v2b_nonfinite_minimum_boundary_drop_uses_general_path_with_v2_parity(
    minimum_boundary_drop: float,
):
    image = np.full((17, 19), 4, dtype=np.uint8)
    image[3:14, 4:15] = 49
    image[6:11, 7:12] = 96
    seed = np.zeros_like(image)
    seed[7:10, 8:11] = 255

    refined, audit = _assert_parity(
        image,
        seed,
        candidate_generation_threshold=80,
        parameters=_parameters(minimum_boundary_drop=minimum_boundary_drop),
    )

    np.testing.assert_array_equal(refined, seed)
    assert audit["valid_expansions"] == 0


def test_v2b_uses_eight_connectivity_for_diagonal_growth():
    image = np.zeros((13, 13), dtype=np.uint8)
    diagonal = np.arange(2, 11)
    image[diagonal, diagonal] = 70
    seed = np.zeros_like(image)
    seed[2, 2] = 255
    parameters = _parameters(
        max_growth_pixels=12,
        minimum_foreground_intensity=1,
        minimum_boundary_coverage=0,
        minimum_boundary_drop=0,
        boundary_weight=0,
        stability_weight=0,
        recovery_weight=1,
        instability_penalty_weight=0,
        diffuse_penalty_weight=0,
        comparable_score_tolerance=1,
    )

    refined, _ = _assert_parity(
        image,
        seed,
        candidate_generation_threshold=80,
        parameters=parameters,
    )

    assert np.all(refined[diagonal, diagonal] == 255)
    assert np.count_nonzero(refined) == diagonal.size


def test_v2b_matches_v2_for_seed_and_one_pixel_halo_at_image_edge():
    image = np.full((13, 15), 3, dtype=np.uint8)
    image[:7, :8] = 48
    image[:4, :5] = 96
    seed = np.zeros_like(image)
    seed[:3, :4] = 255

    refined, _ = _assert_parity(
        image,
        seed,
        candidate_generation_threshold=80,
        parameters=_parameters(max_growth_pixels=9),
    )

    assert np.all(refined[seed > 0] == 255)
    assert refined.shape == image.shape


def test_v2b_matches_v2_competition_distance_and_never_takes_ties():
    image = np.full((17, 29), 2, dtype=np.uint8)
    image[4:13, 3:26] = 65
    image[6:11, 4:9] = 105
    image[6:11, 20:25] = 105
    seed = np.zeros_like(image)
    seed[7:10, 5:8] = 255
    competitor = np.zeros_like(image)
    competitor[7:10, 21:24] = 255

    refined, audit = _assert_parity(
        image,
        seed,
        competitor=competitor,
        candidate_generation_threshold=90,
        parameters=_parameters(max_growth_pixels=20),
    )

    assert np.all(refined[seed > 0] == 255)
    assert not np.any(refined[competitor > 0])
    assert audit["competition_limited_pixels"] > 0
    # The middle column is equidistant and therefore is not owned by this seed.
    assert not np.any(refined[:, 14])


def test_v2b_preserves_entire_hole_component_containing_a_competing_seed():
    image = np.full((15, 15), 90, dtype=np.uint8)
    ring = np.zeros_like(image)
    ring[2:13, 2] = ring[2:13, 12] = 255
    ring[2, 2:13] = ring[12, 2:13] = 255
    competitor = np.zeros_like(image)
    competitor[7, 7] = 255

    refined, audit = _assert_parity(
        image,
        ring,
        competitor=competitor,
        parameters=_parameters(max_growth_pixels=0),
    )

    assert not np.any(refined[3:12, 3:12])
    assert audit["protected_holes"] == 1
    assert audit["protected_hole_pixels"] == 9 * 9


@pytest.mark.parametrize("with_competitor", [False, True])
def test_v2b_empty_seed_matches_v2(with_competitor: bool):
    image = np.arange(99, dtype=np.uint8).reshape(9, 11)
    seed = np.zeros_like(image)
    competitor = np.zeros_like(image)
    if with_competitor:
        competitor[3:5, 4:7] = 255

    refined, audit = _assert_parity(
        image,
        seed,
        competitor=competitor if with_competitor else None,
        parameters=_parameters(),
    )

    assert not np.any(refined)
    assert audit["thresholds_evaluated"] == 0


def test_v2b_zero_growth_matches_v2_and_keeps_seed_immutable():
    image = np.full((11, 11), 70, dtype=np.uint8)
    seed = np.zeros_like(image)
    seed[3:8, 3:8] = 255

    refined, audit = _assert_parity(
        image,
        seed,
        candidate_generation_threshold=50,
        parameters=_parameters(max_growth_pixels=0),
    )

    np.testing.assert_array_equal(refined, seed)
    assert audit["expanded_foreground_pixels"] == 0
    assert audit["selected_threshold"] == 50.0


@pytest.mark.parametrize(
    "make_arguments",
    [
        pytest.param(
            lambda: (
                np.zeros((8, 9), dtype=np.uint8),
                np.zeros((7, 9), dtype=np.uint8),
                None,
                None,
            ),
            id="image-seed-shape",
        ),
        pytest.param(
            lambda: (
                np.zeros((8, 9), dtype=np.uint8),
                np.zeros((8, 9), dtype=np.uint8),
                np.zeros((8, 8), dtype=np.uint8),
                None,
            ),
            id="competitor-shape",
        ),
        pytest.param(
            lambda: _overlapping_arguments(),
            id="overlapping-seeds",
        ),
        pytest.param(
            lambda: (
                np.zeros((8, 9), dtype=np.uint8),
                np.ones((8, 9), dtype=np.uint8),
                None,
                np.nan,
            ),
            id="nonfinite-threshold",
        ),
    ],
)
def test_v2b_rejects_the_same_invalid_inputs_as_v2(
    make_arguments: Callable[
        [], tuple[np.ndarray, np.ndarray, np.ndarray | None, float | None]
    ],
):
    image, seed, competitor, threshold = make_arguments()
    kwargs = {
        "competing_seed_mask": competitor,
        "candidate_generation_threshold": threshold,
        "parameters": _parameters(),
    }

    with pytest.raises(ValueError):
        heuristic_v2_refine(image, seed, **kwargs)
    with pytest.raises(ValueError):
        heuristic_v2b_refine(image, seed, **kwargs)


def _overlapping_arguments() -> tuple[np.ndarray, np.ndarray, np.ndarray, None]:
    image = np.zeros((8, 9), dtype=np.uint8)
    seed = np.zeros_like(image)
    competitor = np.zeros_like(image)
    seed[3, 4] = competitor[3, 4] = 255
    return image, seed, competitor, None


def test_v2b_plateaus_update_previous_area_before_later_growth():
    image = np.full((31, 31), 5, dtype=np.uint8)
    image[5:26, 5:26] = 50
    image[8:23, 8:23] = 70
    image[12:19, 12:19] = 100
    # These disconnected values add evaluated thresholds at which the
    # seed-connected area is unchanged.
    image[3, 14] = 65
    image[3, 16] = 60
    seed = np.zeros_like(image)
    seed[13:18, 13:18] = 255

    _, audit = _assert_parity(
        image,
        seed,
        candidate_generation_threshold=90,
        parameters=_parameters(
            max_growth_pixels=20,
            comparable_score_tolerance=0.2,
        ),
    )

    assert audit["selected_threshold"] == 50.0
    assert audit["thresholds_evaluated"] >= 5
    assert audit["selected_step_growth_ratio"] == pytest.approx(
        (21 * 21 - 15 * 15) / (15 * 15)
    )


@pytest.mark.parametrize("fixture_seed", [3, 19, 101])
@pytest.mark.parametrize(
    "parameters",
    [
        _parameters(),
        _parameters(threshold_step=1.25, max_threshold_steps=11),
        _parameters(
            max_growth_pixels=6,
            minimum_boundary_coverage=0.2,
            stable_area_growth_ratio=0.2,
            comparable_score_tolerance=0.08,
        ),
    ],
)
@pytest.mark.parametrize("dtype", [np.uint8, np.float32])
def test_v2b_random_small_fixture_parity(
    fixture_seed: int,
    parameters: HeuristicV2RefinementParameters,
    dtype: type[np.generic],
):
    rng = np.random.default_rng(fixture_seed)
    integer_image = rng.integers(0, 15, size=(18, 21), dtype=np.uint8)
    integer_image[3:15, 4:17] = rng.integers(38, 52, size=(12, 13), dtype=np.uint8)
    integer_image[7:12, 8:13] = rng.integers(88, 106, size=(5, 5), dtype=np.uint8)
    seed = np.zeros(integer_image.shape, dtype=np.uint8)
    seed[8:11, 9:12] = 255

    if dtype is np.float32:
        image = integer_image.astype(np.float32) - np.float32(20.5)
        threshold = 64.5
        parameters = replace(parameters, minimum_foreground_intensity=-15.5)
    else:
        image = integer_image
        threshold = 85.0

    _assert_parity(
        image,
        seed,
        candidate_generation_threshold=threshold,
        parameters=parameters,
    )


def test_v2b_backend_uses_distinct_method_name_and_preserves_batch_order():
    image = np.full((13, 13), 3, dtype=np.uint8)
    image[3:10, 3:10] = 55
    seed_a = np.zeros_like(image)
    seed_a[5:8, 5:8] = 255
    seed_b = np.zeros_like(image)
    seed_b[2:4, 2:4] = 255
    parameters = _parameters()
    backend = HeuristicV2bRefinementBackend(parameters)
    inputs = [
        RoiRefinementInput("a", image, seed_a, candidate_generation_threshold=45),
        RoiRefinementInput("b", image, seed_b, candidate_generation_threshold=45),
    ]

    predictions = backend.refine_batch(inputs)

    assert HEURISTIC_V2B_METHOD_NAME == "heuristic_v2b"
    assert backend.method_name == HEURISTIC_V2B_METHOD_NAME
    assert backend.protects_candidate_identity is True
    assert len(predictions) == len(inputs)
    for item, prediction in zip(inputs, predictions, strict=True):
        expected, _ = heuristic_v2_refine(
            item.image,
            item.candidate_mask,
            candidate_generation_threshold=item.candidate_generation_threshold,
            parameters=parameters,
        )
        np.testing.assert_array_equal(prediction.mask, expected, strict=True)
        assert prediction.metadata["refinement_algorithm"] == HEURISTIC_V2B_METHOD_NAME

