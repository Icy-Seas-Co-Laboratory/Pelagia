"""Verify source registration freezes a checked source without queueing work."""

from datetime import datetime
import hashlib
import json
import os
import shutil
from uuid import UUID, uuid4

import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")
from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes.v2 import router
from Pelagia.domain import PipelineStage
from Pelagia.services.asset_registrations import AssetRegistrationService
from Pelagia.services.context import AppContext
from Pelagia.storage.processing_runs import ProcessingRunRepository
from test_api_v2 import _authorization
from test_postgres import postgres_repo  # noqa: F401 -- shared isolated PostgreSQL fixture


def _client(repository, import_root):
    repository.config.file_browser.root_path_import_dir = import_root
    app = FastAPI()
    app.include_router(router)
    app.state.context = AppContext(config=repository.config, repository=repository)
    return TestClient(app)


def _source(path):
    path.mkdir(parents=True)
    assert cv2.imwrite(str(path / "frame_001.png"), np.zeros((3, 4), dtype=np.uint8))
    assert cv2.imwrite(str(path / "frame_002.png"), np.ones((3, 4), dtype=np.uint8))


def _register(
    client, headers, source, *, collections=None,
    scan_mode="area_scan", line_scan_axis=None, source_foreground_polarity="dark",
):
    preview = client.post(
        "/v2/imports/preview", headers=headers,
        json={"source_path": str(source), "kind": "image_sequence"},
    )
    assert preview.status_code == 200, preview.text
    request = {
        "source_path": str(source),
        "kind": "image_sequence",
        "checksum": preview.json()["checksum"],
        "request_id": str(uuid4()),
        "scan_mode": scan_mode,
        "source_foreground_polarity": source_foreground_polarity,
    }
    if line_scan_axis is not None:
        request["line_scan_axis"] = line_scan_axis
    if collections is not None:
        request["collections"] = collections
    response = client.post("/v2/imports", headers=headers, json=request)
    assert response.status_code == 201, response.text
    return response.json()


def test_registered_asset_detail_edit_and_pristine_removal_are_project_scoped(
    postgres_repo, tmp_path,
):
    project = postgres_repo.create_project(f"registered-manage-{uuid4().hex}")
    other_project = postgres_repo.create_project(f"registered-manage-other-{uuid4().hex}")
    source = tmp_path / "allowed" / "sequence"
    _source(source)
    client = _client(postgres_repo, source.parent)
    editor = _authorization(postgres_repo, project["id"], "editor")
    viewer = _authorization(postgres_repo, project["id"], "viewer")
    other_editor = _authorization(postgres_repo, other_project["id"], "editor")
    registered = _register(client, editor, source, collections=["Survey A"])
    path = f"/v2/assets/{registered['asset_id']}/registration"

    detail = client.get(path, headers=viewer)
    assert detail.status_code == 200, detail.text
    assert detail.json()["asset"] | {
        "collections": ["Survey A"],
        "scan_mode": "area_scan",
        "source_foreground_polarity": "dark",
        "archived": False,
        "archived_at": None,
        "source_context_editable": True,
        "removable": True,
        "removal_action": "delete",
        "blocking_reason": None,
    } == detail.json()["asset"]
    assert client.get(path, headers=other_editor).status_code == 404
    assert client.patch(path, headers=viewer, json={
        "collections": ["Survey B"], "scan_mode": "area_scan",
        "source_foreground_polarity": "dark",
    }).status_code == 403

    edited = client.patch(path, headers=editor, json={
        "collections": [], "scan_mode": "line_scan", "line_scan_axis": "y",
        "source_foreground_polarity": "bright",
    })
    assert edited.status_code == 200, edited.text
    assert edited.json()["asset"]["collections"] == ["none"]
    assert edited.json()["asset"]["scan_mode"] == "line_scan"
    assert edited.json()["asset"]["line_scan_axis"] == "y"
    assert edited.json()["asset"]["source_foreground_polarity"] == "bright"
    assert client.delete(path, headers=viewer).status_code == 403
    assert client.delete(path, headers=other_editor).status_code == 404

    removed = client.delete(path, headers=editor)
    assert removed.status_code == 200, removed.text
    assert removed.json() == {
        "status": "deleted",
        "asset_id": registered["asset_id"],
        "acquisition_run_id": registered["run_id"],
        "archived_at": None,
    }
    assert source.exists()  # registration deletion never owns the scientist's source files
    assert client.get(path, headers=editor).status_code == 404
    assert postgres_repo.get_run(registered["run_id"], project_id=str(project["id"])) is None


