"""Preparation of fresh v2 imaging assets without source re-registration."""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes.v2 import router
from Pelagia.domain import AssetKind, FrameRecord, PipelineStage, PlannedRun, RawAssetManifest, RunManifest
from Pelagia.services.context import AppContext
from Pelagia.services.refinement_runs import RefinementRunService
from Pelagia.storage.refinement_generations import RefinementGenerationRepository
from Pelagia.workers.handlers import extract_frames_handler
from Pelagia.workers.registry import default_handler_registry
from Pelagia.workers.worker import Worker
from scientific_fixture_support import worker_context_with_test_kvstore, write_tiny_mjpeg_video
from test_api_v2 import _authorization
from test_postgres import postgres_repo  # noqa: F401


def _client(repository) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.state.context = AppContext(config=repository.config, repository=repository)
    return TestClient(app)


def _asset(repository, project, source, *, metadata=None, checksum=None):
    run_id, asset_id = str(uuid4()), str(uuid4())
    payload = source.read_bytes()
    repository.register_planned_run(PlannedRun(manifest=RunManifest(
        run_id=run_id, run_key=f"prep-{uuid4().hex}", instrument="tiny-camera",
        source_path=str(source), source_type="video", created_at=datetime.now(timezone.utc),
        metadata={"project_id": str(project["id"])}, assets=[RawAssetManifest(
            asset_id=asset_id, filename=source.name, path=str(source), kind=AssetKind.VIDEO,
            size_bytes=len(payload), checksum=checksum or f"sha256:{hashlib.sha256(payload).hexdigest()}",
            collections=["preparation-test"], metadata=metadata if metadata is not None else {
                "source_scan_mode": "line_scan", "source_foreground_polarity": "bright",
                "line_scan_geometry": {"scan_axis": "y"},
            },
        )],
    )), project_id=str(project["id"]))
    return run_id, asset_id


def test_preparation_preview_submit_is_scoped_idempotent_and_freezes_source(postgres_repo, tmp_path):
    project = postgres_repo.create_project(f"prepare-{uuid4().hex}")
    other = postgres_repo.create_project(f"prepare-other-{uuid4().hex}")
    source = tmp_path / "tiny.avi"
    source.write_bytes(b"registered-video-bytes")
    run_id, asset_id = _asset(postgres_repo, project, source)
    manager = _authorization(postgres_repo, project["id"], "manager")
    viewer = _authorization(postgres_repo, project["id"], "viewer")
    other_manager = _authorization(postgres_repo, other["id"], "manager")
    client = _client(postgres_repo)

    body = {"asset_ids": [asset_id]}
    assert client.post("/v2/asset-preparations/preview", headers=viewer, json=body).status_code == 403
    assert client.post("/v2/asset-preparations/preview", headers=other_manager, json=body).status_code == 404
    preview = client.post("/v2/asset-preparations/preview", headers=manager, json=body)
    assert preview.status_code == 200, preview.text
    assert preview.json() == {"assets": [{
        "asset_id": asset_id, "decision": "queue", "stage": "extraction",
        "frame_count": 0, "segmented_frame_count": 0, "candidate_count": 0,
        "job_id": None, "job_status": None, "reason": None,
        "source_scan_mode": "line_scan", "line_scan_axis": "y",
        "source_foreground_polarity": "bright", "correction_strategy": "flatfield_profile",
        "warnings": [],
    }], "jobs": []}
    assert postgres_repo.list_jobs(project_id=str(project["id"])) == []

    request_id = str(uuid4())
    accepted = client.post("/v2/asset-preparations", headers=manager, json={**body, "request_id": request_id})
    assert accepted.status_code == 202, accepted.text
    item = accepted.json()["assets"][0]
    assert item["decision"] == "queue"
    assert item["job_status"] == "queued"
    job = postgres_repo.get_job(item["job_id"], project_id=str(project["id"]))
    assert str(job["run_id"]) == run_id
    assert job["payload"]["n_tile"] == 1
    assert job["payload"]["enqueue_segment"] is True
    assert job["payload"]["expected_source_checksum"].startswith("sha256:")
    assert job["payload"]["generate_backgrounds"] is False
    assert job["payload"]["generate_flatfield_profiles"] is True
    assert job["payload"]["flatfield_axis"] == 0
    assert job["payload"]["segment_options"]["apply_preprocessing"] is True
    assert job["payload"]["segment_options"]["roi_encoding"] == "zstd"
    assert job["payload"]["segment_options"]["mask_encoding"] == "zstd"
    assert job["payload"]["segment_options"]["store_roi_payload_min_area"] == 0
    assert job["payload"]["segment_options"]["store_roi_payload_min_width"] == 0
    assert job["payload"]["segment_options"]["store_roi_payload_min_height"] == 0
    assert job["payload"]["segment_options"]["store_roi_payload_min_width_plus_height"] == 0
    assert job["payload"]["segment_options"]["always_store_mask"] is True
    intermediate = job["payload"]["segment_options"]["candidate_intermediate_policy"]
    assert intermediate["version"] == "versioned_refinement_intermediate.v1"
    assert intermediate["role"] == "versioned_refinement_input"
    assert intermediate["payload_retention"] == "all_candidates"
    assert intermediate["configured_roi_policy"]["large_roi_encoding"] == "jpg"
    assert intermediate["configured_payload_retention"]["store_roi_payload_min_width"] == (
        postgres_repo.config.processing.roi_recording.store_roi_payload_min_width
    )
    assert job["payload"]["metadata"]["source_foreground_polarity"] == "bright"

    replay = client.post("/v2/asset-preparations", headers=manager, json={**body, "request_id": request_id})
    assert replay.status_code == 202
    assert replay.json()["assets"][0]["job_id"] == item["job_id"]
    assert len(postgres_repo.list_jobs(project_id=str(project["id"]))) == 1


