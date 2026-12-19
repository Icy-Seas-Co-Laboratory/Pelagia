from uuid import UUID

import pytest

from Pelagia.storage.project_purge import get_project_removal, purge_project, start_project_removal, step_project_removal
from Pelagia.storage import project_purge
from test_postgres import postgres_repo  # noqa: F401
from test_refinement_generations import _candidate


def test_purge_removes_project_and_legacy_records_but_keeps_other_projects(postgres_repo):
    repository = postgres_repo
    project, _, _, _ = _candidate(repository)
    other_project, other_asset, _, _ = _candidate(repository)
    key = repository.get_project(project)["project_key"]
    with pytest.raises(ValueError, match="Deactivate"):
        purge_project(repository, UUID(str(project)), expected_key=key)
    repository.deactivate_project(project)
    result = purge_project(repository, UUID(str(project)), expected_key=key)
    assert result["deleted_rows"]["projects"] == 1
    assert result["deleted_rows"]["detection_candidate"] == 1
    assert repository.get_project(project) is None
    assert repository.get_asset(str(other_asset), project_id=other_project) is not None


def test_purge_rejects_unclassified_tables(postgres_repo):
    repository = postgres_repo
    project = repository.create_project("purge-unknown-ownership")
    repository.deactivate_project(project["id"])
    with repository.connect() as connection:
        connection.execute(f"CREATE TABLE {repository.schema}.unexpected_project_data (project_id uuid)")
        connection.commit()
    with pytest.raises(ValueError, match="unexpected_project_data"):
        purge_project(repository, UUID(str(project["id"])), expected_key=project["project_key"])
    assert repository.get_project(project["id"]) is not None


@pytest.mark.parametrize("online", [False, True])
def test_purge_rolls_back_cross_project_foreign_key_side_effects(postgres_repo, online):
    repository = postgres_repo
    project, asset, _, _ = _candidate(repository)
    other = repository.create_project("purge-retained")
    key = repository.get_project(project)["project_key"]
    repository.deactivate_project(project)
    with repository.connect() as connection:
        connection.execute(
            f"INSERT INTO {repository.schema}.logs (project_id, asset_id, event_type) VALUES (%s,%s,'test')",
            (other["id"], asset),
        )
        connection.commit()

    with pytest.raises(RuntimeError, match="unplanned write.*logs"):
        purge_project(repository, UUID(str(project)), expected_key=key, online=online)
    assert repository.get_project(project) is not None
    assert repository.get_asset(str(asset), project_id=project) is not None
    with repository.connect() as connection:
        row = connection.execute(
            f"SELECT asset_id FROM {repository.schema}.logs WHERE project_id=%s AND event_type='test'",
            (other["id"],),
        ).fetchone()
    assert str(row["asset_id"]) == str(asset)


def test_online_purge_allows_retained_project_writes(postgres_repo, monkeypatch):
    repository = postgres_repo
    selected = repository.create_project("purge-online")
    retained = repository.create_project("purge-online-retained")
    repository.deactivate_project(selected["id"])
    record_candidates = project_purge._record_payload_candidates

    def record_with_concurrent_write(cursor, schema, project_id):
        with repository.connect() as connection:
            connection.execute("SET LOCAL lock_timeout='500ms'")
            row = connection.execute(
                f"UPDATE {schema}.projects SET description='concurrent' WHERE id=%s RETURNING id",
                (retained["id"],),
            ).fetchone()
            assert row is not None
            connection.execute(
                f"INSERT INTO {schema}.logs (project_id, event_type) VALUES (%s,'concurrent')",
                (retained["id"],),
            )
            connection.commit()
        return record_candidates(cursor, schema, project_id)

    monkeypatch.setattr(project_purge, "_record_payload_candidates", record_with_concurrent_write)
    purge_project(repository, UUID(str(selected["id"])), expected_key=selected["project_key"], online=True)
    assert repository.get_project(selected["id"]) is None
    assert repository.get_project(retained["id"])["description"] == "concurrent"


