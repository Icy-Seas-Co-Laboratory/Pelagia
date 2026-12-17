"""Exercise frozen scientific inputs through the real durable worker."""

from dataclasses import replace
from uuid import UUID, uuid4

import numpy as np
import pytest

import Pelagia.services.refinement_runs as refinement_runs
import Pelagia.workers.stages.versioned_refinement as versioned_refinement
from Pelagia.domain import DetectionRecord, PipelineStage
from Pelagia.processing.frame_codec import encode_array_payload
from Pelagia.processing.roi_codec import ROI_IMAGE_FORMAT, ROI_MASK_FORMAT, encode_roi_pair
from Pelagia.services.context import AppContext
from Pelagia.services.refinement_runs import RefinementRunService
from Pelagia.storage.refinement_generations import RefinementGenerationRepository
from Pelagia.storage.refinement_profile import RefinementProfileConflict, RefinementProfileRepository
from Pelagia.workers.registry import default_handler_registry
from Pelagia.workers.worker import Worker
from test_incremental_processing_submissions import _project_with_frames
from test_postgres import postgres_repo  # noqa: F401 -- shared isolated PostgreSQL fixture


def _candidate(repository, *, encoding="raw"):
    project, asset = _project_with_frames(repository, count=1)
    [frame] = repository.list_frames(asset)
    image = np.array([[3, 5], [7, 9]], dtype=np.uint8)
    seed = np.ones((2, 2), dtype=np.uint8)
    if encoding == "packed_roi":
        roi = mask = encode_roi_pair(image, seed)
        roi_encoding = mask_encoding = "zstd"
        roi_format, mask_format = ROI_IMAGE_FORMAT, ROI_MASK_FORMAT
    else:
        roi, roi_encoding, roi_format = encode_array_payload(image, encoding=encoding)
        mask, mask_encoding, mask_format = encode_array_payload(seed, encoding=encoding)
    record = DetectionRecord(
        run_id=str(frame["run_id"]), frame_id=str(frame["id"]), roi_index=0,
        bbox_x=1, bbox_y=1, bbox_w=2, bbox_h=2,
        crop_bbox_x=1, crop_bbox_y=1, crop_bbox_w=2, crop_bbox_h=2,
        area=4, perimeter=8, major_axis_length=2, minor_axis_length=2,
        min_gray_value=3, mean_gray_value=6,
        roi_payload=roi, mask_payload=mask,
        roi_encoding=roi_encoding, roi_format=roi_format, roi_dtype="uint8", roi_shape=[2, 2],
        mask_encoding=mask_encoding, mask_format=mask_format, mask_dtype="uint8", mask_shape=[2, 2],
    )
    [candidate] = repository.replace_detections(record.run_id, asset, [record])
    return UUID(project), UUID(asset), candidate["id"], record


def _worker(repository):
    repository.config.queue.min_available_memory_fraction = 0
    context = AppContext(config=repository.config, repository=repository)
    return Worker(context, default_handler_registry(), worker_id="versioned-refinement-test")


def _candidate_population(repository, *, count):
    project, asset, _candidate_id, record = _candidate(repository)
    records = [
        replace(
            record,
            roi_index=index,
            bbox_x=index * 3,
            crop_bbox_x=index * 3,
        )
        for index in range(count)
    ]
    inserted = repository.replace_frame_detections(
        record.run_id,
        [record.frame_id],
        records,
        project_id=str(project),
        returning="ids",
    )
    assert len(inserted) == count
    return project, asset