def test_processed_asset_removal_archives_and_restore_preserves_scientific_records(
    postgres_repo, tmp_path,
):
    project = postgres_repo.create_project(f"registered-archive-{uuid4().hex}")
    other_project = postgres_repo.create_project(f"registered-archive-other-{uuid4().hex}")
    source = tmp_path / "allowed" / "sequence"
    _source(source)
    client = _client(postgres_repo, source.parent)
    editor = _authorization(postgres_repo, project["id"], "editor")
    viewer = _authorization(postgres_repo, project["id"], "viewer")
    other_editor = _authorization(postgres_repo, other_project["id"], "editor")
    registered = _register(client, editor, source, collections=["Survey A"])
    asset_id, run_id = registered["asset_id"], registered["run_id"]
    job = postgres_repo.create_job(
        PipelineStage.EXTRACT_FRAMES,
        project_id=str(project["id"]), run_id=run_id, asset_id=asset_id,
        payload={"source": "archive-regression"},
    )
    frozen_run_id = ProcessingRunRepository(postgres_repo).freeze(
        project_id=project["id"], request_id=uuid4(), pipeline_version="archive-regression",
        resolved_config={"stage": "test"}, asset_ids=[asset_id],
    )
    path = f"/v2/assets/{asset_id}/registration"

    detail = client.get(path, headers=editor).json()["asset"]
    assert detail["source_context_editable"] is False
    assert detail["removal_action"] == "archive"
    changed_source_fact = client.patch(path, headers=editor, json={
        "collections": ["Survey B"], "scan_mode": "line_scan", "line_scan_axis": "x",
        "source_foreground_polarity": "bright",
    })
    assert changed_source_fact.status_code == 409
    assert client.patch(path, headers=editor, json={"scan_mode": "area_scan"}).status_code == 422
    collections_only = client.patch(path, headers=editor, json={"collections": ["Survey B"]})
    assert collections_only.status_code == 200, collections_only.text

    before = client.get("/v2/assets", headers=viewer)
    assert before.status_code == 200
    assert before.json()["matching_count"] == 1
    assert before.json()["facets"]["kinds"] == [{"kind": "image_sequence", "count": 1}]
    archived = client.delete(path, headers=editor)
    assert archived.status_code == 200, archived.text
    assert archived.json()["status"] == "archived"
    assert archived.json()["archived_at"] is not None
    assert source.exists()

    # Direct lookup and all durable records remain available while active
    # populations, counts, and facets omit the archived asset.
    archived_detail = client.get(path, headers=viewer)
    assert archived_detail.status_code == 200
    assert archived_detail.json()["asset"]["archived"] is True
    assert archived_detail.json()["asset"]["removal_action"] is None
    assert client.patch(path, headers=editor, json={
        "collections": ["Survey C"], "scan_mode": "area_scan",
        "source_foreground_polarity": "dark",
    }).status_code == 409
    after = client.get("/v2/assets", headers=viewer)
    assert after.status_code == 200
    assert after.json()["assets"] == []
    assert after.json()["matching_count"] == 0
    assert after.json()["facets"]["kinds"] == []
    archived_page = client.get("/v2/assets", headers=viewer, params={"archived": True})
    assert archived_page.status_code == 200
    assert [row["id"] for row in archived_page.json()["assets"]] == [asset_id]
    assert archived_page.json()["matching_count"] == 1
    assert archived_page.json()["facets"]["kinds"] == [
        {"kind": "image_sequence", "count": 1},
    ]
    assert postgres_repo.get_run(run_id, project_id=str(project["id"])) is not None
    assert [target["asset_id"] for target in ProcessingRunRepository(postgres_repo).list_targets(
        frozen_run_id, project_id=project["id"],
    )] == [UUID(asset_id)]
    assert [row["id"] for row in postgres_repo.list_jobs(
        run_id=run_id, project_id=str(project["id"]),
    )] == [job["id"]]
    repeated = client.delete(path, headers=editor)
    assert repeated.status_code == 200
    assert repeated.json() == archived.json()
    restore_path = f"{path}/restore"
    assert client.post(restore_path, headers=viewer).status_code == 403
    assert client.post(restore_path, headers=other_editor).status_code == 404

    restored = client.post(restore_path, headers=editor)
    assert restored.status_code == 200, restored.text
    assert restored.json()["asset"]["archived"] is False
    assert restored.json()["asset"]["removal_action"] == "archive"
    active = client.get("/v2/assets", headers=viewer).json()
    assert active["matching_count"] == 1
    assert [row["id"] for row in active["assets"]] == [asset_id]
    assert client.get(
        "/v2/assets", headers=viewer, params={"archived": True},
    ).json()["matching_count"] == 0
    [asset] = postgres_repo.list_assets(run_id=run_id, project_id=str(project["id"]))
    assert "asset_archive" not in asset["metadata"]
    [event] = asset["metadata"]["asset_archive_history"]
    assert datetime.fromisoformat(event["archived_at"]) == datetime.fromisoformat(
        archived.json()["archived_at"],
    )
    assert event["restored_at"] is not None
    assert postgres_repo.get_job(str(job["id"]), project_id=str(project["id"])) is not None


def test_immutable_source_context_correction_creates_audited_successor(
    postgres_repo, tmp_path,
):
    project = postgres_repo.create_project(f"registered-correction-{uuid4().hex}")
    other_project = postgres_repo.create_project(f"registered-correction-other-{uuid4().hex}")
    source = tmp_path / "allowed" / "sequence"
    _source(source)
    client = _client(postgres_repo, source.parent)
    editor = _authorization(postgres_repo, project["id"], "editor")
    other_editor = _authorization(postgres_repo, other_project["id"], "editor")
    registered = _register(
        client, editor, source, collections=["Survey A"],
        scan_mode="line_scan", line_scan_axis="y",
        source_foreground_polarity="bright",
    )
    old_asset_id, old_run_id = registered["asset_id"], registered["run_id"]
    old_job = postgres_repo.create_job(
        PipelineStage.EXTRACT_FRAMES,
        project_id=str(project["id"]), run_id=old_run_id, asset_id=old_asset_id,
        payload={"source": "context-correction-regression"},
    )
    endpoint = f"/v2/assets/{old_asset_id}/registration/context-correction"
    correction = {
        "request_id": str(uuid4()),
        "expected_checksum": registered["preview"]["checksum"],
        "expected_scan_mode": "line_scan",
        "expected_line_scan_axis": "y",
        "expected_source_foreground_polarity": "bright",
        "corrected_scan_mode": "line_scan",
        "corrected_line_scan_axis": "y",
        "corrected_source_foreground_polarity": "dark",
        "reason": "Confirmed light-field acquisition; foreground objects are dark.",
    }

    assert client.post(endpoint, headers=other_editor, json=correction).status_code == 404
    stale = client.post(endpoint, headers=editor, json={
        **correction,
        "request_id": str(uuid4()),
        "expected_source_foreground_polarity": "dark",
        "corrected_source_foreground_polarity": "bright",
    })
    assert stale.status_code == 409, stale.text

    corrected = client.post(endpoint, headers=editor, json=correction)
    assert corrected.status_code == 201, corrected.text
    result = corrected.json()
    assert result | {
        "status": "superseded",
        "archived_asset_id": old_asset_id,
        "archived_run_id": old_run_id,
        "checksum": registered["preview"]["checksum"],
        "previous_context": {
            "scan_mode": "line_scan", "line_scan_axis": "y",
            "source_foreground_polarity": "bright",
        },
        "corrected_context": {
            "scan_mode": "line_scan", "line_scan_axis": "y",
            "source_foreground_polarity": "dark",
        },
    } == result
    replacement_asset_id = result["replacement_asset_id"]
    replacement_run_id = result["replacement_run_id"]
    assert replacement_asset_id != old_asset_id
    assert replacement_run_id != old_run_id
    assert postgres_repo.list_jobs(
        run_id=replacement_run_id, project_id=str(project["id"]),
    ) == []

    old_detail = client.get(
        f"/v2/assets/{old_asset_id}/registration", headers=editor,
    ).json()["asset"]
    assert old_detail["archived"] is True
    assert old_detail["scan_mode"] == "line_scan"
    assert old_detail["line_scan_axis"] == "y"
    assert old_detail["source_foreground_polarity"] == "bright"
    assert old_detail["restorable"] is False
    assert old_detail["superseded_by_asset_id"] == result["replacement_asset_id"]
    assert old_detail["supersedes_asset_id"] is None
    replacement_detail = client.get(
        f"/v2/assets/{replacement_asset_id}/registration", headers=editor,
    ).json()["asset"]
    assert replacement_detail["archived"] is False
    assert replacement_detail["scan_mode"] == "line_scan"
    assert replacement_detail["line_scan_axis"] == "y"
    assert replacement_detail["source_foreground_polarity"] == "dark"
    assert replacement_detail["checksum"] == old_detail["checksum"]
    assert replacement_detail["path"] == old_detail["path"]
    assert replacement_detail["removal_action"] == "archive"
    assert replacement_detail["restorable"] is False
    assert replacement_detail["supersedes_asset_id"] == old_asset_id
    assert replacement_detail["superseded_by_asset_id"] is None

    [old_asset] = postgres_repo.list_assets(
        run_id=old_run_id, project_id=str(project["id"]),
    )
    [replacement_asset] = postgres_repo.list_assets(
        run_id=replacement_run_id, project_id=str(project["id"]),
    )
    assert old_asset["metadata"]["source_foreground_polarity"] == "bright"
    assert old_asset["metadata"]["asset_archive"]["reason"] == "source_context_superseded"
    assert old_asset["metadata"]["source_context_superseded_by"]["replacement_asset_id"] == replacement_asset_id
    lineage = replacement_asset["metadata"]["source_context_correction"]
    assert lineage["supersedes_asset_id"] == old_asset_id
    assert lineage["supersedes_run_id"] == old_run_id
    assert lineage["previous_context"]["source_foreground_polarity"] == "bright"
    assert postgres_repo.get_job(
        str(old_job["id"]), project_id=str(project["id"]),
    ) is not None

    replay = client.post(endpoint, headers=editor, json=correction)
    assert replay.status_code == 201
    assert replay.json() == result
    conflict = client.post(endpoint, headers=editor, json={
        **correction, "reason": "A different use of the same request id.",
    })
    assert conflict.status_code == 409
    assert client.post(
        f"/v2/assets/{old_asset_id}/registration/restore", headers=editor,
    ).status_code == 409

    removed_successor = client.delete(
        f"/v2/assets/{replacement_asset_id}/registration", headers=editor,
    )
    assert removed_successor.status_code == 200
    assert removed_successor.json()["status"] == "archived"
    assert postgres_repo.get_run(
        replacement_run_id, project_id=str(project["id"]),
    ) is not None


