"""Verify matching scientific geometry summaries and exported values."""

import csv
from dataclasses import replace
import hashlib
import io
import json
from uuid import uuid4
from zipfile import ZipFile

from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes.v2 import router
from Pelagia.domain import PipelineStage
from Pelagia.services.context import AppContext
from Pelagia.services.refinement_products import summarize_geometry
from test_api_v2 import _authorization
from test_postgres import postgres_repo  # noqa: F401 -- isolated PostgreSQL fixture
from test_refinement_generations import _candidate, _worker


def test_area_bins_preserve_missing_values_and_boundaries():
    summary = summarize_geometry(uuid4(), [{"area": value} for value in (None, 0, 10, 100, 1_000)])
    assert summary["observation_count"] == 5
    assert summary["missing_area_count"] == 1
    assert [interval["count"] for interval in summary["area_bins"]] == [1, 1, 1, 1]
    assert summary["area_units"] == "px2"


def test_generation_export_is_deterministic_scoped_and_matches_summary(postgres_repo):
    project, asset, _, record = _candidate(postgres_repo)
    postgres_repo.replace_detections(record.run_id, asset, [replace(record, roi_index=i) for i in range(3)])
    viewer = _authorization(postgres_repo, project, "viewer")
    editor = _authorization(postgres_repo, project, "editor")
    other_project = postgres_repo.create_project("versioned-geometry-other")["id"]
    other = _authorization(postgres_repo, other_project, "viewer")
    app = FastAPI()
    app.include_router(router)
    app.state.context = AppContext(config=postgres_repo.config, repository=postgres_repo)
    client = TestClient(app)

    accepted = client.post("/v2/processing-runs", headers=editor, json={
        "request_id": str(uuid4()), "asset_ids": [str(asset)],
    })
    assert accepted.status_code == 202
    [generation] = client.get(f"/v2/processing-runs/{accepted.json()['id']}", headers=editor).json()["generations"]
    path = f"/v2/generations/{generation['id']}"
    assert client.get(f"{path}/geometry-export", headers=viewer).status_code == 409
    assert client.get(f"{path}/geometry-count", headers=viewer).status_code == 409
    assert _worker(postgres_repo).run_once(stages=[PipelineStage.VERSIONED_ROI_REFINEMENT]) == 1
    assert client.get(f"{path}/geometry-summary", headers=other).status_code == 404
    summary = client.get(f"{path}/geometry-summary", headers=viewer).json()
    assert summary["observation_count"] == 3
    assert summary["area_bins"][0]["count"] == 3
    assert client.get(f"{path}/geometry-count", headers=viewer).json() == {"observation_count": 3}
    assert client.get(f"{path}/geometry-count", headers=other).status_code == 404
    first = client.get(f"{path}/geometry-export", headers=viewer)
    second = client.get(f"{path}/geometry-export", headers=viewer)
    assert first.status_code == 200
    assert first.content == second.content
    assert first.headers["x-pelagia-artifact-sha256"] == hashlib.sha256(first.content).hexdigest()
    with ZipFile(io.BytesIO(first.content)) as bundle:
        manifest = json.loads(bundle.read("manifest.json"))
        assert manifest["summary"] == summary
        assert manifest["generation_fingerprint"] == generation["fingerprint"]
        assert manifest["processing_run_id"] == accepted.json()["id"]
        for name, checksum in manifest["files"].items():
            assert hashlib.sha256(bundle.read(name)).hexdigest() == checksum

    observations = client.get(f"{path}/observations", headers=viewer).json()["observations"]
    selected_ids = [observations[2]["id"], observations[0]["id"]]
    selection = {"observation_ids": selected_ids}
    selected_summary = client.post(f"{path}/geometry-summary", headers=viewer, json=selection)
    assert selected_summary.status_code == 200
    assert selected_summary.json()["observation_count"] == 2
    archive = client.post(f"{path}/geometry-export", headers=viewer, json=selection)
    assert archive.status_code == 200
    assert archive.headers["content-disposition"] != first.headers["content-disposition"]
    reordered = client.post(f"{path}/geometry-export", headers=viewer, json={"observation_ids": selected_ids[::-1]})
    assert reordered.content == archive.content
    with ZipFile(io.BytesIO(archive.content)) as bundle:
        manifest = json.loads(bundle.read("manifest.json"))
        assert manifest["selected_observation_ids"] == sorted(selected_ids)
        assert manifest["summary"] == selected_summary.json()
        rows = csv.DictReader(io.StringIO(bundle.read("observations.csv").decode()))
        assert [row["observation_id"] for row in rows] == sorted(selected_ids)

    for product in ("geometry-summary", "geometry-export"):
        product_path = f"{path}/{product}"
        assert client.post(product_path, headers=other, json=selection).status_code == 404
        assert client.post(product_path, headers=viewer, json={"observation_ids": []}).status_code == 422
        assert client.post(product_path, headers=viewer, json={"observation_ids": [selected_ids[0]] * 2}).status_code == 409
        assert client.post(product_path, headers=viewer, json={"observation_ids": [selected_ids[0], str(uuid4())]}).status_code == 409
