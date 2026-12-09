from __future__ import annotations

import hashlib
import json
from uuid import uuid4

import cv2
import numpy as np
import pytest

from Pelagia.domain import PipelineStage
from Pelagia.processing import recipe_fingerprints
from Pelagia.services.preset_recipe_execution import _frames, centered_frames, queue_asset
from Pelagia.services.processing_populations import ProcessingPopulationService
from Pelagia.services.processing_presets import (
    ProcessingPresetService,
    PRESET_PIPELINE_VERSION,
)
from Pelagia.services.processing_readiness import ProcessingReadinessService
from Pelagia.services.processing_queue import ProcessingSubmissionService
from Pelagia.services.processing_recipe_io import read_recipe_product
from Pelagia.storage.processing_recipe_products import ProcessingRecipeProductRepository
from Pelagia.storage.recipe_stage_reuse import RecipeStageReuseRepository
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


class _ReportedVideoCapture:
    def __init__(self, reported_count, reads):
        self.reported_count = reported_count
        self.reads = list(reads)
        self.read_count = 0
        self.released = False

    def isOpened(self):
        return True

    def get(self, prop):
        assert prop == cv2.CAP_PROP_FRAME_COUNT
        return self.reported_count

    def read(self):
        self.read_count += 1
        result = self.reads.pop(0) if self.reads else (False, None)
        if isinstance(result, BaseException):
            raise result
        return result

    def release(self):
        self.released = True


@pytest.mark.parametrize("reported_count", [0, 6])
def test_video_unknown_or_underreported_count_decodes_to_first_eof(
    monkeypatch, reported_count
):
    decoded = [np.full((3, 4), index, np.uint8) for index in range(7)]
    capture = _ReportedVideoCapture(
        reported_count, [(True, image) for image in decoded] + [(False, None)]
    )
    monkeypatch.setattr(cv2, "VideoCapture", lambda _path: capture)
    monkeypatch.setattr(
        "Pelagia.services.preset_recipe_execution._verify_video_packet_count",
        lambda *_args, **_kwargs: pytest.fail("underreports do not need packet proof"),
    )
    diagnostics = {}
    reported, frames = _frames(__file__, "video", diagnostics=diagnostics)
    result = list(centered_frames(frames, reported, 5))
    assert reported == reported_count
    assert [item[3] for item in result] == [[0, 1, 2, 3, 4]] * 3 + [
        [1, 2, 3, 4, 5], [2, 3, 4, 5, 6], [2, 3, 4, 5, 6], [2, 3, 4, 5, 6]
    ]
    assert [int(item[1][0, 0]) for item in result] == list(range(7))
    assert diagnostics["source_frame_count_decoded"] == 7
    assert diagnostics["frame_count_mismatch"] is bool(reported_count)
    assert capture.read_count == 8
    assert capture.released


def test_video_header_overreport_requires_matching_packet_proof(monkeypatch):
    decoded = [np.full((3, 4), index, np.uint8) for index in range(7)]
    capture = _ReportedVideoCapture(
        20, [(True, image) for image in decoded] + [(False, None)]
    )
    verified = []

    def verify(path, *, decoded_count, reported_count):
        verified.append((path, decoded_count, reported_count))
        return {"tool": "ffprobe", "packet_count": decoded_count}

    monkeypatch.setattr(cv2, "VideoCapture", lambda _path: capture)
    monkeypatch.setattr(
        "Pelagia.services.preset_recipe_execution._verify_video_packet_count", verify
    )
    diagnostics = {}
    reported, frames = _frames(__file__, "video", diagnostics=diagnostics)
    result = list(centered_frames(frames, reported, 5))
    assert [int(item[1][0, 0]) for item in result] == list(range(7))
    assert verified == [(__file__, 7, 20)]
    assert diagnostics["packet_count_verification"] == {
        "tool": "ffprobe", "packet_count": 7
    }
    assert diagnostics["frame_count_completion_basis"] == (
        "opencv_first_decoder_eof_verified_against_ffprobe_packet_count"
    )
    assert capture.read_count == 8
    assert capture.released


