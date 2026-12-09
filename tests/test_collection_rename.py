"""Stable collection renames must preserve scientific records and v1 source tags."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes.v2 import router
from Pelagia.services.context import AppContext
from Pelagia.storage.review_collections import CollectionRenameConflict, ReviewCollectionRepository
from test_api_v2 import _authorization
from test_postgres import postgres_repo  # noqa: F401
from test_review_collections import _members
from test_review_vocabularies import _selection


def _create(store, project, name):
    return store.create(project_id=project, name=name, actor_user_id=None, actor_username="rename-test")


def test_rename_preserves_roi_identity_and_updates_active_and_archived_source_tags(postgres_repo):
    repo = postgres_repo
    project, selection = _selection(repo)
    other = str(repo.create_project(f"other-rename-{uuid4().hex}")["id"])
    store = ReviewCollectionRepository(repo)
    collection = _create(store, project, "Survey")
    _create(store, other, "Survey")
    ids = [str(item["observation_id"]) for item in _members(repo, project, selection)]
    with repo.connect() as connection, connection.cursor() as cursor:
        cursor.execute(f"UPDATE {repo.schema}.raw_assets SET collections=ARRAY['Survey','untouched'] WHERE project_id=%s", (project,))
        cursor.execute(f"""INSERT INTO {repo.schema}.raw_assets
            (id,project_id,run_id,filename,path,kind,checksum,size_bytes,collections,media_count,metadata)
            SELECT %s,project_id,run_id,filename||'-archived',path,kind,checksum,size_bytes,collections,media_count,
                   metadata || '{{"asset_archive":{{"reason":"fixture"}}}}'::jsonb
            FROM {repo.schema}.raw_assets WHERE project_id=%s LIMIT 1""", (uuid4(), project))
        store.attach_members_in_cursor(cursor, project_id=project, collection_id=str(collection["id"]), observation_ids=ids)
        cursor.execute(f"SELECT to_jsonb(roi) AS value FROM {repo.schema}.versioned_refined_rois roi WHERE project_id=%s ORDER BY id", (project,))
        before_rois = cursor.fetchall()
        cursor.execute(f"SELECT * FROM {repo.schema}.review_collection_members WHERE collection_id=%s ORDER BY position", (collection["id"],))
        before_members = cursor.fetchall()
        connection.commit()

    before = store.get(project_id=project, collection_id=str(collection["id"]))
    renamed = store.rename(project_id=project, collection_id=str(collection["id"]), expected_name="Survey", name="  Training set  ")
    assert renamed == {**before, "name": "Training set"}
    assert store.get(project_id=other, collection_id=str(collection["id"])) is None
    assert {row["name"] for row in store.list(project_id=project)} == {"Training set", "untouched"}
    assert [row["name"] for row in store.list(project_id=other)] == ["Survey"]
    with repo.connect() as connection:
        assets = connection.execute(f"SELECT collections FROM {repo.schema}.raw_assets WHERE project_id=%s", (project,)).fetchall()
        assert len(assets) == 2
        assert all(row["collections"] == ["Training set", "untouched"] for row in assets)
        assert connection.execute(f"SELECT to_jsonb(roi) AS value FROM {repo.schema}.versioned_refined_rois roi WHERE project_id=%s ORDER BY id", (project,)).fetchall() == before_rois
        assert connection.execute(f"SELECT * FROM {repo.schema}.review_collection_members WHERE collection_id=%s ORDER BY position", (collection["id"],)).fetchall() == before_members


def test_stale_and_colliding_names_leave_catalog_unchanged(postgres_repo):
    project = str(postgres_repo.create_project(f"rename-conflict-{uuid4().hex}")["id"])
    store = ReviewCollectionRepository(postgres_repo)
    first = _create(store, project, "First")
    _create(store, project, "Taken")
    for expected, name in [("Stale", "New"), ("First", "tAkEn")]:
        with pytest.raises(CollectionRenameConflict):
            store.rename(project_id=project, collection_id=str(first["id"]), expected_name=expected, name=name)
        assert store.get(project_id=project, collection_id=str(first["id"]))["name"] == "First"


def test_reusing_a_name_does_not_implicitly_rename_or_hide_legacy_assets(postgres_repo):
    from test_incremental_processing_submissions import _project_with_frames

    project, asset = _project_with_frames(postgres_repo, count=1)
    with postgres_repo.connect() as connection:
        connection.execute(f"UPDATE {postgres_repo.schema}.raw_assets SET collections=ARRAY['Survey'] WHERE id=%s", (asset,))
        connection.commit()
    store = ReviewCollectionRepository(postgres_repo)
    [before] = store.list(project_id=project)
    reused = _create(store, project, "survey")
    assert reused["id"] == before["id"]
    assert reused["name"] == "Survey"
    [after] = store.list(project_id=project)
    assert after["name"] == "Survey" and after["asset_count"] == 1


def test_concurrent_renames_to_same_name_have_one_winner(postgres_repo):
    project = str(postgres_repo.create_project(f"rename-race-{uuid4().hex}")["id"])
    store = ReviewCollectionRepository(postgres_repo)
    rows = [_create(store, project, name) for name in ["First", "Second"]]
    ready = Barrier(2)

    def rename(row):
        ready.wait(timeout=10)
        try:
            return store.rename(project_id=project, collection_id=str(row["id"]), expected_name=row["name"], name="Winner")["name"]
        except CollectionRenameConflict:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as executor:
        assert sorted(executor.map(rename, rows)) == ["Winner", "conflict"]
    assert len(store.list(project_id=project)) == 2


def test_rename_api_enforces_project_editor_access_and_conflicts(postgres_repo):
    repo = postgres_repo
    project = str(repo.create_project(f"rename-api-{uuid4().hex}")["id"])
    other = str(repo.create_project(f"rename-api-other-{uuid4().hex}")["id"])
    collection = _create(ReviewCollectionRepository(repo), project, "Original")
    app = FastAPI()
    app.include_router(router)
    app.state.context = AppContext(config=repo.config, repository=repo)
    client = TestClient(app)
    path = f'/v2/collections/{collection["id"]}'
    body = {"expected_name": "Original", "name": "Renamed"}
    assert client.patch(path, headers=_authorization(repo, project, "viewer"), json=body).status_code == 403
    assert client.patch(path, headers=_authorization(repo, other, "editor"), json=body).status_code == 404
    headers = _authorization(repo, project, "editor")
    response = client.patch(path, headers=headers, json=body)
    assert response.status_code == 200, response.text
    assert response.json()["id"] == str(collection["id"])
    assert response.json()["name"] == "Renamed"
    assert client.patch(path, headers=headers, json=body).status_code == 409
    assert client.patch(path, headers=headers, json={"expected_name": "Renamed", "name": " "}).status_code == 422
    delete_body = {"expected_name": "Renamed"}
    assert client.request("DELETE", path, headers=_authorization(repo, project, "viewer"), json=delete_body).status_code == 403
    assert client.request("DELETE", path, headers=_authorization(repo, other, "editor"), json=delete_body).status_code == 404
    assert client.request("DELETE", path, headers=headers, json={"expected_name": "stale"}).status_code == 409
    assert client.request("DELETE", path, headers=headers, json=delete_body).status_code == 200
    assert client.get(path, headers=headers).status_code == 404
