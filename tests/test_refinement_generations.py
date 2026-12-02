"""Exercise frozen scientific inputs through the real durable worker."""

from dataclasses import replace
from uuid import UUID, uuid4

import numpy as np
import pytest

from Pelagia.domain import DetectionRecord, PipelineStage
from Pelagia.processing.frame_codec import encode_array_payload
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
    roi, roi_encoding, roi_format = encode_array_payload(np.array([[3, 5], [7, 9]], dtype=np.uint8), encoding=encoding)
    mask, mask_encoding, mask_format = encode_array_payload(np.ones((2, 2), dtype=np.uint8), encoding=encoding)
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


def test_retained_refinement_reuse_and_promotion_leave_legacy_history_intact(postgres_repo):
    project, asset, candidate, record = _candidate(postgres_repo, encoding="zstd")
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
    [historical] = generations.list_for_run(baseline, project_id=project)
    assert historical["id"] == first["id"]
    assert [item["id"] for item in postgres_repo.list_refined_detections(record.frame_id, project_id=str(project))] == [legacy["id"]]
    with postgres_repo.connect() as connection:
        assert connection.execute(
            f"SELECT refined_detection_id FROM {postgres_repo.schema}.roi_label_annotations WHERE id = %s",
            (assertion["id"],),
        ).fetchone()["refined_detection_id"] == legacy["id"]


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


def test_worker_retry_after_publication_keeps_output_identity(postgres_repo, monkeypatch):
    project, asset, candidate, record = _candidate(postgres_repo)
    run = RefinementRunService(postgres_repo).submit(project_id=project, request_id=uuid4(), asset_ids=[asset])
    worker = _worker(postgres_repo)
    stage = PipelineStage.VERSIONED_ROI_REFINEMENT
    with monkeypatch.context() as crash:
        crash.setattr(postgres_repo, "complete_job", lambda *_args, **_kwargs: None)
        assert worker.run_once(stages=[stage]) == 1

    generations = RefinementGenerationRepository(postgres_repo)
    [generation] = generations.list_for_run(run, project_id=project)
    [output] = generations.list_outputs(generation["id"], project_id=project)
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