@pytest.mark.parametrize(
    "failure",
    [
        "ffprobe is unavailable; decoded prefix retained",
        "packet count does not match decoded prefix",
    ],
)
def test_video_header_overreport_keeps_decoded_prefix_when_ffprobe_is_unavailable_or_disagrees(
    monkeypatch, failure
):
    decoded = [np.full((3, 4), index, np.uint8) for index in range(4)]
    capture = _ReportedVideoCapture(
        20, [(True, image) for image in decoded] + [(False, None)]
    )
    monkeypatch.setattr(cv2, "VideoCapture", lambda _path: capture)

    def reject(*_args, **_kwargs):
        raise ValueError(failure)

    monkeypatch.setattr(
        "Pelagia.services.preset_recipe_execution._verify_video_packet_count", reject
    )
    diagnostics = {}
    reported, frames = _frames(__file__, "video", diagnostics=diagnostics)
    result = list(centered_frames(frames, reported, 1))
    assert [int(item[1][0, 0]) for item in result] == list(range(4))
    assert diagnostics["packet_count_verification"] == {
        "tool": "ffprobe", "verified": False, "error": failure,
    }
    assert diagnostics["coverage_uncertain"] is True
    assert failure in diagnostics["warnings"][-1]
    assert capture.read_count == 5
    assert capture.released


def test_video_first_failed_read_is_terminal_even_if_a_later_read_would_succeed(monkeypatch):
    decoded = [np.full((3, 4), index, np.uint8) for index in range(5)]
    capture = _ReportedVideoCapture(
        8,
        [(True, image) for image in decoded[:4]]
        + [(False, None), (True, decoded[4])],
    )
    monkeypatch.setattr(cv2, "VideoCapture", lambda _path: capture)
    monkeypatch.setattr(
        "Pelagia.services.preset_recipe_execution._verify_video_packet_count",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            ValueError("packet count does not match decoded prefix")
        ),
    )
    diagnostics = {}
    reported, frames = _frames(__file__, "video", diagnostics=diagnostics)
    result = list(centered_frames(frames, reported, 1))
    assert [int(item[1][0, 0]) for item in result] == list(range(4))
    assert diagnostics["source_frame_count_decoded"] == 4
    assert diagnostics["decoder_termination"] == "first_failed_read"
    assert diagnostics["coverage_uncertain"] is True
    assert capture.read_count == 5
    assert capture.released


def test_video_decoder_error_is_terminal_and_preserves_its_contiguous_prefix(monkeypatch):
    decoded = [np.full((3, 4), index, np.uint8) for index in range(5)]
    capture = _ReportedVideoCapture(
        8,
        [(True, image) for image in decoded[:4]]
        + [cv2.error("damaged stream"), (True, decoded[4])],
    )
    monkeypatch.setattr(cv2, "VideoCapture", lambda _path: capture)
    monkeypatch.setattr(
        "Pelagia.services.preset_recipe_execution._verify_video_packet_count",
        lambda *_args, **_kwargs: {"tool": "ffprobe", "packet_count": 4},
    )
    diagnostics = {}
    reported, frames = _frames(__file__, "video", diagnostics=diagnostics)
    result = list(centered_frames(frames, reported, 1))
    assert [int(item[1][0, 0]) for item in result] == list(range(4))
    assert diagnostics["source_frame_count_decoded"] == 4
    assert diagnostics["decoder_termination"] == "opencv_read_error"
    assert diagnostics["corruption_suspected"] is True
    assert diagnostics["coverage_uncertain"] is True
    assert "source coverage remains uncertain" in diagnostics["warnings"][0]
    assert capture.read_count == 5
    assert capture.released


def test_packet_count_verification_accepts_supported_one_packet_per_frame_codec(
    monkeypatch,
):
    from Pelagia.services.preset_recipe_execution import _verify_video_packet_count

    observed = {}

    class FakeProcess:
        def __init__(self, command, *, stdout, stderr):
            observed["command"] = command
            stdout.write(
                json.dumps(
                    {
                        "streams": [
                            {
                                "codec_name": "mjpeg",
                                "codec_tag_string": "MJPG",
                                "nb_read_packets": "7",
                            }
                        ]
                    }
                ).encode()
            )

        def wait(self, *, timeout=None):
            observed["timeout"] = timeout
            return 0

    monkeypatch.setattr(
        "Pelagia.services.preset_recipe_execution.subprocess.Popen", FakeProcess
    )
    result = _verify_video_packet_count(
        __file__, decoded_count=7, reported_count=20
    )
    assert result["packet_count"] == 7
    assert result["verified_one_packet_per_frame"] is True
    assert observed["command"][-2:] == ["--", __file__]
    assert observed["timeout"] == 10