def test_source_context_correction_rechecks_source_revision_before_writing(
    postgres_repo, tmp_path, monkeypatch,
):
    project = postgres_repo.create_project(f"registered-correction-race-{uuid4().hex}")
    source = tmp_path / "allowed" / "frame.png"
    source.parent.mkdir(parents=True)
    assert cv2.imwrite(str(source), np.zeros((8, 8), dtype=np.uint8))
    client = _client(postgres_repo, source.parent)
    editor = _authorization(postgres_repo, project["id"], "editor")
    preview = client.post(
        "/v2/imports/preview", headers=editor,
        json={"source_path": str(source), "kind": "image"},
    ).json()
    registered_response = client.post("/v2/imports", headers=editor, json={
        "source_path": str(source),
        "kind": "image",
        "checksum": preview["checksum"],
        "request_id": str(uuid4()),
        "scan_mode": "line_scan",
        "line_scan_axis": "y",
        "source_foreground_polarity": "bright",
    })
    assert registered_response.status_code == 201, registered_response.text
    registered = registered_response.json()
    postgres_repo.create_job(
        PipelineStage.EXTRACT_FRAMES,
        project_id=str(project["id"]), run_id=registered["run_id"],
        asset_id=registered["asset_id"], payload={"source": "revision-race"},
    )

    original_revision = AssetRegistrationService.source_revision
    revision_calls = 0

    def changing_revision(*, path, kind):
        nonlocal revision_calls
        revision_calls += 1
        if revision_calls == 3:
            assert cv2.imwrite(str(source), np.full((8, 8), 255, dtype=np.uint8))
        return original_revision(path=path, kind=kind)

    monkeypatch.setattr(
        AssetRegistrationService, "source_revision", staticmethod(changing_revision),
    )
    response = client.post(
        f"/v2/assets/{registered['asset_id']}/registration/context-correction",
        headers=editor,
        json={
            "request_id": str(uuid4()),
            "expected_checksum": preview["checksum"],
            "expected_scan_mode": "line_scan",
            "expected_line_scan_axis": "y",
            "expected_source_foreground_polarity": "bright",
            "corrected_scan_mode": "line_scan",
            "corrected_line_scan_axis": "y",
            "corrected_source_foreground_polarity": "dark",
            "reason": "Race regression.",
        },
    )
    assert response.status_code == 409, response.text
    assert "changed after verification" in response.json()["detail"]
    detail = client.get(
        f"/v2/assets/{registered['asset_id']}/registration", headers=editor,
    ).json()["asset"]
    assert detail["archived"] is False
    assert detail["source_foreground_polarity"] == "bright"
    assert len(postgres_repo.list_assets(project_id=str(project["id"]))) == 1


def test_preview_and_register_source_without_creating_jobs(postgres_repo, tmp_path):
    project = postgres_repo.create_project(f"source-register-{uuid4().hex}")
    source = tmp_path / "allowed" / "sequence"
    _source(source)
    client = _client(postgres_repo, source.parent)
    headers = _authorization(postgres_repo, project["id"], "editor")

    preview = client.post(
        "/v2/imports/preview", headers=headers,
        json={"source_path": str(source), "kind": "image_sequence"},
    )
    assert preview.status_code == 200, preview.text
    inspected = preview.json()
    assert inspected["kind"] == "image_sequence"
    assert inspected["checksum"].startswith("sha256-prefix16m-v1:")
    assert inspected["checksum_status"] == "bounded_prefix16m_v1"
    assert "path" not in inspected
    assert inspected["collections"] == ["none"]
    assert inspected["scan_mode"] is None
    assert inspected["line_scan_axis"] is None
    assert inspected["source_foreground_polarity"] is None

    request = {"source_path": str(source), "kind": "image_sequence", "checksum": inspected["checksum"], "request_id": str(uuid4()), "scan_mode": "area_scan", "source_foreground_polarity": "dark"}
    registered = client.post("/v2/imports", headers=headers, json=request)
    assert registered.status_code == 201, registered.text
    result = registered.json()
    assert result["job_count"] == 0
    assert result["preview"]["checksum"] == inspected["checksum"]
    assert postgres_repo.list_jobs(run_id=result["run_id"], project_id=str(project["id"])) == []
    [asset] = postgres_repo.list_assets(run_id=result["run_id"], project_id=str(project["id"]))
    assert str(asset["id"]) == result["asset_id"]
    assert asset["checksum"] == inspected["checksum"]

    shutil.rmtree(source)
    replay = client.post("/v2/imports", headers=headers, json=request)
    assert replay.status_code == 201
    assert replay.json() == result
    assert client.post(
        "/v2/imports", headers=headers, json={**request, "kind": "video"},
    ).status_code == 409


