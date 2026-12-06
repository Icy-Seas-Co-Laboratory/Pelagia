"""Exact-output CPU optimizations for the v2 seeded refinement heuristic.

The v2b method keeps v2's scientific settings, threshold sequence, connectivity,
selection rules, and final mask validation.  It reduces repeated work by running
threshold evaluation in the permitted region, caching metrics for unchanged
nested masks, and deferring orientation calculation until selection is complete.
"""

from __future__ import annotations

from dataclasses import asdict

import cv2
import numpy as np

from .detection_refinement import RoiRefinementInput, RoiRefinementPrediction
from .frame_preprocess import as_binary_mask, as_grayscale_array
from .heuristic_refinement_v2 import (
    HeuristicV2RefinementParameters,
    _axial_mean_angle,
    _empty_audit,
    _estimate_noise_floor,
    _mask_uint8,
    _threshold_sequence,
)
from .mask_augmentation import finalize_heuristic_mask


HEURISTIC_V2B_METHOD_NAME = "heuristic_v2b"


class HeuristicV2bRefinementBackend:
    """CPU-only whole-crop backend with exact v2 selection semantics."""

    method_name = HEURISTIC_V2B_METHOD_NAME
    protects_candidate_identity = True

    def __init__(self, parameters: HeuristicV2RefinementParameters | None = None) -> None:
        self.parameters = parameters or HeuristicV2RefinementParameters()

    def refine_batch(self, inputs: list[RoiRefinementInput]) -> list[RoiRefinementPrediction]:
        return [self.refine(item) for item in inputs]

    def refine(self, item: RoiRefinementInput) -> RoiRefinementPrediction:
        mask, audit = heuristic_v2b_refine(
            item.image,
            item.candidate_mask,
            competing_seed_mask=item.competing_seed_mask,
            candidate_generation_threshold=item.candidate_generation_threshold,
            parameters=self.parameters,
        )
        return RoiRefinementPrediction(
            mask=mask,
            metadata={
                "inference_backend": "pelagia_builtin",
                "refinement_algorithm": HEURISTIC_V2B_METHOD_NAME,
                "refinement_algorithm_version": 1,
                "refinement_parameters": asdict(self.parameters),
                "heuristic_v2b_audit": audit,
                "dominant_edge_angle_degrees": audit["dominant_edge_angle_degrees"],
                "edge_strength": audit["selected_boundary_median_drop"],
            },
        )


