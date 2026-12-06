from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes import v2_media_browser


def test_collection_source_frames_are_bounded_and_keep_member_then_frame_order(monkeypatch):
    project_id, collection_id = uuid4(), uuid4()

    class Repository:
        pass

    calls = []
    class Members:
        def __init__(self, repository):
            assert isinstance(repository, Repository)
        def list_source_frames(self, *, project_id, collection_id, offset, limit):
            calls.append((project_id, collection_id, offset, limit))
            return [
                {"position": 0, "asset_id": uuid4(), "asset_filename": "first.avi", "frame_index": 0},
                {"position": 1, "asset_id": uuid4(), "asset_filename": "first.avi", "frame_index": 1},
                {"position": 2, "asset_id": uuid4(), "asset_filename": "first.avi", "frame_index": 2},
            ]
        def source_frame_count(self, *, project_id, collection_id):
            assert project_id == str(project_id_) and collection_id == str(collection_id_)
            return 3

    project_id_, collection_id_ = project_id, collection_id
    monkeypatch.setattr(v2_media_browser, "ReviewCollectionRepository", Members)
    monkeypatch.setattr(v2_media_browser, "require_project_read", lambda request: SimpleNamespace(project_id=project_id))
    app = FastAPI()
    app.state.context = SimpleNamespace(repository=Repository())
    app.include_router(v2_media_browser.router, prefix="/v2")

    response = TestClient(app).get(f"/v2/media-browser/collections/{collection_id}/frames?limit=3")

    assert response.status_code == 200, response.text
    assert calls == [(str(project_id), str(collection_id), 0, 3)]
    body = response.json()
    assert [(row["asset_filename"], row["frame_index"]) for row in body["frames"]] == [
        ("first.avi", 0), ("first.avi", 1), ("first.avi", 2),
    ]
    assert body["next_after_position"] is None
    assert body["frame_count"] == 3


def test_deep_collection_window_does_not_expand_preceding_frames(postgres_repo):
    """A deep scrub resolves only its requested frames, not 100M generated rows."""
    from test_refinement_generations import _candidate
    from Pelagia.storage.review_collections import ReviewCollectionRepository
    project, asset, _, _ = _candidate(postgres_repo)
    with postgres_repo.connect() as connection:
        connection.execute(f"UPDATE {postgres_repo.schema}.raw_assets SET media_count=100000000,collections=ARRAY['Deep filmstrip'] WHERE id=%s", (asset,))
        connection.commit()
    catalog=ReviewCollectionRepository(postgres_repo)
    collection=catalog.list(project_id=str(project),query='Deep filmstrip')[0]
    # Bound every connection used by this repository for this regression, while
    # leaving the fixture's connection implementation intact afterwards.
    original=postgres_repo.connect
    from contextlib import contextmanager
    @contextmanager
    def bounded_connect():
        with original() as connection:
            connection.execute("SET LOCAL statement_timeout='2s'")
            yield connection
    postgres_repo.connect=bounded_connect
    try:
        rows=catalog.list_source_frames(project_id=str(project),collection_id=str(collection['id']),offset=99999990,limit=4)
    finally:
        postgres_repo.connect=original
    assert [row['frame_index'] for row in rows]==[99999990,99999991,99999992,99999993]
    assert [row['position'] for row in rows]==[99999990,99999991,99999992,99999993]


def test_collection_frame_count_is_an_aggregate_not_a_frame_expansion(postgres_repo):
    from test_refinement_generations import _candidate
    from Pelagia.storage.review_collections import ReviewCollectionRepository

    project, asset, _, _ = _candidate(postgres_repo)
    with postgres_repo.connect() as connection:
        connection.execute(
            f"UPDATE {postgres_repo.schema}.raw_assets SET media_count=100000000,collections=ARRAY['Virtual timeline'] WHERE id=%s",
            (asset,),
        )
        connection.commit()
    catalog = ReviewCollectionRepository(postgres_repo)
    collection = catalog.list(project_id=str(project), query="Virtual timeline")[0]

    original = postgres_repo.connect
    from contextlib import contextmanager
    @contextmanager
    def bounded_connect():
        with original() as connection:
            connection.execute("SET LOCAL statement_timeout='2s'")
            yield connection
    postgres_repo.connect = bounded_connect
    try:
        assert catalog.source_frame_count(project_id=str(project), collection_id=str(collection['id'])) == 100000000
    finally:
        postgres_repo.connect = original


def test_collection_frame_count_distinguishes_empty_from_unavailable(postgres_repo):
    from Pelagia.storage.review_collections import ReviewCollectionRepository

    first_project = postgres_repo.create_project(f"virtual-count-{uuid4().hex}")
    second_project = postgres_repo.create_project(f"virtual-count-{uuid4().hex}")
    catalog = ReviewCollectionRepository(postgres_repo)
    empty = catalog.create(project_id=first_project["id"], name="empty", actor_user_id=None, actor_username="test")

    assert catalog.source_frame_count(project_id=first_project["id"], collection_id=str(empty["id"])) == 0
    assert catalog.source_frame_count(project_id=second_project["id"], collection_id=str(empty["id"])) is None
    assert catalog.source_frame_count(project_id=first_project["id"], collection_id=str(uuid4())) is None


from test_postgres import postgres_repo  # noqa: F401,E402
