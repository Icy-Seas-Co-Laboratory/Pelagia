"""Authorization and persistence checks for the v2 administration boundary."""

from __future__ import annotations

from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes import auth, v2
from Pelagia.services.context import AppContext
from test_postgres import postgres_repo  # noqa: F401 -- shared isolated PostgreSQL fixture


def _client(repository) -> TestClient:
    app = FastAPI()
    app.include_router(auth.projects_router)
    app.include_router(v2.router)
    app.state.context = AppContext(config=repository.config, repository=repository)
    return TestClient(app)


def _authorization(repository, project: dict, *, role: str, is_admin: bool = False) -> dict[str, str]:
    user = repository.create_user(
        f"administration-{role}-{uuid4().hex}",
        password="test-password",
        is_admin=is_admin,
    )
    repository.add_project_member(str(user["id"]), str(project["id"]), role=role)
    session = repository.create_session(str(user["id"]), str(project["id"]))
    return {"Authorization": f"Bearer {session['token']}"}


def test_project_creation_validates_and_persists_storage_settings_atomically(postgres_repo):
    seed = postgres_repo.create_project(f"administration-seed-{uuid4().hex}")
    admin = _authorization(postgres_repo, seed, role="admin", is_admin=True)
    client = _client(postgres_repo)

    invalid_key = f"invalid-storage-{uuid4().hex}"
    invalid = client.post(
        "/projects",
        headers=admin,
        json={
            "project_key": invalid_key,
            "storage_settings": {"mask_encoding": "jpg"},
        },
    )
    assert invalid.status_code == 422
    assert "mask encoding must be lossless" in invalid.json()["detail"]
    assert postgres_repo.get_project_by_key(invalid_key) is None

    project_key = f"configured-storage-{uuid4().hex}"
    created = client.post(
        "/projects",
        headers=admin,
        json={
            "project_key": project_key,
            "project_name": "Configured storage",
            "description": "Scientific image storage policy fixture.",
            "metadata": {"instrument_family": "microscopy"},
            "storage_settings": {
                "frame_encoding": "png",
                "frame_quality": 91,
                "small_roi_encoding": "zstd",
                "large_roi_encoding": "png",
                "large_roi_min_pixels": 65536,
                "roi_quality": 88,
                "mask_encoding": "raw",
            },
        },
    )
    assert created.status_code == 200, created.text
    project = postgres_repo.get_project_by_key(project_key)
    assert project is not None
    assert project["settings"] == {
        "storage": {
            "frame": {"encoding": "png", "quality": 91},
            "roi": {
                "small_encoding": "zstd",
                "large_encoding": "png",
                "large_min_pixels": 65536,
                "quality": 88,
                "mask_encoding": "raw",
            },
        }
    }
    assert project["description"] == "Scientific image storage policy fixture."
    assert project["metadata"] == {"instrument_family": "microscopy"}


def test_administration_reads_require_global_admin_and_are_bounded(postgres_repo):
    active = postgres_repo.create_project(f"administration-active-{uuid4().hex}")
    inactive = postgres_repo.create_project(
        f"administration-inactive-{uuid4().hex}",
        is_active=False,
    )
    admin = _authorization(postgres_repo, active, role="admin", is_admin=True)
    manager = _authorization(postgres_repo, active, role="manager")
    postgres_repo.touch_worker(
        "administration-worker",
        "idle",
        capabilities=["extract_frames"],
        metadata={"private_fixture_value": "must-not-be-returned"},
        pid=12345,
    )
    client = _client(postgres_repo)

    for path in ("/v2/administration/overview", "/v2/administration/projects"):
        assert client.get(path).status_code == 401
        assert client.get(path, headers=manager).status_code == 403

    overview = client.get("/v2/administration/overview?worker_limit=1", headers=admin)
    assert overview.status_code == 200, overview.text
    body = overview.json()
    assert body["postgres"]["healthy"] is True
    assert body["workers"] == {"total": 1, "online": 1, "busy": 0}
    assert body["worker_sessions"]["limit"] == 1
    assert body["worker_sessions"]["has_more"] is False
    assert len(body["worker_sessions"]["items"]) == 1
    worker = body["worker_sessions"]["items"][0]
    assert worker["worker_id"] == "administration-worker"
    assert "metadata" not in worker
    assert "pid" not in worker

    projects = client.get(
        "/v2/administration/projects?active_only=false&limit=1&offset=0",
        headers=admin,
    )
    assert projects.status_code == 200, projects.text
    assert len(projects.json()["projects"]) == 1
    assert projects.json()["has_more"] is True
    assert projects.json()["page"] == {
        "limit": 1,
        "offset": 0,
        "count": 1,
        "next_offset": 1,
    }
    all_response = client.get(
        "/v2/administration/projects?active_only=false&limit=100&offset=0",
        headers=admin,
    ).json()
    assert all_response["has_more"] is False
    all_projects = all_response["projects"]
    ids = {project["id"] for project in all_projects}
    assert str(active["id"]) in ids
    assert str(inactive["id"]) in ids
