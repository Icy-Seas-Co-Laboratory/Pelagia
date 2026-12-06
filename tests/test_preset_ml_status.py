"""Read models expose independently scheduled optional ML evidence."""

from __future__ import annotations

from copy import deepcopy
from uuid import uuid4

from Pelagia.domain import PipelineStage
from Pelagia.services.preset_recipe_execution import queue_asset
from Pelagia.services.processing_populations import ProcessingPopulationService
from Pelagia.services.processing_presets import PRESET_PIPELINE_VERSION, ProcessingPresetService
from Pelagia.services.processing_readiness import ProcessingReadinessService
from Pelagia.storage.preset_ml_status import PresetMlStatusRepository
from Pelagia.workers.registry import default_handler_registry
from Pelagia.workers.worker import Worker
from test_postgres import postgres_repo
from test_preset_ml_evidence import ARTIFACT, PIN, FakeOracle
from test_preset_ml_handoffs import _OfflineOracle, _completed_cpu_handoff
from test_preset_recipe_execution import _setup
from test_processing_recipe_io_integration import _settings


def _ml_stage(repository, environment):
    [item] = ProcessingReadinessService(repository).assess(
        project_id=environment.project_id, asset_ids=[environment.asset_id],
    )["items"]
    return next(stage for stage in item["stages"] if stage["id"] == "ml_evidence")


def test_readiness_tracks_cpu_success_oracle_wait_and_ml_completion(postgres_repo, tmp_path):
    environment, producer, handoff = _completed_cpu_handoff(postgres_repo, tmp_path)
    consumer_id = str(handoff["consumer_job_id"])

    queued = _ml_stage(postgres_repo, environment)
    assert queued["state"] == "queued"
    assert queued["complete"] is False
    assert queued["dispatch"]["consumer_job_id"] == consumer_id
    assert queued["dispatch"]["state"] == "queued"

    [claimed] = postgres_repo.claim_jobs(
        "ml-status-offline", stages=[PipelineStage.CLASSIFY], limit=1,
    )
    assert str(claimed["id"]) == consumer_id
    assert postgres_repo.hold_job_for_oracle_dependency(
        consumer_id, worker_id=claimed["worker_id"],
        lease_token=str(claimed["lease_token"]), error_message="fixture Oracle outage",
    ) is not None
    waiting = PresetMlStatusRepository(postgres_repo).jobs(
        project_id=environment.project_id, job_ids=[str(producer["id"])],
    )[str(producer["id"])]
    assert waiting["state"] == "waiting_for_oracle"
    assert _ml_stage(postgres_repo, environment)["state"] == "queued"

    # Recovery releases only the ML child.  The already successful CPU job is
    # never replayed merely because Oracle Builder had been unavailable.
    with postgres_repo.connect() as connection:
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.processing_jobs
                SET status='queued',available_at=NOW(),control_reason=NULL,
                    error_message=NULL WHERE id=%s AND project_id=%s""",
            (consumer_id, environment.project_id),
        )
        connection.commit()
    environment.context.oracle = FakeOracle()
    assert Worker(
        environment.context, default_handler_registry(), worker_id="ml-status-recovered",
    ).run_once(stages=[PipelineStage.CLASSIFY]) == 1

    completed = PresetMlStatusRepository(postgres_repo).jobs(
        project_id=environment.project_id, job_ids=[str(producer["id"])],
    )[str(producer["id"])]
    assert completed["state"] == "complete"
    assert completed["completed_observations"] == completed["observation_count"] > 0
    ready = _ml_stage(postgres_repo, environment)
    assert ready["state"] == "complete"
    assert ready["complete"] is True


def test_ml_status_keeps_two_pinned_targets_separate_for_one_asset(postgres_repo, tmp_path):
    environment, preset = _setup(postgres_repo, tmp_path)
    settings_a = _settings()
    settings_a["ml_evidence"] = {
        "enabled": True, "model_ref": ARTIFACT, "model_fingerprint_sha256": PIN,
    }
    revision_a = ProcessingPresetService(environment.context).add_revision(
        project_id=environment.project_id, preset_id=str(preset["id"]),
        expected_current_revision_id=str(preset["current_revision"]["id"]),
        pipeline_version=PRESET_PIPELINE_VERSION, settings=settings_a, compatibility={},
        actor_user_id=None, actor_username="ml-status-target-a",
    )

    def cpu_job(revision_id: str, worker_id: str):
        job = queue_asset(
            environment.context, project_id=environment.project_id,
            asset=postgres_repo.get_asset(environment.asset_id, project_id=environment.project_id),
            snapshot=ProcessingPopulationService(postgres_repo)._preset_snapshot(
                environment.project_id, revision_id,
            ),
            request_id=str(uuid4()), actor={},
        )
        assert Worker(
            environment.context, default_handler_registry(), worker_id=worker_id,
        ).run_once(stages=[PipelineStage.SEGMENT]) == 1
        return postgres_repo.get_job(str(job["id"]), project_id=environment.project_id)

    environment.context.oracle = _OfflineOracle()
    first = cpu_job(str(revision_a["id"]), "ml-status-target-a")
    settings_b = deepcopy(settings_a)
    settings_b["ml_evidence"] = {
        "enabled": True, "model_ref": "second-pinned-classifier",
        "model_fingerprint_sha256": "c" * 64,
    }
    revision_b = ProcessingPresetService(environment.context).add_revision(
        project_id=environment.project_id, preset_id=str(preset["id"]),
        expected_current_revision_id=str(revision_a["id"]),
        pipeline_version=PRESET_PIPELINE_VERSION, settings=settings_b, compatibility={},
        actor_user_id=None, actor_username="ml-status-target-b",
    )
    second = cpu_job(str(revision_b["id"]), "ml-status-target-b")

    statuses = PresetMlStatusRepository(postgres_repo).jobs(
        project_id=environment.project_id, job_ids=[str(first["id"]), str(second["id"])],
    )
    first_status = statuses[str(first["id"])]
    second_status = statuses[str(second["id"])]
    assert first_status["state"] == second_status["state"] == "queued"
    assert first_status["handoff_id"] != second_status["handoff_id"]
    assert first_status["consumer_job_id"] != second_status["consumer_job_id"]
    assert first_status["producer_job_id"] == str(first["id"])
    # The second target intentionally reuses the immutable CPU generation,
    # but it still receives its own pinned ML consumer rather than sharing
    # target A's evidence queue.
    assert second_status["producer_job_id"] == str(first["id"])