def test_refinement_population_over_one_thousand_is_snapshotted_and_published(postgres_repo):
    project, asset = _candidate_population(postgres_repo, count=1_001)
    runs = RefinementRunService(postgres_repo)

    preview = runs.preview(project_id=project, asset_ids=[asset])
    assert preview["targets"] == [{
        "asset_id": asset,
        "decision": "queue",
        "candidate_count": 1_001,
        "generation_id": None,
        "reason": None,
    }]
    run = runs.submit(
        project_id=project,
        request_id=uuid4(),
        asset_ids=[asset],
        expected_plan_digest=preview["plan_digest"],
    )
    generations = RefinementGenerationRepository(postgres_repo)
    [generation] = generations.list_for_run(run, project_id=project)
    with postgres_repo.connect() as connection:
        frozen_count = connection.execute(
            f"""SELECT count(*) AS total
            FROM {postgres_repo.schema}.refinement_generation_inputs
            WHERE generation_id = %s AND project_id = %s""",
            (generation["id"], project),
        ).fetchone()["total"]
    assert frozen_count == 1_001

    assert _worker(postgres_repo).run_once(stages=[PipelineStage.VERSIONED_ROI_REFINEMENT]) == 1
    completed = generations.get(generation["id"], project_id=project)
    assert completed["job_status"] == "succeeded"
    assert completed["completed_at"] is not None
    assert generations.count_outputs(generation["id"], project_id=project) == 1_001


def test_refinement_manifest_budget_rejects_complete_population_atomically(postgres_repo, monkeypatch):
    project, asset, _candidate_id, _record = _candidate(postgres_repo)
    monkeypatch.setattr(refinement_runs, "MAX_VERSIONED_REFINEMENT_MANIFEST_BYTES_PER_ASSET", 1)
    runs = RefinementRunService(postgres_repo)

    preview = runs.preview(project_id=project, asset_ids=[asset])
    assert preview["plan_digest"] is None
    assert preview["targets"][0]["decision"] == "blocked"
    assert "frozen input manifest exceeds 1 bytes" in preview["targets"][0]["reason"]

    request_id = uuid4()
    with pytest.raises(ValueError, match="frozen input manifest exceeds 1 bytes"):
        runs.submit(project_id=project, request_id=request_id, asset_ids=[asset])
    with postgres_repo.connect() as connection:
        persisted = connection.execute(
            f"""SELECT count(*) AS total FROM {postgres_repo.schema}.processing_runs
            WHERE project_id = %s AND request_id = %s""",
            (project, request_id),
        ).fetchone()["total"]
    assert persisted == 0


def test_worker_refines_across_bounded_decoded_batches_then_publishes_once(postgres_repo, monkeypatch):
    project, asset = _candidate_population(postgres_repo, count=5)
    run = RefinementRunService(postgres_repo).submit(
        project_id=project, request_id=uuid4(), asset_ids=[asset],
    )
    original_prepare = RefinementGenerationRepository.prepare_outputs
    batch_sizes = []

    def capture_batch(self, outputs, *, project_id):
        batch_sizes.append(len(outputs))
        return original_prepare(self, outputs, project_id=project_id)

    monkeypatch.setattr(RefinementGenerationRepository, "prepare_outputs", capture_batch)
    monkeypatch.setattr(versioned_refinement, "MAX_FROZEN_BATCH_DECODED_BYTES", 16)
    monkeypatch.setattr(versioned_refinement, "MAX_FROZEN_BATCH_INPUTS", 10)

    assert _worker(postgres_repo).run_once(stages=[PipelineStage.VERSIONED_ROI_REFINEMENT]) == 1
    generations = RefinementGenerationRepository(postgres_repo)
    [generation] = generations.list_for_run(run, project_id=project)
    assert batch_sizes == [2, 2, 1]
    assert generation["completed_at"] is not None
    assert generations.count_outputs(generation["id"], project_id=project) == 5
    outputs = generations.list_outputs(generation["id"], project_id=project, limit=10)
    for output in outputs:
        assert output["roi_payload_ref"] == output["mask_payload_ref"]
        assert output["roi_format"] == ROI_IMAGE_FORMAT
        assert output["mask_format"] == ROI_MASK_FORMAT
        assert output["roi_payload_bytes"] == output["mask_payload_bytes"]


