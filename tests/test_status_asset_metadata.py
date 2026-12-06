from __future__ import annotations

import json
from uuid import uuid4

from test_postgres import postgres_repo  # noqa: F401 -- isolated PostgreSQL schema
from test_v2_dashboard import _asset, _authorization, _client


def test_status_asset_metadata_rejects_viewer_oversize_and_cross_project_atomically(postgres_repo):
    project = postgres_repo.create_project(f"status-metadata-{uuid4()}")
    other = postgres_repo.create_project(f"status-metadata-other-{uuid4()}")
    manager = _authorization(postgres_repo, project["id"])
    viewer = _authorization(postgres_repo, project["id"], role="viewer")
    client = _client(postgres_repo)
    _, local, _ = _asset(postgres_repo, project["id"], collection="local")
    _, foreign, _ = _asset(postgres_repo, other["id"], collection="private")
    change = {
        "asset_ids": [local],
        "collections": {"operation": "add", "values": ["survey"]},
    }
    assert client.patch("/v2/dashboard/assets/metadata", headers=viewer, json=change).status_code == 403
    assert client.patch(
        "/v2/dashboard/assets/metadata",
        headers=manager,
        json={**change, "asset_ids": [str(uuid4()) for _ in range(251)]},
    ).status_code == 422
    response = client.patch(
        "/v2/dashboard/assets/metadata",
        headers=manager,
        json={**change, "asset_ids": [local, foreign]},
    )
    assert response.status_code == 404
    assert postgres_repo.get_asset(local, project_id=str(project["id"]))["collections"] == ["local"]
    assert postgres_repo.list_logs(
        project_id=str(project["id"]), asset_id=local,
        event_type="asset.metadata_updated", limit=10,
    ) == []


