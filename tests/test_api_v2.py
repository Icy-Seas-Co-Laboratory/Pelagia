"""Exercise the v2 contract with real authorization, persistence and worker execution."""

from struct import unpack
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes.v2 import router
from Pelagia.domain import PipelineStage
from Pelagia.services.context import AppContext
from test_postgres import postgres_repo  # noqa: F401 -- shared isolated PostgreSQL fixture
from test_refinement_generations import _candidate, _worker


def _authorization(repository, project_id, role):
    user = repository.create_user(f"v2-{role}-{uuid4()}", password="test-password")
    repository.add_project_member(str(user["id"]), str(project_id), role=role)
    session = repository.create_session(str(user["id"]), str(project_id))
    return {"Authorization": f"Bearer {session['token']}"}


def test_versioned_api_runs_real_pipeline_and_scopes_history(postgres_repo):
    project, asset, _, _ = _candidate(postgres_repo)
    other_project = postgres_repo.create_project("v2-other-project")["id"]
    manager = _authorization(postgres_repo, project, "manager")
    viewer = _authorization(postgres_repo, project, "viewer")
    other = _authorization(postgres_repo, other_project, "manager")
    app = FastAPI()
    app.include_router(router)
    app.state.context = AppContext(config=postgres_repo.config, repository=postgres_repo)
    client = TestClient(app)

    assert client.get("/v2/projects/current").status_code == 401
    assert client.get("/v2/projects/current", headers=viewer).json()["id"] == str(project)
    asset_page = client.get("/v2/assets?limit=1", headers=viewer).json()
    assert [item["id"] for item in asset_page["assets"]] == [str(asset)]
    assert asset_page["next_after_id"] is None
    assert client.get("/v2/assets", headers=other).json()["assets"] == []
    assert client.get("/v2/assets?preferred_only=true", headers=viewer).json()["assets"] == []

    request = {"request_id": str(uuid4()), "asset_ids": [str(asset)], "policy": "experiment"}
    assert client.post("/v2/processing-runs", headers=viewer, json=request).status_code == 403
    selected_elsewhere = client.post("/v2/processing-runs", headers=other, json=request)
    assert selected_elsewhere.status_code == 422
    accepted = client.post("/v2/processing-runs", headers=manager, json=request)
    assert accepted.status_code == 202, accepted.text
    assert client.post("/v2/processing-runs", headers=manager, json=request).json() == accepted.json()
    assert client.post(
        "/v2/processing-runs", headers=manager, json={**request, "policy": "refresh"},
    ).status_code == 409

    run_id = accepted.json()["id"]
    run_path = f"/v2/processing-runs/{run_id}"
    assert client.get(run_path, headers=other).status_code == 404
    [created] = client.get(run_path, headers=viewer).json()["generations"]
    assert created["completed_at"] is None
    assert created["job_status"] == "queued"
    assert client.post(f"{run_path}/actions/pause", headers=viewer).status_code == 403
    assert client.post(f"{run_path}/actions/pause", headers=manager).json()["affected_jobs"] == 1
    assert client.post(f"{run_path}/actions/resume", headers=manager).json()["affected_jobs"] == 1
    assert _worker(postgres_repo).run_once(stages=[PipelineStage.VERSIONED_ROI_REFINEMENT]) == 1

    [completed] = client.get(run_path, headers=viewer).json()["generations"]
    assert completed["id"] == created["id"]
    assert completed["job_status"] == "succeeded"
    assert completed["completed_at"] is not None
    observations = f"/v2/generations/{completed['id']}/observations"
    assert client.get(observations, headers=other).status_code == 404
    [output] = client.get(observations, headers=viewer).json()["observations"]
    identity = client.get(f"/v2/resolve/{output['id']}", headers=viewer).json()
    assert identity["kind"] == "observation"
    assert client.get(identity["path"], headers=viewer).json() == output
    image_path = f"{identity['path']}/image"
    assert client.get(image_path, headers=other).status_code == 404
    for kind in ("roi", "mask"):
        image = client.get(image_path, headers=viewer, params={"kind": kind})
        assert image.status_code == 200
        assert image.content.startswith(b"\x89PNG\r\n\x1a\n")
        assert image.headers["cache-control"] == "no-store"
    thumbnail = client.get(image_path, headers=viewer, params={"max_edge": 1})
    assert thumbnail.status_code == 200
    assert unpack(">II", thumbnail.content[16:24]) == (1, 1)
    assert client.get(image_path, headers=other, params={"max_edge": 1}).status_code == 404
    assert client.get(image_path, headers=viewer, params={"max_edge": 513}).status_code == 422

    preference = f"/v2/profiles/production/assets/{asset}"
    assert client.get(preference, headers=viewer).json()["revision"] == 0
    promotion = {"generation_id": completed["id"], "expected_revision": 0}
    assert client.put(preference, headers=viewer, json=promotion).status_code == 403
    assert client.put(preference, headers=manager, json=promotion).json()["revision"] == 1
    [preferred_asset] = client.get("/v2/assets?preferred_only=true", headers=viewer).json()["assets"]
    assert preferred_asset["preferred_generation_id"] == completed["id"]
    assert client.get("/v2/assets?preferred_only=true", headers=other).json()["assets"] == []

    label = postgres_repo.create_curation_label(project_id=str(project), name="versioned-api-label")
    annotations_path = f"{identity['path']}/annotations"
    proposal = {"label_id": str(label["id"]), "expected_current_id": None}
    assert client.get(annotations_path, headers=other).status_code == 404
    assert client.post(annotations_path, headers=viewer, json=proposal).status_code == 403
    written = client.post(annotations_path, headers=manager, json=proposal)
    assert written.status_code == 201, written.text
    assert written.json()["actor_user_id"] is not None
    assert written.json()["observation_id"] == output["id"]
    assert client.post(annotations_path, headers=manager, json=proposal).status_code == 409
    assert client.get(annotations_path, headers=viewer).json()["annotations"] == [written.json()]

    verify_path = f"/v2/generations/{completed['id']}/verify-payloads"
    assert client.post(verify_path, headers=viewer).status_code == 403
    assert client.post(verify_path, headers=other).status_code == 404
    integrity = client.post(verify_path, headers=manager)
    assert integrity.status_code == 200, integrity.text
    assert integrity.json()["missing_count"] == integrity.json()["size_conflict_count"] == 0
    assert integrity.json()["present_count"] > 0
