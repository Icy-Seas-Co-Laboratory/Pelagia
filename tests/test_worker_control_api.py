from dataclasses import replace
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes import v2
from Pelagia.config import AdministrationConfig
from Pelagia.services.context import AppContext
from test_administration_api import _authorization
from test_postgres import postgres_repo


def test_worker_controls_require_system_admin_and_local_spawn_opt_in(postgres_repo, tmp_path):
    config = replace(postgres_repo.config, administration=AdministrationConfig(state_directory=tmp_path))
    app = FastAPI(); app.include_router(v2.router)
    app.state.context = AppContext(config=config, repository=postgres_repo)
    client = TestClient(app)
    project = postgres_repo.create_project(f"worker-api-{uuid4().hex}")
    admin = _authorization(postgres_repo, project, role="admin", is_admin=True)
    manager = _authorization(postgres_repo, project, role="manager")
    url = "/v2/administration/workers"
    assert client.get(url).status_code == 401
    assert client.get(url, headers=manager).status_code == 403
    assert client.post(url + "/start", headers=manager, json={"profile": "cpu", "request_id": str(uuid4())}).status_code == 403
    assert client.post(url + "/anything/stop", headers=manager).status_code == 403
    overview = client.get(url, headers=admin)
    assert overview.status_code == 200, overview.text
    assert overview.json()["control_enabled"] is False
    assert {profile["id"] for profile in overview.json()["profiles"]} == {"cpu", "ml"}
    assert client.post(url + "/start", headers=admin, json={"profile": "cpu", "request_id": str(uuid4())}).status_code == 409
    assert client.post(url + "/start", headers=admin, json={"profile": "shell", "request_id": str(uuid4())}).status_code == 422
    assert client.post(url + "/start", headers=admin, json={"profile": "cpu", "request_id": str(uuid4()), "command": "echo forbidden"}).status_code == 422
    postgres_repo.touch_worker("external-api-worker", status="idle", capabilities=["segment"])
    stopped = client.post(url + "/external-api-worker/stop", headers=admin, json={"reason": "Scheduled maintenance"})
    assert stopped.status_code == 202, stopped.text
    session = postgres_repo.get_worker_session("external-api-worker")
    assert session["shutdown_requested"] is True
    assert session["metadata"]["shutdown_actor_id"]
