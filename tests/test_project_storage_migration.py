"""Deployment-shaped PostgreSQL and SkerryKV routing and cutover checks."""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
import os
from pathlib import Path
import shutil
import socket
import subprocess
from time import monotonic, sleep
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes import auth
from Pelagia.config import SkerryKVConfig
from Pelagia.domain import AssetKind, DetectionRecord, FrameRecord, PipelineStage, PlannedRun, RawAssetManifest, RunManifest
from Pelagia.services.context import AppContext
from Pelagia.services.project_storage_migration import bind_new_project_store, migrate_project_storage
from Pelagia.storage.skerrykv import SkerryKVError, SkerryKVStore
from test_postgres import postgres_repo  # noqa: F401


@contextmanager
def _serve_store(root: Path):
    binary = shutil.which("skerry")
    if binary is None:
        pytest.skip("SkerryKV CLI is unavailable.")
    subprocess.run([binary, "init", "--path", str(root)], check=True, capture_output=True)
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    config_file = root / "config.toml"
    config_file.write_text(
        config_file.read_text().replace("127.0.0.1:7788", f"127.0.0.1:{port}")
        .replace("max_size_bytes = 8589934592", "max_size_bytes = 1572864")
        .replace("max_object_mib = 64", "max_object_mib = 1"),
        encoding="utf-8",
    )
    endpoint = f"http://127.0.0.1:{port}"
    token = uuid4().hex
    store = SkerryKVStore(endpoint, token=token, timeout_seconds=3)
    with (root / "test.log").open("w") as log:
        process = subprocess.Popen(
            [binary, "serve", "--config", str(config_file)], stdout=log, stderr=log,
            env={**os.environ, "SKERRY_TOKEN": token},
        )
        try:
            deadline = monotonic() + 5
            while monotonic() < deadline:
                try:
                    store.status()
                    break
                except SkerryKVError:
                    if process.poll() is not None:
                        raise RuntimeError((root / "test.log").read_text())
                    sleep(0.05)
            else:
                raise RuntimeError("SkerryKV did not start.")
            yield store, SkerryKVConfig(endpoint=endpoint, token=token, timeout_seconds=3)
        finally:
            process.terminate()
            process.wait(timeout=10)


def _frame(repository, project_id: str, ref: str) -> str:
    run_id, asset_id = str(uuid4()), str(uuid4())
    repository.register_planned_run(
        PlannedRun(manifest=RunManifest(
            run_id=run_id, run_key=run_id, instrument="fixture", source_path="/source.avi",
            source_type=AssetKind.VIDEO.value, created_at=datetime.now(timezone.utc),
            assets=[RawAssetManifest(
                asset_id=asset_id, filename="source.avi", path="/source.avi",
                kind=AssetKind.VIDEO, size_bytes=20, checksum="fixture",
            )],
        )),
        project_id=project_id,
    )
    [frame] = repository.replace_frames(run_id, [FrameRecord(
        run_id=run_id, asset_id=asset_id, frame_index=0, width=2, height=2,
        preview_thumbhash=b"preview", kvstore_hash=ref, payload_ref=ref,
    )])
    return str(frame["id"])