def test_v2_bounded_source_registration_is_ready_for_preparation(postgres_repo, tmp_path):
    project = postgres_repo.create_project(f"prepare-bounded-import-{uuid4().hex}")
    source = write_tiny_mjpeg_video(tmp_path / "bounded-import.avi")
    postgres_repo.config.file_browser.root_path_import_dir = tmp_path
    manager = _authorization(postgres_repo, project["id"], "manager")
    client = _client(postgres_repo)

    preview = client.post("/v2/imports/preview", headers=manager, json={
        "source_path": str(source), "kind": "video",
        "scan_mode": "area_scan", "source_foreground_polarity": "dark",
    })
    assert preview.status_code == 200, preview.text
    assert preview.json()["checksum"].startswith("sha256-prefix16m-v1:")
    assert preview.json()["checksum_status"] == "bounded_prefix16m_v1"
    registered = client.post("/v2/imports", headers=manager, json={
        "source_path": str(source), "kind": "video", "checksum": preview.json()["checksum"],
        "request_id": str(uuid4()), "scan_mode": "area_scan", "source_foreground_polarity": "dark",
    })
    assert registered.status_code == 201, registered.text

    readiness = client.post("/v2/asset-preparations/preview", headers=manager, json={
        "asset_ids": [registered.json()["asset_id"]],
    })
    assert readiness.status_code == 200, readiness.text
    assert readiness.json()["assets"][0]["decision"] == "queue"
    accepted = client.post("/v2/asset-preparations", headers=manager, json={
        "request_id": str(uuid4()), "asset_ids": [registered.json()["asset_id"]],
    })
    assert accepted.status_code == 202, accepted.text
    job = postgres_repo.get_job(accepted.json()["assets"][0]["job_id"], project_id=str(project["id"]))
    assert job["payload"]["expected_source_checksum"] == preview.json()["checksum"]


