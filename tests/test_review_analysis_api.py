"""Review scatter analysis keeps the same scoped authorization as observation browse."""

from dataclasses import replace
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes.v2 import router
from Pelagia.domain import PipelineStage
from Pelagia.services.context import AppContext
from test_api_v2 import _authorization
from test_postgres import postgres_repo  # noqa: F401
from test_refinement_generations import _candidate, _worker


def test_scatter_analysis_is_project_scoped_and_reports_display_sample(postgres_repo):
    project, asset, _, record = _candidate(postgres_repo)
    postgres_repo.replace_detections(record.run_id, str(asset), [record, replace(record, roi_index=1, area=2)])
    other_project = postgres_repo.create_project(f"scatter-other-{uuid4().hex}")["id"]
    manager = _authorization(postgres_repo, project, "manager")
    viewer = _authorization(postgres_repo, project, "viewer")
    other = _authorization(postgres_repo, other_project, "viewer")
    app = FastAPI()
    app.include_router(router)
    app.state.context = AppContext(config=postgres_repo.config, repository=postgres_repo)
    client = TestClient(app)

    accepted = client.post("/v2/processing-runs", headers=manager, json={
        "request_id": str(uuid4()), "asset_ids": [str(asset)], "policy": "experiment",
    })
    assert accepted.status_code == 202
    assert _worker(postgres_repo).run_once(stages=[PipelineStage.VERSIONED_ROI_REFINEMENT]) == 1
    [generation] = client.get(f"/v2/processing-runs/{accepted.json()['id']}", headers=viewer).json()["generations"]
    assert client.put(f"/v2/profiles/production/assets/{asset}", headers=manager, json={
        "generation_id": generation["id"], "expected_revision": 0,
    }).status_code == 200
    body = {"scope": {}, "x": "area_px2", "y": "aspect_ratio", "max_points": 2, "seed": 42}
    result = client.post("/v2/analysis/scatter", headers=viewer, json=body)
    assert result.status_code == 200, result.text
    payload = result.json()
    assert payload["x"] == {"key": "area_px2", "label": "Area", "unit": "px²"}
    assert payload["sampling"] == "full_scope"
    assert payload["total_observations"] == payload["evaluated_observations"] == 2
    assert payload["valid_observations"] == payload["displayed_observations"] == 2
    point = payload["points"][0]
    assert point["asset_id"] == str(asset)
    assert point["cluster"] is None

    cross_project = client.post("/v2/analysis/scatter", headers=other, json={
        **body, "scope": {"asset_id": str(asset)},
    })
    assert cross_project.status_code == 404
    sample_request = {**body, "max_points": 1, "cluster_count": 2}
    degenerate = client.post("/v2/analysis/scatter", headers=viewer, json=sample_request)
    assert degenerate.status_code == 200
    sampled = degenerate.json()
    assert sampled["clustering"]["clusters"] == 0
    assert sampled["points"][0]["cluster"] is None
    assert sampled["sampling"] == "stable_index_sample"
    assert (sampled["total_observations"], sampled["evaluated_observations"]) == (2, 1)
    assert client.post("/v2/analysis/scatter", headers=viewer, json=sample_request).json() == sampled
    empty = client.post("/v2/analysis/scatter", headers=viewer, json={
        **body, "cluster_count": 3, "scope": {"search": "missing-source"},
    })
    assert empty.status_code == 200, empty.text
    assert empty.json()["total_observations"] == 0
    assert empty.json()["points"] == []

    archived = client.delete(f"/v2/assets/{asset}/registration", headers=manager)
    assert archived.status_code == 200
    assert archived.json()["status"] == "archived"
    hidden = client.post("/v2/analysis/scatter", headers=viewer, json=body).json()
    assert hidden["total_observations"] == 0
    assert hidden["points"] == []
    historical = client.post("/v2/analysis/scatter", headers=viewer, json={
        **body, "scope": {"asset_id": str(asset)},
    }).json()
    assert historical["total_observations"] == 2
    assert len(historical["points"]) == 2


