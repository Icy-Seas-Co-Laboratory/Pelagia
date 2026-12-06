"""Project terms are immediately useful without publishing a vocabulary."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes.v2 import router
from Pelagia.services.context import AppContext
from test_api_v2 import _authorization
from test_postgres import postgres_repo  # noqa: F401
from test_review_model_sources import _completed_observations


def test_descriptor_entry_creates_reuses_and_removes_project_terms_with_cas(postgres_repo):
    project, [observation] = _completed_observations(postgres_repo, count=1)
    manager = _authorization(postgres_repo, project, "manager")
    editor = _authorization(postgres_repo, project, "editor")
    viewer = _authorization(postgres_repo, project, "viewer")
    app = FastAPI()
    app.include_router(router)
    app.state.context = AppContext(config=postgres_repo.config, repository=postgres_repo)
    client = TestClient(app)
    url = f"/v2/observations/{observation['id']}/descriptors"
    assert client.get('/v2/descriptors', headers=viewer).json() == {"concepts": []}
    body = {"kind": "target_tag", "names": ["Blurry", "Transparent"], "expected_assertion_ids": []}
    assert client.post(url, headers=viewer, json=body).status_code == 403
    created = client.post(url, headers=editor, json=body)
    assert created.status_code == 200, created.text
    result = created.json()
    assert {tag["name"] for tag in result["tags"]} == {"Blurry", "Transparent"}
    assert len(result["concepts"]) == 2
    assert client.get('/v2/vocabularies', headers=manager).json() == []
    assertion_ids = [tag["id"] for tag in result["tags"]]
    reused = client.post(url, headers=editor, json={**body, "names": ["blurry", "TRANSPARENT"], "expected_assertion_ids": assertion_ids})
    assert reused.status_code == 200, reused.text
    assert {tag["id"] for tag in reused.json()["tags"]} == set(assertion_ids)
    stale = client.post(url, headers=editor, json={**body, "names": ["Never created"]})
    assert stale.status_code == 409, stale.text
    assert len(client.get('/v2/descriptors', headers=viewer).json()["concepts"]) == 2
    tag = result["tags"][0]
    removed = client.put(f"/v2/observations/{observation['id']}/tags", headers=editor,
                         json={"action": "remove", "concept_ids": [tag["concept_id"]], "expected_assertion_ids": assertion_ids})
    assert removed.status_code == 200 and len(removed.json()["tags"]) == 1
    with postgres_repo.connect() as connection:
        revision = connection.execute(
            f"SELECT id,state FROM {postgres_repo.schema}.project_vocabulary_revisions WHERE project_id=%s", (project,),
        ).fetchone()
        assert revision["state"] == "local"
    assert client.post(f"/v2/vocabularies/{revision['id']}/publish", headers=manager).status_code == 409


def test_descriptor_entry_is_project_scoped_and_does_not_create_terms_on_failure(postgres_repo):
    project, [observation] = _completed_observations(postgres_repo, count=1)
    other, _ = _completed_observations(postgres_repo, count=1)
    foreign_editor = _authorization(postgres_repo, other, "editor")
    viewer = _authorization(postgres_repo, other, "viewer")
    app = FastAPI()
    app.include_router(router)
    app.state.context = AppContext(config=postgres_repo.config, repository=postgres_repo)
    client = TestClient(app)
    response = client.post(f"/v2/observations/{observation['id']}/descriptors", headers=foreign_editor,
                           json={"kind": "image_tag", "names": ["Forbidden cross-project term"], "expected_assertion_ids": []})
    assert response.status_code == 404, response.text
    assert client.get('/v2/descriptors', headers=viewer).json()["concepts"] == []
