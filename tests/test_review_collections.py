"""Focused durable working-set collection coverage."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from uuid import UUID
from uuid import uuid4

from Pelagia.domain import AssetKind, PlannedRun, RawAssetManifest, RunManifest
from Pelagia.services.selection_operations import execute_selection_operation
from Pelagia.storage.review_collections import ReviewCollectionRepository
from Pelagia.storage.scientific_selections import ScientificSelectionRepository
from Pelagia.storage.selection_operations import SelectionOperationRepository
from test_review_vocabularies import _selection
from test_postgres import postgres_repo  # noqa: F401


def _members(repository, project, selection):
    return ScientificSelectionRepository(repository).list_items(selection["id"], project_id=project, owner_user_id=None, after_position=None, limit=20)


def test_collection_membership_is_idempotent_and_counter_is_statement_exact(postgres_repo):
    project, selection = _selection(postgres_repo)
    store = ReviewCollectionRepository(postgres_repo)
    collection = store.create(project_id=project, name="working", actor_user_id=None, actor_username="test")
    ids = [str(row["observation_id"]) for row in _members(postgres_repo, project, selection)]
    with postgres_repo.connect() as connection, connection.cursor() as cursor:
        first = store.attach_members_in_cursor(cursor, project_id=project, collection_id=str(collection["id"]), observation_ids=ids, actor_username="test")
        second = store.attach_members_in_cursor(cursor, project_id=project, collection_id=str(collection["id"]), observation_ids=ids, actor_username="test")
        connection.commit()
    assert first == {"applied": len(ids), "unchanged": 0}
    assert second == {"applied": 0, "unchanged": len(ids)}
    row = next(item for item in store.list(project_id=project) if item["id"] == collection["id"])
    assert row["roi_count"] == len(ids)
    with postgres_repo.connect() as connection:
        connection.execute(f"DELETE FROM {postgres_repo.schema}.review_collection_members WHERE project_id=%s AND collection_id=%s", (project, collection["id"]))
        connection.commit()
    assert next(item for item in store.list(project_id=project) if item["id"] == collection["id"])["roi_count"] == 0


def test_copy_and_move_preserve_roi_identity_with_durable_selection_operation(postgres_repo):
    project, selection = _selection(postgres_repo)
    store = ReviewCollectionRepository(postgres_repo)
    source = store.create(project_id=project, name="source", actor_user_id=None, actor_username="test")
    target = store.create(project_id=project, name="target", actor_user_id=None, actor_username="test")
    ids = [str(row["observation_id"]) for row in _members(postgres_repo, project, selection)]
    with postgres_repo.connect() as connection, connection.cursor() as cursor:
        store.attach_members_in_cursor(cursor, project_id=project, collection_id=str(source["id"]), observation_ids=ids, actor_username="test")
        connection.commit()
    ops = SelectionOperationRepository(postgres_repo)
    copy = ops.submit(project_id=project, selection_id=str(selection["id"]), request_id=str(uuid4()), kind="collection_copy", request={"collection_id": str(target["id"])}, actor_user_id=None, actor_username="test")
    assert execute_selection_operation(postgres_repo, project_id=project, operation_id=str(copy["id"]))["applied_count"] == len(ids)
    move = ops.submit(project_id=project, selection_id=str(selection["id"]), request_id=str(uuid4()), kind="collection_move", request={"collection_id": str(target["id"]), "source_collection_id": str(source["id"])}, actor_user_id=None, actor_username="test")
    assert execute_selection_operation(postgres_repo, project_id=project, operation_id=str(move["id"]))["applied_count"] == len(ids)
    assert store.list(project_id=project, query="source")[0]["roi_count"] == 0
    assert store.list(project_id=project, query="target")[0]["roi_count"] == len(ids)


def test_catalog_bridges_v1_asset_names_without_roi_inheritance(postgres_repo):
    project, selection = _selection(postgres_repo)
    member = _members(postgres_repo, project, selection)[0]
    with postgres_repo.connect() as connection:
        connection.execute(f"UPDATE {postgres_repo.schema}.raw_assets SET collections=ARRAY['legacy-tag'] WHERE id=(SELECT asset_id FROM {postgres_repo.schema}.versioned_refined_rois WHERE id=%s)", (member["observation_id"],))
        connection.commit()
    row = ReviewCollectionRepository(postgres_repo).list(project_id=project, query="legacy")[0]
    assert row["id"] is not None and row["asset_count"] == 1 and row["roi_count"] == 0


def test_source_collection_counts_and_members_exclude_archived_registrations(postgres_repo):
    """A superseded registration must not create a blank duplicate filmstrip item."""
    from test_incremental_processing_submissions import _project_with_frames

    project, active_asset = _project_with_frames(postgres_repo, count=2)
    archived_asset = str(UUID(int=1))
    postgres_repo.register_planned_run(PlannedRun(
        manifest=RunManifest(
            run_id=str(uuid4()), run_key=f"superseded-{uuid4().hex}", instrument="pytest",
            source_path="/tmp/incremental.avi", source_type=AssetKind.VIDEO.value,
            created_at=datetime.now(timezone.utc),
            assets=[RawAssetManifest(
                asset_id=archived_asset, filename="incremental.avi", path="/tmp/incremental.avi",
                kind=AssetKind.VIDEO, size_bytes=1, checksum=f"sha256:{uuid4().hex}",
                collections=["source-set", "archive-only"], media_count=7,
                metadata={"asset_archive": {"reason": "source_context_superseded", "replacement_asset_id": active_asset}},
            )],
        ), jobs=[],
    ), project_id=project)
    with postgres_repo.connect() as connection:
        connection.execute(f"UPDATE {postgres_repo.schema}.raw_assets SET collections=ARRAY['source-set'],media_count=2 WHERE id=%s", (active_asset,))
        connection.commit()

    store = ReviewCollectionRepository(postgres_repo)
    [collection] = store.list(project_id=project)
    assert collection["name"] == "source-set"
    assert collection["asset_count"] == 1
    assert collection["source_frame_count"] == 2
    assert collection["source_preview_available"] is True
    collection_id = str(collection["id"])
    [member] = store.list_member_assets(project_id=project, collection_id=collection_id, after_position=None, limit=1)
    assert str(member["asset_id"]) == active_asset
    assert member["position"] == 0
    assert member["frame_count"] == 2
    assert store.list_member_assets(project_id=project, collection_id=collection_id, after_position=0, limit=1) == []
    frames = store.list_source_frames(project_id=project, collection_id=collection_id, offset=0, limit=10)
    assert [(str(frame["asset_id"]), frame["frame_index"]) for frame in frames] == [(active_asset, 0), (active_asset, 1)]

    with postgres_repo.connect() as connection:
        connection.execute(f"UPDATE {postgres_repo.schema}.raw_assets SET metadata=metadata || %s::jsonb WHERE id=%s", ('{"asset_archive":{"reason":"test"}}', active_asset))
        connection.commit()
    [empty] = store.list(project_id=project)
    assert empty["id"] == collection["id"]
    assert empty["asset_count"] == empty["source_frame_count"] == 0
    assert empty["source_preview_available"] is False
    assert store.list_member_assets(project_id=project, collection_id=collection_id, after_position=None, limit=10) == []
    assert store.list_source_frames(project_id=project, collection_id=collection_id, offset=0, limit=10) == []
    with postgres_repo.connect() as connection:
        assert connection.execute(f"SELECT count(*) AS count FROM {postgres_repo.schema}.raw_assets WHERE project_id=%s", (project,)).fetchone()["count"] == 2


def test_collection_totals_report_recorded_duration_coverage(postgres_repo):
    from test_incremental_processing_submissions import _project_with_frames

    project, known_asset = _project_with_frames(postgres_repo, count=1)
    unknown_asset = str(UUID(int=42))
    postgres_repo.register_planned_run(PlannedRun(
        manifest=RunManifest(
            run_id=str(uuid4()), run_key=f"duration-{uuid4().hex}", instrument="pytest",
            source_path="/tmp/unknown.avi", source_type=AssetKind.VIDEO.value,
            created_at=datetime.now(timezone.utc),
            assets=[RawAssetManifest(
                asset_id=unknown_asset, filename="unknown.avi", path="/tmp/unknown.avi",
                kind=AssetKind.VIDEO, size_bytes=7, checksum=f"sha256:{uuid4().hex}",
                collections=["duration-set"], media_count=1,
            )],
        ), jobs=[],
    ), project_id=project)
    with postgres_repo.connect() as connection:
        connection.execute(
            f"UPDATE {postgres_repo.schema}.raw_assets SET collections=ARRAY['duration-set'],size_bytes=5,metadata=metadata || '{{\"duration_seconds\":12.5}}'::jsonb WHERE id=%s",
            (known_asset,),
        )
        connection.commit()

    [collection] = ReviewCollectionRepository(postgres_repo).list(project_id=project)
    assert collection["source_size_bytes"] == 12
    assert collection["source_duration_seconds"] == 12.5
    assert collection["source_duration_asset_count"] == 1
    assert collection["asset_count"] == 2


def test_deleting_collection_removes_tags_and_members_but_retains_sources_and_rois(postgres_repo):
    project, selection = _selection(postgres_repo)
    store = ReviewCollectionRepository(postgres_repo)
    collection = store.create(project_id=project, name="remove-me", actor_user_id=None, actor_username="test")
    member = _members(postgres_repo, project, selection)[0]
    with postgres_repo.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"UPDATE {postgres_repo.schema}.raw_assets SET collections=ARRAY['keep-me','remove-me'] WHERE id=(SELECT asset_id FROM {postgres_repo.schema}.versioned_refined_rois WHERE id=%s)",
            (member["observation_id"],),
        )
        store.attach_members_in_cursor(cursor, project_id=project, collection_id=str(collection["id"]), observation_ids=[str(member["observation_id"])])
        connection.commit()

    result = store.delete(project_id=project, collection_id=str(collection["id"]), expected_name="remove-me")
    assert result == {"removed_source_asset_count": 1, "removed_roi_member_count": 1}
    assert store.get(project_id=project, collection_id=str(collection["id"])) is None
    with postgres_repo.connect() as connection:
        asset = connection.execute(
            f"SELECT collections FROM {postgres_repo.schema}.raw_assets WHERE project_id=%s", (project,)
        ).fetchone()
        assert asset["collections"] == ["keep-me"]
        assert connection.execute(
            f"SELECT count(*) AS count FROM {postgres_repo.schema}.versioned_refined_rois WHERE project_id=%s", (project,)
        ).fetchone()["count"] > 0
        assert connection.execute(
            f"SELECT count(*) AS count FROM {postgres_repo.schema}.review_collection_members WHERE project_id=%s", (project,)
        ).fetchone()["count"] == 0