def test_removal_resumes_at_a_committed_batch_and_fences_project(postgres_repo):
    repository = postgres_repo
    project, _, _, _ = _candidate(repository)
    selected = UUID(str(project))
    key = repository.get_project(project)["project_key"]
    retained = repository.create_project("purge-resume-retained")
    repository.deactivate_project(project)
    with repository.connect() as connection:
        connection.execute(
            f"INSERT INTO {repository.schema}.logs (project_id,event_type) SELECT %s,'test' FROM generate_series(1,3)",
            (selected,),
        )
        connection.commit()

    def start():
        return start_project_removal(repository, selected, expected_key=key, actor_id="admin", reason="test")

    operation = start()
    assert operation["status"] == "deleting"
    assert start()["id"] == operation["id"]
    with pytest.raises(Exception, match="being removed"):
        repository.update_project(project, is_active=True)
    with repository.connect() as connection:
        with pytest.raises(Exception, match="unavailable during or after removal"):
            connection.execute(
                f"INSERT INTO {repository.schema}.logs (project_id,event_type) VALUES (%s,'late')", (selected,),
            )
        connection.rollback()
        connection.execute(
            f"INSERT INTO {repository.schema}.logs (project_id,event_type) VALUES (%s,'retained')", (retained["id"],),
        )
        connection.commit()

    for _ in range(250):
        operation = step_project_removal(repository, selected, batch_size=2)
        if operation["deleted_rows"].get("logs", 0) == 2:
            break
    else:
        pytest.fail("The first logs batch did not commit")
    assert get_project_removal(repository, selected)["deleted_rows"]["logs"] == 2
    assert start()["id"] == operation["id"]

    for _ in range(250):
        operation = step_project_removal(repository, selected, batch_size=2)
        if operation["status"] == "complete":
            break
    else:
        pytest.fail("Project removal did not complete")
    assert operation["deleted_rows"]["logs"] == 3
    assert operation["deleted_rows"]["projects"] == 1
    assert step_project_removal(repository, selected)["status"] == "complete"
    assert repository.get_project(project) is None
    assert repository.get_project(retained["id"]) is not None


def test_detach_without_restore_receipt_is_rejected(postgres_repo):
    from uuid import uuid4

    repository = postgres_repo
    project = repository.create_project("no-receipt")
    repository.deactivate_project(project["id"])
    with pytest.raises(ValueError, match="restore"):
        start_project_removal(
            repository, project["id"], expected_key="no-receipt",
            actor_id="admin", reason="test", archive_id=uuid4(),
        )


def test_prepare_project_removal_foreign_key_index(postgres_repo):
    from Pelagia.storage.project_removal_indexes import build_removal_indexes, inspect_removal_indexes

    repository = postgres_repo
    schema = repository.schema
    with repository.connect() as connection:
        connection.execute(f"CREATE TABLE {schema}.index_parent (id bigint PRIMARY KEY)")
        connection.execute(f"""CREATE TABLE {schema}.index_child (parent_id bigint,
            CONSTRAINT removal_test_fk FOREIGN KEY (parent_id) REFERENCES {schema}.index_parent(id))""")
        connection.commit()
    candidates = inspect_removal_indexes(repository, min_relation_bytes=0)
    assert any(row["constraint_name"] == "removal_test_fk" for row in candidates)
    result = build_removal_indexes(repository, ["index_child.removal_test_fk"])
    assert len(result) == 1
    assert not any(row["constraint_name"] == "removal_test_fk"
                   for row in inspect_removal_indexes(repository, min_relation_bytes=0))