def heuristic_v2b_refine(
    image: np.ndarray,
    candidate_mask: np.ndarray,
    *,
    competing_seed_mask: np.ndarray | None = None,
    candidate_generation_threshold: float | None = None,
    parameters: HeuristicV2RefinementParameters | None = None,
) -> tuple[np.ndarray, dict[str, float | int | str | None]]:
    """Return the v2 mask and audit with an optimized threshold-evaluation core."""
    resolved = parameters or HeuristicV2RefinementParameters()
    source_gray = as_grayscale_array(image)
    discrete_intensity = np.issubdtype(source_gray.dtype, np.integer)
    use_uint8_drop_histogram = source_gray.dtype == np.dtype(np.uint8)
    gray = source_gray.astype(np.float32, copy=False)
    seed = as_binary_mask(candidate_mask) > 0
    if gray.shape[:2] != seed.shape:
        raise ValueError("image and candidate_mask must have matching spatial shapes.")

    if competing_seed_mask is None:
        competing = np.zeros(seed.shape, dtype=bool)
    else:
        competing = as_binary_mask(competing_seed_mask) > 0
        if competing.shape != seed.shape:
            raise ValueError(
                "competing_seed_mask and candidate_mask must have matching spatial shapes."
            )
    overlap_pixels = int(np.count_nonzero(seed & competing))
    if overlap_pixels:
        raise ValueError(
            "candidate_mask and competing_seed_mask overlap; immutable seed retention "
            "and candidate identity protection cannot both be satisfied."
        )

    seed_pixels = int(np.count_nonzero(seed))
    empty_audit = _empty_audit(seed_pixels=seed_pixels, overlap_pixels=overlap_pixels)
    if seed_pixels == 0:
        finalized, hole_audit = finalize_heuristic_mask(
            np.zeros(seed.shape, dtype=np.uint8),
            seed_mask=seed,
            protected_mask=competing,
        )
        empty_audit.update(hole_audit)
        empty_audit["competing_seed_pixels"] = int(np.count_nonzero(competing))
        return finalized, empty_audit

    finite = np.isfinite(gray)
    if candidate_generation_threshold is None:
        finite_seed_values = gray[seed & finite]
        if finite_seed_values.size:
            starting_threshold = float(
                np.percentile(finite_seed_values, resolved.inferred_seed_percentile)
            )
        else:
            starting_threshold = 0.0
        threshold_source = "seed_percentile"
    else:
        starting_threshold = float(candidate_generation_threshold)
        if not np.isfinite(starting_threshold):
            raise ValueError("candidate_generation_threshold must be finite when provided.")
        threshold_source = "candidate_generation"

    if int(resolved.max_growth_pixels) == 0:
        audit = dict(empty_audit)
        audit.update(
            {
                "starting_threshold": starting_threshold,
                "threshold_source": threshold_source,
                "selected_threshold": starting_threshold,
            }
        )
        finalized, hole_audit = finalize_heuristic_mask(
            _mask_uint8(seed), seed_mask=seed, protected_mask=competing
        )
        refined_pixels = int(np.count_nonzero(finalized))
        audit.update(hole_audit)
        audit.update(
            {
                "refined_foreground_pixels": refined_pixels,
                "expanded_foreground_pixels": refined_pixels - seed_pixels,
                "competing_seed_pixels": int(np.count_nonzero(competing)),
            }
        )
        return finalized, audit

    seed_distance = cv2.distanceTransform((~seed).astype(np.uint8), cv2.DIST_C, 3)
    permitted = seed_distance <= float(int(resolved.max_growth_pixels))
    permitted &= finite
    permitted &= ~competing
    permitted |= seed

    competition_limited_pixels = 0
    if np.any(competing):
        competing_distance = cv2.distanceTransform(
            (~competing).astype(np.uint8), cv2.DIST_C, 3
        )
        own_territory = seed_distance < competing_distance
        own_territory |= seed
        before = int(np.count_nonzero(permitted))
        permitted &= own_territory
        permitted |= seed
        competition_limited_pixels = before - int(np.count_nonzero(permitted))

    background_level, noise_sigma, minimum_threshold = _estimate_noise_floor(
        gray,
        permitted=permitted,
        seed=seed,
        competing=competing,
        starting_threshold=starting_threshold,
        parameters=resolved,
    )
    thresholds = _threshold_sequence(
        starting_threshold,
        minimum_threshold,
        step=resolved.threshold_step,
        maximum_steps=int(resolved.max_threshold_steps),
        observed_values=gray[permitted & finite] if discrete_intensity else None,
    )
    contrast_scale = max(
        float(noise_sigma),
        float(resolved.minimum_background_margin),
        float(resolved.minimum_boundary_drop),
        np.finfo(np.float32).eps,
    )
    minimum_drop = max(resolved.minimum_boundary_drop, 0.5 * noise_sigma)
    diffuse_cutoff = background_level + max(
        resolved.minimum_background_margin, 2.0 * noise_sigma
    )

    region = _permitted_region(permitted, halo=1)
    gray_local = gray[region]
    seed_local = seed[region]
    permitted_local = permitted[region]
    non_seed_local = ~seed_local
    below_start_local = gray_local < starting_threshold
    diffuse_local = gray_local <= diffuse_cutoff

    baseline_metrics = _boundary_metrics(
        gray_local,
        seed_local,
        minimum_drop=minimum_drop,
        contrast_scale=contrast_scale,
        uint8_drop_histogram=use_uint8_drop_histogram,
        include_angle=False,
    )
    baseline_score = resolved.boundary_weight * baseline_metrics["score"]
    selected = seed_local.copy()
    selected_area = seed_pixels
    selected_threshold = starting_threshold
    selected_score = float(baseline_score)
    best_supported_score = float(baseline_score)
    selected_step_growth = 0.0
    selected_stability = 1.0
    selected_recovered = 0
    selected_diffuse_fraction = 0.0

    previous_area = seed_pixels
    thresholds_evaluated = 0
    valid_expansions = 0
    cached_area: int | None = None
    cached_metrics: dict[str, float | None] | None = None
    cached_recovery: tuple[int, float, float, float] | None = None

    for threshold in thresholds:
        expanded = _seed_connected_mask(
            seed_local,
            permitted=permitted_local,
            eligible=gray_local >= threshold,
        )
        area = int(np.count_nonzero(expanded))
        thresholds_evaluated += 1
        if area <= seed_pixels:
            previous_area = area
            cached_area = None
            cached_metrics = None
            cached_recovery = None
            continue

        if cached_area == area and cached_metrics is not None:
            metrics = cached_metrics
        else:
            metrics = _boundary_metrics(
                gray_local,
                expanded,
                minimum_drop=minimum_drop,
                contrast_scale=contrast_scale,
                uint8_drop_histogram=use_uint8_drop_histogram,
                include_angle=False,
            )
            cached_area = area
            cached_metrics = metrics
            cached_recovery = None

        step_growth = max(0.0, float(area - previous_area) / float(max(previous_area, 1)))
        boundary_is_valid = (
            metrics["coverage"] >= resolved.minimum_boundary_coverage
            and metrics["median_drop"] >= minimum_drop
        )
        if not boundary_is_valid:
            previous_area = area
            continue
        valid_expansions += 1

        stability = 1.0 / (
            1.0 + step_growth / max(resolved.stable_area_growth_ratio, np.finfo(float).eps)
        )
        instability = max(
            0.0,
            step_growth - resolved.stable_area_growth_ratio,
        ) / max(resolved.stable_area_growth_ratio, np.finfo(float).eps)
        instability = min(1.0, instability)

        if cached_recovery is None:
            recovered = area - seed_pixels
            recovered_below_start = int(
                np.count_nonzero(expanded & non_seed_local & below_start_local)
            )
            recovery_extent = min(1.0, float(recovered) / float(max(seed_pixels, 1)))
            lower_intensity_fraction = float(recovered_below_start) / float(max(recovered, 1))
            recovery = recovery_extent * (0.5 + 0.5 * lower_intensity_fraction)
            diffuse_fraction = float(
                np.count_nonzero(expanded & non_seed_local & diffuse_local)
            ) / float(max(recovered, 1))
            diffuse_penalty = diffuse_fraction * recovery_extent
            cached_recovery = (
                recovered_below_start,
                recovery,
                diffuse_fraction,
                diffuse_penalty,
            )
        else:
            (
                recovered_below_start,
                recovery,
                diffuse_fraction,
                diffuse_penalty,
            ) = cached_recovery

        weak_boundary_fraction = 1.0 - min(1.0, float(metrics["score"]))
        score = (
            resolved.boundary_weight * metrics["score"]
            + resolved.stability_weight * stability
            + resolved.recovery_weight * recovery
            - resolved.instability_penalty_weight * instability * weak_boundary_fraction
            - resolved.diffuse_penalty_weight * diffuse_penalty
        )
        improves_baseline = score >= baseline_score + resolved.minimum_score_improvement
        is_new_best = score > best_supported_score
        comparable_to_best = score >= best_supported_score - resolved.comparable_score_tolerance
        if improves_baseline and (is_new_best or (comparable_to_best and area > selected_area)):
            selected = expanded
            selected_area = area
            selected_threshold = float(threshold)
            selected_score = float(score)
            selected_step_growth = step_growth
            selected_stability = stability
            selected_recovered = recovered_below_start
            selected_diffuse_fraction = diffuse_fraction
        if improves_baseline:
            best_supported_score = max(best_supported_score, float(score))
        previous_area = area

    selected |= seed_local
    selected &= ~competing[region]
    selected |= seed_local
    selected_metrics = _boundary_metrics(
        gray_local,
        selected,
        minimum_drop=minimum_drop,
        contrast_scale=contrast_scale,
        uint8_drop_histogram=False,
        include_angle=True,
    )
    selected_full = np.zeros(seed.shape, dtype=bool)
    selected_full[region] = selected
    selected_full |= seed
    selected_full &= ~competing
    selected_full |= seed
    finalized, hole_audit = finalize_heuristic_mask(
        _mask_uint8(selected_full), seed_mask=seed, protected_mask=competing
    )
    refined_pixels = int(np.count_nonzero(finalized))
    return finalized, {
        "seed_foreground_pixels": seed_pixels,
        "refined_foreground_pixels": refined_pixels,
        "expanded_foreground_pixels": refined_pixels - seed_pixels,
        "recovered_below_start_pixels": selected_recovered,
        "starting_threshold": starting_threshold,
        "threshold_source": threshold_source,
        "minimum_threshold": float(minimum_threshold),
        "selected_threshold": float(selected_threshold),
        "thresholds_evaluated": thresholds_evaluated,
        "valid_expansions": valid_expansions,
        "baseline_score": float(baseline_score),
        "selected_score": float(selected_score),
        "selected_boundary_median_drop": float(selected_metrics["median_drop"]),
        "selected_boundary_lower_quartile_drop": float(selected_metrics["lower_quartile_drop"]),
        "selected_boundary_coverage": float(selected_metrics["coverage"]),
        "selected_step_growth_ratio": float(selected_step_growth),
        "selected_stability": float(selected_stability),
        "selected_diffuse_fraction": float(selected_diffuse_fraction),
        "background_level": float(background_level),
        "background_noise_sigma": float(noise_sigma),
        "competing_seed_pixels": int(np.count_nonzero(competing)),
        "competing_seed_overlap_pixels": overlap_pixels,
        "competition_limited_pixels": competition_limited_pixels,
        "dominant_edge_angle_degrees": selected_metrics["dominant_angle"],
        **hole_audit,
    }


