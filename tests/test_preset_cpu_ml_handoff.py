"""CPU recipe publication must not wait for the optional Oracle ML stage."""

from __future__ import annotations

from uuid import uuid4

from Pelagia.domain import PipelineStage
from Pelagia.services.preset_recipe_execution import queue_asset
from Pelagia.services.processing_populations import ProcessingPopulationService
from Pelagia.services.processing_presets import PRESET_PIPELINE_VERSION, ProcessingPresetService
from Pelagia.storage.processing_recipe_products import ProcessingRecipeProductRepository
from Pelagia.storage.refinement_generations import RefinementGenerationRepository
from Pelagia.workers.registry import default_handler_registry
from Pelagia.workers.worker import Worker
from test_postgres import postgres_repo
from test_preset_ml_evidence import ARTIFACT, PIN
from test_preset_recipe_execution import _setup
from test_processing_recipe_io_integration import _settings


class _OfflineOracle:
    """Fail loudly if the CPU recipe attempts optional inference."""

    def __getattr__(self, name):  # pragma: no cover - assertion failure is the test result.
        raise AssertionError(f"CPU recipe unexpectedly accessed Oracle Builder: {name}")


def test_cpu_recipe_completes_and_projects_review_while_ml_is_pending(postgres_repo, tmp_path):
    environment, preset = _setup(postgres_repo, tmp_path)
    settings = _settings()
    settings["ml_evidence"] = {
        "enabled": True,
        "model_ref": ARTIFACT,
        "model_fingerprint_sha256": PIN,
    }
    revision = ProcessingPresetService(environment.context).add_revision(
        project_id=environment.project_id,
        preset_id=str(preset["id"]),
        expected_current_revision_id=str(preset["current_revision"]["id"]),
        pipeline_version=PRESET_PIPELINE_VERSION,
        settings=settings,
        compatibility={},
        actor_user_id=None,
        actor_username="cpu-ml-handoff-test",
    )
    job = queue_asset(
        environment.context,
        project_id=environment.project_id,
        asset=postgres_repo.get_asset(environment.asset_id, project_id=environment.project_id),
        snapshot=ProcessingPopulationService(postgres_repo)._preset_snapshot(
            environment.project_id, str(revision["id"]),
        ),
        request_id=str(uuid4()),
        actor={},
    )
    environment.context.oracle = _OfflineOracle()

    assert Worker(
        environment.context, default_handler_registry(), worker_id="cpu-ml-handoff-test",
    ).run_once(stages=[PipelineStage.SEGMENT]) == 1

    completed = postgres_repo.get_job(str(job["id"]), project_id=environment.project_id)
    assert completed["status"] == "succeeded", completed.get("error_message")
    assert completed["result"]["ml_evidence"]["status"] == "pending"
    handoff_id = completed["result"]["ml_evidence"]["handoff_id"]
    consumer_job_id = completed["result"]["ml_evidence"]["consumer_job_id"]
    assert consumer_job_id
    checkpoints = ProcessingRecipeProductRepository(postgres_repo).list_checkpoints(
        str(job["id"]), project_id=environment.project_id, limit=100,
    )
    assert len(checkpoints) == completed["result"]["frame_count"] == 5
    assert RefinementGenerationRepository(postgres_repo).query_outputs(
        project_id=environment.project_id, population="retained", limit=250,
    )
    with postgres_repo.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"""SELECT status, checkpoint_count, observation_count,
                       expected_checkpoint_count, expected_observation_count
                FROM {postgres_repo.schema}.preset_ml_handoffs
                WHERE id=%s AND project_id=%s""",
            (handoff_id, environment.project_id),
        )
        handoff = cursor.fetchone()
    assert handoff["status"] == "closed"
    assert handoff["checkpoint_count"] == handoff["expected_checkpoint_count"] == len(checkpoints)
    assert handoff["observation_count"] == handoff["expected_observation_count"] > 0
    child = postgres_repo.get_job(consumer_job_id, project_id=environment.project_id)
    assert child["stage"] == PipelineStage.CLASSIFY.value
    assert child["status"] == "queued"