def test_staged_batch_failure_leaves_generation_unpublished(postgres_repo, monkeypatch):
    project, asset = _candidate_population(postgres_repo, count=3)
    run = RefinementRunService(postgres_repo).submit(
        project_id=project, request_id=uuid4(), asset_ids=[asset],
    )
    original_prepare = RefinementGenerationRepository.prepare_outputs
    calls = 0

    def fail_second_batch(self, outputs, *, project_id):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("staged output failure")
        return original_prepare(self, outputs, project_id=project_id)

    monkeypatch.setattr(RefinementGenerationRepository, "prepare_outputs", fail_second_batch)
    monkeypatch.setattr(versioned_refinement, "MAX_FROZEN_BATCH_DECODED_BYTES", 8)
    monkeypatch.setattr(versioned_refinement, "MAX_FROZEN_BATCH_INPUTS", 10)

    assert _worker(postgres_repo).run_once(stages=[PipelineStage.VERSIONED_ROI_REFINEMENT]) == 1
    generations = RefinementGenerationRepository(postgres_repo)
    [generation] = generations.list_for_run(run, project_id=project)
    assert calls == 2
    assert generation["completed_at"] is None
    assert generation["job_status"] == "queued"
    assert generations.count_outputs(generation["id"], project_id=project) == 0


def test_missing_prepared_output_is_rejected_before_atomic_publication(postgres_repo, monkeypatch):
    project, asset = _candidate_population(postgres_repo, count=3)
    run = RefinementRunService(postgres_repo).submit(
        project_id=project, request_id=uuid4(), asset_ids=[asset],
    )
    original_publish = RefinementGenerationRepository.publish_prepared

    def omit_last_output(self, *, outputs, **kwargs):
        return original_publish(self, outputs=outputs[:-1], **kwargs)

    monkeypatch.setattr(RefinementGenerationRepository, "publish_prepared", omit_last_output)

    assert _worker(postgres_repo).run_once(stages=[PipelineStage.VERSIONED_ROI_REFINEMENT]) == 1
    generations = RefinementGenerationRepository(postgres_repo)
    [generation] = generations.list_for_run(run, project_id=project)
    assert generation["completed_at"] is None
    assert generation["job_status"] == "queued"
    assert generations.count_outputs(generation["id"], project_id=project) == 0


def test_preview_rejects_one_input_over_decoded_resource_limit(postgres_repo, monkeypatch):
    project, asset, _candidate_id, _record = _candidate(postgres_repo)
    monkeypatch.setattr(refinement_runs, "MAX_VERSIONED_REFINEMENT_DECODED_BYTES_PER_INPUT", 7)

    preview = RefinementRunService(postgres_repo).preview(project_id=project, asset_ids=[asset])
    assert preview["plan_digest"] is None
    assert preview["targets"][0]["decision"] == "blocked"
    assert "per-input limit of 7 bytes" in preview["targets"][0]["reason"]


def test_preview_allows_aggregate_encoded_bytes_over_per_input_budget(postgres_repo, monkeypatch):
    project, asset = _candidate_population(postgres_repo, count=5)
    monkeypatch.setattr(refinement_runs, "MAX_VERSIONED_REFINEMENT_REFERENCE_BYTES_PER_INPUT", 10)

    preview = RefinementRunService(postgres_repo).preview(project_id=project, asset_ids=[asset])
    assert preview["targets"][0]["decision"] == "queue"
    assert preview["targets"][0]["candidate_count"] == 5

    monkeypatch.setattr(refinement_runs, "MAX_VERSIONED_REFINEMENT_REFERENCE_BYTES_PER_INPUT", 7)
    blocked = RefinementRunService(postgres_repo).preview(project_id=project, asset_ids=[asset])
    assert blocked["targets"][0]["decision"] == "blocked"
    assert "encoded payloads exceed the per-input limit of 7 bytes" in blocked["targets"][0]["reason"]