def test_source_context_is_frozen_in_preview_run_and_asset(postgres_repo, tmp_path):
    project = postgres_repo.create_project(f"source-context-{uuid4().hex}")
    source = tmp_path / "allowed" / "sequence"
    _source(source)
    client = _client(postgres_repo, source.parent)
    headers = _authorization(postgres_repo, project["id"], "editor")
    context = {
        "collections": [" Survey A ", "Plankton", "Survey A"],
        "scan_mode": "line_scan",
        "line_scan_axis": "y",
        "source_foreground_polarity": "bright",
    }
    preview_request = {"source_path": str(source), "kind": "image_sequence", **context}
    preview = client.post("/v2/imports/preview", headers=headers, json=preview_request)
    assert preview.status_code == 200, preview.text
    assert {
        key: preview.json()[key]
        for key in ("collections", "scan_mode", "line_scan_axis", "source_foreground_polarity")
    } == {
        "collections": ["Survey A", "Plankton"],
        "scan_mode": "line_scan",
        "line_scan_axis": "y",
        "source_foreground_polarity": "bright",
    }

    request = {
        **preview_request,
        "checksum": preview.json()["checksum"],
        "request_id": str(uuid4()),
    }
    registered = client.post("/v2/imports", headers=headers, json=request)
    assert registered.status_code == 201, registered.text
    assert registered.json()["preview"] == preview.json()
    run = postgres_repo.get_run(registered.json()["run_id"], project_id=str(project["id"]))
    assert run is not None
    frozen = run["metadata"]["source_registration"]
    assert frozen["input"]["collections"] == ["Survey A", "Plankton"]
    assert frozen["input"]["scan_mode"] == "line_scan"
    assert frozen["input"]["line_scan_axis"] == "y"
    assert frozen["input"]["source_foreground_polarity"] == "bright"
    assert frozen["response"]["preview"] == preview.json()
    [asset] = postgres_repo.list_assets(
        run_id=registered.json()["run_id"], project_id=str(project["id"]),
    )
    assert asset["collections"] == ["Survey A", "Plankton"]
    assert asset["metadata"]["collections"] == ["Survey A", "Plankton"]
    assert asset["metadata"]["source_foreground_polarity"] == "bright"
    assert asset["metadata"]["source_scan_mode"] == "line_scan"
    assert asset["metadata"]["line_scan_geometry"] == {"scan_axis": "y"}

    assert client.post("/v2/imports", headers=headers, json=request).json() == registered.json()
    conflict = client.post(
        "/v2/imports", headers=headers,
        json={**request, "source_foreground_polarity": "dark"},
    )
    assert conflict.status_code == 409
    duplicate = client.post(
        "/v2/imports", headers=headers,
        json={**request, "request_id": str(uuid4()), "collections": ["Different context"]},
    )
    assert duplicate.status_code == 201
    assert duplicate.json()["status"] == "skipped_duplicate"
    assert duplicate.json()["asset_id"] == registered.json()["asset_id"]
    assert duplicate.json()["duplicate_of"]["asset_id"] == registered.json()["asset_id"]
    [unchanged] = postgres_repo.list_assets(
        run_id=registered.json()["run_id"], project_id=str(project["id"]),
    )
    assert unchanged["collections"] == asset["collections"]
    assert unchanged["metadata"] == asset["metadata"]


def test_matching_source_identities_are_previewed_and_skipped_per_project(postgres_repo, tmp_path):
    project = postgres_repo.create_project(f"source-duplicate-{uuid4().hex}")
    other_project = postgres_repo.create_project(f"source-duplicate-other-{uuid4().hex}")
    first = tmp_path / "allowed" / "first"
    second = tmp_path / "allowed" / "second"
    _source(first)
    shutil.copytree(first, second)
    client = _client(postgres_repo, first.parent)
    headers = _authorization(postgres_repo, project["id"], "editor")
    payload = {
        "kind": "image_sequence", "scan_mode": "area_scan",
        "source_foreground_polarity": "dark",
    }
    first_preview = client.post(
        "/v2/imports/preview", headers=headers,
        json={"source_path": str(first), **payload},
    )
    assert first_preview.status_code == 200, first_preview.text
    first_registered = client.post(
        "/v2/imports", headers=headers,
        json={
            "source_path": str(first), "checksum": first_preview.json()["checksum"],
            "request_id": str(uuid4()), **payload,
        },
    )
    assert first_registered.status_code == 201, first_registered.text
    assert first_registered.json()["status"] == "registered"

    # Simulate a pre-v2 bounded-identity record. Its immutable full SHA-256 is
    # deliberately retained; a new bounded registration can still recognize it
    # by safely reading the current, same-size registered source prefix.
    legacy_digest = hashlib.sha256()
    for frame in sorted(first.iterdir()):
        legacy_digest.update(frame.name.encode())
        legacy_digest.update(frame.read_bytes())
    with postgres_repo.connect() as connection:
        connection.execute(
            f"UPDATE {postgres_repo.schema}.raw_assets SET checksum=%s WHERE id=%s",
            (f"sha256:{legacy_digest.hexdigest()}", first_registered.json()["asset_id"]),
        )
        connection.commit()

    duplicate_preview = client.post(
        "/v2/imports/preview", headers=headers,
        json={"source_path": str(second), **payload},
    )
    assert duplicate_preview.status_code == 200, duplicate_preview.text
    assert duplicate_preview.json()["checksum"] == first_preview.json()["checksum"]
    assert duplicate_preview.json()["duplicate_of"] == {
        "asset_id": first_registered.json()["asset_id"],
        "run_id": first_registered.json()["run_id"],
        "filename": "first",
        "path": str(first.resolve()),
    }
    skipped = client.post(
        "/v2/imports", headers=headers,
        json={
            "source_path": str(second), "checksum": duplicate_preview.json()["checksum"],
            "request_id": str(uuid4()), **payload,
        },
    )
    assert skipped.status_code == 201, skipped.text
    assert skipped.json()["status"] == "skipped_duplicate"
    assert skipped.json()["asset_id"] == first_registered.json()["asset_id"]
    assert len(postgres_repo.list_assets(project_id=str(project["id"]))) == 1

    # Project boundaries are scientific boundaries: the same exact source is
    # registered independently in another project and is not previewed there
    # as a duplicate of the first project's source.
    other_headers = _authorization(postgres_repo, other_project["id"], "editor")
    foreign_preview = client.post(
        "/v2/imports/preview", headers=other_headers,
        json={"source_path": str(second), **payload},
    )
    assert foreign_preview.status_code == 200, foreign_preview.text
    assert foreign_preview.json()["duplicate_of"] is None
    foreign = client.post(
        "/v2/imports", headers=other_headers,
        json={
            "source_path": str(second), "checksum": foreign_preview.json()["checksum"],
            "request_id": str(uuid4()), **payload,
        },
    )
    assert foreign.status_code == 201, foreign.text
    assert foreign.json()["status"] == "registered"