def test_batched_cutover_resumes_and_keeps_shared_hashes_in_each_project(postgres_repo, tmp_path, monkeypatch):
    config = postgres_repo.config
    first = str(postgres_repo.create_project("first")["id"])
    second = str(postgres_repo.create_project("second", is_active=False)["id"])
    with ExitStack() as stack:
        shared, shared_config = stack.enter_context(_serve_store(tmp_path / "shared"))
        shared_hot, shared_hot_config = stack.enter_context(_serve_store(tmp_path / "shared-hot"))
        first_store, first_config = stack.enter_context(_serve_store(tmp_path / "first"))
        second_store, second_config = stack.enter_context(_serve_store(tmp_path / "second"))
        config.cold_storage = shared_config
        config.hot_storage = shared_hot_config
        config.project_storage = {first: first_config, second: second_config}
        postgres_repo.hot_store = shared_hot

        common_bytes = b"s" * (800 * 1024)
        common = shared.put_store(common_bytes)
        first_only = shared.put_store(b"x" * (800 * 1024))
        ignored = shared.put_store(b"no Pelagia references")
        frame = _frame(postgres_repo, first, common)
        _frame(postgres_repo, first, first_only)
        _frame(postgres_repo, second, common)
        with postgres_repo.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"UPDATE {postgres_repo.schema}.raw_assets SET metadata = jsonb_build_object('payload_ref', %s::text) WHERE project_id = %s",
                (first_only, second),
            )
        frame_row = postgres_repo.get_frame(frame, project_id=first)
        candidate = DetectionRecord(
            run_id=str(frame_row["run_id"]), frame_id=frame, roi_index=0,
            bbox_x=0, bbox_y=0, bbox_w=2, bbox_h=2, area=4, perimeter=8,
            major_axis_length=2, minor_axis_length=2, min_gray_value=1,
            mean_gray_value=1, roi_payload=common_bytes, mask_payload=b"hot-only",
        )
        [candidate_row] = postgres_repo.replace_frame_detections(
            str(frame_row["run_id"]), [frame], [candidate], project_id=first,
        )
        assert candidate_row["roi_payload_ref"] == common
        hot_only = candidate_row["mask_payload_ref"]
        queued = postgres_repo.create_job(PipelineStage.EXTRACT_FRAMES, project_id=first)

        original_upload = SkerryKVStore.put_stream

        def fail_one_destination(self, payload, size):
            if self.endpoint == second_store.endpoint:
                raise RuntimeError("simulate a destination write failure")
            return original_upload(self, payload, size)

        with monkeypatch.context() as patch:
            patch.setattr(SkerryKVStore, "put_stream", fail_one_destination)
            with pytest.raises(RuntimeError, match="destination write failure"):
                migrate_project_storage(
                    postgres_repo, release_source=True, batch_objects=1, batch_bytes=64,
                    report=lambda event: None, source_roots=[tmp_path / "shared"],
                )
        assert shared.key_exists(common)

        def stop_after_batch(event):
            assert event["status"] == "batch_complete"
            assert event["verified_objects"] == 1
            assert event["released_objects"] == 1
            assert event["reclaimed_bytes"] >= len(common_bytes)
            raise InterruptedError("simulate a stopped operator process")

        with pytest.raises(InterruptedError):
            migrate_project_storage(
                postgres_repo, release_source=True, batch_objects=1, batch_bytes=64,
                report=stop_after_batch, source_roots=[tmp_path / "shared"],
            )
        assert sum(shared.key_exists(key) for key in (common, first_only)) == 1
        assert postgres_repo.claim_jobs("migration-worker", limit=1) == []

        configured = AppContext.from_config(config)
        stack.callback(configured.close)
        with pytest.raises(RuntimeError, match="migration is incomplete"):
            configured.for_project(first)

        events = []
        migrate_project_storage(
            postgres_repo, release_source=True, batch_objects=1, batch_bytes=64, report=events.append,
        )
        assert events[-1]["status"] == "complete"
        assert first_store.get_store(common) == second_store.get_store(common) == common_bytes
        assert first_store.key_exists(first_only)
        assert not second_store.key_exists(first_only)
        assert first_store.get_store(hot_only) == b"hot-only"
        assert not shared_hot.key_exists(common) and not shared_hot.key_exists(hot_only)
        assert not second_store.key_exists(hot_only)
        assert not shared.key_exists(common) and not shared.key_exists(first_only)
        assert shared.key_exists(ignored)
        frame_row = configured.repository.get_frame(frame, project_id=first)
        assert frame_row["payload_ref"] == common
        assert configured.for_project(first).kvstore.endpoint == first_config.endpoint
        assert configured.for_project(second).hot_storage.endpoint == second_config.endpoint
        assert configured.repository.hot_store_for_project(first).endpoint == first_config.endpoint
        administrator = configured.repository.create_user("storage-admin", password="fixture-password", is_admin=True)
        session = configured.repository.create_session(str(administrator["id"]), None)
        app = FastAPI()
        app.state.context = configured
        app.include_router(auth.projects_router)
        response = TestClient(app).get(f"/projects/{first}/storage-usage?estimate=true", headers={
            "Authorization": f"Bearer {session['token']}",
        })
        assert response.status_code == 200, response.text
        assert response.json()["dedicated_storage"]["used_bytes"] >= len(common_bytes)
        candidate = DetectionRecord(
            run_id=str(frame_row["run_id"]), frame_id=frame, roi_index=0,
            bbox_x=0, bbox_y=0, bbox_w=2, bbox_h=2, area=4, perimeter=8,
            major_axis_length=2, minor_axis_length=2, min_gray_value=1,
            mean_gray_value=1, roi_payload=b"dedicated candidate",
        )
        [stored] = configured.repository.replace_frame_detections(
            str(frame_row["run_id"]), [frame], [candidate], project_id=first,
        )
        ref = stored["roi_payload_ref"]
        assert first_store.get_store(ref) == candidate.roi_payload
        assert not second_store.key_exists(ref) and not shared.key_exists(ref)
        assert postgres_repo.claim_jobs("worker-with-stale-config", limit=1) == []
        assert str(configured.repository.claim_jobs("migration-worker", limit=1)[0]["id"]) == str(queued["id"])

        new_project = str(postgres_repo.create_project("new-project")["id"])
        with pytest.raises(RuntimeError, match="Provision a dedicated"):
            configured.for_project(new_project)
        new_store, new_config = stack.enter_context(_serve_store(tmp_path / "new"))
        config.project_storage[new_project] = new_config
        bind_new_project_store(postgres_repo, new_project)
        refreshed = AppContext.from_config(config)
        stack.callback(refreshed.close)
        assert refreshed.for_project(new_project).kvstore.endpoint == new_store.endpoint


def test_cutover_rejects_endpoint_alias_before_source_deletion(postgres_repo, tmp_path):
    project = str(postgres_repo.create_project("alias")["id"])
    with _serve_store(tmp_path / "shared") as (source, shared_config):
        postgres_repo.config.hot_storage = postgres_repo.config.cold_storage = shared_config
        postgres_repo.config.project_storage = {
            project: SkerryKVConfig(
                endpoint=shared_config.endpoint.replace("127.0.0.1", "localhost"),
                token=shared_config.token,
            ),
        }
        key = source.put_store(b"keep this object")
        _frame(postgres_repo, project, key)
        with pytest.raises(RuntimeError, match="independent SkerryKV namespace"):
            migrate_project_storage(
                postgres_repo, release_source=True, batch_objects=1, batch_bytes=64,
                report=lambda event: None,
            )
        assert source.get_store(key) == b"keep this object"
        assert postgres_repo.dedicated_store_for_project(project) is None
