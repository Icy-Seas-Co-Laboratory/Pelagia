"""Production recipe completion is discoverable and usable through Review APIs."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes import v2
from test_api_v2 import _authorization
from test_postgres import postgres_repo  # noqa: F401
from test_recipe_observation_projection import _completed_recipe


def test_completed_recipe_is_browsable_inspectable_and_project_scoped(postgres_repo, tmp_path):
    env, job = _completed_recipe(postgres_repo, tmp_path)
    headers = _authorization(postgres_repo, env.project_id, "manager")
    other = postgres_repo.create_project("other-review-project")
    outsider = _authorization(postgres_repo, other["id"], "viewer")
    app = FastAPI()
    app.include_router(v2.router)
    app.state.context = env.context
    client = TestClient(app)
    retained = client.post("/v2/query/observations", headers=headers, json={"population": "retained"})
    assert retained.status_code == 200, retained.text
    rows = retained.json()["observations"]
    assert rows and all(row["asset_id"] == env.asset_id for row in rows)
    preferred = client.post("/v2/query/observations", headers=headers, json={"population": "production"})
    assert preferred.json()["observations"] == rows
    observation = rows[0]
    for kind in ("roi", "mask"):
        path = f"/v2/observations/{observation['id']}/image?kind={kind}"
        rendered = client.get(path, headers=headers)
        assert rendered.status_code == 200, rendered.text
        assert rendered.content.startswith(b"\x89PNG\r\n\x1a\n")
        assert client.get(path, headers=outsider).status_code == 404
    products = client.get(f"/v2/recipe-products/jobs/{job['id']}", headers=headers)
    assert products.status_code == 200, products.text
    assert products.json()["review_generation_id"] == observation["generation_id"]
    assert products.json()["review_complete"] is True
    details = client.get(f"/v2/dashboard/jobs/{job['id']}", headers=headers)
    assert details.status_code == 200, details.text
    assert details.json()["job"]["generation_id"] == observation["generation_id"]
    assert details.json()["job"]["generation_completed_at"]
    assert client.get(f"/v2/dashboard/jobs/{job['id']}", headers=outsider).status_code == 404
