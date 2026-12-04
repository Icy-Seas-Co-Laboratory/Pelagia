"""Integration coverage for frozen-selection geometry products."""

from dataclasses import replace
import csv
import hashlib
import io
import json
from uuid import uuid4
from zipfile import ZipFile

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes.v2 import router
from Pelagia.domain import PipelineStage
from Pelagia.services.context import AppContext
from Pelagia.storage.observation_annotations import ObservationAnnotationRepository
from test_api_v2 import _authorization
from test_postgres import postgres_repo  # noqa: F401
from test_refinement_generations import _candidate, _worker


def _published(client, repository, headers, asset):
    accepted = client.post("/v2/processing-runs", headers=headers, json={"request_id": str(uuid4()), "asset_ids": [str(asset)]})
    assert accepted.status_code == 202
    assert _worker(repository).run_once(stages=[PipelineStage.VERSIONED_ROI_REFINEMENT]) == 1
    return client.get(f"/v2/processing-runs/{accepted.json()['id']}", headers=headers).json()["generations"][0]


def test_frozen_selection_geometry_is_owner_scoped_and_reproducible(postgres_repo):
    project, asset, _, record = _candidate(postgres_repo)
    postgres_repo.replace_detections(record.run_id, asset, [replace(record, roi_index=index) for index in range(12)])
    owner = _authorization(postgres_repo, project, "editor")
    other = _authorization(postgres_repo, project, "viewer")
    other_project, _, _, _ = _candidate(postgres_repo)
    outsider = _authorization(postgres_repo, other_project, "viewer")
    app = FastAPI(); app.include_router(router); app.state.context = AppContext(config=postgres_repo.config, repository=postgres_repo)
    client = TestClient(app)
    generation = _published(client, postgres_repo, owner, asset)
    frozen = client.post("/v2/selections/observations", headers=owner, json={"request_id": str(uuid4()), "generation_id": generation["id"]})
    assert frozen.status_code == 200, frozen.text
    selection = frozen.json(); path = f"/v2/selections/{selection['id']}"
    assert selection["member_count"] == 12
    assert client.get(f"{path}/geometry-summary", headers=other).status_code == 404
    assert client.get(f"{path}/geometry-summary", headers=outsider).status_code == 404
    summary = client.get(f"{path}/geometry-summary", headers=owner)
    assert summary.status_code == 200 and summary.json()["observation_count"] == 12
    first = client.get(f"{path}/geometry-export", headers=owner)
    second = client.get(f"{path}/geometry-export", headers=owner)
    assert first.status_code == second.status_code == 200
    assert first.content == second.content
    assert first.headers["x-pelagia-artifact-sha256"] == hashlib.sha256(first.content).hexdigest()
    with ZipFile(io.BytesIO(first.content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        rows = list(csv.DictReader(io.StringIO(archive.read("observations.csv").decode())))
        assert manifest["summary"] == summary.json()
        assert len(rows) == 12
        assert hashlib.sha256(archive.read("observations.csv")).hexdigest() == manifest["files"]["observations.csv"]


def test_empty_frozen_selection_has_valid_zero_product(postgres_repo):
    project, asset, _, _ = _candidate(postgres_repo)
    editor = _authorization(postgres_repo, project, "editor")
    app = FastAPI(); app.include_router(router); app.state.context = AppContext(config=postgres_repo.config, repository=postgres_repo)
    client = TestClient(app)
    frozen = client.post("/v2/selections/observations", headers=editor, json={"request_id": str(uuid4()), "asset_id": str(asset), "method": "does-not-exist"})
    assert frozen.status_code == 200
    path = f"/v2/selections/{frozen.json()['id']}"
    assert client.get(f"{path}/geometry-summary", headers=editor).json()["observation_count"] == 0
    with ZipFile(io.BytesIO(client.get(f"{path}/geometry-export", headers=editor).content)) as archive:
        assert list(csv.DictReader(io.StringIO(archive.read("observations.csv").decode()))) == []


def test_explicit_frozen_selection_spans_1200_retained_observations(postgres_repo):
    project, asset, _, record = _candidate(postgres_repo)
    postgres_repo.replace_detections(record.run_id, asset, [replace(record, roi_index=index) for index in range(600)])
    editor = _authorization(postgres_repo, project, "editor")
    app = FastAPI(); app.include_router(router); app.state.context = AppContext(config=postgres_repo.config, repository=postgres_repo)
    client = TestClient(app)
    first = _published(client, postgres_repo, editor, asset)
    second_run = client.post("/v2/processing-runs", headers=editor, json={"request_id": str(uuid4()), "asset_ids": [str(asset)], "policy": "experiment"})
    assert second_run.status_code == 202
    assert _worker(postgres_repo).run_once(stages=[PipelineStage.VERSIONED_ROI_REFINEMENT]) == 1
    second = client.get(f"/v2/processing-runs/{second_run.json()['id']}", headers=editor).json()["generations"][0]
    ids = []
    # The public observation page is bounded; the frozen selection is not. Read its remaining pages through the dedicated list API.
    for generation in (first, second):
        cursor = None
        collected = []
        while True:
            suffix = "" if cursor is None else f"?after_id={cursor}"
            page = client.get(f"/v2/generations/{generation['id']}/observations{suffix}", headers=editor).json()
            collected.extend(item["id"] for item in page["observations"])
            cursor = page["next_after_id"]
            if not cursor: break
        ids.extend(collected)
    ids = list(dict.fromkeys(ids))
    assert len(ids) == 1_200
    frozen = client.post("/v2/selections/observations", headers=editor, json={"request_id": str(uuid4()), "observation_ids": ids})
    assert frozen.status_code == 200, frozen.text
    assert frozen.json()["member_count"] == 1_200
    summary = client.get(f"/v2/selections/{frozen.json()['id']}/geometry-summary", headers=editor)
    assert summary.json()["observation_count"] == 1_200
    exported = client.get(f"/v2/selections/{frozen.json()['id']}/geometry-export", headers=editor)
    assert exported.status_code == 200
    with ZipFile(io.BytesIO(exported.content)) as archive:
        rows = list(csv.DictReader(io.StringIO(archive.read("observations.csv").decode())))
        provenance = [json.loads(line) for line in archive.read("generation_provenance.jsonl").splitlines()]
        manifest = json.loads(archive.read("manifest.json"))
        assert len(rows) == 1_200
        assert {row["observation_id"] for row in rows} == set(ids)
        assert {row["generation_id"] for row in provenance} == {first["id"], second["id"]}
        assert len(provenance) == summary.json()["generation_count"] == 2
        for filename, checksum in manifest["files"].items():
            assert hashlib.sha256(archive.read(filename)).hexdigest() == checksum


@pytest.mark.parametrize("invalid_area", ["NaN", "Infinity", "-1"])
def test_corrupt_area_rejects_summary_and_export(postgres_repo, invalid_area):
    project, asset, _, _ = _candidate(postgres_repo)
    editor = _authorization(postgres_repo, project, "editor")
    app = FastAPI()
    app.include_router(router)
    app.state.context = AppContext(config=postgres_repo.config, repository=postgres_repo)
    client = TestClient(app)
    generation = _published(client, postgres_repo, editor, asset)
    frozen = client.post("/v2/selections/observations", headers=editor, json={
        "request_id": str(uuid4()), "generation_id": generation["id"],
    })
    assert frozen.status_code == 200
    # Simulate persisted corruption in this isolated fixture. Supported product
    # writes never mutate committed geometry; exports must still reject it.
    with postgres_repo.connect() as connection:
        connection.execute(
            f"UPDATE {postgres_repo.schema}.versioned_refined_rois SET area = %s::double precision WHERE generation_id = %s",
            (invalid_area, generation["id"]),
        )
        connection.commit()
    for product in ("geometry-summary", "geometry-export"):
        response = client.get(f"/v2/selections/{frozen.json()['id']}/{product}", headers=editor)
        assert response.status_code == 409
        assert "invalid area" in response.json()["detail"]


def test_export_retains_annotation_snapshot_after_revision(postgres_repo):
    project, asset, _, _ = _candidate(postgres_repo)
    editor = _authorization(postgres_repo, project, "editor")
    app = FastAPI(); app.include_router(router); app.state.context = AppContext(config=postgres_repo.config, repository=postgres_repo)
    client = TestClient(app)
    generation = _published(client, postgres_repo, editor, asset)
    observation = client.get(f"/v2/generations/{generation['id']}/observations", headers=editor).json()["observations"][0]
    first = postgres_repo.create_curation_label(project_id=str(project), name="snapshot-first")
    second = postgres_repo.create_curation_label(project_id=str(project), name="snapshot-second")
    annotations = ObservationAnnotationRepository(postgres_repo)
    original = annotations.assign(project_id=str(project), observation_id=observation["id"], label_id=str(first["id"]), expected_current_id=None, actor_user_id=None, actor_username="tester", notes="first")
    frozen = client.post("/v2/selections/observations", headers=editor, json={"request_id": str(uuid4()), "observation_ids": [observation["id"]]})
    assert frozen.status_code == 200
    annotations.assign(project_id=str(project), observation_id=observation["id"], label_id=str(second["id"]), expected_current_id=str(original["id"]), actor_user_id=None, actor_username="tester", notes="second")
    archive = client.get(f"/v2/selections/{frozen.json()['id']}/geometry-export", headers=editor)
    with ZipFile(io.BytesIO(archive.content)) as bundle:
        row = next(csv.DictReader(io.StringIO(bundle.read("observations.csv").decode())))
    snapshot = json.loads(row["annotation_snapshot"])
    assert snapshot["id"] == str(original["id"])
    assert snapshot["label_name"] == "snapshot-first"