def test_source_context_validation_and_area_scan_metadata(postgres_repo, tmp_path):
    project = postgres_repo.create_project(f"source-context-validation-{uuid4().hex}")
    source = tmp_path / "allowed" / "sequence"
    _source(source)
    client = _client(postgres_repo, source.parent)
    headers = _authorization(postgres_repo, project["id"], "editor")
    base = {"source_path": str(source), "kind": "image_sequence"}

    missing_axis = client.post(
        "/v2/imports/preview", headers=headers, json={**base, "scan_mode": "line_scan"},
    )
    assert missing_axis.status_code == 422
    invalid_area_axis = client.post(
        "/v2/imports/preview", headers=headers,
        json={**base, "scan_mode": "area_scan", "line_scan_axis": "x"},
    )
    assert invalid_area_axis.status_code == 422
    undeclared_axis = client.post(
        "/v2/imports/preview", headers=headers, json={**base, "line_scan_axis": "y"},
    )
    assert undeclared_axis.status_code == 422

    preview = client.post(
        "/v2/imports/preview", headers=headers,
        json={**base, "collections": [], "scan_mode": "area_scan", "source_foreground_polarity": "dark"},
    )
    assert preview.status_code == 200, preview.text
    registered = client.post(
        "/v2/imports", headers=headers,
        json={
            **base,
            "collections": [],
            "scan_mode": "area_scan",
            "source_foreground_polarity": "dark",
            "checksum": preview.json()["checksum"],
            "request_id": str(uuid4()),
        },
    )
    assert registered.status_code == 201, registered.text
    [asset] = postgres_repo.list_assets(
        run_id=registered.json()["run_id"], project_id=str(project["id"]),
    )
    assert asset["collections"] == ["none"]
    assert asset["metadata"]["collections"] == ["none"]
    assert asset["metadata"]["source_foreground_polarity"] == "dark"
    assert asset["metadata"]["source_scan_mode"] == "area_scan"
    assert "line_scan_geometry" not in asset["metadata"]


def test_new_registration_requires_explicit_scan_and_polarity_before_writing(postgres_repo, tmp_path):
    project = postgres_repo.create_project(f"source-context-required-{uuid4().hex}")
    source = tmp_path / "allowed" / "sequence"
    _source(source)
    client = _client(postgres_repo, source.parent)
    headers = _authorization(postgres_repo, project["id"], "editor")
    preview = client.post("/v2/imports/preview", headers=headers, json={"source_path": str(source), "kind": "image_sequence"}).json()
    response = client.post("/v2/imports", headers=headers, json={"source_path": str(source), "kind": "image_sequence", "checksum": preview["checksum"], "request_id": str(uuid4())})
    assert response.status_code == 422
    assert postgres_repo.list_assets(project_id=str(project["id"])) == []


def test_legacy_default_context_registration_replays_without_source(postgres_repo, tmp_path):
    project = postgres_repo.create_project(f"source-context-legacy-{uuid4().hex}")
    source = tmp_path / "allowed" / "sequence"
    _source(source)
    client = _client(postgres_repo, source.parent)
    headers = _authorization(postgres_repo, project["id"], "editor")
    preview = client.post(
        "/v2/imports/preview", headers=headers,
        json={"source_path": str(source), "kind": "image_sequence"},
    ).json()
    request = {
        "source_path": str(source),
        "kind": "image_sequence",
        "checksum": preview["checksum"],
        "request_id": str(uuid4()),
        "scan_mode": "area_scan",
        "source_foreground_polarity": "dark",
    }
    registered = client.post("/v2/imports", headers=headers, json=request)
    assert registered.status_code == 201, registered.text
    run_id = registered.json()["run_id"]
    run = postgres_repo.get_run(run_id, project_id=str(project["id"]))
    metadata = dict(run["metadata"])
    registration = dict(metadata["source_registration"])
    frozen_input = dict(registration["input"])
    frozen_response = dict(registration["response"])
    frozen_preview = dict(frozen_response["preview"])
    for key in ("collections", "scan_mode", "line_scan_axis", "source_foreground_polarity"):
        frozen_input.pop(key)
        frozen_preview.pop(key)
    frozen_response["preview"] = frozen_preview
    registration.update({"input": frozen_input, "response": frozen_response})
    metadata["source_registration"] = registration
    with postgres_repo.connect() as connection:
        connection.execute(
            f"UPDATE {postgres_repo.schema}.runs SET metadata = %s::jsonb WHERE id = %s",
            (json.dumps(metadata), run_id),
        )
        connection.commit()

    shutil.rmtree(source)
    replay = client.post("/v2/imports", headers=headers, json={key: value for key, value in request.items() if key not in {"scan_mode", "source_foreground_polarity"}})
    assert replay.status_code == 201, replay.text
    assert replay.json()["run_id"] == registered.json()["run_id"]
    assert replay.json()["asset_id"] == registered.json()["asset_id"]
    assert replay.json()["preview"]["collections"] == ["none"]
    assert replay.json()["preview"]["scan_mode"] is None
    conflict = client.post(
        "/v2/imports", headers=headers,
        json={**request, "collections": ["new scientific context"]},
    )
    assert conflict.status_code == 409


def test_same_request_id_is_scoped_to_the_project(postgres_repo, tmp_path):
    first = postgres_repo.create_project(f"source-register-first-{uuid4().hex}")
    second = postgres_repo.create_project(f"source-register-second-{uuid4().hex}")
    source = tmp_path / "allowed" / "sequence"
    _source(source)
    client = _client(postgres_repo, source.parent)
    request = {
        "source_path": str(source), "kind": "image_sequence", "request_id": str(uuid4()), "scan_mode": "area_scan", "source_foreground_polarity": "dark",
    }
    first_headers = _authorization(postgres_repo, first["id"], "editor")
    preview = client.post(
        "/v2/imports/preview", headers=first_headers,
        json={"source_path": str(source), "kind": "image_sequence"},
    ).json()
    request["checksum"] = preview["checksum"]
    first_response = client.post("/v2/imports", headers=first_headers, json=request)
    second_response = client.post(
        "/v2/imports", headers=_authorization(postgres_repo, second["id"], "editor"), json=request,
    )
    assert first_response.status_code == second_response.status_code == 201
    assert first_response.json()["run_id"] != second_response.json()["run_id"]


def test_registration_rejects_outside_root_and_changed_source(postgres_repo, tmp_path):
    project = postgres_repo.create_project(f"source-register-safe-{uuid4().hex}")
    allowed = tmp_path / "allowed"
    source = allowed / "sequence"
    _source(source)
    outside = tmp_path / "outside"
    _source(outside)
    client = _client(postgres_repo, allowed)
    headers = _authorization(postgres_repo, project["id"], "editor")

    assert client.post(
        "/v2/imports/preview", headers=headers,
        json={"source_path": str(outside), "kind": "image_sequence"},
    ).status_code == 403

    preview = client.post(
        "/v2/imports/preview", headers=headers,
        json={"source_path": str(source), "kind": "image_sequence"},
    )
    assert preview.status_code == 200
    assert cv2.imwrite(str(source / "frame_002.png"), np.full((3, 4), 9, dtype=np.uint8))
    changed = client.post(
        "/v2/imports", headers=headers,
        json={
            "source_path": str(source), "kind": "image_sequence",
            "checksum": preview.json()["checksum"], "request_id": str(uuid4()), "scan_mode": "area_scan", "source_foreground_polarity": "dark",
        },
    )
    assert changed.status_code == 409


