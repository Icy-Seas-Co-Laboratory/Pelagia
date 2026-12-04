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
    assert sampled["sampling"] == "stable_hash_sample"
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
