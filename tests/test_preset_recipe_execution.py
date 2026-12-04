from __future__ import annotations

import hashlib
import json
from uuid import uuid4

import cv2
import numpy as np
import pytest

from Pelagia.domain import PipelineStage
from Pelagia.services.preset_recipe_execution import centered_frames
from Pelagia.services.processing_populations import ProcessingPopulationService
from Pelagia.services.processing_presets import (
    ProcessingPresetService,
    PRESET_PIPELINE_VERSION,
)
from Pelagia.services.processing_queue import ProcessingSubmissionService
from Pelagia.services.processing_recipe_io import read_recipe_product
from Pelagia.storage.processing_recipe_products import ProcessingRecipeProductRepository
from Pelagia.workers.registry import default_handler_registry
from Pelagia.workers.worker import Worker
from test_postgres import postgres_repo
from test_processing_recipe_io_integration import _environment, _settings


def test_streaming_centered_windows_keep_width_and_decode_once():
    seen = []

    def decode():
        for index in range(7):
            seen.append(index)
            yield np.full((3, 4), index, np.uint8)

    result = list(centered_frames(decode(), 7, 5))
    assert seen == list(range(7))
    assert [item[3] for item in result] == [[0, 1, 2, 3, 4]] * 3 + [[1, 2, 3, 4, 5]] + [
        [2, 3, 4, 5, 6]
    ] * 3
    assert [int(item[1][0, 0]) for item in result] == list(range(7))


def _setup(repository, tmp_path, *, correction="none"):
    env = _environment(repository, source_scan_mode="line_scan")
    path = tmp_path / "raw.avi"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 5, (40, 32))
    if not writer.isOpened():
        pytest.skip("MJPG codec unavailable")
    for offset in range(5):
        image = np.full((32, 40, 3), 220, np.uint8)
        image[8:18, 11 + offset : 20 + offset] = 40
        writer.write(image)
    writer.release()
    metadata = {
        "source_scan_mode": "line_scan",
        "source_foreground_polarity": "dark",
        "line_scan_geometry": {"scan_axis": "y"},
    }
    with repository.connect() as connection:
        connection.execute(
            f"UPDATE {repository.schema}.raw_assets SET path=%s, checksum=%s, size_bytes=%s, metadata=%s::jsonb WHERE id=%s",
            (
                str(path),
                "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest(),
                path.stat().st_size,
                json.dumps(metadata),
                env.asset_id,
            ),
        )
        # Existing frame is preserved, but its acquisition facts must agree.
        connection.execute(
            f"UPDATE {repository.schema}.frames SET metadata=metadata || %s::jsonb WHERE asset_id=%s",
            (json.dumps(metadata), env.asset_id),
        )
        connection.commit()
    service = ProcessingPresetService(env.context)
    settings = _settings(correction_mode=correction)
    if correction != "none":
        settings["preprocessing"]["correction_window_size"] = 3
    preset = service.create(
        project_id=env.project_id,
        name="Streaming fixture",
        description=None,
        pipeline_version=PRESET_PIPELINE_VERSION,
        settings=settings,
        compatibility={},
        actor_user_id=None,
        actor_username="test",
    )
    return env, preset


@pytest.mark.parametrize("correction", ["none", "mean_background", "flatfield_profile"])
def test_preset_population_executes_raw_video_with_frozen_settings_and_keeps_prior_inputs(
    postgres_repo, tmp_path, correction
):
    env, preset = _setup(postgres_repo, tmp_path, correction=correction)
    original = postgres_repo.get_frame(str(env.frame["id"]), project_id=env.project_id)
    population = ProcessingPopulationService(postgres_repo)
    request = {
        "operation": "preset",
        "preset_revision_id": str(preset["current_revision"]["id"]),
        "selection": {"mode": "explicit", "asset_ids": [env.asset_id]},
    }
    submitted = population.submit(
        project_id=env.project_id, request_id=str(uuid4()), request=request
    )
    director = ProcessingSubmissionService(env.context)
    assert director.dispatch(limit=1) == 1
    assert director.dispatch(limit=1) == 1
    state = population.status(
        project_id=env.project_id, submission_id=str(submitted["id"])
    )
    assert state["blocked_count"] == 0, state
    [child] = state["child_runs"]
    job_id = str(child["id"])
    worker = Worker(
        env.context, default_handler_registry(), worker_id="registered-preset-test"
    )
    assert worker.run_once(stages=[PipelineStage.SEGMENT]) == 1
    job = postgres_repo.get_job(job_id, project_id=env.project_id)
    assert job["status"] == "succeeded", job.get("error_message")
    assert job["result"]["frame_count"] == 5
    prior_after = postgres_repo.get_frame(
        str(env.frame["id"]), project_id=env.project_id
    )
    assert prior_after == original
    checkpoints = ProcessingRecipeProductRepository(postgres_repo)
    first = checkpoints.get_for_job_unit(
        job_id, "source-frame:0", project_id=env.project_id
    )
    last = checkpoints.get_for_job_unit(
        job_id, "source-frame:4", project_id=env.project_id
    )
    assert first["result_metadata"]["preset_revision_id"] == str(
        preset["current_revision"]["id"]
    )
    assert last["result_metadata"]["correction_window_indices"] == (
        [4] if correction == "none" else [2, 3, 4]
    )
    assert first["result_metadata"]["correction_window_indices"] == (
        [0] if correction == "none" else [0, 1, 2]
    )
    mask = read_recipe_product(
        env.context, env.project_id, str(first["id"]), "threshold_mask"
    )
    assert mask.shape == (32, 40)
    if correction == "none":
        assert 0 < np.count_nonzero(mask) < mask.size // 2


