"""Frozen frame recipes run through the existing worker, lease, and queue."""

from Pelagia.domain import PipelineStage
from Pelagia.services.processing_recipe_io import plan_frame_recipe, read_recipe_product
from Pelagia.storage.processing_recipe_products import ProcessingRecipeProductRepository
from Pelagia.workers.registry import default_handler_registry
from Pelagia.workers.worker import Worker
from test_postgres import postgres_repo  # noqa: F401 -- isolated PostgreSQL schema
from test_processing_recipe_io_integration import _environment, _settings


def test_existing_segment_worker_executes_complete_frozen_recipe(postgres_repo):
    environment = _environment(postgres_repo)
    manifest = plan_frame_recipe(
        environment.context, environment.project_id, str(environment.frame["id"]), _settings(),
    )
    job = postgres_repo.create_job(
        PipelineStage.SEGMENT, project_id=environment.project_id,
        run_id=str(environment.frame["run_id"]), asset_id=environment.asset_id,
        payload={"memory_recipe_units": [manifest]},
    )
    environment.source_store.reads = 0
    worker = Worker(environment.context, default_handler_registry(), worker_id="fused-recipe-worker")

    assert worker.run_once(stages=[PipelineStage.SEGMENT]) == 1
    saved_job = postgres_repo.get_job(str(job["id"]), project_id=environment.project_id)
    assert saved_job["status"] == "succeeded", saved_job.get("error_message")
    saved = ProcessingRecipeProductRepository(postgres_repo).get_for_job_unit(
        job["id"], f"frame:{environment.frame['id']}", project_id=environment.project_id,
    )
    assert saved is not None
    keys = {product["product_key"] for product in saved["products"]}
    assert {"preprocessed", "threshold_mask", "augmented_mask"} <= keys
    assert any(key.startswith("candidate/") for key in keys)
    assert any(key.startswith("refined/") for key in keys)
    assert environment.source_store.reads == 1
    mask = read_recipe_product(
        environment.context, environment.project_id, str(saved["id"]), "threshold_mask",
    )
    assert mask.shape == environment.source.shape


def test_recipe_worker_honors_cancellation_at_publication_boundary(postgres_repo, monkeypatch):
    environment = _environment(postgres_repo)
    manifest = plan_frame_recipe(
        environment.context, environment.project_id, str(environment.frame["id"]), _settings(),
    )
    job = postgres_repo.create_job(
        PipelineStage.SEGMENT, project_id=environment.project_id,
        run_id=str(environment.frame["run_id"]), asset_id=environment.asset_id,
        payload={"memory_recipe_units": [manifest]},
    )
    original_publish = ProcessingRecipeProductRepository.publish
    def cancel_then_publish(repository, **arguments):
        postgres_repo.cancel_jobs(
            project_id=environment.project_id, job_ids=[str(job["id"])], reason="cancel before commit",
        )
        return original_publish(repository, **arguments)
    monkeypatch.setattr(ProcessingRecipeProductRepository, "publish", cancel_then_publish)
    worker = Worker(environment.context, default_handler_registry(), worker_id="cancelled-recipe-worker")

    assert worker.run_once(stages=[PipelineStage.SEGMENT]) == 1
    assert environment.output_store.writes > 0
    saved_job = postgres_repo.get_job(str(job["id"]), project_id=environment.project_id)
    assert saved_job["status"] == "cancelled"
    assert ProcessingRecipeProductRepository(postgres_repo).get_for_job_unit(
        job["id"], f"frame:{environment.frame['id']}", project_id=environment.project_id,
    ) is None
