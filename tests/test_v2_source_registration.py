"""Verify source registration freezes a checked source without queueing work."""

import shutil
from uuid import uuid4

import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")
from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes.v2 import router
from Pelagia.services.context import AppContext
from test_api_v2 import _authorization
from test_postgres import postgres_repo  # noqa: F401 -- shared isolated PostgreSQL fixture


def _client(repository, import_root):
    repository.config.file_browser.root_path_import_dir = import_root
    app = FastAPI()
    app.include_router(router)
    app.state.context = AppContext(config=repository.config, repository=repository)
    return TestClient(app)


def _source(path):
    path.mkdir(parents=True)
    assert cv2.imwrite(str(path / "frame_001.png"), np.zeros((3, 4), dtype=np.uint8))
    assert cv2.imwrite(str(path / "frame_002.png"), np.ones((3, 4), dtype=np.uint8))


def test_preview_and_register_source_without_creating_jobs(postgres_repo, tmp_path):
    project = postgres_repo.create_project(f"source-register-{uuid4().hex}")
    source = tmp_path / "allowed" / "sequence"
    _source(source)
    client = _client(postgres_repo, source.parent)
    headers = _authorization(postgres_repo, project["id"], "editor")

    preview = client.post(
        "/v2/imports/preview", headers=headers,
        json={"source_path": str(source), "kind": "image_sequence"},
    )
    assert preview.status_code == 200, preview.text
    inspected = preview.json()
    assert inspected["kind"] == "image_sequence"
    assert inspected["checksum"].startswith("sha256:")
    assert "path" not in inspected

    request = {"source_path": str(source), "kind": "image_sequence", "checksum": inspected["checksum"], "request_id": str(uuid4())}
    registered = client.post("/v2/imports", headers=headers, json=request)
    assert registered.status_code == 201, registered.text
    result = registered.json()
    assert result["job_count"] == 0
    assert result["preview"]["checksum"] == inspected["checksum"]
    assert postgres_repo.list_jobs(run_id=result["run_id"], project_id=str(project["id"])) == []
    [asset] = postgres_repo.list_assets(run_id=result["run_id"], project_id=str(project["id"]))
    assert str(asset["id"]) == result["asset_id"]
    assert asset["checksum"] == inspected["checksum"]

    shutil.rmtree(source)
    replay = client.post("/v2/imports", headers=headers, json=request)
    assert replay.status_code == 201
    assert replay.json() == result
    assert client.post(
        "/v2/imports", headers=headers, json={**request, "kind": "video"},
    ).status_code == 409


def test_same_request_id_is_scoped_to_the_project(postgres_repo, tmp_path):
    first = postgres_repo.create_project(f"source-register-first-{uuid4().hex}")
    second = postgres_repo.create_project(f"source-register-second-{uuid4().hex}")
    source = tmp_path / "allowed" / "sequence"
    _source(source)
    client = _client(postgres_repo, source.parent)
    request = {
        "source_path": str(source), "kind": "image_sequence", "request_id": str(uuid4()),
    }
    first_headers = _authorization(postgres_repo, first["id"], "editor")
    preview = client.post(
        "/v2/imports/preview", headers=first_headers,
        json={"source_path": str(source), "kind": "image_sequence"},
    ).json()
    request["checksum"] = preview["checksum"]
    first_response = client.post("/v2/imports", headers=first_headers, json=request)
    second_response = client.post(
        "/v2/imports", headers=_authorization(postgres_repo, second["id"], "editor"), json=request,
    )
    assert first_response.status_code == second_response.status_code == 201
    assert first_response.json()["run_id"] != second_response.json()["run_id"]