def test_preparation_blocks_missing_context_and_partial_extraction_without_writes(postgres_repo, tmp_path):
    project = postgres_repo.create_project(f"prepare-block-{uuid4().hex}")
    manager = _authorization(postgres_repo, project["id"], "manager")
    client = _client(postgres_repo)
    source = tmp_path / "blocked.avi"
    source.write_bytes(b"blocked")
    run_id, missing_asset = _asset(postgres_repo, project, source, metadata={})

    blocked = client.post("/v2/asset-preparations/preview", headers=manager, json={"asset_ids": [missing_asset]})
    assert blocked.status_code == 200
    assert blocked.json()["assets"][0]["decision"] == "blocked"
    assert "source scan mode" in blocked.json()["assets"][0]["reason"]
    rejected = client.post("/v2/asset-preparations", headers=manager, json={
        "request_id": str(uuid4()), "asset_ids": [missing_asset],
    })
    assert rejected.status_code == 422
    assert postgres_repo.list_jobs(project_id=str(project["id"])) == []

    complete_source = tmp_path / "partial.avi"
    complete_source.write_bytes(b"partial")
    partial_run, partial_asset = _asset(postgres_repo, project, complete_source)
    postgres_repo.replace_frames(partial_run, [FrameRecord(
        asset_id=partial_asset, frame_index=0, width=2, height=2,
        preview_thumbhash=b"thumb", kvstore_hash="frame-payload", source_ref=str(complete_source),
        payload_ref="frame-payload", payload_encoding="zstd", payload_format="zstd_ndarray_c_order",
        payload_dtype="uint8", payload_shape=[2, 2],
    )])
    partial = client.post("/v2/asset-preparations/preview", headers=manager, json={"asset_ids": [partial_asset]})
    assert partial.status_code == 200, partial.text
    assert partial.json()["assets"][0]["decision"] == "blocked"
    assert "partial extraction" in partial.json()["assets"][0]["reason"]


def test_preparation_blocks_when_lossless_intermediate_codec_is_disabled(
    postgres_repo, tmp_path, monkeypatch,
):
    project = postgres_repo.create_project(f"prepare-codec-{uuid4().hex}")
    manager = _authorization(postgres_repo, project["id"], "manager")
    client = _client(postgres_repo)
    source = tmp_path / "codec-disabled.avi"
    source.write_bytes(b"codec-disabled")
    _run_id, asset_id = _asset(postgres_repo, project, source)
    # Keep CoreConfig internally valid while excluding the preparation
    # intermediate's required zstd codec. Masks must remain lossless.
    monkeypatch.setattr(postgres_repo.config.image_data_storage, "allowed_encodings", ["jpg", "png"])
    monkeypatch.setattr(postgres_repo.config.processing.roi_recording, "mask_encoding", "png")

    body = {"asset_ids": [asset_id]}
    preview = client.post("/v2/asset-preparations/preview", headers=manager, json=body)
    assert preview.status_code == 200
    [item] = preview.json()["assets"]
    assert item["decision"] == "blocked"
    assert "requires lossless Zstandard" in item["reason"]

    submitted = client.post(
        "/v2/asset-preparations", headers=manager,
        json={**body, "request_id": str(uuid4())},
    )
    assert submitted.status_code == 422
    assert "requires lossless Zstandard" in submitted.json()["detail"]
    assert postgres_repo.list_jobs(project_id=str(project["id"])) == []


def test_preparation_worker_rejects_changed_source_before_frame_writes(postgres_repo, tmp_path):
    project = postgres_repo.create_project(f"prepare-checksum-{uuid4().hex}")
    manager = _authorization(postgres_repo, project["id"], "manager")
    client = _client(postgres_repo)
    source = tmp_path / "mutable.avi"
    source.write_bytes(b"registered-content")
    _run_id, asset_id = _asset(postgres_repo, project, source)
    accepted = client.post("/v2/asset-preparations", headers=manager, json={
        "request_id": str(uuid4()), "asset_ids": [asset_id],
    })
    assert accepted.status_code == 202, accepted.text
    job_id = accepted.json()["assets"][0]["job_id"]
    job = postgres_repo.get_job(job_id, project_id=str(project["id"]))

    source.write_bytes(b"changed-after-registration")
    try:
        extract_frames_handler(job, AppContext(config=postgres_repo.config, repository=postgres_repo))
    except ValueError as exc:
        assert "checksum changed before extraction" in str(exc)
    else:  # pragma: no cover - explicit scientific-integrity assertion
        raise AssertionError("changed source was accepted")
    assert postgres_repo.list_frames(asset_id, project_id=str(project["id"])) == []