def test_migrate_populated_schema_and_fence_existing_project(postgres_repo, monkeypatch):
    from uuid import uuid4

    from psycopg.errors import ObjectNotInPrerequisiteState

    from Pelagia.config import CoreConfig
    from Pelagia.storage import postgres
    from Pelagia.storage.project_purge import freeze_project_for_archive, release_project_archive_fence

    config = CoreConfig()
    config.database.dsn = postgres_repo.config.database.dsn
    config.database.schema_name = f"pelagia_upgrade_{uuid4().hex}"
    repository = postgres.PostgresRepository(config)
    migrations = postgres.available_migrations
    try:
        with monkeypatch.context() as previous:
            previous.setattr(postgres, "available_migrations", lambda: [
                item for item in migrations() if int(item["filename"].split("_", 1)[0]) <= 83
            ])
            repository.initialize_schema()
        project = repository.create_project("legacy-migrated-project")
        repository.deactivate_project(project["id"])
        repository.initialize_schema()
        assert repository.get_project(project["id"])["project_key"] == project["project_key"]
        project_id = UUID(str(project["id"]))
        fence = freeze_project_for_archive(repository, project_id, expected_key=project["project_key"])
        assert freeze_project_for_archive(
            repository, project_id, expected_key=project["project_key"],
        )["id"] == fence["id"]
        with repository.connect() as connection, pytest.raises(ObjectNotInPrerequisiteState):
            connection.execute(
                f"UPDATE {repository.schema}.project_asset_lifecycle SET revision=revision+1 WHERE project_id=%s",
                (project_id,),
            )
        release_project_archive_fence(repository, project_id, expected_key=project["project_key"])
        replacement = freeze_project_for_archive(repository, project_id, expected_key=project["project_key"])
        assert replacement["id"] != fence["id"]
    finally:
        with repository.connect() as connection:
            connection.execute(f"DROP SCHEMA IF EXISTS {repository.schema} CASCADE")
        repository.close()


def test_project_archive_fence_blocks_indirect_writes(postgres_repo):
    from psycopg.errors import ObjectNotInPrerequisiteState

    from Pelagia.storage.project_purge import freeze_project_for_archive, release_project_archive_fence

    repository = postgres_repo
    project_id, _, candidate_id, _ = _candidate(repository)
    other_project, _, other_candidate_id, _ = _candidate(repository)
    project = repository.get_project(project_id)
    repository.deactivate_project(project_id)
    freeze_project_for_archive(repository, project_id, expected_key=project["project_key"])
    query = f"UPDATE {repository.schema}.detection_candidate SET roi_index=roi_index WHERE id=%s"
    with repository.connect() as connection, pytest.raises(ObjectNotInPrerequisiteState):
        connection.execute(query, (candidate_id,))
    with repository.connect() as connection:
        assert connection.execute(query, (other_candidate_id,)).rowcount == 1
    assert repository.get_project(other_project)["is_active"]
    release_project_archive_fence(repository, project_id, expected_key=project["project_key"])
    with repository.connect() as connection:
        assert connection.execute(query, (candidate_id,)).rowcount == 1


def test_dedicated_removal_verifies_marker_and_skips_legacy_gc_queue(postgres_repo, monkeypatch):
    from types import SimpleNamespace

    from Pelagia.config import SkerryKVConfig
    from Pelagia.storage import blob_store

    repository = postgres_repo
    project_id, _, _, _ = _candidate(repository)
    project = repository.get_project(project_id)
    repository.deactivate_project(project_id)
    endpoint = "http://dedicated.test:7788"
    marker = f"Pelagia project storage {project_id} ".encode() + bytes(16)
    marker_key = "ca" * 32
    repository.config.project_storage[str(project_id)] = SkerryKVConfig(endpoint=endpoint)
    with repository.connect() as connection:
        connection.execute(
            f"INSERT INTO {repository.schema}.project_payload_stores (project_id,endpoint,marker_key,ready)"
            " VALUES (%s,%s,%s,true)", (project_id, endpoint, marker_key),
        )
        connection.execute(f"DELETE FROM {repository.schema}.object_gc_candidates")
    returned_marker = b"wrong store"
    monkeypatch.setattr(
        blob_store, "create_skerrykv_store",
        lambda config: SimpleNamespace(endpoint=config.endpoint, get_store=lambda key: returned_marker),
    )

    def start():
        return start_project_removal(
            repository, project_id, expected_key=project["project_key"], actor_id="admin", reason="test",
        )

    with pytest.raises(ValueError, match="namespace marker"):
        start()
    returned_marker = marker
    operation = start()
    assert operation["store_marker"] == marker_key
    while operation["status"] != "complete":
        operation = step_project_removal(repository, project_id, batch_size=10)
    assert operation["payload_phase"] == 0
    with repository.connect() as connection:
        assert connection.execute(f"SELECT count(*) AS n FROM {repository.schema}.object_gc_candidates").fetchone()["n"] == 0