def test_decoded_population_must_fit_correction_window():
    frames = iter([np.zeros((3, 4), np.uint8), np.ones((3, 4), np.uint8)])
    with pytest.raises(ValueError, match="fit the decoded source frame count"):
        list(centered_frames(frames, 20, 3))


def test_video_insufficient_population_produces_no_shrunken_correction_window(monkeypatch):
    decoded = [np.full((3, 4), index, np.uint8) for index in range(2)]
    capture = _ReportedVideoCapture(
        20, [(True, image) for image in decoded] + [(False, None)]
    )
    monkeypatch.setattr(cv2, "VideoCapture", lambda _path: capture)
    monkeypatch.setattr(
        "Pelagia.services.preset_recipe_execution._verify_video_packet_count",
        lambda *_args, **_kwargs: {"tool": "ffprobe", "packet_count": 2},
    )
    diagnostics = {}
    reported, frames = _frames(__file__, "video", diagnostics=diagnostics)
    assert list(
        centered_frames(frames, reported, 3, allow_insufficient_population=True)
    ) == []
    assert diagnostics["source_frame_count_decoded"] == 2
    assert capture.read_count == 3
    assert capture.released


def test_unopenable_video_records_zero_decoded_warning(monkeypatch):
    capture = _ReportedVideoCapture(0, [])
    monkeypatch.setattr(capture, "isOpened", lambda: False)
    monkeypatch.setattr(cv2, "VideoCapture", lambda _path: capture)
    diagnostics = {}
    reported, frames = _frames(__file__, "video", diagnostics=diagnostics)
    assert reported == 0
    assert list(frames) == []
    assert diagnostics["source_frame_count_decoded"] == 0
    assert diagnostics["coverage_uncertain"] is True
    assert diagnostics["warnings"]
    assert capture.released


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
    phase_counts = job["result"]["timings"]["phase_counts"]
    assert phase_counts["source_verify"] == phase_counts["source_open"] == 1
    assert phase_counts["source_read_decode"] == 6  # Five frames and the EOF read.
    assert job["summary"] == f"Apply Streaming fixture to {job['payload']['registered_preset_recipe']['asset']['filename']}"
    progress = [event["payload"]["progress"] for event in postgres_repo.list_job_events(
        project_id=env.project_id, job_id=job_id, ascending=True,
    ) if event["event_type"] == "job.progress_updated"]
    assert progress[0]["message"] == "Verifying registered source for preset processing"
    assert progress[1]["message"] == "Applying preset Streaming fixture to frame 1"
    for item in progress[1:-1]:
        frame_index = item["current"]["frame_index"]
        assert item["completed"] == frame_index
        assert item["message"] == f"Applying preset Streaming fixture to frame {frame_index + 1}"
    assert progress[-1]["completed"] == 5
    assert progress[-1]["message"] == "Finished applying preset Streaming fixture"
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


def test_bounded_source_identity_reads_only_the_prefix_and_processing_accepts_it(tmp_path):
    from Pelagia.processing.ingest_analysis import (
        BOUNDED_SOURCE_IDENTITY_PREFIX_BYTES,
        bounded_source_identity,
        is_bounded_source_identity,
    )
    from Pelagia.services.preset_recipe_execution import _verify_source

    path = tmp_path / "source.bin"
    path.write_bytes(b"a" * BOUNDED_SOURCE_IDENTITY_PREFIX_BYTES + b"tail")
    identity = bounded_source_identity(path, "image")
    assert identity.startswith("sha256-prefix16m-v1:")
    assert is_bounded_source_identity(identity)
    assert not is_bounded_source_identity("sha256-prefix16m-v1:01:" + "0" * 64)
    assert not is_bounded_source_identity("sha256-prefix16m-v1:١:" + "0" * 64)
    assert _verify_source(path, "image", identity, lambda: None)["root"]["st_size"] == str(path.stat().st_size)