def test_active_or_failed_v2_preparation_blocks_partial_snapshot_without_consuming_intent(postgres_repo):
    project, asset, _candidate_id, record = _candidate(postgres_repo)
    postgres_repo.upsert_frame_stage_status(
        project_id=str(project), frame_ids=[record.frame_id], stage="segment", status="succeeded",
    )
    root = postgres_repo.create_job(
        PipelineStage.EXTRACT_FRAMES,
        project_id=str(project), run_id=record.run_id, asset_id=str(asset), status="succeeded",
        payload={"preparation_pipeline": "full_frame_extract_segment_v1"},
        idempotency_key=f"v2-asset-preparation:{uuid4()}:{asset}",
    )
    postgres_repo.create_job(
        PipelineStage.SEGMENT,
        project_id=str(project), run_id=record.run_id, asset_id=str(asset), status="succeeded",
        payload={"preparation_pipeline": "full_frame_extract_segment_v1",
                 "preparation_root_job_id": str(root["id"]), "frame_ids": [record.frame_id]},
    )
    sibling = postgres_repo.create_job(
        PipelineStage.SEGMENT,
        project_id=str(project), run_id=record.run_id, asset_id=str(asset), status="queued",
        payload={"preparation_pipeline": "full_frame_extract_segment_v1",
                 "preparation_root_job_id": str(root["id"]), "frame_ids": [record.frame_id]},
    )
    service = RefinementRunService(postgres_repo)

    active = service.preview(project_id=project, asset_ids=[asset])
    assert active["targets"][0]["decision"] == "blocked"
    assert "preparation is still in progress" in active["targets"][0]["reason"]
    request_id = uuid4()
    with pytest.raises(ValueError, match="preparation is still in progress"):
        service.submit(project_id=project, request_id=request_id, asset_ids=[asset])
    with postgres_repo.connect() as connection:
        assert connection.execute(
            f"SELECT count(*) AS total FROM {postgres_repo.schema}.processing_runs "
            "WHERE project_id = %s AND request_id = %s",
            (project, request_id),
        ).fetchone()["total"] == 0
        connection.execute(
            f"UPDATE {postgres_repo.schema}.processing_jobs "
            "SET status = 'failed', error_message = 'batch failed', finished_at = NOW() WHERE id = %s",
            (sibling["id"],),
        )
        connection.commit()

    failed = service.preview(project_id=project, asset_ids=[asset])
    assert failed["targets"][0]["decision"] == "blocked"
    assert "retry or resume" in failed["targets"][0]["reason"]
    with postgres_repo.connect() as connection:
        connection.execute(
            f"UPDATE {postgres_repo.schema}.processing_jobs "
            "SET status = 'succeeded', error_message = NULL WHERE id = %s",
            (sibling["id"],),
        )
        connection.execute(
            f"UPDATE {postgres_repo.schema}.frame_processing_status "
            "SET candidate_detection_status = 'succeeded', candidate_detection_count = 1 "
            "WHERE project_id = %s AND frame_id = %s",
            (project, record.frame_id),
        )
        connection.commit()

    ready = service.preview(project_id=project, asset_ids=[asset])
    assert ready["targets"][0]["decision"] == "queue", ready["targets"][0]["reason"]
    assert ready["targets"][0]["candidate_count"] == 1


