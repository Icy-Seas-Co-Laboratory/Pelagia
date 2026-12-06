"""Collection scope remains one exact Review cohort across read and freeze APIs."""
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes.v2 import router
from Pelagia.domain import PipelineStage
from Pelagia.services.context import AppContext
from Pelagia.storage.review_collections import ReviewCollectionRepository
from test_api_v2 import _authorization
from test_postgres import postgres_repo  # noqa: F401
from test_refinement_generations import _candidate, _worker
from test_review_vocabularies import _headers_for, _selection
from test_review_collections import _members


def test_collection_scope_drives_query_facets_scatter_and_exact_freeze(postgres_repo):
    project, asset, _, record = _candidate(postgres_repo)
    postgres_repo.replace_detections(record.run_id, str(asset), [record, replace(record, roi_index=1, area=2)])
    manager = _authorization(postgres_repo, project, "manager")
    app = FastAPI(); app.include_router(router)
    app.state.context = AppContext(config=postgres_repo.config, repository=postgres_repo)
    client = TestClient(app)
    run = client.post("/v2/processing-runs", headers=manager, json={"request_id": str(uuid4()), "asset_ids": [str(asset)], "policy": "experiment"})
    assert run.status_code == 202
    assert _worker(postgres_repo).run_once(stages=[PipelineStage.VERSIONED_ROI_REFINEMENT]) == 1
    generation = client.get(f"/v2/processing-runs/{run.json()['id']}", headers=manager).json()["generations"][0]
    assert client.put(f"/v2/profiles/production/assets/{asset}", headers=manager, json={"generation_id": generation["id"], "expected_revision": 0}).status_code == 200
    live = client.post("/v2/query/observations", headers=manager, json={"population": "retained"}).json()["observations"]
    assert len(live) == 2
    store = ReviewCollectionRepository(postgres_repo)
    source = store.create(project_id=str(project), name="scoped", actor_user_id=None, actor_username="test")
    target = store.create(project_id=str(project), name="moved", actor_user_id=None, actor_username="test")
    catalog_item=client.get(f"/v2/collections/{source['id']}",headers=manager)
    assert catalog_item.status_code==200 and catalog_item.json()['name']=='scoped'
    assert client.get(f"/v2/collections/{uuid4()}",headers=manager).status_code==404
    other=postgres_repo.create_project(f'other-collection-{uuid4().hex}')
    private=store.create(project_id=str(other['id']),name='Private',actor_user_id=None,actor_username='test')
    assert client.get(f"/v2/collections/{private['id']}",headers=manager).status_code==404
    selected = live[0]["id"]
    with postgres_repo.connect() as connection, connection.cursor() as cursor:
        store.attach_members_in_cursor(cursor, project_id=str(project), collection_id=str(source["id"]), observation_ids=[selected], actor_username="test")
        connection.commit()
    scope = {"population": "retained", "collection_id": str(source["id"])}
    assert [row["id"] for row in client.post("/v2/query/observations", headers=manager, json=scope).json()["observations"]] == [selected]
    assert client.post("/v2/review/taxonomy-facets", headers=manager, json=scope).json()["matching_count"] == 1
    scatter = client.post("/v2/analysis/scatter", headers=manager, json={"scope": scope, "x": "area_px2", "y": "aspect_ratio", "max_points": 10})
    assert scatter.status_code == 200 and scatter.json()["total_observations"] == 1
    frozen = client.post("/v2/selections/observations", headers=manager, json={**scope, "request_id": str(uuid4())})
    assert frozen.status_code == 200 and frozen.json()["member_count"] == 1
    with postgres_repo.connect() as connection, connection.cursor() as cursor:
        assert store.apply_member_in_cursor(cursor, project_id=str(project), collection_id=str(target["id"]), observation_id=selected, action="move", source_collection_id=str(source["id"]), actor_user_id=None, actor_username="test")
        connection.commit()
    item = client.get(f"/v2/selections/{frozen.json()['id']}/items", headers=manager).json()["items"][0]
    assert item["collection_membership_snapshot"] and item["collection_membership_snapshot"][0]["collection_id"] == str(source["id"])
    assert client.post("/v2/query/observations", headers=manager, json=scope).json()["observations"] == []
    # Older selection rows predate collection snapshots; NULL remains honestly
    # unknown rather than being reconstructed from current mutable membership.
    with postgres_repo.connect() as connection:
        connection.execute(f"UPDATE {postgres_repo.schema}.scientific_selection_observations SET collection_membership_snapshot=NULL WHERE selection_id=%s", (frozen.json()["id"],))
        connection.commit()
    assert client.get(f"/v2/selections/{frozen.json()['id']}/items", headers=manager).json()["items"][0]["collection_membership_snapshot"] is None


