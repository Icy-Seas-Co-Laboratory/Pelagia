from uuid import uuid4

from Pelagia.services.observation_scatter import scatter


def _row(index: int, *, area: float | None = None):
    return {
        "id": uuid4(), "asset_id": uuid4(), "asset_filename": f"source-{index % 2}.png",
        "area": index + 1.0 if area is None else area,
        "perimeter": index + 2.0, "major_axis_length": index + 3.0,
        "minor_axis_length": index + 1.0, "bbox_w": index + 5,
        "bbox_h": index + 2, "crop_bbox_w": index + 7, "crop_bbox_h": index + 4,
        "centroid_x": index + .5, "centroid_y": index + 1.5,
        "mean_gray_value": 20.0 + index,
    }


def test_scatter_exposes_units_missingness_and_deterministic_clusters():
    rows = [_row(index) for index in range(5)] + [_row(5, area=float("nan"))]
    first = scatter(
        rows, x="area_px2", y="aspect_ratio", cluster_count=2, seed=7,
        total_observations=12, evaluated_observations=6, sample_limit=6,
    )
    second = scatter(
        rows, x="area_px2", y="aspect_ratio", cluster_count=2, seed=7,
        total_observations=12, evaluated_observations=6, sample_limit=6,
    )
    assert first["x"] == {"key": "area_px2", "label": "Area", "unit": "px²"}
    assert first["y"]["unit"] == "width / height"
    assert first["sampling"] == "stable_index_sample"
    assert (first["valid_observations"], first["missing_observations"]) == (5, 1)
    assert first["clustering"] == {
        "algorithm": "kmeans-zscore", "requested_clusters": 2, "clusters": 2,
        "seed": 7, "iterations": first["clustering"]["iterations"],
    }
    assert [(item["observation_id"], item["cluster"]) for item in first["points"]] == [
        (item["observation_id"], item["cluster"]) for item in second["points"]
    ]
    assert all(item["asset_filename"].startswith("source-") for item in first["points"])


def test_scatter_reports_empty_intersection_and_degenerate_cluster_request():
    empty = scatter([_row(0, area=float("nan"))], x="area_px2", y="aspect_ratio", cluster_count=3, seed=0,
                    total_observations=1, evaluated_observations=1, sample_limit=1)
    assert empty["points"] == []
    assert (empty["valid_observations"], empty["missing_observations"]) == (0, 1)
    assert empty["clustering"]["clusters"] == 0
    degenerate = scatter([_row(0), _row(0)], x="area_px2", y="aspect_ratio", cluster_count=8, seed=0,
                         total_observations=2, evaluated_observations=2, sample_limit=2)
    assert [point["cluster"] for point in degenerate["points"]] == [None, None]
    assert degenerate["clustering"] == {
        "algorithm": "kmeans-zscore", "requested_clusters": 8, "clusters": 0, "seed": 0, "iterations": 0,
    }
