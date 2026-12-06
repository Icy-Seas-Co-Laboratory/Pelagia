"""Project readers can inspect codecs without acquiring management privileges."""
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes import auth
from Pelagia.api.routes.v2 import router
from Pelagia.services.context import AppContext
from test_api_v2 import _authorization
from test_postgres import postgres_repo  # noqa: F401


def test_storage_configuration_is_readable_scoped_and_preserves_v1_permissions(postgres_repo):
    project = postgres_repo.create_project(f"configuration-{uuid4().hex}")
    other = postgres_repo.create_project(f"configuration-other-{uuid4().hex}")
    postgres_repo.update_project(str(project["id"]), settings={"storage": {
        "roi": {"large_min_pixels": 1234, "private_metadata": "not-a-codec-setting"},
        "credentials": "not-exposed-to-readers", "frame": {"private_metadata": "not-exposed"},
    }})
    postgres_repo.update_project(str(other["id"]), settings={"storage": {"roi": {"large_min_pixels": 5678}}})
    viewer = _authorization(postgres_repo, project["id"], "viewer")
    editor = _authorization(postgres_repo, project["id"], "editor")
    manager = _authorization(postgres_repo, project["id"], "manager")
    other_viewer = _authorization(postgres_repo, other["id"], "viewer")
    app = FastAPI()
    app.state.context = AppContext(config=postgres_repo.config, repository=postgres_repo)
    app.include_router(router)
    app.include_router(auth.projects_router)
    client = TestClient(app)
    path = "/v2/project-settings/storage"
    assert client.get(path).status_code == 401
    for headers in (viewer, editor, manager):
        response = client.get(path, headers=headers)
        assert response.status_code == 200, response.text
        assert response.json()["project_id"] == str(project["id"])
        assert response.json()["configured"] == {"roi": {"large_min_pixels": 1234}}
        assert response.json()["effective"]["roi"]["large_min_pixels"] == 1234
    scoped = client.get(path, headers=other_viewer, params={"project_id": str(project["id"])})
    assert scoped.status_code == 200
    assert scoped.json()["project_id"] == str(other["id"])
    assert scoped.json()["effective"]["roi"]["large_min_pixels"] == 5678

    management_path = f"/projects/{project['id']}/storage-settings"
    for headers in (viewer, editor, other_viewer):
        assert client.get(management_path, headers=headers).status_code == 403
        assert client.patch(management_path, headers=headers, json={"large_roi_min_pixels": 4096}).status_code == 403
    saved = client.patch(management_path, headers=manager, json={"large_roi_min_pixels": 4096})
    assert saved.status_code == 200, saved.text
    assert client.get(path, headers=viewer).json()["effective"]["roi"]["large_min_pixels"] == 4096


def test_postprocessing_configuration_defaults_and_manager_patch(postgres_repo):
    project = postgres_repo.create_project(f"postprocessing-{uuid4().hex}")
    viewer = _authorization(postgres_repo, project["id"], "viewer")
    editor = _authorization(postgres_repo, project["id"], "editor")
    manager = _authorization(postgres_repo, project["id"], "manager")
    app = FastAPI()
    app.state.context = AppContext(config=postgres_repo.config, repository=postgres_repo)
    app.include_router(router)
    client = TestClient(app)
    path = "/v2/project-settings/postprocessing"
    response = client.get(path, headers=viewer)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "project_id": str(project["id"]), "configured": {},
        "effective": {"dimensions": 32, "pca_sample_count": 10_000, "neighbors": 15, "seed": 42},
    }
    for headers in (viewer, editor):
        assert client.patch(path, headers=headers, json={"neighbors": 9}).status_code == 403
    patched = client.patch(path, headers=manager, json={
        "pca_sample_count": 2_000, "neighbors": 9, "seed": 7,
    })
    assert patched.status_code == 200, patched.text
    assert patched.json()["configured"] == {
        "pca_sample_count": 2_000, "neighbors": 9, "seed": 7,
    }
    assert patched.json()["effective"] == {
        "dimensions": 32, "pca_sample_count": 2_000, "neighbors": 9, "seed": 7,
    }
    assert client.patch(path, headers=manager, json={}).status_code == 422
    assert client.patch(path, headers=manager, json={"dimensions": 16}).status_code == 422
    assert client.patch(path, headers=manager, json={"pca_sample_count": 32}).status_code == 422
    assert client.patch(
        path, headers=manager, json={"pca_sample_count": 1_000_001},
    ).status_code == 422
    assert client.patch(path, headers=manager, json={"neighbors": True}).status_code == 422
