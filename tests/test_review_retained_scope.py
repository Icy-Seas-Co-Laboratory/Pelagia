"""Retained browse, analysis and frozen membership use one scientific scope."""

from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes.v2 import router
from Pelagia.domain import PipelineStage
from Pelagia.services.context import AppContext
from test_api_v2 import _authorization
from test_postgres import postgres_repo  # noqa: F401
from test_refinement_generations import _candidate, _worker


def test_retained_scope_includes_unpreferred_generations_and_freezes_exact_members(postgres_repo):
    project, asset, _, _ = _candidate(postgres_repo)
    editor = _authorization(postgres_repo, project, "manager")
    app = FastAPI()
    app.include_router(router)
    app.state.context = AppContext(config=postgres_repo.config, repository=postgres_repo)
    client = TestClient(app)
    generations = []
    for _ in range(2):
        accepted = client.post("/v2/processing-runs", headers=editor, json={
            "request_id": str(uuid4()), "asset_ids": [str(asset)], "policy": "experiment",
        })
        assert accepted.status_code == 202, accepted.text
        assert _worker(postgres_repo).run_once(stages=[PipelineStage.VERSIONED_ROI_REFINEMENT]) == 1
        [generation] = client.get(f"/v2/processing-runs/{accepted.json()['id']}", headers=editor).json()["generations"]
        generations.append(generation)

    assert client.post("/v2/query/observations", headers=editor, json={}).json()["observations"] == []
    retained = client.post("/v2/query/observations", headers=editor, json={"population": "retained"})
    assert retained.status_code == 200, retained.text
    observations = retained.json()["observations"]
    assert {row["generation_id"] for row in observations} == {row["id"] for row in generations}
    assert len(observations) == 2

    promoted = client.put(f"/v2/profiles/production/assets/{asset}", headers=editor, json={
        "generation_id": generations[0]["id"], "expected_revision": 0,
    })
    assert promoted.status_code == 200, promoted.text
    production = client.post("/v2/query/observations", headers=editor, json={"population": "production"}).json()
    assert len(production["observations"]) == 1
    assert production["observations"][0]["generation_id"] == generations[0]["id"]

    page = client.post("/v2/query/observations", headers=editor, json={"population": "retained", "limit": 1}).json()
    assert page["next_cursor"]
    assert client.post("/v2/query/observations", headers=editor, json={
        "population": "production", "cursor": page["next_cursor"],
    }).status_code == 422
    request = {"population": "retained", "request_id": str(uuid4())}
    frozen = client.post("/v2/selections/observations", headers=editor, json=request)
    assert frozen.status_code == 200, frozen.text
    assert frozen.json()["member_count"] == 2
    assert frozen.json()["scope"]["population"] == "retained"
    assert client.post("/v2/selections/observations", headers=editor, json=request).json()["id"] == frozen.json()["id"]
    analysis = client.post("/v2/analysis/scatter", headers=editor, json={
        "scope": {"population": "retained"}, "x": "area_px2", "y": "aspect_ratio", "max_points": 10,
    })
    assert analysis.status_code == 200, analysis.text
    assert analysis.json()["total_observations"] == 2

    # Partial generations remain exact-scope history, never completed-retained results.
    with postgres_repo.connect() as connection:
        connection.execute(
            f"UPDATE {postgres_repo.schema}.refinement_generations SET completed_at=NULL WHERE id=%s",
            (generations[1]["id"],),
        )
        connection.commit()
    assert len(client.post("/v2/query/observations", headers=editor, json={"population": "retained"}).json()["observations"]) == 1
    assert len(client.post("/v2/query/observations", headers=editor, json={"generation_id": generations[1]["id"], "population": "retained"}).json()["observations"]) == 1
    # Frozen membership survives later changes to live scope and preference.
    assert client.get(f"/v2/selections/{frozen.json()['id']}", headers=editor).json()["member_count"] == 2
