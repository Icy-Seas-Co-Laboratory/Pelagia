"""Bounded, reproducible scalar scatter analysis for Review observations."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Any, Literal


class ObservationScatterError(ValueError):
    """Raised when a Review scalar analysis cannot be evaluated."""


AxisKey = Literal[
    "area_px2", "perimeter_px", "major_axis_px", "minor_axis_px",
    "bbox_width_px", "bbox_height_px", "crop_width_px", "crop_height_px",
    "bbox_area_px2", "contour_area_px2", "aspect_ratio",
    "centroid_x_px", "centroid_y_px", "mean_gray_value",
    "analysis_component_1", "analysis_component_2", "analysis_component_3",
]


@dataclass(frozen=True, slots=True)
class Axis:
    key: AxisKey
    label: str
    unit: str


AXES: dict[str, Axis] = {
    "area_px2": Axis("area_px2", "Area", "px²"),
    "perimeter_px": Axis("perimeter_px", "Perimeter", "px"),
    "major_axis_px": Axis("major_axis_px", "Major axis", "px"),
    "minor_axis_px": Axis("minor_axis_px", "Minor axis", "px"),
    "bbox_width_px": Axis("bbox_width_px", "Detection width", "px"),
    "bbox_height_px": Axis("bbox_height_px", "Detection height", "px"),
    "crop_width_px": Axis("crop_width_px", "Crop width", "px"),
    "crop_height_px": Axis("crop_height_px", "Crop height", "px"),
    "bbox_area_px2": Axis("bbox_area_px2", "Detection bounding-box area", "px²"),
    "contour_area_px2": Axis("contour_area_px2", "Contour area", "px²"),
    "aspect_ratio": Axis("aspect_ratio", "Detection aspect ratio", "width / height"),
    "centroid_x_px": Axis("centroid_x_px", "Centroid X", "px"),
    "centroid_y_px": Axis("centroid_y_px", "Centroid Y", "px"),
    "mean_gray_value": Axis("mean_gray_value", "Mean gray value", "intensity"),
    "analysis_component_1": Axis("analysis_component_1", "Analysis component 1", "component"),
    "analysis_component_2": Axis("analysis_component_2", "Analysis component 2", "component"),
    "analysis_component_3": Axis("analysis_component_3", "Analysis component 3", "component"),
}


def axis_catalog() -> list[dict[str, str]]:
    return [{"key": axis.key, "label": axis.label, "unit": axis.unit} for axis in AXES.values()]


def _finite(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _value(row: dict[str, Any], key: str) -> float | None:
    if key.startswith("analysis_component_"):
        component = int(key.rsplit("_", 1)[1]) - 1
        coordinates = row.get("analysis_coordinates")
        if not isinstance(coordinates, (list, tuple)) or component >= len(coordinates):
            return None
        return _finite(coordinates[component])
    if key == "aspect_ratio":
        width = _finite(row.get("bbox_w"))
        height = _finite(row.get("bbox_h"))
        return None if width is None or height is None or height <= 0 else width / height
    if key == "bbox_area_px2":
        width = _finite(row.get("bbox_w"))
        height = _finite(row.get("bbox_h"))
        return None if width is None or height is None else width * height
    column = {
        "area_px2": "area", "contour_area_px2": "area",
        "perimeter_px": "perimeter",
        "major_axis_px": "major_axis_length",
        "minor_axis_px": "minor_axis_length",
        "bbox_width_px": "bbox_w",
        "bbox_height_px": "bbox_h",
        "crop_width_px": "crop_bbox_w",
        "crop_height_px": "crop_bbox_h",
        "centroid_x_px": "centroid_x",
        "centroid_y_px": "centroid_y",
        "mean_gray_value": "mean_gray_value",
    }.get(key)
    return None if column is None else _finite(row.get(column))


def _standardize(values: list[float]) -> list[float]:
    # Scale first so squaring deviations remains finite for large measurements.
    magnitude = max(map(abs, values)) or 1.0
    scaled = [value / magnitude for value in values]
    mean = math.fsum(scaled) / len(scaled)
    variance = math.fsum((value - mean) ** 2 for value in scaled) / len(scaled)
    deviation = math.sqrt(variance) or 1.0
    return [(value - mean) / deviation for value in scaled]


def _cluster(points: list[dict[str, Any]], *, count: int, seed: int) -> tuple[list[int | None], int, int]:
    if count < 2 or len(points) < 2:
        return [None] * len(points), 0, 0
    xs = _standardize([point["x"] for point in points])
    ys = _standardize([point["y"] for point in points])
    values = list(zip(xs, ys, strict=True))
    # Identical coordinates cannot define distinct k-means centers. Sorting the
    # eligible centers before seeded sampling keeps requests reproducible even
    # when the database returns an equivalent cohort in another row order.
    distinct = sorted(set(values))
    actual_count = min(count, len(distinct))
    if actual_count < 2:
        return [None] * len(points), 0, 0
    centers = random.Random(seed).sample(distinct, actual_count)
    assignments = [0] * len(values)
    iterations = 0
    for iterations in range(1, 51):
        next_assignments = [
            min(range(actual_count), key=lambda cluster: (value[0] - centers[cluster][0]) ** 2 + (value[1] - centers[cluster][1]) ** 2)
            for value in values
        ]
        next_centers = []
        for cluster in range(actual_count):
            members = [value for value, assignment in zip(values, next_assignments, strict=True) if assignment == cluster]
            next_centers.append(centers[cluster] if not members else (
                sum(value[0] for value in members) / len(members),
                sum(value[1] for value in members) / len(members),
            ))
        if next_assignments == assignments and next_centers == centers:
            assignments = next_assignments
            break
        assignments, centers = next_assignments, next_centers
    occupied = sorted(set(assignments))
    if len(occupied) < 2:
        return [None] * len(points), 0, iterations
    labels = {old: new for new, old in enumerate(occupied)}
    return [labels[assignment] for assignment in assignments], len(occupied), iterations


def scatter(
    rows: list[dict[str, Any]], *, x: str, y: str, cluster_count: int, seed: int,
    total_observations: int, evaluated_observations: int, sample_limit: int, count_status: str = "exact",
) -> dict[str, Any]:
    """Project selected scalar rows into a transparent, bounded scatter payload."""
    if x not in AXES or y not in AXES:
        raise ObservationScatterError("Choose axes from the published scalar observation catalog.")
    valid = []
    for row in rows:
        x_value, y_value = _value(row, x), _value(row, y)
        if x_value is not None and y_value is not None:
            valid.append({
                "observation_id": row["id"], "asset_id": row["asset_id"],
                "asset_filename": row["asset_filename"], "x": x_value, "y": y_value,
                "cluster": row.get("cluster_label"),
            })
    missing = evaluated_observations - len(valid)
    assignments, actual_clusters, iterations = _cluster(valid, count=cluster_count, seed=seed)
    if cluster_count >= 2:
        for point, cluster in zip(valid, assignments, strict=True):
            point["cluster"] = cluster
    return {
        "x": {"key": AXES[x].key, "label": AXES[x].label, "unit": AXES[x].unit},
        "y": {"key": AXES[y].key, "label": AXES[y].label, "unit": AXES[y].unit},
        "total_observations": total_observations,
        "evaluated_observations": evaluated_observations,
        "valid_observations": len(valid),
        "missing_observations": missing,
        "displayed_observations": len(valid),
        "sample_limit": sample_limit,
        "count_status": count_status,
        "sampling": "full_scope" if count_status == "exact" and total_observations <= evaluated_observations else "stable_index_sample",
        "clustering": None if cluster_count < 2 else {
            "algorithm": "kmeans-zscore", "requested_clusters": cluster_count,
            "clusters": actual_clusters, "seed": seed, "iterations": iterations,
        },
        "points": valid,
    }