def test_registration_rejects_outside_root_and_changed_source(postgres_repo, tmp_path):
    project = postgres_repo.create_project(f"source-register-safe-{uuid4().hex}")
    allowed = tmp_path / "allowed"
    source = allowed / "sequence"
    _source(source)
    outside = tmp_path / "outside"
    _source(outside)
    client = _client(postgres_repo, allowed)
    headers = _authorization(postgres_repo, project["id"], "editor")

    assert client.post(
        "/v2/imports/preview", headers=headers,
        json={"source_path": str(outside), "kind": "image_sequence"},
    ).status_code == 403

    preview = client.post(
        "/v2/imports/preview", headers=headers,
        json={"source_path": str(source), "kind": "image_sequence"},
    )
    assert preview.status_code == 200
    assert cv2.imwrite(str(source / "frame_002.png"), np.full((3, 4), 9, dtype=np.uint8))
    changed = client.post(
        "/v2/imports", headers=headers,
        json={
            "source_path": str(source), "kind": "image_sequence",
            "checksum": preview.json()["checksum"], "request_id": str(uuid4()),
        },
    )
    assert changed.status_code == 409


def test_sequence_preview_rejects_a_frame_outside_allowed_roots(postgres_repo, tmp_path):
    project = postgres_repo.create_project(f"source-register-link-{uuid4().hex}")
    allowed = tmp_path / "allowed"
    source = allowed / "sequence"
    outside = tmp_path / "outside"
    _source(source)
    _source(outside)
    (source / "frame_003.png").symlink_to(outside / "frame_001.png")
    client = _client(postgres_repo, allowed)
    headers = _authorization(postgres_repo, project["id"], "editor")
    request = {"source_path": str(source), "kind": "image_sequence"}
    assert client.post("/v2/imports/preview", headers=headers, json=request).status_code == 403


def test_source_browser_lists_only_configured_non_hidden_paths(postgres_repo, tmp_path):
    project = postgres_repo.create_project(f"source-browse-{uuid4().hex}")
    allowed = tmp_path / "allowed"
    sequence = allowed / "sequence"
    _source(sequence)
    nested = allowed / "nested"
    nested.mkdir(parents=True)
    (allowed / ".hidden-source").mkdir()
    (allowed / "hidden-link").symlink_to(allowed / ".hidden-source", target_is_directory=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (allowed / "outside-link").symlink_to(outside, target_is_directory=True)
    client = _client(postgres_repo, allowed)
    headers = _authorization(postgres_repo, project["id"], "editor")

    roots = client.get("/v2/imports/browse", headers=headers)
    assert roots.status_code == 200, roots.text
    assert roots.json()["entries"] == []
    assert roots.json()["roots"] == [{"label": "allowed", "path": str(allowed.resolve())}]

    listed = client.get("/v2/imports/browse", headers=headers, params={"directory": str(allowed)})
    assert listed.status_code == 200, listed.text
    assert [entry["name"] for entry in listed.json()["entries"]] == ["nested", "sequence"]
    assert all(entry["path"].startswith(str(allowed.resolve())) for entry in listed.json()["entries"])
    assert listed.json()["parent_directory"] is None

    nested_listing = client.get("/v2/imports/browse", headers=headers, params={"directory": str(nested)})
    assert nested_listing.status_code == 200
    assert nested_listing.json()["parent_directory"] == str(allowed.resolve())
    assert client.get("/v2/imports/browse", headers=headers, params={"directory": str(outside)}).status_code == 403
    assert client.get("/v2/imports/browse", headers=headers, params={"directory": str(allowed / ".hidden-source")}).status_code == 403
    assert client.get("/v2/imports/browse", headers=headers, params={"directory": str(allowed / "hidden-link")}).status_code == 403
    assert client.get("/v2/imports/browse", headers=_authorization(postgres_repo, project["id"], "viewer")).status_code == 403


def test_source_browser_is_bounded(postgres_repo, tmp_path):
    project = postgres_repo.create_project(f"source-browse-limit-{uuid4().hex}")
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    for index in range(3):
        (allowed / f"source-{index}").mkdir()
    client = _client(postgres_repo, allowed)
    headers = _authorization(postgres_repo, project["id"], "editor")

    response = client.get("/v2/imports/browse", headers=headers, params={"directory": str(allowed), "limit": 2})
    assert response.status_code == 200, response.text
    assert [entry["name"] for entry in response.json()["entries"]] == ["source-0", "source-1"]
    assert response.json()["truncated"] is True
    assert client.get("/v2/imports/browse", headers=headers, params={"limit": 201}).status_code == 422