def test_tiny_video_runs_extract_preprocess_segment_then_versioned_refinement(postgres_repo, tmp_path):
    recording = postgres_repo.config.processing.roi_recording
    recording.store_roi_payload_min_area = 1_000_000
    recording.store_roi_payload_min_width = 1_000
    recording.store_roi_payload_min_height = 1_000
    recording.store_roi_payload_min_width_plus_height = 2_000
    recording.always_store_mask = False
    project = postgres_repo.create_project(f"prepare-chain-{uuid4().hex}")
    source = write_tiny_mjpeg_video(tmp_path / "tiny-chain.avi")
    _run_id, asset_id = _asset(postgres_repo, project, source)
    manager = _authorization(postgres_repo, project["id"], "manager")
    client = _client(postgres_repo)
    accepted = client.post("/v2/asset-preparations", headers=manager, json={
        "request_id": str(uuid4()), "asset_ids": [asset_id],
    })
    assert accepted.status_code == 202, accepted.text

    postgres_repo.config.queue.min_available_memory_fraction = 0
    context = worker_context_with_test_kvstore(postgres_repo, str(project["id"]), tmp_path)
    worker = Worker(context, default_handler_registry(), worker_id="tiny-preparation-chain")
    assert worker.run_once(stages=[PipelineStage.EXTRACT_FRAMES]) == 1
    assert worker.run_once(stages=[PipelineStage.SEGMENT]) == 1

    frames = postgres_repo.list_frames(asset_id, project_id=str(project["id"]))
    assert len(frames) == 3
    candidates = postgres_repo.list_detections(asset_id, project_id=str(project["id"]))
    assert candidates
    assert all(candidate["roi_encoding"] == "zstd" for candidate in candidates)
    assert all(candidate["mask_encoding"] == "zstd" for candidate in candidates)
    assert all(candidate["roi_payload_ref"] for candidate in candidates)
    assert all(candidate["mask_payload_ref"] for candidate in candidates)
    assert all(
        candidate["metadata"]["candidate_intermediate_policy"]["payload_retention"] == "all_candidates"
        for candidate in candidates
    )
    preview = RefinementRunService(postgres_repo).preview(
        project_id=project["id"], asset_ids=[asset_id], policy="complete",
    )
    assert preview["targets"][0]["decision"] == "queue"
    refinement_id = RefinementRunService(postgres_repo).submit(
        project_id=project["id"], request_id=uuid4(), asset_ids=[asset_id],
    )
    assert worker.run_once(stages=[PipelineStage.VERSIONED_ROI_REFINEMENT]) == 1
    [generation] = RefinementGenerationRepository(postgres_repo).list_for_run(
        refinement_id, project_id=project["id"],
    )
    assert generation["job_status"] == "succeeded"
    assert generation["completed_at"] is not None