def test_source_change_after_membership_freeze_blocks_without_writes(
    postgres_repo, tmp_path
):
    env, preset = _setup(postgres_repo, tmp_path)
    population = ProcessingPopulationService(postgres_repo)
    submitted = population.submit(
        project_id=env.project_id,
        request_id=str(uuid4()),
        request={
            "operation": "preset",
            "preset_revision_id": str(preset["current_revision"]["id"]),
            "selection": {"mode": "explicit", "asset_ids": [env.asset_id]},
        },
    )
    director = ProcessingSubmissionService(env.context)
    director.dispatch(limit=1)
    with postgres_repo.connect() as connection:
        connection.execute(
            f"UPDATE {postgres_repo.schema}.raw_assets SET metadata=metadata || %s::jsonb WHERE id=%s",
            (json.dumps({"source_foreground_polarity": "bright"}), env.asset_id),
        )
        connection.commit()
    director.dispatch(limit=1)
    state = population.status(
        project_id=env.project_id, submission_id=str(submitted["id"])
    )
    assert state["blocked_count"] == 1
    assert "facts changed" in state["child_runs"][0]["outcome"]["reason"]
    assert env.output_store.writes == 0


def test_frozen_recipe_retry_does_not_duplicate_submission_or_rebind_policy(
    postgres_repo, tmp_path, monkeypatch
):
    env, preset = _setup(postgres_repo, tmp_path)
    population = ProcessingPopulationService(postgres_repo)
    request = {
        "operation": "preset",
        "preset_revision_id": str(preset["current_revision"]["id"]),
        "selection": {"mode": "explicit", "asset_ids": [env.asset_id]},
    }
    request_id = str(uuid4())
    first = population.submit(
        project_id=env.project_id, request_id=request_id, request=request
    )

    def changed_settings(*args):
        raise AssertionError(
            "Retry must retain accepted settings, not resolve current preferences"
        )

    monkeypatch.setattr(population, "_preset_snapshot", changed_settings)
    retry = population.submit(
        project_id=env.project_id, request_id=request_id, request=request
    )
    assert retry["id"] == first["id"]
    assert retry["request"]["_preset_snapshot"] == first["request"]["_preset_snapshot"]


def test_cancelled_preset_worker_does_not_publish_partial_frame(
    postgres_repo, tmp_path, monkeypatch
):
    env, preset = _setup(postgres_repo, tmp_path)
    population = ProcessingPopulationService(postgres_repo)
    submitted = population.submit(
        project_id=env.project_id,
        request_id=str(uuid4()),
        request={
            "operation": "preset",
            "preset_revision_id": str(preset["current_revision"]["id"]),
            "selection": {"mode": "explicit", "asset_ids": [env.asset_id]},
        },
    )
    director = ProcessingSubmissionService(env.context)
    director.dispatch(limit=1)
    director.dispatch(limit=1)
    [child] = population.status(
        project_id=env.project_id, submission_id=str(submitted["id"])
    )["child_runs"]
    job_id = str(child["id"])
    original = ProcessingRecipeProductRepository.publish

    def cancel_before_publish(repo, **kwargs):
        postgres_repo.cancel_jobs(
            project_id=env.project_id, job_ids=[job_id], reason="test publication fence"
        )
        return original(repo, **kwargs)

    monkeypatch.setattr(
        ProcessingRecipeProductRepository, "publish", cancel_before_publish
    )
    Worker(
        env.context, default_handler_registry(), worker_id="cancel-preset-test"
    ).run_once(stages=[PipelineStage.SEGMENT])
    assert (
        postgres_repo.get_job(job_id, project_id=env.project_id)["status"]
        == "cancelled"
    )
    assert (
        ProcessingRecipeProductRepository(postgres_repo).get_for_job_unit(
            job_id, "source-frame:0", project_id=env.project_id
        )
        is None
    )