def test_bounded_sequence_identity_has_one_asset_wide_read_budget_and_folds_all_members(tmp_path):
    from Pelagia.processing.ingest_analysis import (
        BOUNDED_SOURCE_IDENTITY_PREFIX_BYTES,
        bounded_source_identity,
    )

    source = tmp_path / "sequence"
    source.mkdir()
    member_size = 8 * 1024 * 1024
    for name in ("001.png", "002.png", "003.png"):
        (source / name).write_bytes(b"a" * member_size)

    checkpoints = 0

    def checkpoint():
        nonlocal checkpoints
        checkpoints += 1

    initial = bounded_source_identity(source, "image_sequence", checkpoint=checkpoint)
    # Hashing reads in 1 MiB chunks, so 16 checkpoints proves the aggregate
    # source budget rather than 16 MiB per member.
    assert checkpoints == BOUNDED_SOURCE_IDENTITY_PREFIX_BYTES // (1024 * 1024)

    # The third member receives no content budget, but its membership and size
    # are still folded into the source identity.
    (source / "003.png").write_bytes(b"z" * (member_size + 1))
    assert bounded_source_identity(source, "image_sequence") != initial


@pytest.mark.parametrize("previous_failure", [False, True])
def test_recipe_runs_after_worker_update_with_unchanged_job_payload(
    postgres_repo, tmp_path, monkeypatch, previous_failure,
):
    env, preset = _setup(postgres_repo, tmp_path)
    snapshot = ProcessingPopulationService(postgres_repo)._preset_snapshot(
        env.project_id, str(preset["current_revision"]["id"]),
    )
    asset = postgres_repo.get_asset(env.asset_id, project_id=env.project_id)
    worker = Worker(env.context, default_handler_registry(), worker_id="changed-worker-test")
    with monkeypatch.context() as old_build:
        old_build.setattr(recipe_fingerprints, "processing_implementation_digest", lambda: "a" * 64)
        job = queue_asset(
            env.context, project_id=env.project_id, asset=asset, snapshot=snapshot,
            request_id=str(uuid4()), actor={},
        )
    job_id = str(job["id"])
    planned = job["payload"]["registered_preset_recipe"]
    if previous_failure:
        postgres_repo.record_failure(job_id, "Implementation changed", retryable=False,
                                     failure_category="implementation_changed")
        assert postgres_repo.retry_job(job_id, project_id=env.project_id)["status"] == "queued"

    assert worker.run_once(stages=[PipelineStage.SEGMENT]) == 1
    completed = postgres_repo.get_job(job_id, project_id=env.project_id)
    assert completed["status"] == "succeeded", completed.get("error_message")
    assert completed["payload"] == job["payload"]
    current_keys = recipe_fingerprints.stage_operation_keys(
        source_binding=planned["binding"], settings=snapshot["settings"],
        storage_policy=snapshot["storage_policy"], pipeline_version=snapshot["pipeline_version"],
    )
    products = ProcessingRecipeProductRepository(postgres_repo)
    saved = products.list_checkpoints(
        job_id, project_id=env.project_id,
    )
    assert len(saved) == 5
    for item in saved:
        checkpoint = products.get(item["id"], project_id=env.project_id)
        assert checkpoint["result_metadata"]["stage_fingerprints"] == current_keys
    reuse = RecipeStageReuseRepository(postgres_repo).find_longest_prefix(
        project_id=env.project_id, asset_id=env.asset_id, source_key=current_keys["source"],
        requested_keys=current_keys,
    )
    assert str(reuse["producer_job_id"]) == job_id
    [assessment] = ProcessingReadinessService(postgres_repo).assess(
        project_id=env.project_id, asset_ids=[env.asset_id], preset_revision_id=snapshot["preset_revision_id"],
    )["items"]
    assert assessment["ready"]


