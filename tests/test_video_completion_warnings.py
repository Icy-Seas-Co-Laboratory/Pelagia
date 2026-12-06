"""Video damage completes the attempted work with explicit scientific coverage."""

from types import SimpleNamespace
from uuid import uuid4

import pytest

from Pelagia.domain import PipelineStage
from Pelagia.services import preset_recipe_execution as execution
from Pelagia.services.processing_populations import ProcessingPopulationService
from Pelagia.services.processing_queue import ProcessingSubmissionService
from Pelagia.storage.processing_recipe_products import ProcessingRecipeProductRepository
from Pelagia.storage.recipe_observation_projection import projected_ids
from Pelagia.storage.refinement_generations import RefinementGenerationRepository
from Pelagia.storage.refinement_profile import RefinementProfileRepository
from Pelagia.workers.registry import default_handler_registry
from Pelagia.workers.worker import Worker
from test_postgres import postgres_repo  # noqa: F401
from test_preset_recipe_execution import _setup


def _run(env, preset):
    populations = ProcessingPopulationService(env.context.repository)
    submission = populations.submit(project_id=env.project_id, request_id=str(uuid4()), request={
        "operation": "preset", "preset_revision_id": str(preset["current_revision"]["id"]),
        "selection": {"mode": "explicit", "asset_ids": [env.asset_id]},
    })
    director = ProcessingSubmissionService(env.context)
    director.dispatch(limit=1)
    director.dispatch(limit=1)
    [job] = populations.status(project_id=env.project_id, submission_id=submission["id"])["child_runs"]
    Worker(env.context, default_handler_registry(), worker_id="warning-video").run_once(stages=[PipelineStage.SEGMENT])
    return env.context.repository.get_job(str(job["id"]), project_id=env.project_id)


def _partial_decoder(monkeypatch, count):
    original = execution.cv2.VideoCapture

    class Capture:
        def __init__(self, path):
            self.capture = original(path)
            self.decoded = 0

        def isOpened(self):
            return self.capture.isOpened()

        def get(self, key):
            return self.capture.get(key)

        def read(self):
            if self.decoded == count:
                return False, None
            self.decoded += 1
            return self.capture.read()

        def release(self):
            self.capture.release()

    monkeypatch.setattr(execution.cv2, "VideoCapture", Capture)
    monkeypatch.setattr(execution, "_verify_video_packet_count", lambda *args, **kwargs: (_ for _ in ()).throw(ValueError("Damaged packet coverage is uncertain")))


def test_partial_video_publishes_complete_decodable_population_with_warnings(postgres_repo, tmp_path, monkeypatch):
    env, preset = _setup(postgres_repo, tmp_path, correction="mean_background")
    _partial_decoder(monkeypatch, 3)
    job = _run(env, preset)
    assert job["status"] == "succeeded", job.get("error_message")
    assert job["attempt_count"] == 1
    assert job["result"]["warnings"]
    assert job["result"]["frame_count"] == job["result"]["source_frame_count_decoded"] == 3
    assert job["result"]["source_frame_count_reported"] == 5
    assert job["result"]["source_frame_count_evidence"]["coverage_uncertain"] is True
    checkpoints = ProcessingRecipeProductRepository(postgres_repo).list_checkpoints(job["id"], project_id=env.project_id, limit=10)
    assert len(checkpoints) == 3
    assert all(ProcessingRecipeProductRepository(postgres_repo).get_for_job_unit(job["id"], f"source-frame:{index}", project_id=env.project_id)["result_metadata"]["correction_window_indices"] == [0, 1, 2] for index in range(3))
    generation_id = projected_ids(env.project_id, job["id"])["generation_id"]
    assert RefinementGenerationRepository(postgres_repo).get(generation_id, project_id=env.project_id)["completed_at"]
    assert RefinementProfileRepository(postgres_repo).preferred(project_id=env.project_id, asset_id=env.asset_id)["generation_id"] == generation_id


@pytest.mark.parametrize("unopenable", [False, True])
def test_zero_valid_output_warning_never_invents_a_generation(postgres_repo, tmp_path, monkeypatch, unopenable):
    env, preset = _setup(postgres_repo, tmp_path, correction="mean_background")
    if unopenable:
        monkeypatch.setattr(execution.cv2, "VideoCapture", lambda path: SimpleNamespace(isOpened=lambda: False, release=lambda: None))
    else:
        _partial_decoder(monkeypatch, 2)
    job = _run(env, preset)
    assert job["status"] == "succeeded", job.get("error_message")
    assert job["result"]["completion"] == "completed_with_warning_no_valid_outputs"
    assert job["result"]["warnings"]
    assert job["result"]["frame_count"] == job["result"]["product_count"] == 0
    assert job["result"]["source_frame_count_decoded"] == (0 if unopenable else 2)
    generation_id = projected_ids(env.project_id, job["id"])["generation_id"]
    assert RefinementGenerationRepository(postgres_repo).get(generation_id, project_id=env.project_id) is None
    assert RefinementProfileRepository(postgres_repo).preferred(project_id=env.project_id, asset_id=env.asset_id) is None
