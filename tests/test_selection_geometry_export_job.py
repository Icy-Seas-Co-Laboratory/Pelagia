"""Frozen selection geometry uses the durable export worker for large workflows."""

import csv
import io
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes.v2 import router
from Pelagia.domain import PipelineStage
from Pelagia.services.context import AppContext
from test_api_v2 import _authorization
from test_postgres import postgres_repo  # noqa: F401
from test_refinement_generations import _candidate, _worker
from test_selection_products import _published


def test_selection_geometry_export_is_owner_scoped_idempotent_and_queued(postgres_repo):
    project, asset, _, _ = _candidate(postgres_repo)
    owner = _authorization(postgres_repo, project, "editor")
    other = _authorization(postgres_repo, project, "editor")
    app = FastAPI()
    app.include_router(router)
    app.state.context = AppContext(config=postgres_repo.config, repository=postgres_repo)
    client = TestClient(app)
    generation = _published(client, postgres_repo, owner, asset)
    frozen = client.post("/v2/selections/observations", headers=owner, json={
        "request_id": str(uuid4()), "generation_id": generation["id"],
    }).json()
    request_id = str(uuid4())
    route = f"/v2/selections/{frozen['id']}/geometry-exports"
    submitted = client.post(route, headers=owner, json={"request_id": request_id})
    assert submitted.status_code == 202, submitted.text
    repeated = client.post(route, headers=owner, json={"request_id": request_id})
    assert repeated.status_code == 202, repeated.text
    assert repeated.json()["disposition"] == "existing"
    assert repeated.json()["export"]["id"] == submitted.json()["export"]["id"]
    assert repeated.json()["job"]["id"] == submitted.json()["job"]["id"]
    assert client.post(
        route, headers=other, json={"request_id": str(uuid4())},
    ).status_code == 404

    assert _worker(postgres_repo).run_once(stages=[PipelineStage.EXPORT_BUNDLE]) == 1
    artifact = postgres_repo.get_export_artifact(
        submitted.json()["export"]["id"], project_id=str(project),
    )
    assert artifact["status"] == "succeeded"
    path = Path(artifact["artifact_path"])
    assert path.is_file()
    assert path.name == f"{artifact['id']}.zip"
    with ZipFile(path) as archive:
        rows = list(csv.DictReader(io.StringIO(archive.read("observations.csv").decode())))
    assert len(rows) == frozen["member_count"] == 1