def test_sequence_preview_rejects_a_frame_outside_allowed_roots(postgres_repo, tmp_path):
    project = postgres_repo.create_project(f"source-register-link-{uuid4().hex}")
    allowed = tmp_path / "allowed"
    source = allowed / "sequence"
    outside = tmp_path / "outside"
    _source(source)
    _source(outside)
    (source / "frame_003.png").symlink_to(outside / "frame_001.png")
    client = _client(postgres_repo, allowed)
    headers = _authorization(postgres_repo, project["id"], "editor")
    request = {"source_path": str(source), "kind": "image_sequence"}
    assert client.post("/v2/imports/preview", headers=headers, json=request).status_code == 403


def test_source_browser_lists_only_configured_non_hidden_paths(postgres_repo, tmp_path):
    project = postgres_repo.create_project(f"source-browse-{uuid4().hex}")
    allowed = tmp_path / "allowed"
    sequence = allowed / "sequence"
    _source(sequence)
    nested = allowed / "nested"
    nested.mkdir(parents=True)
    (allowed / ".hidden-source").mkdir()
    (allowed / "hidden-link").symlink_to(allowed / ".hidden-source", target_is_directory=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (allowed / "outside-link").symlink_to(outside, target_is_directory=True)
    client = _client(postgres_repo, allowed)
    headers = _authorization(postgres_repo, project["id"], "editor")

    roots = client.get("/v2/imports/browse", headers=headers)
    assert roots.status_code == 200, roots.text
    assert roots.json()["entries"] == []
    assert roots.json()["roots"] == [{"label": "allowed", "path": str(allowed.resolve())}]

    listed = client.get("/v2/imports/browse", headers=headers, params={"directory": str(allowed)})
    assert listed.status_code == 200, listed.text
    assert [entry["name"] for entry in listed.json()["entries"]] == ["nested", "sequence"]
    assert all(entry["path"].startswith(str(allowed.resolve())) for entry in listed.json()["entries"])
    assert listed.json()["parent_directory"] is None

    nested_listing = client.get("/v2/imports/browse", headers=headers, params={"directory": str(nested)})
    assert nested_listing.status_code == 200
    assert nested_listing.json()["parent_directory"] == str(allowed.resolve())
    assert client.get("/v2/imports/browse", headers=headers, params={"directory": str(outside)}).status_code == 403
    assert client.get("/v2/imports/browse", headers=headers, params={"directory": str(allowed / ".hidden-source")}).status_code == 403
    assert client.get("/v2/imports/browse", headers=headers, params={"directory": str(allowed / "hidden-link")}).status_code == 403
    assert client.get("/v2/imports/browse", headers=_authorization(postgres_repo, project["id"], "viewer")).status_code == 403


def test_source_browser_is_bounded(postgres_repo, tmp_path):
    project = postgres_repo.create_project(f"source-browse-limit-{uuid4().hex}")
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    for index in range(3):
        (allowed / f"source-{index}").mkdir()
    client = _client(postgres_repo, allowed)
    headers = _authorization(postgres_repo, project["id"], "editor")

    response = client.get("/v2/imports/browse", headers=headers, params={"directory": str(allowed), "limit": 2})
    assert response.status_code == 200, response.text
    assert [entry["name"] for entry in response.json()["entries"]] == ["source-0", "source-1"]
    assert response.json()["truncated"] is True
    assert client.get("/v2/imports/browse", headers=headers, params={"limit": 201}).status_code == 422


def test_discovery_deduplicates_overlapping_mixed_file_and_folder_selections(postgres_repo, tmp_path):
    project = postgres_repo.create_project(f"source-discover-{uuid4().hex}")
    allowed = tmp_path / "allowed"
    sequence = allowed / "sequence"
    nested = allowed / "nested"
    _source(sequence)
    _source(nested)
    still = allowed / "still.png"
    assert cv2.imwrite(str(still), np.full((5, 6), 3, dtype=np.uint8))
    video = allowed / "movie.mp4"
    video.write_bytes(b"not decoded during discovery")
    client = _client(postgres_repo, allowed)
    headers = _authorization(postgres_repo, project["id"], "editor")

    response = client.post(
        "/v2/imports/discover", headers=headers,
        json={"source_paths": [str(allowed), str(sequence), str(still), str(allowed)], "recursive": True},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["selected_path_count"] == 1
    assert {(source["filename"], source["kind"]) for source in payload["sources"]} == {
        ("allowed", "image_sequence"), ("sequence", "image_sequence"), ("nested", "image_sequence"), ("movie.mp4", "video"),
    }
    assert any("Covered selection" in warning for warning in payload["warnings"])
    assert client.post("/v2/imports/discover", headers=_authorization(postgres_repo, project["id"], "viewer"), json={"source_paths": [str(allowed)]}).status_code == 403
    assert client.post("/v2/imports/discover", headers=headers, json={"source_paths": []}).status_code == 422


def test_individual_image_auto_preview_registers_only_that_image(postgres_repo, tmp_path):
    project = postgres_repo.create_project(f"source-image-{uuid4().hex}")
    allowed = tmp_path / "allowed"
    _source(allowed / "sibling-frames")
    image = allowed / "still.png"
    assert cv2.imwrite(str(image), np.zeros((7, 9), dtype=np.uint8))
    client = _client(postgres_repo, allowed)
    headers = _authorization(postgres_repo, project["id"], "editor")
    preview = client.post("/v2/imports/preview", headers=headers, json={"source_path": str(image), "kind": "auto"})
    assert preview.status_code == 200, preview.text
    assert preview.json()["kind"] == "image"
    assert preview.json()["media_count"] == 1
    request = {"source_path": str(image), "kind": "auto", "checksum": preview.json()["checksum"], "request_id": str(uuid4()), "scan_mode": "area_scan", "source_foreground_polarity": "dark"}
    registered = client.post("/v2/imports", headers=headers, json=request)
    assert registered.status_code == 201, registered.text
    [asset] = postgres_repo.list_assets(run_id=registered.json()["run_id"], project_id=str(project["id"]))
    assert asset["path"] == str(image.resolve())
    assert asset["media_count"] == 1


def test_single_source_auto_preserves_exact_discovery_and_video_validation(postgres_repo, tmp_path):
    project = postgres_repo.create_project(f"source-auto-validation-{uuid4().hex}")
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    empty = allowed / "empty"
    empty.mkdir()
    video_folder = allowed / "one-video"
    video_folder.mkdir()
    (video_folder / "movie.mp4").write_bytes(b"video discovery only checks supported extension")
    text_file = allowed / "not-a-video.txt"
    text_file.write_text("not a video")
    client = _client(postgres_repo, allowed)
    headers = _authorization(postgres_repo, project["id"], "editor")

    assert client.post("/v2/imports/preview", headers=headers, json={"source_path": str(empty), "kind": "auto"}).status_code == 422
    assert client.post("/v2/imports/preview", headers=headers, json={"source_path": str(text_file), "kind": "video"}).status_code == 422
    video_preview = client.post("/v2/imports/preview", headers=headers, json={"source_path": str(video_folder), "kind": "auto"})
    assert video_preview.status_code == 200, video_preview.text
    assert video_preview.json()["kind"] == "video"


def test_nonrecursive_discovery_keeps_explicit_nested_selection(postgres_repo, tmp_path):
    project = postgres_repo.create_project(f"source-nonrecursive-{uuid4().hex}")
    allowed = tmp_path / "allowed"
    parent = allowed / "parent"
    child = parent / "child"
    _source(child)
    client = _client(postgres_repo, allowed)
    headers = _authorization(postgres_repo, project["id"], "editor")

    response = client.post(
        "/v2/imports/discover", headers=headers,
        json={"source_paths": [str(parent), str(child)], "recursive": False},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["selected_path_count"] == 2
    assert [(item["filename"], item["kind"]) for item in payload["sources"]] == [("child", "image_sequence")]


def test_hidden_image_frames_follow_legacy_sequence_policy_and_validate_roots(postgres_repo, tmp_path):
    project = postgres_repo.create_project(f"source-hidden-frame-{uuid4().hex}")
    allowed = tmp_path / "allowed"
    source = allowed / "sequence"
    source.mkdir(parents=True)
    assert cv2.imwrite(str(source / "visible.png"), np.zeros((3, 4), dtype=np.uint8))
    assert cv2.imwrite(str(source / ".hidden.png"), np.ones((3, 4), dtype=np.uint8))
    client = _client(postgres_repo, allowed)
    headers = _authorization(postgres_repo, project["id"], "editor")

    discovered = client.post("/v2/imports/discover", headers=headers, json={"source_paths": [str(source)]})
    assert discovered.status_code == 200, discovered.text
    assert [(item["filename"], item["kind"]) for item in discovered.json()["sources"]] == [("sequence", "image_sequence")]
    assert any("hidden image frame" in warning for warning in discovered.json()["warnings"])
    preview = client.post("/v2/imports/preview", headers=headers, json={"source_path": str(source), "kind": "image_sequence"})
    assert preview.status_code == 200, preview.text
    assert preview.json()["media_count"] == 2
    assert any("hidden image frames" in warning for warning in preview.json()["warnings"])

    outside = tmp_path / "outside.png"
    assert cv2.imwrite(str(outside), np.full((3, 4), 5, dtype=np.uint8))
    (source / ".escaped.png").symlink_to(outside)
    escaped = client.post("/v2/imports/discover", headers=headers, json={"source_paths": [str(source)]})
    assert escaped.status_code == 200
    assert escaped.json()["sources"] == []
    assert any("outside" in warning for warning in escaped.json()["warnings"])
    assert client.post("/v2/imports/preview", headers=headers, json={"source_path": str(source), "kind": "image_sequence"}).status_code == 403


def test_discovery_reports_unreadable_tree_as_actionable_error(postgres_repo, tmp_path, monkeypatch):
    project = postgres_repo.create_project(f"source-walk-error-{uuid4().hex}")
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    client = _client(postgres_repo, allowed)
    headers = _authorization(postgres_repo, project["id"], "editor")

    def unreadable_walk(*args, **kwargs):
        kwargs["onerror"](PermissionError(13, "Permission denied", str(allowed / "blocked")))
        yield from ()

    monkeypatch.setattr("Pelagia.services.import_discovery.walk", unreadable_walk)
    response = client.post("/v2/imports/discover", headers=headers, json={"source_paths": [str(allowed)]})
    assert response.status_code == 422
    assert "permissions" in response.json()["detail"]


def test_discovery_skips_external_symlinks_and_browse_sorts_authorized_entries(postgres_repo, tmp_path):
    project = postgres_repo.create_project(f"source-discover-sort-{uuid4().hex}")
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    assert cv2.imwrite(str(allowed / "small.png"), np.zeros((2, 2), dtype=np.uint8))
    assert cv2.imwrite(str(allowed / "large.png"), np.zeros((10, 10), dtype=np.uint8))
    assert cv2.imwrite(str(outside / "escape.png"), np.zeros((4, 4), dtype=np.uint8))
    (allowed / "linked-dir").symlink_to(outside, target_is_directory=True)
    (allowed / "linked-frame.png").symlink_to(outside / "escape.png")
    os.utime(allowed / "small.png", (1_000_000_000, 1_000_000_000))
    os.utime(allowed / "large.png", (1_100_000_000, 1_100_000_000))
    client = _client(postgres_repo, allowed)
    headers = _authorization(postgres_repo, project["id"], "editor")

    discovered = client.post("/v2/imports/discover", headers=headers, json={"source_paths": [str(allowed)]})
    assert discovered.status_code == 200, discovered.text
    assert "linked-frame.png" not in {item["filename"] for item in discovered.json()["sources"]}
    assert any("symlink" in warning for warning in discovered.json()["warnings"])

    by_size = client.get("/v2/imports/browse", headers=headers, params={"directory": str(allowed), "sort": "size", "direction": "desc"})
    assert by_size.status_code == 200, by_size.text
    assert [item["name"] for item in by_size.json()["entries"]][:2] == ["large.png", "small.png"]
    assert all(item["modified_at"] for item in by_size.json()["entries"])
    by_modified = client.get("/v2/imports/browse", headers=headers, params={"directory": str(allowed), "sort": "modified", "direction": "asc"})
    assert [item["name"] for item in by_modified.json()["entries"]][:2] == ["small.png", "large.png"]
    assert client.get("/v2/imports/browse", headers=headers, params={"directory": str(allowed), "sort": "unknown"}).status_code == 422


def test_concurrent_exact_checksum_imports_register_only_one_asset(postgres_repo, tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    import Pelagia.api.routes.v2_imports as imports

    project = postgres_repo.create_project(f'concurrent-sha-{uuid4().hex}')
    first = tmp_path / 'allowed' / 'one'
    second = tmp_path / 'allowed' / 'two'
    _source(first)
    shutil.copytree(first, second)
    client = _client(postgres_repo, first.parent)
    headers = _authorization(postgres_repo, project['id'], 'editor')
    context = {'kind': 'image_sequence', 'scan_mode': 'area_scan', 'source_foreground_polarity': 'dark'}
    bodies = []
    for path in (first, second):
        preview = client.post('/v2/imports/preview', headers=headers, json={'source_path': str(path), **context})
        assert preview.status_code == 200, preview.text
        bodies.append({'source_path': str(path), 'checksum': preview.json()['checksum'], 'request_id': str(uuid4()), **context})
    barrier = Barrier(2)
    original = imports._single_asset

    def simultaneous_validation(*args, **kwargs):
        asset = original(*args, **kwargs)
        barrier.wait(timeout=10)
        return asset

    monkeypatch.setattr(imports, '_single_asset', simultaneous_validation)
    with ThreadPoolExecutor(max_workers=2) as workers:
        responses = list(workers.map(lambda body: client.post('/v2/imports', headers=headers, json=body), bodies))
    assert [response.status_code for response in responses] == [201, 201]
    assert sorted(response.json()['status'] for response in responses) == ['registered', 'skipped_duplicate']
    assert len({response.json()['asset_id'] for response in responses}) == 1
    assert len(postgres_repo.list_assets(project_id=str(project['id']))) == 1


def test_queued_source_discovery_is_durable_idempotent_and_owner_scoped(postgres_repo, tmp_path, monkeypatch):
    from Pelagia.services import import_discovery
    from Pelagia.workers.registry import default_handler_registry
    from Pelagia.workers.worker import Worker

    project = postgres_repo.create_project(f"source-discovery-{uuid4().hex}")
    other = postgres_repo.create_project(f"source-discovery-other-{uuid4().hex}")
    root = tmp_path / "media"
    parent = root / "deployment"
    _source(parent / "nested")
    _source(root / "registry-uploads" / "private")
    _source(tmp_path / "outside")
    (parent / "external").symlink_to(tmp_path / "outside", target_is_directory=True)
    (parent / "private.png").symlink_to(root / "registry-uploads" / "private" / "frame_001.png")
    client = _client(postgres_repo, root)
    owner = _authorization(postgres_repo, project["id"], "editor")
    same_project = _authorization(postgres_repo, project["id"], "editor")
    other_project = _authorization(postgres_repo, other["id"], "editor")
    real_walk = import_discovery.walk

    def unexpected_walk(*args, **kwargs):
        pytest.fail("The discovery HTTP request must not walk any directories.")

    monkeypatch.setattr(import_discovery, "walk", unexpected_walk)
    request = {"request_id": str(uuid4()), "entries": [
        {"source_path": str(parent), "recursive": True},
        {"source_path": str(parent), "recursive": False},
        {"source_path": str(root / "registry-uploads" / "private"), "recursive": True},
    ]}
    url = "/v2/imports/discovery-jobs"
    submitted = client.post(url, headers=owner, json=request)
    assert submitted.status_code == 202, submitted.text
    job_id = submitted.json()["id"]
    assert submitted.json()["status"] == "queued"
    assert client.post(url, headers=owner, json=request).json()["id"] == job_id
    assert client.post(url, headers=owner, json={**request, "entries": request["entries"][1:]}).status_code == 409
    status_url = f"{url}/{job_id}"
    assert client.get(status_url, headers=same_project).status_code == 404
    assert client.get(status_url, headers=other_project).status_code == 404
    assert client.get(status_url, headers=owner).json()["groups"] is None

    monkeypatch.setattr(import_discovery, "walk", real_walk)
    postgres_repo.config.queue.min_available_memory_fraction = 0
    worker = Worker(client.app.state.context, default_handler_registry(), worker_id="source-discovery-test")
    worker.run_once(stages=[PipelineStage.SOURCE_DISCOVERY])
    response = client.get(status_url, headers=owner)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "succeeded", response.text
    recursive, shallow, private = response.json()["groups"]
    assert [(s["source_path"], s["kind"]) for s in recursive["sources"]] == [
        (str((parent / "nested").resolve()), "image_sequence"),
    ]
    assert recursive["warnings"]
    assert shallow["sources"] == []
    assert private["sources"] == []
    assert private["warnings"]


def test_one_recursive_import_fans_out_to_four_scans(postgres_repo, tmp_path, monkeypatch):
    from threading import Barrier, Lock

    from Pelagia.services import import_discovery
    from Pelagia.workers.registry import default_handler_registry
    from Pelagia.workers.worker import Worker

    project = postgres_repo.create_project(f"parallel-discovery-{uuid4().hex}")
    root = tmp_path / "deployment"
    for index in range(6):
        _source(root / f"sequence-{index}")
    client = _client(postgres_repo, root)
    headers = _authorization(postgres_repo, project["id"], "editor")
    real_walk = import_discovery.walk
    simultaneous = Barrier(4, timeout=10)
    lock = Lock()
    started = 0

    def instrumented_walk(path, *args, **kwargs):
        nonlocal started
        if path.name.startswith("sequence-"):
            with lock:
                started += 1
                rendezvous = started <= 4
            if rendezvous:
                simultaneous.wait()
        yield from real_walk(path, *args, **kwargs)

    monkeypatch.setattr(import_discovery, "walk", instrumented_walk)
    reply = client.post("/v2/imports/discovery-jobs", headers=headers, json={
        "request_id": str(uuid4()), "entries": [{"source_path": str(root), "recursive": True}],
    })
    assert reply.status_code == 202, reply.text
    assert reply.json()["concurrency"] == 4

    postgres_repo.config.queue.min_available_memory_fraction = 0
    worker = Worker(client.app.state.context, default_handler_registry(), worker_id="parallel-discovery-test")
    worker.run_once(stages=[PipelineStage.SOURCE_DISCOVERY])
    job = client.get(f"/v2/imports/discovery-jobs/{reply.json()['id']}", headers=headers).json()
    assert job["status"] == "succeeded", job
    assert [source["filename"] for source in job["groups"][0]["sources"]] == [f"sequence-{index}" for index in range(6)]


def test_registration_and_preview_share_discovery_io_slots(postgres_repo, tmp_path):
    from contextlib import ExitStack

    project = postgres_repo.create_project(f"import-budget-{uuid4().hex}")
    root = tmp_path / "media"
    _source(root)
    client = _client(postgres_repo, root)
    headers = _authorization(postgres_repo, project["id"], "editor")
    body = {
        "source_path": str(root), "kind": "image_sequence",
        "scan_mode": "area_scan", "source_foreground_polarity": "dark",
    }
    preview = client.post("/v2/imports/preview", headers=headers, json=body)
    assert preview.status_code == 200, preview.text
    registration = {**body, "request_id": str(uuid4()), "checksum": preview.json()["checksum"]}

    with ExitStack() as stack:
        for _ in range(4):
            assert stack.enter_context(postgres_repo.import_io_slot(wait_seconds=0))
        denied = client.post("/v2/imports/preview", headers=headers, json=body)
        assert denied.status_code == 503
        assert denied.headers["Retry-After"] == "1"
        denied = client.post("/v2/imports", headers=headers, json=registration)
        assert denied.status_code == 503
        assert not postgres_repo.list_assets(project_id=str(project["id"]))

    assert client.post("/v2/imports", headers=headers, json=registration).status_code == 201