def test_status_asset_metadata_mirrors_collections_replay_and_preserves_finalized_science(postgres_repo):
    project = postgres_repo.create_project(f"status-metadata-finalized-{uuid4()}")
    manager = _authorization(postgres_repo, project["id"])
    client = _client(postgres_repo)
    run_id, asset_id, frame_id = _asset(
        postgres_repo, project["id"], collection="existing", filename="source.avi"
    )
    registration = {
        "input": {"collections": ["existing"]},
        "response": {"preview": {"collections": ["existing"]}},
    }
    with postgres_repo.connect() as connection:
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.runs
            SET metadata=%s::jsonb WHERE id=%s AND project_id=%s""",
            (json.dumps({"source_registration": registration}), run_id, project["id"]),
        )
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.raw_assets
            SET metadata=%s::jsonb WHERE id=%s AND project_id=%s""",
            (json.dumps({
                "collections": ["existing"],
                "source_scan_mode": "area_scan",
                "source_foreground_polarity": "dark",
                "user_metadata": {"existing_note": "keep"},
            }), asset_id, project["id"]),
        )
        connection.execute(
            f"""INSERT INTO {postgres_repo.schema}.frame_processing_status
            (project_id, frame_id, asset_id, run_id, frame_index, collections)
            VALUES (%s,%s,%s,%s,0,%s)""",
            (project["id"], frame_id, asset_id, run_id, ["existing"]),
        )
        connection.commit()

    response = client.patch(
        "/v2/dashboard/assets/metadata",
        headers=manager,
        json={
            "asset_ids": [asset_id],
            "collections": {"operation": "add", "values": ["training"]},
            "metadata": {"set": {"operator_note": "reviewed"}},
        },
    )
    assert response.status_code == 200, response.text
    with postgres_repo.connect() as connection:
        asset = connection.execute(
            f"SELECT collections, metadata FROM {postgres_repo.schema}.raw_assets WHERE id=%s",
            (asset_id,),
        ).fetchone()
        frame = connection.execute(
            f"SELECT collections FROM {postgres_repo.schema}.frame_processing_status "
            "WHERE project_id=%s AND frame_id=%s",
            (project["id"], frame_id),
        ).fetchone()
        run = connection.execute(
            f"SELECT metadata FROM {postgres_repo.schema}.runs WHERE id=%s", (run_id,)
        ).fetchone()
        lifecycle = connection.execute(
            f"SELECT state FROM {postgres_repo.schema}.project_asset_lifecycle WHERE project_id=%s",
            (project["id"],),
        ).fetchone()
    assert asset["collections"] == ["existing", "training"]
    assert frame["collections"] == ["existing", "training"]
    assert run["metadata"]["source_registration"]["input"]["collections"] == ["existing", "training"]
    assert run["metadata"]["source_registration"]["response"]["preview"]["collections"] == ["existing", "training"]
    assert asset["metadata"]["user_metadata"] == {
        "existing_note": "keep", "operator_note": "reviewed"
    }
    assert asset["metadata"]["source_scan_mode"] == "area_scan"
    assert asset["metadata"]["source_foreground_polarity"] == "dark"
    assert lifecycle["state"] == "open"
    [event] = postgres_repo.list_logs(
        project_id=str(project["id"]), asset_id=asset_id,
        event_type="asset.metadata_updated", limit=10,
    )
    assert event["payload"]["actor_username"]
    assert event["payload"]["changes"] == {
        "collections": {"old": ["existing"], "new": ["existing", "training"]},
        "metadata": {"operator_note": {"old": None, "new": "reviewed"}},
    }

    no_op = client.patch(
        "/v2/dashboard/assets/metadata",
        headers=manager,
        json={
            "asset_ids": [asset_id],
            "collections": {"operation": "add", "values": ["training"]},
            "metadata": {"set": {"operator_note": "reviewed"}},
        },
    )
    assert no_op.status_code == 200
    assert no_op.json()["updated_count"] == 0
    assert no_op.json()["items"][0]["changed"] is False
    assert len(postgres_repo.list_logs(
        project_id=str(project["id"]), asset_id=asset_id,
        event_type="asset.metadata_updated", limit=10,
    )) == 1

    scientific = client.patch(
        "/v2/dashboard/assets/metadata",
        headers=manager,
        json={
            "asset_ids": [asset_id],
            "metadata": {"set": {"source_foreground_polarity": "bright"}},
        },
    )
    assert scientific.status_code == 422
    unchanged = postgres_repo.get_asset(asset_id, project_id=str(project["id"]))
    assert unchanged["metadata"]["source_foreground_polarity"] == "dark"

    with postgres_repo.connect() as connection:
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.project_asset_lifecycle
            SET state='finalized', revision=revision+1 WHERE project_id=%s""",
            (project["id"],),
        )
        connection.commit()
    frozen_page = client.get("/v2/dashboard/progress?group_by=asset", headers=manager)
    assert frozen_page.status_code == 200
    assert frozen_page.json()["asset_metadata_editable"] is False
    assert frozen_page.json()["asset_lifecycle_state"] == "finalized"
    assert all(not column["editable"] for column in frozen_page.json()["column_catalog"])
    finalized_edit = client.patch(
        "/v2/dashboard/assets/metadata",
        headers=manager,
        json={
            "asset_ids": [asset_id],
            "collections": {"operation": "add", "values": ["after-finalize"]},
        },
    )
    assert finalized_edit.status_code == 409
    assert postgres_repo.get_asset(asset_id, project_id=str(project["id"]))["collections"] == [
        "existing", "training"
    ]


def test_status_asset_progress_exposes_only_safe_source_metadata_and_column_contract(postgres_repo):
    project = postgres_repo.create_project(f"status-columns-{uuid4()}")
    viewer = _authorization(postgres_repo, project["id"], role="viewer")
    client = _client(postgres_repo)
    _, asset_id, _ = _asset(postgres_repo, project["id"], filename="source.avi")
    with postgres_repo.connect() as connection:
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.raw_assets
            SET metadata=%s::jsonb WHERE id=%s""",
            (json.dumps({
                "station": "A01", "internal_secret": "hidden",
                "user_metadata": {"deployment": "glider-4"},
            }), asset_id),
        )
        connection.commit()
    response = client.get("/v2/dashboard/progress?group_by=asset", headers=viewer)
    assert response.status_code == 200, response.text
    item = next(row for row in response.json()["items"] if row["id"] == asset_id)
    assert item["source_metadata"] == {"station": "A01"}
    assert item["user_metadata"] == {"deployment": "glider-4"}
    columns = {column["id"]: column for column in response.json()["column_catalog"]}
    assert columns["storage.checksum"]["editable"] is False
    assert columns["metadata.deployment"]["field"] == "user_metadata.deployment"
    assert columns["metadata.deployment"]["editable"] is True


def test_asset_source_frame_count_uses_recorded_total_not_stored_frame_count(postgres_repo):
    project = postgres_repo.create_project(f'status-source-count-{uuid4()}')
    headers = _authorization(postgres_repo, project['id'], role='viewer')
    _, asset_id, _ = _asset(postgres_repo, project['id'])
    client = _client(postgres_repo)
    with postgres_repo.connect() as connection:
        connection.execute(f'''UPDATE {postgres_repo.schema}.raw_assets
            SET metadata=jsonb_build_object('source_frame_count',1014) WHERE id=%s''', (asset_id,))
        connection.commit()
    [item] = client.get('/v2/dashboard/progress?group_by=asset', headers=headers).json()['items']
    assert item['registered_frame_count'] == 1014  # fixture has only one stored frame
    with postgres_repo.connect() as connection:
        connection.execute(f"UPDATE {postgres_repo.schema}.raw_assets SET metadata='{{}}'::jsonb WHERE id=%s", (asset_id,))
        connection.commit()
    [unknown] = client.get('/v2/dashboard/progress?group_by=asset', headers=headers).json()['items']
    assert unknown['registered_frame_count'] is None
    with postgres_repo.connect() as connection:
        connection.execute(f"UPDATE {postgres_repo.schema}.raw_assets SET kind='image' WHERE id=%s", (asset_id,))
        connection.commit()
    [image] = client.get('/v2/dashboard/progress?group_by=asset', headers=headers).json()['items']
    assert image['registered_frame_count'] == 1