def _permitted_region(permitted: np.ndarray, *, halo: int) -> tuple[slice, slice]:
    rows, columns = np.nonzero(permitted)
    if not rows.size or not columns.size:
        return slice(0, permitted.shape[0]), slice(0, permitted.shape[1])
    y0 = max(0, int(rows.min()) - int(halo))
    y1 = min(permitted.shape[0], int(rows.max()) + int(halo) + 1)
    x0 = max(0, int(columns.min()) - int(halo))
    x1 = min(permitted.shape[1], int(columns.max()) + int(halo) + 1)
    return slice(y0, y1), slice(x0, x1)


def _seed_connected_mask(
    seed: np.ndarray,
    *,
    permitted: np.ndarray,
    eligible: np.ndarray,
) -> np.ndarray:
    traversable = permitted & eligible
    traversable |= seed
    component_count, labels = cv2.connectedComponents(
        traversable.astype(np.uint8), connectivity=8
    )
    if component_count <= 1:
        return seed.copy()
    seed_labels = np.unique(labels[seed])
    seed_labels = seed_labels[seed_labels > 0]
    if seed_labels.size == 0:
        return seed.copy()
    selected_labels = np.zeros(component_count, dtype=bool)
    selected_labels[seed_labels] = True
    expanded = selected_labels[labels]
    expanded |= seed
    return expanded


