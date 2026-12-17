from uuid import UUID

import pytest

from Pelagia.storage.project_purge import purge_project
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