@pytest.mark.parametrize("encoding", ["zstd", "packed_roi"])
def test_retained_refinement_reuse_and_promotion_leave_legacy_history_intact(postgres_repo, encoding):
    project, asset, candidate, record = _candidate(postgres_repo, encoding=encoding)
    [legacy] = postgres_repo.upsert_refined_detections([(str(candidate), record)], project_id=str(project))
    label = postgres_repo.create_curation_label(project_id=str(project), name="known-roi")
    [assertion] = postgres_repo.assign_curation_labels(
        project_id=str(project), roi_ids=[str(legacy["id"])], label_id=str(label["id"]),
        actor_user_id=None, actor_username="reviewer",
    )
    runs = RefinementRunService(postgres_repo)
    generations = RefinementGenerationRepository(postgres_repo)
    profiles = RefinementProfileRepository(postgres_repo)
    worker = _worker(postgres_repo)
    stage = PipelineStage.VERSIONED_ROI_REFINEMENT

    request_id = uuid4()
    baseline = runs.submit(project_id=project, request_id=request_id, asset_ids=[asset])
    assert runs.submit(project_id=project, request_id=request_id, asset_ids=[asset]) == baseline
    assert worker.run_once(stages=[stage]) == 1
    [first] = generations.list_for_run(baseline, project_id=project)
    [first_roi] = generations.list_outputs(first["id"], project_id=project)
    assert first["completed_at"] is not None
    assert first_roi["id"] != legacy["id"]

    reuse = runs.submit(project_id=project, request_id=uuid4(), asset_ids=[asset], policy="refresh")
    [reused] = generations.list_for_run(reuse, project_id=project)
    assert reused["id"] == first["id"]
    assert worker.run_once(stages=[stage]) == 0
    preferred = profiles.promote(project_id=project, asset_id=asset, generation_id=first["id"], expected_revision=0)
    assert preferred["revision"] == 1

    experiment = runs.submit(project_id=project, request_id=uuid4(), asset_ids=[asset], policy="experiment")
    [second] = generations.list_for_run(experiment, project_id=project)
    assert second["id"] != first["id"]
    assert second["fingerprint"] == first["fingerprint"]
    with pytest.raises(ValueError, match="completed"):
        profiles.promote(project_id=project, asset_id=asset, generation_id=second["id"], expected_revision=1)
    assert worker.run_once(stages=[stage]) == 1
    [second_roi] = generations.list_outputs(second["id"], project_id=project)
    assert second_roi["id"] != first_roi["id"]
    assert profiles.preferred(project_id=project, asset_id=asset) == preferred
    assert profiles.promote(
        project_id=project, asset_id=asset, generation_id=second["id"], expected_revision=1,
    )["revision"] == 2
    with pytest.raises(RefinementProfileConflict, match="current revision"):
        profiles.promote(project_id=project, asset_id=asset, generation_id=first["id"], expected_revision=1)

    other = postgres_repo.create_project("other-refinement-project")["id"]
    assert generations.get(first["id"], project_id=other) is None
    assert generations.get_output(first_roi["id"], project_id=other) is None
    assert generations.get_output(first_roi["id"], project_id=project)["id"] == first_roi["id"]
    assert generations.production_roi_count(project_id=project) == 1
    assert generations.production_roi_count(project_id=other) == 0
    [historical] = generations.list_for_run(baseline, project_id=project)
    assert historical["id"] == first["id"]
    assert [item["id"] for item in postgres_repo.list_refined_detections(record.frame_id, project_id=str(project))] == [legacy["id"]]
    with postgres_repo.connect() as connection:
        assert connection.execute(
            f"SELECT refined_detection_id FROM {postgres_repo.schema}.roi_label_annotations WHERE id = %s",
            (assertion["id"],),
        ).fetchone()["refined_detection_id"] == legacy["id"]
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.raw_assets
                SET metadata=metadata || '{{"asset_archive":{{}}}}'::jsonb WHERE id=%s""",
            (asset,),
        )
        connection.commit()
    assert generations.production_roi_count(project_id=project) == 0


def test_worker_uses_frozen_candidate_geometry_and_payload_after_legacy_edit(postgres_repo):
    project, asset, candidate, record = _candidate(postgres_repo)
    runs = RefinementRunService(postgres_repo)
    run = runs.submit(project_id=project, request_id=uuid4(), asset_ids=[asset])
    changed = replace(record, bbox_x=0, crop_bbox_x=0, roi_payload=bytes([40, 40, 40, 40]))
    postgres_repo.replace_frame_detections(record.run_id, [record.frame_id], [changed], project_id=str(project))

    assert _worker(postgres_repo).run_once(stages=[PipelineStage.VERSIONED_ROI_REFINEMENT]) == 1
    generations = RefinementGenerationRepository(postgres_repo)
    [generation] = generations.list_for_run(run, project_id=project)
    [output] = generations.list_outputs(generation["id"], project_id=project)
    assert output["candidate_detection_id"] == candidate
    assert output["bbox_x"] == 1
    assert output["mean_gray_value"] == 6


def test_zero_observations_require_completed_segmentation(postgres_repo):
    project, asset = (UUID(value) for value in _project_with_frames(postgres_repo, count=1))
    [frame] = postgres_repo.list_frames(str(asset), project_id=str(project))
    runs = RefinementRunService(postgres_repo)
    request_id = uuid4()
    with pytest.raises(ValueError, match="completed legacy segmentation"):
        runs.submit(project_id=project, request_id=request_id, asset_ids=[asset])
    postgres_repo.upsert_frame_stage_status(
        project_id=str(project), frame_ids=[str(frame["id"])], stage="segment", status="succeeded",
    )
    run = runs.submit(project_id=project, request_id=request_id, asset_ids=[asset])
    assert _worker(postgres_repo).run_once(stages=[PipelineStage.VERSIONED_ROI_REFINEMENT]) == 1
    generations = RefinementGenerationRepository(postgres_repo)
    [generation] = generations.list_for_run(run, project_id=project)
    assert generation["job_status"] == "succeeded"
    assert generation["completed_at"] is not None
    assert generations.list_outputs(generation["id"], project_id=project) == []


@pytest.mark.parametrize("packed", [False, True])
def test_worker_retry_after_publication_keeps_output_identity(postgres_repo, monkeypatch, packed):
    project, asset, candidate, record = _candidate(postgres_repo)
    run = RefinementRunService(postgres_repo).submit(project_id=project, request_id=uuid4(), asset_ids=[asset])
    generations = RefinementGenerationRepository(postgres_repo)
    [generation] = generations.list_for_run(run, project_id=project)
    if not packed:
        # Jobs frozen before the new layout did not carry a packed-mode flag.
        postgres_repo.update_job_payload(str(generation["job_id"]), {"generation_id": str(generation["id"])})
    worker = _worker(postgres_repo)
    stage = PipelineStage.VERSIONED_ROI_REFINEMENT
    with monkeypatch.context() as crash:
        crash.setattr(postgres_repo, "complete_job", lambda *_args, **_kwargs: None)
        assert worker.run_once(stages=[stage]) == 1

    [generation] = generations.list_for_run(run, project_id=project)
    [output] = generations.list_outputs(generation["id"], project_id=project)
    assert output["roi_format"] == (ROI_IMAGE_FORMAT if packed else "raw_ndarray_c_order")
    assert generation["job_status"] == "leased"
    job = postgres_repo.get_job(str(generation["job_id"]), project_id=str(project))
    with pytest.raises(ValueError, match="differ from the generation publication"):
        generations.publish(
            generation_id=generation["id"], project_id=project, job_id=job["id"],
            worker_id=worker.worker_id, lease_token=job["lease_token"],
            outputs=[(candidate, replace(record, roi_index=1))],
        )
    with postgres_repo.connect() as connection:
        connection.execute(
            f"UPDATE {postgres_repo.schema}.processing_jobs SET lease_expires_at = NOW() WHERE id = %s",
            (generation["job_id"],),
        )
        connection.commit()
    assert postgres_repo.requeue_expired_jobs()["queued"] == 1
    with postgres_repo.connect() as connection:
        connection.execute(
            f"UPDATE {postgres_repo.schema}.processing_jobs SET available_at = NOW() WHERE id = %s",
            (generation["job_id"],),
        )
        connection.commit()
    assert worker.run_once(stages=[stage]) == 1
    assert generations.list_outputs(generation["id"], project_id=project) == [output]
    assert generations.get(generation["id"], project_id=project)["job_status"] == "succeeded"