def _boundary_metrics(
    gray: np.ndarray,
    mask: np.ndarray,
    *,
    minimum_drop: float,
    contrast_scale: float,
    uint8_drop_histogram: bool,
    include_angle: bool,
) -> dict[str, float | None]:
    if (
        uint8_drop_histogram
        and not include_angle
        and np.isfinite(minimum_drop)
        and np.isfinite(contrast_scale)
    ):
        return _boundary_metrics_uint8_histogram(
            gray,
            mask,
            minimum_drop=minimum_drop,
            contrast_scale=contrast_scale,
        )
    return _boundary_metrics_general(
        gray,
        mask,
        minimum_drop=minimum_drop,
        contrast_scale=contrast_scale,
        include_angle=include_angle,
    )


def _boundary_metrics_uint8_histogram(
    gray: np.ndarray,
    mask: np.ndarray,
    *,
    minimum_drop: float,
    contrast_scale: float,
) -> dict[str, float | None]:
    histogram = np.zeros(511, dtype=np.int64)
    height, width = mask.shape
    for dy, dx in _NEIGHBOR_OFFSETS:
        inside_y, inside_x, outside_y, outside_x = _neighbor_slices(
            height, width, dy, dx
        )
        pairs = mask[inside_y, inside_x] & ~mask[outside_y, outside_x]
        if not np.any(pairs):
            continue
        pair_drops = (
            gray[inside_y, inside_x][pairs] - gray[outside_y, outside_x][pairs]
        ).astype(np.int16, copy=False)
        histogram += np.bincount(pair_drops + 255, minlength=511)
    cumulative = np.cumsum(histogram)
    total = int(cumulative[-1])
    if total == 0:
        return _empty_boundary_metrics()
    median_drop = _histogram_quantile(cumulative, total, 0.5) - 255.0
    lower_quartile = _histogram_quantile(cumulative, total, 0.25) - 255.0
    first_positive = max(0, min(511, int(np.ceil(float(minimum_drop))) + 255))
    positive_count = (
        total if first_positive == 0
        else total - int(cumulative[first_positive - 1])
    )
    coverage = float(positive_count) / float(total)
    robust_drop = 0.75 * max(0.0, median_drop) + 0.25 * max(0.0, lower_quartile)
    score = coverage * robust_drop / (robust_drop + contrast_scale)
    return {
        "median_drop": median_drop,
        "lower_quartile_drop": lower_quartile,
        "coverage": coverage,
        "score": score,
        "dominant_angle": None,
    }


