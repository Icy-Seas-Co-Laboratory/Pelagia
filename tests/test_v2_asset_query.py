"""Complete-population querying for the Process asset browser."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes.v2 import router
from Pelagia.domain import AssetKind, PlannedRun, RawAssetManifest, RunManifest
from Pelagia.services.context import AppContext
from test_api_v2 import _authorization
from test_postgres import postgres_repo  # noqa: F401 -- shared isolated PostgreSQL fixture


def _client(repository) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.state.context = AppContext(config=repository.config, repository=repository)
    return TestClient(app)


def _assets(repository, project: dict, *, count: int, id_offset: int = 0) -> tuple[str, list[str]]:
    run_id = str(uuid4())
    asset_ids = [str(UUID(int=id_offset + index + 1)) for index in range(count)]
    manifests = []
    for index, asset_id in enumerate(asset_ids):
        kind = AssetKind.VIDEO if index % 3 == 0 else AssetKind.IMAGE
        filename = "rare-diatom-off-page.tif" if index == count - 1 else f"ordinary-source-{index:03d}.tif"
        collections = ["NGA 2026", "deep survey"] if index == count - 1 else ["routine"]
        manifests.append(RawAssetManifest(
            asset_id=asset_id,
            filename=filename,
            path=f"/scientific-fixture/{project['project_key']}/{filename}",
            kind=kind,
            size_bytes=1_000 + index,
            checksum=f"sha256:{index:064x}",
            collections=collections,
        ))
    repository.register_planned_run(
        PlannedRun(manifest=RunManifest(
            run_id=run_id,
            run_key=f"asset-query-{uuid4().hex}",
            instrument="query-fixture",
            source_path="/scientific-fixture",
            source_type="mixed",
            created_at=datetime.now(timezone.utc),
            metadata={"project_id": str(project["id"])},
            assets=manifests,
        )),
        project_id=str(project["id"]),
    )
    return run_id, asset_ids


def test_asset_header_order_is_global_and_keyset_pages_preserve_ties(postgres_repo):
    project = postgres_repo.create_project(f"asset-sort-{uuid4().hex}")
    other = postgres_repo.create_project(f"asset-sort-other-{uuid4().hex}")
    _, identifiers = _assets(postgres_repo, project, count=60)
    _, foreign = _assets(postgres_repo, other, count=1, id_offset=10_000)
    client, headers = _client(postgres_repo), _authorization(postgres_repo, project['id'], 'viewer')
    for sort, direction, expected in [('size', 'desc', list(reversed(identifiers))), ('size', 'asc', identifiers)]:
        received = []
        params = {'sort': sort, 'direction': direction, 'limit': 7}
        while True:
            response = client.get('/v2/assets', headers=headers, params=params)
            assert response.status_code == 200, response.text
            page = response.json()
            received.extend(asset['id'] for asset in page['assets'])
            assert page['matching_count'] == 60
            if not page['next_after_id']:
                break
            params['after_id'] = page['next_after_id']
        assert received == expected
    name_order = client.get('/v2/assets', headers=headers, params={'sort': 'filename', 'direction': 'desc', 'limit': 7}).json()
    assert name_order['assets'][0]['id'] == identifiers[-1]
    with postgres_repo.connect() as connection:
        connection.execute(f"UPDATE {postgres_repo.schema}.raw_assets SET size_bytes=42 WHERE project_id=%s", (project['id'],))
        connection.commit()
    first = client.get('/v2/assets', headers=headers, params={'sort': 'size', 'direction': 'desc', 'limit': 7}).json()
    second = client.get('/v2/assets', headers=headers, params={'sort': 'size', 'direction': 'desc', 'limit': 7, 'after_id': first['next_after_id']}).json()
    assert [asset['id'] for asset in first['assets'] + second['assets']] == list(reversed(identifiers))[:14]
    assert client.get('/v2/assets', headers=headers, params={'sort': 'size', 'after_id': foreign[0]}).status_code == 422
    assert client.get('/v2/assets', headers=headers, params={'sort': 'drop table'}).status_code == 422


def test_asset_frame_order_uses_recorded_media_and_keeps_unknowns_last(postgres_repo):
    import json
    project = postgres_repo.create_project(f"asset-frame-sort-{uuid4().hex}")
    _, identifiers = _assets(postgres_repo, project, count=16)
    with postgres_repo.connect() as connection:
        for index, metadata in [(0, {'source_frame_count': 9}), (3, {'source_frame_count': 9}),
                                (6, {'source_frame_count': 'invalid', 'opencv_source_frame_count': 3}),
                                (9, {'source_frame_count': 0, 'opencv_source_frame_count': 2}),
                                (15, {'source_frame_count': 200.0})]:
            connection.execute(f"UPDATE {postgres_repo.schema}.raw_assets SET metadata=%s::jsonb WHERE id=%s AND project_id=%s",
                               (json.dumps(metadata), identifiers[index], project['id']))
        connection.commit()
    client, headers = _client(postgres_repo), _authorization(postgres_repo, project['id'], 'viewer')
    for direction in ['asc', 'desc']:
        response = client.get('/v2/assets', headers=headers, params={'sort': 'frames', 'direction': direction, 'limit': 250})
        assert response.status_code == 200, response.text
        assets = response.json()['assets']
        assert assets[-1]['id'] == identifiers[12] and assets[-1]['media']['frame_count'] is None
        if direction == 'desc':
            assert [row['id'] for row in assets[:4]] == [identifiers[15], identifiers[3], identifiers[0], identifiers[6]]


def test_asset_query_searches_off_page_with_exact_count_facets_and_project_scope(postgres_repo):
    project = postgres_repo.create_project(f"asset-query-{uuid4().hex}")
    other = postgres_repo.create_project(f"asset-query-other-{uuid4().hex}")
    run_id, asset_ids = _assets(postgres_repo, project, count=60)
    _assets(postgres_repo, other, count=1, id_offset=10_000)
    headers = _authorization(postgres_repo, project["id"], "viewer")
    client = _client(postgres_repo)

    first_page = client.get("/v2/assets?limit=50", headers=headers)
    assert first_page.status_code == 200, first_page.text
    assert len(first_page.json()["assets"]) == 50
    assert asset_ids[-1] not in {asset["id"] for asset in first_page.json()["assets"]}
    assert first_page.json()["next_after_id"] == asset_ids[49]
    assert first_page.json()["matching_count"] == 60
    assert first_page.json()["facets"]["kinds"] == [
        {"kind": "image", "count": 40},
        {"kind": "video", "count": 20},
    ]

    off_page = client.get("/v2/assets", headers=headers, params={"search": "rare-diatom"})
    assert off_page.status_code == 200, off_page.text
    assert [asset["id"] for asset in off_page.json()["assets"]] == [asset_ids[-1]]
    assert off_page.json()["matching_count"] == 1
    assert off_page.json()["facets"]["kinds"] == [{"kind": "image", "count": 1}]

    by_collection = client.get("/v2/assets", headers=headers, params={"search": "NGA 2026"}).json()
    assert [asset["id"] for asset in by_collection["assets"]] == [asset_ids[-1]]
    by_asset_id = client.get("/v2/assets", headers=headers, params={"search": asset_ids[-1]}).json()
    assert [asset["id"] for asset in by_asset_id["assets"]] == [asset_ids[-1]]
    by_run_id = client.get("/v2/assets", headers=headers, params={"search": run_id, "limit": 1}).json()
    assert by_run_id["matching_count"] == 60
    assert len(by_run_id["assets"]) == 1

    other_headers = _authorization(postgres_repo, other["id"], "viewer")
    assert client.get("/v2/assets", headers=other_headers, params={"search": "rare-diatom"}).json()["matching_count"] == 1
    assert client.get("/v2/assets", headers=headers, params={"search": "rare-diatom"}).json()["matching_count"] == 1


def test_asset_kind_filter_has_stable_cursor_pages_and_search_scoped_facets(postgres_repo):
    project = postgres_repo.create_project(f"asset-kind-query-{uuid4().hex}")
    _, asset_ids = _assets(postgres_repo, project, count=60, id_offset=20_000)
    headers = _authorization(postgres_repo, project["id"], "viewer")
    client = _client(postgres_repo)

    collected: list[str] = []
    after_id = None
    while True:
        params = {"kind": "video", "limit": 7}
        if after_id is not None:
            params["after_id"] = after_id
        response = client.get("/v2/assets", headers=headers, params=params)
        assert response.status_code == 200, response.text
        page = response.json()
        assert page["matching_count"] == 20
        assert page["facets"]["kinds"] == [
            {"kind": "image", "count": 40},
            {"kind": "video", "count": 20},
        ]
        assert all(asset["kind"] == "video" for asset in page["assets"])
        collected.extend(asset["id"] for asset in page["assets"])
        after_id = page["next_after_id"]
        if after_id is None:
            break

    assert collected == [asset_id for index, asset_id in enumerate(asset_ids) if index % 3 == 0]
    assert len(collected) == len(set(collected)) == 20
    assert client.get("/v2/assets", headers=headers, params={"kind": "unsupported"}).status_code == 422
