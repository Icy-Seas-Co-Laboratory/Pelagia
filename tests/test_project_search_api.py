"""Instance UUID lookup, authorized archive breadcrumbs, and offline rebuild."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes import v2
from Pelagia.services.context import AppContext
from Pelagia.services.project_archive_locations import (
    catalog_directory, check_archive_locations, rebuild_archive_search, register_archive_location,
    register_project_snapshot,
)
from Pelagia.services.project_archive_verify import SNAPSHOT_FORMAT
from Pelagia.storage.archive_catalog import write_sidecar
from test_postgres import postgres_repo  # noqa: F401


def _login(repository, user_id, project_id=None):
    session = repository.create_session(str(user_id), None if project_id is None else str(project_id), allow_projectless=True)
    return {"Authorization": f"Bearer {session['token']}"}


def _client(repository):
    app = FastAPI()
    app.state.context = AppContext(config=repository.config, repository=repository)
    app.include_router(v2.router)
    return TestClient(app)


def test_search_works_without_project_and_respects_current_membership(postgres_repo):
    one = postgres_repo.create_project("survey-one")
    two = postgres_repo.create_project("survey-two", is_active=False)
    user = postgres_repo.create_user("search-user", password="test-password")
    admin = postgres_repo.create_user("search-admin", password="test-password", is_admin=True)
    postgres_repo.add_project_member(str(user["id"]), str(one["id"]), role="viewer")
    client = _client(postgres_repo)
    url = f"/v2/search/uuid/{two['id']}"
    assert client.get(url).status_code == 401

    member_headers = _login(postgres_repo, user["id"])
    assert client.get(url, headers=member_headers).json() == {"matches": [], "archive_index": "ready"}
    admin_headers = _login(postgres_repo, admin["id"])
    [result] = client.get(url, headers=admin_headers).json()["matches"]
    assert (result["kind"], result["project_key"], result["state"]) == ("project", "survey-two", "inactive")
    assert result["path"] is None

    postgres_repo.add_project_member(str(user["id"]), str(two["id"]), role="viewer")
    [result] = client.get(url, headers=_login(postgres_repo, user["id"], one["id"])).json()["matches"]
    assert result["project_id"] == str(two["id"])
    postgres_repo.remove_project_member(str(user["id"]), str(two["id"]))
    assert client.get(url, headers=member_headers).json()["matches"] == []


def test_archive_registration_and_offline_lookup(postgres_repo, tmp_path):
    config = postgres_repo.config
    config.artifacts.local_root = tmp_path / "state"
    config.artifacts.project_archive_root = tmp_path / "share"
    source = config.artifacts.project_archive_root / "original"
    source.mkdir(parents=True)
    project = postgres_repo.create_project("archive-project", is_active=False)
    user = postgres_repo.create_user("search-member", password="test-password")
    outsider = postgres_repo.create_user("search-outsider", password="test-password")
    postgres_repo.add_project_member(str(user["id"]), str(project["id"]), role="viewer")
    archive_id = uuid4()
    roi_id = uuid4()
    artifact = source / "archive-project.tar.gz"
    artifact.write_bytes(b"archive payload")
    sidecar = write_sidecar(source / "catalog.sqlite", archive_id, [(roi_id, "observation")])
    manifest = source / "location.json"
    fields = {
        "format": "pelagia.archive-location.v1", "project_id": str(project["id"]),
        "archive_id": str(archive_id), "exported_at": "2026-12-15T08:00:00Z",
        "artifact": artifact.name, "catalog": sidecar.name,
        "artifact_sha256": hashlib.sha256(artifact.read_bytes()).hexdigest(),
        "catalog_sha256": hashlib.sha256(sidecar.read_bytes()).hexdigest(),
    }
    manifest.write_text(json.dumps(fields | {"artifact_sha256": "c" * 64}))
    with pytest.raises(ValueError, match="artifact checksum"):
        register_archive_location(postgres_repo, manifest)
    manifest.write_text(json.dumps(fields))
    assert register_archive_location(postgres_repo, manifest) == archive_id
    assert register_archive_location(postgres_repo, manifest) == archive_id

    second = config.artifacts.project_archive_root / "backup-copy"
    second.mkdir()
    (second / artifact.name).write_bytes(artifact.read_bytes())
    (second / sidecar.name).write_bytes(sidecar.read_bytes())
    (second / manifest.name).write_text(manifest.read_text())
    register_archive_location(postgres_repo, second / manifest.name)

    catalog = catalog_directory(config) / "locations.sqlite"
    catalog.unlink()
    url = f"/v2/search/uuid/{roi_id}"
    client = _client(postgres_repo)
    headers = _login(postgres_repo, user["id"])
    assert client.get(url, headers=headers).json() == {"matches": [], "archive_index": "unavailable"}
    assert client.get(url, headers=_login(postgres_repo, outsider["id"])).json() == {"matches": [], "archive_index": "ready"}

    config.artifacts.project_archive_root.rename(tmp_path / "offline")
    assert {row["availability"] for row in check_archive_locations(postgres_repo, archive_id)} == {"offline"}
    rebuild_archive_search(postgres_repo)
    response = client.get(url, headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["archive_index"] == "ready"
    assert len(body["matches"]) == 2
    assert len({row["archive"]["copy_id"] for row in body["matches"]}) == 2
    assert {row["archive"]["availability"] for row in body["matches"]} == {"offline"}
    assert {row["archive"]["locator"] for row in body["matches"]} == {
        "original/archive-project.tar.gz", "backup-copy/archive-project.tar.gz",
    }
    assert all(row["state"] == "archived" for row in body["matches"])
    assert {datetime.fromisoformat(row["archive"]["exported_at"]) for row in body["matches"]} == {
        datetime(2026, 12, 15, 8, tzinfo=timezone.utc),
    }


def test_cataloged_directory_requires_valid_snapshot_payloads(postgres_repo, tmp_path):
    config = postgres_repo.config
    config.artifacts.local_root = tmp_path / "state"
    config.artifacts.project_archive_root = tmp_path / "share"
    archive_id, object_id = uuid4(), uuid4()
    project = postgres_repo.create_project("native-archive", is_active=False)
    admin = postgres_repo.create_user("native-archive-admin", password="test-password", is_admin=True)
    directory = config.artifacts.project_archive_root / str(archive_id)
    (directory / "payloads").mkdir(parents=True)
    catalog = write_sidecar(directory / "catalog.sqlite", archive_id, [(object_id, "observation")])
    payload = directory / "payloads" / "object"
    payload.write_bytes(b"scientific bytes")

    def entry(path):
        return {"path": path.relative_to(directory).as_posix(), "size_bytes": path.stat().st_size,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}

    ledger = directory / "payloads" / "checksums.jsonl"
    ledger.write_text(json.dumps(entry(payload)) + "\n")
    (directory / "manifest.json").write_text(json.dumps({
        "format": SNAPSHOT_FORMAT, "archive_id": str(archive_id), "project_id": str(project["id"]),
        "exported_at": "2026-12-15T08:00:00Z", "restore_supported": False, "detach_eligible": False,
        "files": [entry(catalog), entry(ledger)], "catalog": entry(catalog),
        "payloads": {"ledger_path": entry(ledger)["path"], "object_count": 1, "total_bytes": payload.stat().st_size},
    }))
    payload.write_bytes(b"incorrect bytes!")
    with pytest.raises(ValueError, match="checksum or size"):
        register_project_snapshot(postgres_repo, directory)
    client = _client(postgres_repo)
    headers = _login(postgres_repo, admin["id"])
    assert client.get(f"/v2/search/uuid/{object_id}", headers=headers).json()["matches"] == []
    payload.write_bytes(b"scientific bytes")
    assert register_project_snapshot(postgres_repo, directory) == archive_id
    [match] = client.get(f"/v2/search/uuid/{object_id}", headers=headers).json()["matches"]
    assert match["archive"]["artifact_name"] == str(archive_id)
    assert match["archive"]["locator"] == f"{archive_id}/manifest.json"
    locations_url = f"/v2/administration/projects/{project['id']}/archive-locations"
    [location] = client.get(locations_url, headers=headers).json()
    assert location["archive_id"] == str(archive_id)
    assert location["availability"] == "available"
    outsider = postgres_repo.create_user("native-archive-outsider", password="test-password")
    assert client.get(locations_url, headers=_login(postgres_repo, outsider["id"])).status_code == 403
    payload.unlink()
    assert check_archive_locations(postgres_repo, archive_id)[0]["availability"] == "offline"