def test_review_query_uses_full_scope_order_count_random_and_plot_ranges(postgres_repo):
    project, asset, _, record = _candidate(postgres_repo)
    postgres_repo.replace_detections(record.run_id, str(asset), [record, replace(record, roi_index=1, area=2)])
    manager = _authorization(postgres_repo, project, "manager")
    viewer = _authorization(postgres_repo, project, "viewer")
    app = FastAPI()
    app.include_router(router)
    app.state.context = AppContext(config=postgres_repo.config, repository=postgres_repo)
    client = TestClient(app)

    accepted = client.post("/v2/processing-runs", headers=manager, json={
        "request_id": str(uuid4()), "asset_ids": [str(asset)], "policy": "experiment",
    })
    assert accepted.status_code == 202
    assert _worker(postgres_repo).run_once(stages=[PipelineStage.VERSIONED_ROI_REFINEMENT]) == 1
    [generation] = client.get(f"/v2/processing-runs/{accepted.json()['id']}", headers=viewer).json()["generations"]
    assert client.put(f"/v2/profiles/production/assets/{asset}", headers=manager, json={
        "generation_id": generation["id"], "expected_revision": 0,
    }).status_code == 200
    with postgres_repo.connect() as connection:
        connection.execute(
            f"UPDATE {postgres_repo.schema}.versioned_refined_rois SET area = 4, roi_shape = '[2, 3]'::jsonb "
            "WHERE generation_id = %s AND roi_index = 1", (generation["id"],),
        )
        connection.commit()

    bounds = client.post("/v2/observations/geometry-bounds", headers=viewer, json={})
    assert bounds.status_code == 200, bounds.text
    assert bounds.json() == {
        "bbox_area": {"minimum": 4.0, "maximum": 4.0},
        "aspect_ratio": {"minimum": 1.0, "maximum": 1.0},
        "contour_area": {"minimum": 1.0, "maximum": 4.0},
    }
    geometry_filtered = client.post("/v2/query/observations", headers=viewer, json={
        "plot_filters": [
            {"axis": "bbox_area_px2", "transform": "sqrt", "minimum": 2, "maximum": 2},
            {"axis": "aspect_ratio", "transform": "linear", "minimum": 1, "maximum": 1},
            {"axis": "contour_area_px2", "transform": "sqrt", "minimum": 1.5, "maximum": 2},
        ],
    })
    assert geometry_filtered.status_code == 200, geometry_filtered.text
    assert [item["area"] for item in geometry_filtered.json()["observations"]] == [4]
    overflowing_sqrt = client.post("/v2/query/observations", headers=viewer, json={
        "plot_filters": [{"axis": "bbox_area_px2", "transform": "sqrt", "minimum": 1e200}],
    })
    assert overflowing_sqrt.status_code == 422
    assert "too large" in overflowing_sqrt.text

    area_asc = client.post("/v2/query/observations", headers=viewer, json={
        "sort": "area", "direction": "asc", "limit": 1,
    })
    assert area_asc.status_code == 200, area_asc.text
    first = area_asc.json()
    assert (first["matching_count"], first["count_status"]) == (2, "exact")
    assert first["observations"][0]["area"] == 1
    second = client.post("/v2/query/observations", headers=viewer, json={
        "sort": "area", "direction": "asc", "limit": 1, "cursor": first["next_cursor"],
    })
    assert [item["area"] for item in second.json()["observations"]] == [4], second.json()
    assert second.json()["methods"] == []

    image_area_asc = client.post("/v2/query/observations", headers=viewer, json={
        "sort": "image_area", "direction": "asc", "limit": 1,
    })
    assert image_area_asc.status_code == 200, image_area_asc.text
    image_first = image_area_asc.json()
    assert image_first["observations"][0]["image_width"] == 2
    assert image_first["observations"][0]["image_height"] == 2
    image_area_asc_next = client.post("/v2/query/observations", headers=viewer, json={
        "sort": "image_area", "direction": "asc", "limit": 1, "cursor": image_first["next_cursor"],
    })
    assert image_area_asc_next.status_code == 200, image_area_asc_next.text
    assert image_area_asc_next.json()["observations"][0]["image_width"] == 3
    assert image_area_asc_next.json()["observations"][0]["image_height"] == 2

    image_area_desc = client.post("/v2/query/observations", headers=viewer, json={
        "sort": "image_area", "direction": "desc", "limit": 1,
    })
    assert image_area_desc.status_code == 200, image_area_desc.text
    image_desc_first = image_area_desc.json()
    assert image_desc_first["observations"][0]["image_width"] == 3
    image_area_desc_next = client.post("/v2/query/observations", headers=viewer, json={
        "sort": "image_area", "direction": "desc", "limit": 1, "cursor": image_desc_first["next_cursor"],
    })
    assert image_area_desc_next.status_code == 200, image_area_desc_next.text
    assert image_area_desc_next.json()["observations"][0]["image_width"] == 2

    random_one = client.post("/v2/query/observations", headers=viewer, json={
        "sort": "random", "random_seed": 17, "limit": 1,
    })
    assert random_one.status_code == 200, random_one.text
    random_two = client.post("/v2/query/observations", headers=viewer, json={
        "sort": "random", "random_seed": 17, "limit": 1, "cursor": random_one.json()["next_cursor"],
    })
    assert {random_one.json()["observations"][0]["id"], random_two.json()["observations"][0]["id"]} == {
        item["id"] for item in client.post("/v2/query/observations", headers=viewer, json={}).json()["observations"]
    }
    random_desc_one = client.post("/v2/query/observations", headers=viewer, json={
        "sort": "random", "direction": "desc", "random_seed": 17, "limit": 1,
    })
    random_desc_two = client.post("/v2/query/observations", headers=viewer, json={
        "sort": "random", "direction": "desc", "random_seed": 17, "limit": 1,
        "cursor": random_desc_one.json()["next_cursor"],
    })
    assert {random_desc_one.json()["observations"][0]["id"], random_desc_two.json()["observations"][0]["id"]} == {
        item["id"] for item in client.post("/v2/query/observations", headers=viewer, json={}).json()["observations"]
    }

    ranged = client.post("/v2/query/observations", headers=viewer, json={
        "plot_filters": [{"axis": "area_px2", "transform": "sqrt", "minimum": 1.3}],
    })
    assert ranged.status_code == 200, ranged.text
    assert [item["area"] for item in ranged.json()["observations"]] == [4]
    for sort in ("recorded", "source", "method", "annotation", "ml_label", "ml_confidence", "prototype_similarity"):
        assert client.post("/v2/query/observations", headers=viewer, json={"sort": sort}).status_code == 200
    # Rectangle bounds are expressed in transformed coordinates: log10(1)=0
    # and negative log-space bounds are valid for positive raw values.
    log_ranged = client.post("/v2/query/observations", headers=viewer, json={
        "plot_filters": [{"axis": "area_px2", "transform": "log10", "minimum": -0.1, "maximum": 0.1}],
    })
    assert log_ranged.status_code == 200, log_ranged.text
    assert [item["area"] for item in log_ranged.json()["observations"]] == [1]
    reciprocal = client.post("/v2/query/observations", headers=viewer, json={
        "plot_filters": [{"axis": "area_px2", "transform": "reciprocal", "minimum": -1, "maximum": 1}],
    })
    assert reciprocal.status_code == 200, reciprocal.text
    assert {item["area"] for item in reciprocal.json()["observations"]} == {1, 4}
    facets = client.post("/v2/review/taxonomy-facets", headers=viewer, json={})
    assert facets.status_code == 200, facets.text
    assert facets.json() == {"facets": [], "matching_count": 2, "count_status": "exact"}

    with postgres_repo.connect() as connection:
        connection.execute(
            f"UPDATE {postgres_repo.schema}.versioned_refined_rois SET roi_shape = '[2, 3, 0]'::jsonb "
            "WHERE generation_id = %s AND roi_index = 1", (generation["id"],),
        )
        connection.commit()
    missing_shape = client.post("/v2/query/observations", headers=viewer, json={
        "sort": "image_area", "direction": "desc",
    })
    assert missing_shape.status_code == 200, missing_shape.text
    assert [item["image_width"] for item in missing_shape.json()["observations"]] == [2, None]