def test_recipe_resumes_after_update_and_keeps_saved_checkpoints(postgres_repo, tmp_path, monkeypatch):
    env, preset = _setup(postgres_repo, tmp_path)
    snapshot = ProcessingPopulationService(postgres_repo)._preset_snapshot(
        env.project_id, str(preset["current_revision"]["id"]),
    )
    worker = Worker(env.context, default_handler_registry(), worker_id="partly-processed-test")
    publish = ProcessingRecipeProductRepository.publish

    def interrupt_after_first_frame(self, **kwargs):
        if kwargs["unit_key"] != "source-frame:0":
            raise ValueError("Simulated interruption after frame 1")
        return publish(self, **kwargs)

    with monkeypatch.context() as old_build:
        old_build.setattr(recipe_fingerprints, "processing_implementation_digest", lambda: "a" * 64)
        old_build.setattr(ProcessingRecipeProductRepository, "publish", interrupt_after_first_frame)
        old_build.setattr(cv2, "__version__", "previous-worker-version")
        job = queue_asset(
            env.context, project_id=env.project_id,
            asset=postgres_repo.get_asset(env.asset_id, project_id=env.project_id),
            snapshot=snapshot, request_id=str(uuid4()), actor={},
        )
        assert worker.run_once(stages=[PipelineStage.SEGMENT]) == 1

    job_id = str(job["id"])
    products = ProcessingRecipeProductRepository(postgres_repo)
    checkpoints = products.list_checkpoints(job_id, project_id=env.project_id)
    assert len(checkpoints) == 1
    if postgres_repo.get_job(job_id, project_id=env.project_id)["status"] == "queued":
        postgres_repo.record_failure(job_id, "Stop retries", retryable=False)
    assert postgres_repo.retry_job(job_id, project_id=env.project_id)["status"] == "queued"
    assert worker.run_once(stages=[PipelineStage.SEGMENT]) == 1

    completed = postgres_repo.get_job(job_id, project_id=env.project_id)
    assert completed["status"] == "succeeded", completed.get("error_message")
    assert completed["payload"] == job["payload"]
    assert completed["result"]["frame_count"] == 5
    saved = products.list_checkpoints(job_id, project_id=env.project_id)
    assert len(saved) == 5
    assert saved[:1] == checkpoints
    first, last = [products.get(item["id"], project_id=env.project_id) for item in (saved[0], saved[-1])]
    assert first["result_metadata"]["execution_input"]["decoder"]["version"] == "previous-worker-version"
    assert last["result_metadata"]["execution_input"]["decoder"]["version"] == cv2.__version__
    assert first["result_metadata"]["stage_fingerprints"]["implementation"] == "a" * 64
    keys = last["result_metadata"]["stage_fingerprints"]
    assert keys["implementation"] == recipe_fingerprints.processing_implementation_digest()
    reuse = RecipeStageReuseRepository(postgres_repo).find_longest_prefix(
        project_id=env.project_id, asset_id=env.asset_id, source_key=keys["source"], requested_keys=keys,
    )
    assert reuse is None
    assert completed["result"]["stage_fingerprints"] is None
    readiness = ProcessingReadinessService(postgres_repo)
    scope = {"project_id": env.project_id, "asset_ids": [env.asset_id]}
    assert readiness.assess(**scope)["items"][0]["ready"]
    with monkeypatch.context() as old_build:
        old_build.setattr(recipe_fingerprints, "processing_implementation_digest", lambda: "a" * 64)
        assert not readiness.assess(**scope, preset_revision_id=snapshot["preset_revision_id"])["items"][0]["ready"]


def test_recipe_with_invalid_frozen_preset_data_is_rejected(
    postgres_repo, tmp_path,
):
    env, preset = _setup(postgres_repo, tmp_path)
    snapshot = ProcessingPopulationService(postgres_repo)._preset_snapshot(
        env.project_id, str(preset["current_revision"]["id"]),
    )
    job = queue_asset(
        env.context,
        project_id=env.project_id,
        asset=postgres_repo.get_asset(env.asset_id, project_id=env.project_id),
        snapshot=snapshot,
        request_id=str(uuid4()),
        actor={},
    )
    with postgres_repo.connect() as connection:
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.processing_jobs
                SET payload=jsonb_set(
                    payload,
                    '{{registered_preset_recipe,preset,settings,preprocessing,correction_mode}}',
                    '"mean_background"'::jsonb
                )
                WHERE id=%s AND project_id=%s""",
            (job["id"], env.project_id),
        )
        connection.commit()

    assert Worker(
        env.context, default_handler_registry(), worker_id="invalid-recipe-test",
    ).run_once(stages=[PipelineStage.SEGMENT]) == 1
    failed = postgres_repo.get_job(str(job["id"]), project_id=env.project_id)
    assert failed["status"] == "failed"
    assert failed["failure_category"] == "invalid_recipe_data"
    assert failed["attempt_count"] == 1
    assert "does not match its saved preset revision" in failed["error_message"]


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