def test_failed_preparation_is_returned_for_explicit_recovery_without_auto_requeue(postgres_repo, tmp_path):
    project = postgres_repo.create_project(f"prepare-recovery-{uuid4().hex}")
    manager = _authorization(postgres_repo, project["id"], "manager")
    client = _client(postgres_repo)
    zero_source = tmp_path / "failed-zero.avi"
    partial_source = tmp_path / "failed-partial.avi"
    zero_source.write_bytes(b"zero")
    partial_source.write_bytes(b"partial")
    _zero_run, zero_asset = _asset(postgres_repo, project, zero_source)
    partial_run, partial_asset = _asset(postgres_repo, project, partial_source)
    accepted = client.post("/v2/asset-preparations", headers=manager, json={
        "request_id": str(uuid4()), "asset_ids": [zero_asset, partial_asset],
    })
    assert accepted.status_code == 202, accepted.text
    job_ids = {item["asset_id"]: item["job_id"] for item in accepted.json()["assets"]}
    postgres_repo.replace_frames(partial_run, [FrameRecord(
        asset_id=partial_asset, frame_index=0, width=2, height=2,
        preview_thumbhash=b"thumb", kvstore_hash="partial-frame", source_ref=str(partial_source),
        payload_ref="partial-frame", payload_encoding="zstd", payload_format="zstd_ndarray_c_order",
        payload_dtype="uint8", payload_shape=[2, 2],
    )])
    with postgres_repo.connect() as connection:
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.processing_jobs
                SET status = 'failed', error_message = 'decoder stopped', finished_at = NOW()
                WHERE id = ANY(%s::uuid[])""",
            (list(job_ids.values()),),
        )
        connection.commit()

    preview = client.post("/v2/asset-preparations/preview", headers=manager, json={
        "asset_ids": [zero_asset, partial_asset],
    })
    assert preview.status_code == 200, preview.text
    by_asset = {item["asset_id"]: item for item in preview.json()["assets"]}
    assert by_asset[zero_asset]["decision"] == "blocked"
    assert by_asset[zero_asset]["frame_count"] == 0
    assert by_asset[zero_asset]["job_id"] == job_ids[zero_asset]
    assert by_asset[zero_asset]["job_status"] == "failed"
    assert "retry or resume" in by_asset[zero_asset]["reason"]
    assert by_asset[partial_asset]["decision"] == "blocked"
    assert by_asset[partial_asset]["frame_count"] == 1
    assert by_asset[partial_asset]["job_id"] == job_ids[partial_asset]
    returned_jobs = {job["id"] for job in preview.json()["jobs"]}
    assert returned_jobs == set(job_ids.values())

    before = len(postgres_repo.list_jobs(project_id=str(project["id"])))
    rejected = client.post("/v2/asset-preparations", headers=manager, json={
        "request_id": str(uuid4()), "asset_ids": [zero_asset, partial_asset],
    })
    assert rejected.status_code == 422
    assert len(postgres_repo.list_jobs(project_id=str(project["id"]))) == before


def test_successful_frame_status_waits_for_active_preparation_job_completion(postgres_repo, tmp_path):
    project = postgres_repo.create_project(f"prepare-finalization-{uuid4().hex}")
    manager = _authorization(postgres_repo, project["id"], "manager")
    client = _client(postgres_repo)
    source = tmp_path / "finalizing.avi"
    source.write_bytes(b"finalizing")
    run_id, asset_id = _asset(postgres_repo, project, source)
    accepted = client.post("/v2/asset-preparations", headers=manager, json={
        "request_id": str(uuid4()), "asset_ids": [asset_id],
    })
    assert accepted.status_code == 202, accepted.text
    job_id = accepted.json()["assets"][0]["job_id"]
    [frame] = postgres_repo.replace_frames(run_id, [FrameRecord(
        asset_id=asset_id, frame_index=0, width=2, height=2,
        preview_thumbhash=b"thumb", kvstore_hash="finalizing-frame", source_ref=str(source),
        payload_ref="finalizing-frame", payload_encoding="zstd", payload_format="zstd_ndarray_c_order",
        payload_dtype="uint8", payload_shape=[2, 2],
    )])
    postgres_repo.upsert_frame_stage_status(
        project_id=str(project["id"]), frame_ids=[str(frame["id"])],
        stage="segment", status="succeeded",
    )

    while_active = client.post("/v2/asset-preparations/preview", headers=manager, json={
        "asset_ids": [asset_id],
    })
    assert while_active.status_code == 200, while_active.text
    active_item = while_active.json()["assets"][0]
    assert active_item["decision"] == "in_progress"
    assert active_item["job_id"] == job_id
    assert active_item["job_status"] == "queued"

    with postgres_repo.connect() as connection:
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.processing_jobs
                SET status = 'succeeded', finished_at = NOW(),
                    result = %s::jsonb
                WHERE id = %s""",
            ('{"reported_source_frame_count": 2, "decoded_source_frame_count": 1, "warnings": ["container frame-count mismatch"]}', job_id),
        )
        connection.commit()
    completed = client.post("/v2/asset-preparations/preview", headers=manager, json={
        "asset_ids": [asset_id],
    })
    assert completed.status_code == 200, completed.text
    completed_item = completed.json()["assets"][0]
    assert completed_item["decision"] == "reuse"
    assert completed_item["stage"] == "refinement_ready"
    assert completed_item["job_id"] is None
    assert completed_item["warnings"] == ["container frame-count mismatch"]
    assert completed.json()["jobs"] == []


