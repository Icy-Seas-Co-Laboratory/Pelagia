"""Authorization and persistence checks for the v2 administration boundary."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes import auth, system, v2
from Pelagia.domain import AssetKind, PipelineStage, PlannedRun, RawAssetManifest, RunManifest
from Pelagia.services.context import AppContext
from Pelagia.storage.skerrykv import SkerryKVStore
from test_postgres import postgres_repo  # noqa: F401 -- shared isolated PostgreSQL fixture


def _client(repository) -> TestClient:
    app = FastAPI()
    app.include_router(auth.router)
    app.include_router(auth.projects_router)
    app.include_router(system.router)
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


def test_project_deactivation_suspends_access_and_new_leases(postgres_repo):
    project = postgres_repo.create_project("lifecycle")
    project_id = str(project["id"])
    admin = _authorization(postgres_repo, project, role="admin", is_admin=True)
    viewer = _authorization(postgres_repo, project, role="viewer")
    worker = "lifecycle-worker"
    running = postgres_repo.create_job(PipelineStage.EXTRACT_FRAMES, project_id=project_id)
    assert postgres_repo.claim_jobs(worker, limit=1)[0]["id"] == running["id"]
    queued = postgres_repo.create_job(PipelineStage.EXTRACT_FRAMES, project_id=project_id)
    client = _client(postgres_repo)

    response = client.post("/auth/switch-project", headers=admin, json={"project_selection": True})
    assert response.status_code == 200, response.text
    assert response.json()["project"] is None
    projectless = {"Authorization": f"Bearer {response.json()['token']}"}
    path = f"/projects/{project_id}"
    assert client.patch(path, headers=viewer, json={"is_active": False}).status_code == 403
    assert client.patch(path, headers=projectless, json={"is_active": False}).json()["project"]["is_active"] is False
    assert client.get("/auth/me", headers=admin).status_code == 401
    assert client.get("/auth/me", headers=viewer).status_code == 401
    assert client.get("/projects", headers=projectless).json()["projects"] == []
    assert postgres_repo.claim_jobs(worker, limit=1) == []
    assert postgres_repo.get_job(str(running["id"]), project_id=project_id)["status"] == "leased"
    blocked = client.post("/auth/switch-project", headers=projectless, json={"project_key": "lifecycle"})
    assert blocked.status_code == 422

    assert client.patch(path, headers=projectless, json={"is_active": True}).json()["project"]["is_active"] is True
    assert client.post("/auth/switch-project", headers=projectless, json={"project_key": "lifecycle"}).status_code == 200
    assert postgres_repo.claim_jobs(worker, limit=1)[0]["id"] == queued["id"]


def test_project_storage_estimate_scopes_recorded_sizes_and_avoids_shared_totals(postgres_repo, monkeypatch):
    project = postgres_repo.create_project("storage-inventory")
    unrelated = postgres_repo.create_project("other-inventory")
    project_id = str(project["id"])
    admin = _authorization(postgres_repo, project, role="admin", is_admin=True)
    manager = _authorization(postgres_repo, project, role="manager")
    for target, size in [(project, 4096), (unrelated, 8192)]:
        postgres_repo.register_planned_run(PlannedRun(manifest=RunManifest(
            run_id=str(uuid4()), run_key=target["project_key"], instrument="fixture", source_path="/source.avi",
            source_type=AssetKind.VIDEO.value, created_at=datetime.now(timezone.utc),
            assets=[RawAssetManifest(
                asset_id=str(uuid4()), filename="source.avi", path="/source.avi",
                kind=AssetKind.VIDEO, size_bytes=size, checksum="fixture",
            )],
        )), project_id=str(target["id"]))
    client = _client(postgres_repo)
    store = SkerryKVStore("http://shared.invalid")
    client.app.state.context.kvstore = store
    client.app.state.context.hot_storage = store
    probes = []

    def status(self, **kwargs):
        probes.append(self)
        return {"health": "running", "storage": {"physical_bytes": 10, "index_bytes": 4}}

    monkeypatch.setattr(SkerryKVStore, "status", status)
    estimate = client.get(f"/projects/{project_id}/storage-usage?estimate=true", headers=manager)
    assert estimate.status_code == 200, estimate.text
    assert estimate.json() == {
        "project_id": project_id, "source_count": 1, "source_bytes": 4096,
        "kvstore_file_bytes": None, "roi_bytes": 0, "mask_bytes": 0,
        "queued_jobs": 0, "in_flight_jobs": 0,
    }
    assert probes == []
    assert client.get("/projects/other-inventory/storage-usage?estimate=true", headers=manager).status_code == 403
    usage_path = "/system/usage?include_store_metrics=true"
    assert client.get(usage_path, headers=manager).status_code == 403
    usage = client.get(usage_path, headers=admin).json()["storage"]
    assert usage["skerrykv"]["total_disk_used_bytes"] == 14
    assert usage["artifacts"]["available"] is True
    assert probes == [store]


def test_admin_override_requires_global_role_and_exact_confirmation(postgres_repo):
    anchor = postgres_repo.create_project("removal-auth-anchor")
    project = postgres_repo.create_project("removal-auth-target", is_active=False)
    admin = _authorization(postgres_repo, anchor, role="admin", is_admin=True)
    local_admin = _authorization(postgres_repo, anchor, role="admin")
    client = _client(postgres_repo)
    path = f"/v2/administration/projects/{project['id']}/removal"
    request = {"confirm_project_key": project["project_key"], "reason": "Requested deletion"}
    assert client.post(path, headers=admin, json=request).status_code == 422
    request["delete_without_archive"] = True
    assert client.post(path, headers=local_admin, json=request).status_code == 403
    wrong = client.post(path, headers=admin, json={**request, "confirm_project_key": anchor["project_key"]})
    assert wrong.status_code == 409
    start = client.post(path, headers=admin, json=request)
    assert start.status_code == 202, start.text
    assert start.json()["mode"] == "delete"
    assert client.post(f"{path}/step", headers=local_admin).status_code == 403
    step = client.post(f"{path}/step", headers=admin)
    assert step.status_code == 200, step.text
    assert step.json()["payload_phase"] == 1
    assert client.get(path, headers=admin).json() == step.json()
