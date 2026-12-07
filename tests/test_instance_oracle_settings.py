from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
import sqlite3
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from Pelagia.api.routes import v2
from Pelagia.config import AdministrationConfig, OracleConfig
from Pelagia.services.context import AppContext
from Pelagia.storage.instance_administration import (
    InstanceOracleSettings, InstanceSettingsConflict, instance_state_directory,
)
from test_administration_api import _authorization
from test_postgres import postgres_repo


def setup(repository, tmp_path, *, token="inherited-secret"):
    config = replace(repository.config, administration=AdministrationConfig(state_directory=tmp_path),
                     oracle=OracleConfig(api_token=token))
    context = AppContext(config=config, repository=repository)
    app = FastAPI(); app.include_router(v2.router); app.state.context = context
    project = repository.create_project(f"oracle-settings-{uuid4().hex}")
    admin = _authorization(repository, project, role="admin", is_admin=True)
    return TestClient(app), context, project, admin


def draft(revision="0", **changes):
    return {"revision": revision, "enabled": True, "base_url": "http://oracle.example:8110",
            "api_token_action": "keep", **changes}


def test_settings_are_system_admin_only_and_never_return_tokens(postgres_repo, tmp_path):
    client, context, project, admin = setup(postgres_repo, tmp_path)
    manager = _authorization(postgres_repo, project, role="manager")
    assert client.get("/v2/administration/oracle-builder").status_code == 401
    for path in ("/v2/administration/oracle-builder",):
        assert client.get(path, headers=manager).status_code == 403
        assert client.put(path, headers=manager, json=draft()).status_code == 403
        assert client.post(path + "/test", headers=manager, json=draft()).status_code == 403
    response = client.get("/v2/administration/oracle-builder", headers=admin)
    assert response.status_code == 200, response.text
    assert response.json()["has_api_token"] is True
    assert "inherited-secret" not in response.text
    assert "inherited-secret" not in repr(context.config.oracle)
    assert not InstanceOracleSettings(context.config).path.exists()


def test_save_keep_clear_persists_across_contexts_and_audits_without_secrets(postgres_repo, tmp_path):
    client, context, project, admin = setup(postgres_repo, tmp_path)
    old_job_context = context.for_project(str(project["id"]))
    response = client.put("/v2/administration/oracle-builder", headers=admin,
                          json=draft(api_token_action="replace", api_token="new-secret"))
    assert response.status_code == 200, response.text
    assert "new-secret" not in response.text
    assert response.json()["revision"] == "1"
    assert context.config.oracle.base_url == "http://oracle.example:8110"
    assert old_job_context.config.oracle.base_url == "http://127.0.0.1:8110"
    restarted = AppContext(config=replace(context.config, oracle=OracleConfig()), repository=postgres_repo)
    restarted.refresh_oracle_config(force=True)
    assert restarted.config.oracle.api_token == "new-secret"
    assert restarted.config.oracle.base_url == "http://oracle.example:8110"
    kept = client.put("/v2/administration/oracle-builder", headers=admin, json=draft("1"))
    assert kept.status_code == 200
    assert context.config.oracle.api_token == "new-secret"
    stale = client.put("/v2/administration/oracle-builder", headers=admin, json=draft("1"))
    assert stale.status_code == 409
    cleared = client.put("/v2/administration/oracle-builder", headers=admin,
                         json=draft("2", api_token_action="clear"))
    assert cleared.status_code == 200
    assert cleared.json()["has_api_token"] is False
    assert context.config.oracle.api_token is None
    store = InstanceOracleSettings(context.config)
    assert store.path.stat().st_mode & 0o777 == 0o600
    assert store.directory.stat().st_mode & 0o777 == 0o700
    with sqlite3.connect(store.path) as connection:
        rows = connection.execute("SELECT actor_id,change FROM audit ORDER BY revision").fetchall()
    assert len(rows) == 3
    assert all(row[0] for row in rows)
    assert "new-secret" not in json.dumps(rows)
    assert "inherited-secret" not in json.dumps(rows)


def test_connection_test_uses_draft_but_does_not_save(postgres_repo, tmp_path, monkeypatch):
    client, context, _, admin = setup(postgres_repo, tmp_path)
    observed = []
    class Probe:
        def __init__(self, config): observed.append(config)
        def health(self): return {"status": "ready"}
        def close(self): pass
    monkeypatch.setattr("Pelagia.services.instance_oracle_settings.OracleInferenceClient", Probe)
    response = client.post("/v2/administration/oracle-builder/test", headers=admin,
                           json=draft(enabled=False, api_token_action="replace", api_token="draft-secret"))
    assert response.json()["status"] == "ready"
    assert "draft-secret" not in response.text
    assert observed[0].api_token == "draft-secret"
    assert observed[0].enabled is True
    assert observed[0].retry_attempts == 0
    assert not InstanceOracleSettings(context.config).path.exists()


@pytest.mark.parametrize("change", [
    {"base_url": "http://name:password@oracle.test"},
    {"base_url": "file:///private/key"},
    {"base_url": "http://oracle.test?token=secret"},
    {"api_token_action": "replace", "api_token": "secret\nvalue"},
    {"max_items_per_request": 1025},
    {"read_timeout_seconds": -1},
])
def test_settings_reject_invalid_values_without_echoing_secrets(postgres_repo, tmp_path, change):
    client, context, _, admin = setup(postgres_repo, tmp_path)
    response = client.put("/v2/administration/oracle-builder", headers=admin, json=draft(**change))
    assert response.status_code == 422, response.text
    assert "password@" not in response.text and "secret\\nvalue" not in response.text
    assert "\"input\"" not in response.text
    assert not InstanceOracleSettings(context.config).path.exists()


def test_inherited_url_credentials_are_not_exposed(postgres_repo, tmp_path):
    client, context, _, admin = setup(postgres_repo, tmp_path)
    context.config = replace(context.config, oracle=OracleConfig(base_url="http://name:password@oracle.test/path?token=hidden"))
    response = client.get("/v2/administration/oracle-builder", headers=admin)
    assert response.status_code == 200
    assert response.json()["base_url"] == "http://oracle.test/path"
    assert response.json()["configuration_warning"]
    assert "password" not in response.text and "hidden" not in response.text


def test_store_concurrent_edits_compare_revision_and_keep_audit_atomic(postgres_repo, tmp_path):
    config = replace(postgres_repo.config, administration=AdministrationConfig(state_directory=tmp_path))
    store = InstanceOracleSettings(config)
    store.save(revision="0", settings={"enabled": True}, actor_id="first")
    def edit(index):
        try:
            return store.save(revision="1", settings={"enabled": False}, actor_id=str(index))
        except InstanceSettingsConflict:
            return "conflict"
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(edit, (1, 2)))
    assert sorted(outcomes) == ["2", "conflict"]
    with sqlite3.connect(store.path) as connection:
        assert connection.execute("SELECT count(*) FROM audit").fetchone()[0] == 2


def test_instance_namespace_excludes_password_and_separates_catalog_schemas(tmp_path):
    from Pelagia.config import CoreConfig
    config = CoreConfig(administration=AdministrationConfig(state_directory=tmp_path))
    other = replace(config, database=replace(config.database, dsn=config.database.dsn.replace(":postgres@", ":rotated@")))
    assert instance_state_directory(config) == instance_state_directory(other)
    separate = replace(config, database=replace(config.database, schema_name="another_catalog"))
    assert instance_state_directory(config) != instance_state_directory(separate)