def test_preparation_aggregates_segment_batches_and_blocks_on_one_failed_child(postgres_repo, tmp_path):
    project = postgres_repo.create_project(f"prepare-batch-state-{uuid4().hex}")
    manager = _authorization(postgres_repo, project["id"], "manager")
    client = _client(postgres_repo)
    source = tmp_path / "batch-state.avi"
    source.write_bytes(b"batch-state")
    run_id, asset_id = _asset(postgres_repo, project, source)
    frames = postgres_repo.replace_frames(run_id, [FrameRecord(
        asset_id=asset_id, frame_index=index, width=2, height=2,
        preview_thumbhash=f"thumb-{index}".encode(), kvstore_hash=f"batch-frame-{index}",
        source_ref=str(source), payload_ref=f"batch-frame-{index}", payload_encoding="zstd",
        payload_format="zstd_ndarray_c_order", payload_dtype="uint8", payload_shape=[2, 2],
    ) for index in range(2)])
    root = postgres_repo.create_job(
        PipelineStage.EXTRACT_FRAMES, project_id=str(project["id"]), run_id=run_id,
        asset_id=asset_id, status="succeeded", payload={
            "preparation_pipeline": "full_frame_extract_segment_v1",
        }, idempotency_key=f"v2-asset-preparation:{uuid4()}:{asset_id}",
    )
    child_context = {
        "preparation_pipeline": "full_frame_extract_segment_v1",
        "preparation_root_job_id": str(root["id"]),
    }
    first = postgres_repo.create_job(
        PipelineStage.SEGMENT, project_id=str(project["id"]), run_id=run_id, asset_id=asset_id,
        status="succeeded", payload={
            "frame_ids": [str(frames[0]["id"])],
            **child_context,
        },
    )
    failed = postgres_repo.create_job(
        PipelineStage.SEGMENT, project_id=str(project["id"]), run_id=run_id, asset_id=asset_id,
        status="failed", payload={
            "frame_ids": [str(frames[1]["id"])],
            **child_context,
        },
    )
    active = postgres_repo.create_job(
        PipelineStage.SEGMENT, project_id=str(project["id"]), run_id=run_id, asset_id=asset_id,
        status="queued", payload={
            "frame_ids": [str(frames[0]["id"])],
            **child_context,
        },
    )
    postgres_repo.upsert_frame_stage_status(
        project_id=str(project["id"]), frame_ids=[str(frames[0]["id"])],
        stage="segment", status="succeeded", job_id=str(first["id"]),
    )
    with postgres_repo.connect() as connection:
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.frame_processing_status
                SET candidate_detection_status = 'succeeded'
                WHERE project_id = %s AND frame_id = %s""",
            (project["id"], frames[0]["id"]),
        )
        connection.commit()

    preview = client.post("/v2/asset-preparations/preview", headers=manager, json={
        "asset_ids": [asset_id],
    })
    assert preview.status_code == 200, preview.text
    item = preview.json()["assets"][0]
    assert item["frame_count"] == 2
    assert item["segmented_frame_count"] == 1
    assert item["decision"] == "blocked"
    assert item["job_id"] == str(failed["id"])
    assert item["job_status"] == "failed"
    assert str(active["id"]) not in {job["id"] for job in preview.json()["jobs"]}


def test_new_preparation_root_supersedes_older_terminal_failure(postgres_repo, tmp_path):
    project = postgres_repo.create_project(f"prepare-supersede-{uuid4().hex}")
    manager = _authorization(postgres_repo, project["id"], "manager")
    client = _client(postgres_repo)
    source = tmp_path / "supersede.avi"
    source.write_bytes(b"supersede")
    run_id, asset_id = _asset(postgres_repo, project, source)
    old = postgres_repo.create_job(
        PipelineStage.EXTRACT_FRAMES, project_id=str(project["id"]), run_id=run_id,
        asset_id=asset_id, status="failed", payload={
            "preparation_pipeline": "full_frame_extract_segment_v1",
        }, idempotency_key=f"v2-asset-preparation:{uuid4()}:{asset_id}",
    )
    current = postgres_repo.create_job(
        PipelineStage.EXTRACT_FRAMES, project_id=str(project["id"]), run_id=run_id,
        asset_id=asset_id, status="queued", payload={
            "preparation_pipeline": "full_frame_extract_segment_v1",
        }, idempotency_key=f"v2-asset-preparation:{uuid4()}:{asset_id}",
    )

    preview = client.post("/v2/asset-preparations/preview", headers=manager, json={
        "asset_ids": [asset_id],
    })
    assert preview.status_code == 200, preview.text
    item = preview.json()["assets"][0]
    assert item["decision"] == "in_progress"
    assert item["job_id"] == str(current["id"])
    assert str(old["id"]) not in {job["id"] for job in preview.json()["jobs"]}

