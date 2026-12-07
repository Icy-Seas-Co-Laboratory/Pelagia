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
from Pelagia.services.roi_interchange import import_roi_dataset
from Pelagia.storage.observation_annotations import ObservationAnnotationRepository
from test_api_v2 import _authorization
from test_postgres import postgres_repo  # noqa: F401
from test_refinement_generations import _candidate, _worker
from test_roi_interchange_postgres import _operation, _source, roi_repository  # noqa: F401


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


def test_imported_roi_geometry_export_retains_unknown_local_lineage(
    roi_repository, tmp_path,
):
    project = roi_repository.create_project(f"imported-selection-{uuid4().hex}")
    project_id = str(project["id"])
    editor = _authorization(roi_repository, project["id"], "editor")
    observation_ids: list[str] = []
    generation_ids: set[str] = set()
    for index in range(3):
        source = tmp_path / f"imported-{index}.sqlite"
        _source(source)
        import_id = _operation(roi_repository, project_id, source)
        report = import_roi_dataset(
            roi_repository, source, project_id=project_id, import_id=import_id,
            collection_name=f"Imported {index}", actor_user_id=None,
            actor_username="tester", duplicate_policy="reject",
            mask_policy="preserve", mask_preset_revision_id=None,
            expected_source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
        )
        assert report["imported_count"] == 1
        with roi_repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT item.observation_id, observation.generation_id
                    FROM {roi_repository.schema}.roi_interchange_items item
                    JOIN {roi_repository.schema}.versioned_refined_rois observation
                      ON observation.id=item.observation_id
                     AND observation.project_id=item.project_id
                    WHERE item.import_id=%s AND item.project_id=%s""",
                (import_id, project_id),
            )
            imported = cursor.fetchone()
        observation_ids.append(str(imported["observation_id"]))
        generation_ids.add(str(imported["generation_id"]))

    app = FastAPI()
    app.include_router(router)
    app.state.context = AppContext(
        config=roi_repository.config, repository=roi_repository,
    )
    client = TestClient(app)
    frozen = client.post(
        "/v2/selections/observations", headers=editor,
        json={"request_id": str(uuid4()), "observation_ids": observation_ids},
    )
    assert frozen.status_code == 200, frozen.text
    assert frozen.json()["member_count"] == 3
    exported = client.get(
        f"/v2/selections/{frozen.json()['id']}/geometry-export", headers=editor,
    )
    assert exported.status_code == 200, exported.text
    with ZipFile(io.BytesIO(exported.content)) as archive:
        rows = list(csv.DictReader(io.StringIO(archive.read("observations.csv").decode())))
        provenance = [
            json.loads(line)
            for line in archive.read("generation_provenance.jsonl").splitlines()
        ]
        manifest = json.loads(archive.read("manifest.json"))
    assert len(rows) == manifest["summary"]["observation_count"] == 3
    assert {row["observation_id"] for row in rows} == set(observation_ids)
    assert all(row["asset_id"] == row["asset_filename"] == "" for row in rows)
    assert all((row["x_px"], row["y_px"], row["width_px"], row["height_px"]) == ("0", "0", "7", "6") for row in rows)
    assert len(provenance) == manifest["summary"]["generation_count"] == 3
    assert {row["generation_id"] for row in provenance} == generation_ids
    assert all(row["asset_id"] is None and row["asset_filename"] is None for row in provenance)
    assert all(row["processing_run_id"] is None and row["pipeline_version"] is None for row in provenance)
    assert all(row["resolved_config"]["schema"] == "pelagia.roi-import-generation.v1" for row in provenance)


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