def test_verification_rejects_hash_to_decode_race(tmp_path):
    from Pelagia.services.preset_recipe_execution import _verify_source

    path = tmp_path / "source.bin"
    path.write_bytes(b"original")
    checksum = "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
    changed = False

    def mutate_after_read():
        nonlocal changed
        if not changed:
            changed = True
            path.write_bytes(b"changed!")

    with pytest.raises(ValueError, match="changed while"):
        _verify_source(path, "image", checksum, mutate_after_read)


def test_sequence_decoder_uses_verified_member_revisions(tmp_path):
    from Pelagia.services.preset_recipe_execution import _frames, _verify_source

    path = tmp_path / "sequence"
    path.mkdir()
    for index in range(3):
        cv2.imwrite(str(path / f"{index}.png"), np.full((8, 8), index, np.uint8))
    digest = hashlib.sha256()
    for member in sorted(path.iterdir()):
        digest.update(member.name.encode())
        digest.update(member.read_bytes())
    verified = _verify_source(
        path, "image_sequence", "sha256:" + digest.hexdigest(), lambda: None
    )
    cv2.imwrite(str(path / "1.png"), np.full((8, 8), 100, np.uint8))
    count, frames = _frames(path, "image_sequence", verified)
    assert count == 3
    next(frames)
    with pytest.raises(ValueError, match="changed during"):
        next(frames)


def test_recorded_product_reads_are_project_scoped_and_paged(postgres_repo, tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from Pelagia.api.routes.v2 import router
    from test_api_v2 import _authorization

    env, preset = _setup(postgres_repo, tmp_path)
    population = ProcessingPopulationService(postgres_repo)
    submitted = population.submit(
        project_id=env.project_id,
        request_id=str(uuid4()),
        request={
            "operation": "preset",
            "preset_revision_id": str(preset["current_revision"]["id"]),
            "selection": {"mode": "explicit", "asset_ids": [env.asset_id]},
        },
    )
    director = ProcessingSubmissionService(env.context)
    director.dispatch(limit=1)
    director.dispatch(limit=1)
    child = population.status(
        project_id=env.project_id, submission_id=str(submitted["id"])
    )["child_runs"][0]
    Worker(
        env.context, default_handler_registry(), worker_id="product-read-api"
    ).run_once(stages=[PipelineStage.SEGMENT])
    app = FastAPI()
    app.include_router(router)
    app.state.context = env.context
    client = TestClient(app)
    viewer = _authorization(postgres_repo, env.project_id, "viewer")
    other_project = str(
        postgres_repo.create_project("recipe-other-" + str(uuid4()))["id"]
    )
    outsider = _authorization(postgres_repo, other_project, "viewer")
    path = f"/v2/recipe-products/jobs/{child['id']}"
    page = client.get(path + "?limit=2", headers=viewer)
    assert page.status_code == 200
    result = page.json()
    assert len(result["frames"]) == 2 and result["next_after_frame"] == 1
    assert client.get(path, headers=outsider).status_code == 404
    checkpoint = result["frames"][0]["id"]
    product_path = f"/v2/recipe-products/checkpoints/{checkpoint}"
    products = client.get(
        product_path + "?role=threshold_mask&limit=1", headers=viewer
    ).json()["products"]
    assert [product["product_key"] for product in products] == ["threshold_mask"]
    image = client.get(product_path + "/image?key=threshold_mask", headers=viewer)
    assert image.status_code == 200 and image.headers["content-type"] == "image/png"
    assert (
        client.get(
            product_path + "/image?key=threshold_mask", headers=outsider
        ).status_code
        == 404
    )
    assert client.get(product_path, headers=outsider).json()["products"] == []


def test_api_only_codec_override_is_frozen_without_changing_project(
    postgres_repo, tmp_path
):
    env, preset = _setup(postgres_repo, tmp_path)
    population = ProcessingPopulationService(postgres_repo)
    baseline = population._preset_snapshot(
        env.project_id, str(preset["current_revision"]["id"])
    )
    submitted = population.submit(
        project_id=env.project_id,
        request_id=str(uuid4()),
        request={
            "operation": "preset",
            "preset_revision_id": str(preset["current_revision"]["id"]),
            "selection": {"mode": "explicit", "asset_ids": [env.asset_id]},
            "storage_overrides": {
                "frame_encoding": "png",
                "small_roi_encoding": "png",
                "large_roi_encoding": "png",
            },
        },
    )
    frozen = submitted["request"]["_preset_snapshot"]["storage_policy"]
    assert (
        frozen["frame"]["encoding"] == "png"
        and frozen["small_roi"]["encoding"] == "png"
    )
    assert (
        population._preset_snapshot(
            env.project_id, str(preset["current_revision"]["id"])
        )["storage_policy"]
        == baseline["storage_policy"]
    )