def test_focused_membership_put_is_compare_and_set_across_two_editors(postgres_repo):
    project, selection = _selection(postgres_repo)
    observation_id = str(_members(postgres_repo, project, selection)[0]["observation_id"])
    store = ReviewCollectionRepository(postgres_repo)
    first = store.create(project_id=project, name="first", actor_user_id=None, actor_username="test")
    second = store.create(project_id=project, name="second", actor_user_id=None, actor_username="test")
    _, editor_one = _headers_for(postgres_repo, project, username=f"editor-one-{uuid4()}", role="editor")
    _, editor_two = _headers_for(postgres_repo, project, username=f"editor-two-{uuid4()}", role="editor")
    app = FastAPI(); app.include_router(router)
    app.state.context = AppContext(config=postgres_repo.config, repository=postgres_repo)
    start = Barrier(2)
    def submit(headers, collection_id):
        with TestClient(app) as client:
            start.wait(timeout=3)
            return client.put(f"/v2/observations/{observation_id}/collections?collection_id={collection_id}", headers=headers, json={"action": "add", "expected_collection_ids": []}).status_code
    with ThreadPoolExecutor(max_workers=2) as executor:
        statuses = list(executor.map(lambda args: submit(*args), [(editor_one, first["id"]), (editor_two, second["id"])]))
    assert sorted(statuses) == [200, 409]
    assert sum(row["roi_count"] for row in store.list(project_id=project) if row["id"] in {first["id"], second["id"]}) == 1


def test_opposing_collection_moves_are_deadlock_bounded_and_keep_counters(postgres_repo):
    project, selection = _selection(postgres_repo)
    observations = [str(item["observation_id"]) for item in _members(postgres_repo, project, selection)]
    store = ReviewCollectionRepository(postgres_repo)
    left = store.create(project_id=project, name="left", actor_user_id=None, actor_username="test")
    right = store.create(project_id=project, name="right", actor_user_id=None, actor_username="test")
    with postgres_repo.connect() as connection, connection.cursor() as cursor:
        store.attach_members_in_cursor(cursor, project_id=project, collection_id=str(left["id"]), observation_ids=[observations[0]], actor_username="test")
        store.attach_members_in_cursor(cursor, project_id=project, collection_id=str(right["id"]), observation_ids=[observations[1]], actor_username="test")
        connection.commit()
    start = Barrier(2)
    def move(observation_id, destination, source):
        with postgres_repo.connect() as connection, connection.cursor() as cursor:
            cursor.execute("SET LOCAL statement_timeout='3s'")
            start.wait(timeout=3)
            changed = store.apply_member_in_cursor(cursor, project_id=project, collection_id=str(destination), observation_id=observation_id, action="move", source_collection_id=str(source), actor_user_id=None, actor_username="test")
            connection.commit(); return changed
    with ThreadPoolExecutor(max_workers=2) as executor:
        changed = list(executor.map(lambda args: move(*args), [(observations[0], right["id"], left["id"]), (observations[1], left["id"], right["id"])]))
    assert changed == [True, True]
    counts = {row["id"]: row["roi_count"] for row in store.list(project_id=project) if row["id"] in {left["id"], right["id"]}}
    assert counts == {left["id"]: 1, right["id"]: 1}
    assert store.observation_collections(project_id=project, observation_id=observations[0])[0]["id"] == right["id"]
    assert store.observation_collections(project_id=project, observation_id=observations[1])[0]["id"] == left["id"]