def _histogram_quantile(
    cumulative: np.ndarray, total: int, quantile: float,
) -> float:
    position = (total - 1) * float(quantile)
    lower_rank = int(np.floor(position))
    upper_rank = int(np.ceil(position))
    lower = int(np.searchsorted(cumulative, lower_rank + 1, side="left"))
    upper = int(np.searchsorted(cumulative, upper_rank + 1, side="left"))
    fraction = position - lower_rank
    return float(lower + (upper - lower) * fraction)


def _boundary_metrics_general(
    gray: np.ndarray,
    mask: np.ndarray,
    *,
    minimum_drop: float,
    contrast_scale: float,
    include_angle: bool,
) -> dict[str, float | None]:
    drops: list[np.ndarray] = []
    angles: list[np.ndarray] = []
    height, width = mask.shape
    for dy, dx in _NEIGHBOR_OFFSETS:
        inside_y, inside_x, outside_y, outside_x = _neighbor_slices(
            height, width, dy, dx
        )
        pairs = mask[inside_y, inside_x] & ~mask[outside_y, outside_x]
        if not np.any(pairs):
            continue
        pair_drops = gray[inside_y, inside_x][pairs] - gray[outside_y, outside_x][pairs]
        pair_drops = pair_drops[np.isfinite(pair_drops)]
        if pair_drops.size == 0:
            continue
        drops.append(pair_drops.astype(np.float32, copy=False))
        if include_angle:
            edge_angle = float((np.degrees(np.arctan2(dy, dx)) + 90.0) % 180.0)
            angles.append(np.full(pair_drops.shape, edge_angle, dtype=np.float32))
    if not drops:
        return _empty_boundary_metrics()
    all_drops = np.concatenate(drops)
    median_drop = float(np.median(all_drops))
    lower_quartile = float(np.percentile(all_drops, 25.0))
    positive = all_drops >= float(minimum_drop)
    coverage = float(np.mean(positive))
    robust_drop = 0.75 * max(0.0, median_drop) + 0.25 * max(0.0, lower_quartile)
    score = coverage * robust_drop / (robust_drop + contrast_scale)
    dominant_angle = None
    if include_angle:
        all_angles = np.concatenate(angles)
        dominant_angle = _axial_mean_angle(all_angles[positive], all_drops[positive])
    return {
        "median_drop": median_drop,
        "lower_quartile_drop": lower_quartile,
        "coverage": coverage,
        "score": score,
        "dominant_angle": dominant_angle,
    }


def _neighbor_slices(
    height: int, width: int, dy: int, dx: int,
) -> tuple[slice, slice, slice, slice]:
    return (
        slice(max(0, -dy), min(height, height - dy)),
        slice(max(0, -dx), min(width, width - dx)),
        slice(max(0, dy), min(height, height + dy)),
        slice(max(0, dx), min(width, width + dx)),
    )


def _empty_boundary_metrics() -> dict[str, float | None]:
    return {
        "median_drop": 0.0,
        "lower_quartile_drop": 0.0,
        "coverage": 0.0,
        "score": 0.0,
        "dominant_angle": None,
    }


_NEIGHBOR_OFFSETS = (
    (-1, -1),
    (-1, 0),
    (-1, 1),
    (0, -1),
    (0, 1),
    (1, -1),
    (1, 0),
    (1, 1),
)
