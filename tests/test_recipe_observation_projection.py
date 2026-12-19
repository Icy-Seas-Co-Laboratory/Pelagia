"""Recipe-product compatibility projection into retained Review observations."""

from __future__ import annotations

import json
from copy import deepcopy
from uuid import uuid4

import pytest

from Pelagia.domain import PipelineStage
from Pelagia.services.processing_populations import ProcessingPopulationService
from Pelagia.services.processing_queue import ProcessingSubmissionService
from Pelagia.services.processing_presets import PRESET_PIPELINE_VERSION, ProcessingPresetService
from Pelagia.services.recipe_observation_projection import (
    PRODUCTION_INITIALIZATION_REASON,
    RecipeObservationProjectionService,
    projected_ids,
)
from Pelagia.storage.processing_recipe_products import ProcessingRecipeProductRepository
from Pelagia.storage.observation_annotations import ObservationAnnotationRepository
from Pelagia.storage.postgres import RefinementPublicationLeaseLost
from Pelagia.storage.recipe_observation_projection import RecipeObservationProjectionRepository
from Pelagia.storage.refinement_generations import RefinementGenerationRepository
from Pelagia.storage.refinement_profile import RefinementProfileRepository
from Pelagia.workers.registry import default_handler_registry
from Pelagia.workers.worker import Worker
from test_postgres import postgres_repo
from test_preset_recipe_execution import _setup
from test_processing_recipe_io_integration import _settings


def _completed_recipe(repository, tmp_path):
    environment, preset = _setup(repository, tmp_path)
    population = ProcessingPopulationService(repository)
    submission = population.submit(
        project_id=environment.project_id,
        request_id=str(uuid4()),
        request={
            "operation": "preset",
            "preset_revision_id": str(preset["current_revision"]["id"]),
            "selection": {"mode": "explicit", "asset_ids": [environment.asset_id]},
        },
    )
    director = ProcessingSubmissionService(environment.context)
    assert director.dispatch(limit=1) == 1
    assert director.dispatch(limit=1) == 1
    [child] = population.status(
        project_id=environment.project_id, submission_id=str(submission["id"])
    )["child_runs"]
    Worker(
        environment.context,
        default_handler_registry(),
        worker_id="recipe-projection-test",
    ).run_once(stages=[PipelineStage.SEGMENT])
    job = repository.get_job(str(child["id"]), project_id=environment.project_id)
    assert job["status"] == "succeeded", job.get("error_message")
    return environment, job


def _complete_recipe_again(environment, source_job, *, worker_id):
    repository = environment.context.repository
    queued = repository.create_job(
        PipelineStage.SEGMENT,
        project_id=environment.project_id,
        run_id=str(source_job["run_id"]),
        asset_id=environment.asset_id,
        payload=deepcopy(source_job["payload"]),
        summary="Paged recipe backfill test",
        idempotency_key=f"paged-recipe-test:{uuid4()}",
    )
    Worker(
        environment.context, default_handler_registry(), worker_id=worker_id,
    ).run_once(stages=[PipelineStage.SEGMENT])
    job = repository.get_job(
        str(queued["id"]), project_id=environment.project_id
    )
    assert job["status"] == "succeeded", job.get("error_message")
    return job


def test_recipe_projection_reuses_exact_products_and_initializes_first_preference(
    postgres_repo, tmp_path
):
    environment, job = _completed_recipe(postgres_repo, tmp_path)
    service = RecipeObservationProjectionService(postgres_repo)
    writes_before = environment.output_store.writes

    projected = service.project_job(
        project_id=environment.project_id, job_id=str(job["id"])
    )
    identities = projected_ids(environment.project_id, job["id"])
    assert projected["generation_id"] == str(identities["generation_id"])
    generation_repository = RefinementGenerationRepository(postgres_repo)
    generation = generation_repository.get(
        identities["generation_id"], project_id=environment.project_id
    )
    assert generation["completed_at"] is not None
    observations = generation_repository.list_outputs(
        identities["generation_id"], project_id=environment.project_id, limit=250
    )
    assert len(observations) == projected["observation_count"] > 0
    assert environment.output_store.writes == writes_before
    checkpoints = ProcessingRecipeProductRepository(postgres_repo).list_checkpoints(
        str(job["id"]), project_id=environment.project_id, limit=100
    )
    with pytest.raises(RefinementPublicationLeaseLost):
        service.project_checkpoint(
            project_id=environment.project_id,
            checkpoint_id=checkpoints[0]["id"],
            worker_id="obsolete-worker",
            lease_token=str(uuid4()),
        )
    first_checkpoint = ProcessingRecipeProductRepository(postgres_repo).get(
        checkpoints[0]["id"], project_id=environment.project_id
    )
    source_products = {item["product_key"]: item for item in first_checkpoint["products"]}
    observation = next(
        item
        for item in observations
        if item["metadata"]["recipe_checkpoint_id"] == str(first_checkpoint["id"])
    )
    keys = observation["metadata"]["recipe_product_keys"]
    descriptors = observation["metadata"]["recipe_product_descriptors"]
    assert descriptors["roi"] == source_products[keys["roi"]]["descriptor"]
    assert descriptors["mask"] == source_products[keys["mask"]]["descriptor"]
    assert observation["roi_payload_ref"] == descriptors["roi"]["payload_ref"]
    assert observation["mask_payload_ref"] == descriptors["mask"]["payload_ref"]

    preference = RefinementProfileRepository(postgres_repo).preferred(
        project_id=environment.project_id, asset_id=environment.asset_id
    )
    assert preference["generation_id"] == identities["generation_id"]
    assert preference["revision"] == 1
    preferred_observations = generation_repository.query_outputs(
        project_id=environment.project_id, limit=250
    )
    assert {item["id"] for item in preferred_observations} == {
        item["id"] for item in observations
    }

    with postgres_repo.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"""SELECT promoted_by_user_id, promotion_reason
            FROM {postgres_repo.schema}.preferred_refinement_revisions
            WHERE project_id = %s AND asset_id = %s AND revision = 1""",
            (environment.project_id, environment.asset_id),
        )
        provenance = cursor.fetchone()
    assert provenance["promotion_reason"] == PRODUCTION_INITIALIZATION_REASON

    label = postgres_repo.create_curation_label(
        project_id=environment.project_id, name="projection-preserved"
    )
    annotation = ObservationAnnotationRepository(postgres_repo).assign(
        project_id=environment.project_id,
        observation_id=str(observations[0]["id"]),
        label_id=str(label["id"]),
        expected_current_id=None,
        actor_user_id=None,
        actor_username="projection-test",
    )

    replay = service.finalize_job(
        project_id=environment.project_id, job_id=str(job["id"])
    )
    assert replay["completed"] is True
    assert replay["preferred_initialized"] is False
    assert generation_repository.list_outputs(
        identities["generation_id"], project_id=environment.project_id, limit=250
    ) == observations
    assert ObservationAnnotationRepository(postgres_repo).list_for_observation(
        str(observations[0]["id"]), project_id=environment.project_id
    )[0]["id"] == annotation["id"]
    assert environment.output_store.writes == writes_before


def test_recipe_descriptor_metadata_is_compact_at_rest_and_hydrated_on_read(
    postgres_repo, tmp_path,
):
    environment, job = _completed_recipe(postgres_repo, tmp_path)
    service = RecipeObservationProjectionService(postgres_repo)
    service.project_job(project_id=environment.project_id, job_id=str(job["id"]))
    outputs = RefinementGenerationRepository(postgres_repo).list_outputs(
        projected_ids(environment.project_id, job["id"])["generation_id"],
        project_id=environment.project_id,
    )
    output = outputs[0]
    # Detailed reads preserve the old descriptor view without persisting it.
    descriptors = output["metadata"]["recipe_product_descriptors"]
    with postgres_repo.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"SELECT metadata FROM {postgres_repo.schema}.versioned_refined_rois WHERE id=%s",
            (output["id"],),
        )
        assert "recipe_product_descriptors" not in cursor.fetchone()["metadata"]
        # Seed one exact legacy copy to exercise the bounded, proof-carrying
        # historical compactor rather than merely the new projection writer.
        cursor.execute(
            f"""UPDATE {postgres_repo.schema}.versioned_refined_rois
                SET metadata = metadata || %s::jsonb WHERE id=%s""",
            (json.dumps({"recipe_product_descriptors": descriptors}), output["id"]),
        )
        connection.commit()

    projection = RecipeObservationProjectionRepository(postgres_repo)
    assert projection.compact_projected_descriptor_metadata(
        project_id=environment.project_id, observation_start=output["id"],
        observation_last=output["id"], batch_size=1,
    ) == {"compacted": 1, "has_more": True, "next_key": str(output["id"])}
    compacted = service.compact_projected_descriptor_metadata(batch_size=1)
    assert compacted["compacted"] == 0
    with postgres_repo.connect() as connection:
        metadata = connection.execute(
            f"SELECT metadata FROM {postgres_repo.schema}.versioned_refined_rois WHERE id=%s",
            (output["id"],),
        ).fetchone()["metadata"]
    assert "recipe_product_descriptors" not in metadata
    restored = RefinementGenerationRepository(postgres_repo).get_output(
        output["id"], project_id=environment.project_id,
    )
    assert restored is not None
    assert restored["metadata"]["recipe_product_descriptors"] == descriptors


def test_recipe_projection_conflict_rolls_back_checkpoint_marker_and_is_project_scoped(
    postgres_repo, tmp_path
):
    environment, job = _completed_recipe(postgres_repo, tmp_path)
    service = RecipeObservationProjectionService(postgres_repo)
    checkpoints = ProcessingRecipeProductRepository(postgres_repo).list_checkpoints(
        str(job["id"]), project_id=environment.project_id, limit=100
    )
    checkpoint = checkpoints[0]
    other_project = postgres_repo.create_project(f"recipe-projection-fence-{uuid4()}")["id"]
    with pytest.raises(ValueError, match="unavailable in this project"):
        service.project_checkpoint(
            project_id=other_project, checkpoint_id=checkpoint["id"]
        )

    generation_id = projected_ids(environment.project_id, job["id"])["generation_id"]
    observations = RefinementGenerationRepository(postgres_repo).list_outputs(
        generation_id, project_id=environment.project_id, limit=250
    )
    observation = next(
        row for row in observations
        if row["metadata"]["recipe_checkpoint_id"] == str(checkpoint["id"])
    )
    with postgres_repo.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"""UPDATE {postgres_repo.schema}.versioned_refined_rois
            SET metadata = jsonb_set(metadata, '{{recipe_hash}}', to_jsonb(%s::text), false)
            WHERE id = %s AND project_id = %s""",
            ("corrupt-recipe-hash", observation["id"], environment.project_id),
        )
        cursor.execute(
            f"""DELETE FROM {postgres_repo.schema}.recipe_observation_projection_checkpoints
            WHERE checkpoint_id = %s AND project_id = %s""",
            (checkpoint["id"], environment.project_id),
        )
        connection.commit()

    with pytest.raises(ValueError, match="identity conflicts"):
        service.project_checkpoint(
            project_id=environment.project_id, checkpoint_id=checkpoint["id"]
        )
    with postgres_repo.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"""SELECT count(*)::integer AS count
            FROM {postgres_repo.schema}.recipe_observation_projection_checkpoints
            WHERE checkpoint_id = %s AND project_id = %s""",
            (checkpoint["id"], environment.project_id),
        )
        assert cursor.fetchone()["count"] == 0


def test_recipe_projection_backfill_is_scoped_and_does_not_replace_preference(
    postgres_repo, tmp_path
):
    environment, job = _completed_recipe(postgres_repo, tmp_path)
    service = RecipeObservationProjectionService(postgres_repo)
    result = service.backfill(project_id=environment.project_id)
    assert result == {
        "examined_jobs": 1,
        "projected_jobs": 1,
        "completed_jobs": 1,
        "failures": [],
        "next_cursor": None,
    }
    first = RefinementProfileRepository(postgres_repo).preferred(
        project_id=environment.project_id, asset_id=environment.asset_id
    )

    population = ProcessingPopulationService(postgres_repo)
    preset_id = job["payload"]["registered_preset_recipe"]["preset"]["preset_revision_id"]
    submission = population.submit(
        project_id=environment.project_id,
        request_id=str(uuid4()),
        request={
            "operation": "preset",
            "preset_revision_id": preset_id,
            "selection": {"mode": "explicit", "asset_ids": [environment.asset_id]},
        },
    )
    director = ProcessingSubmissionService(environment.context)
    director.dispatch(limit=1)
    director.dispatch(limit=1)
    [child] = population.status(
        project_id=environment.project_id, submission_id=str(submission["id"])
    )["child_runs"]
    Worker(
        environment.context,
        default_handler_registry(),
        worker_id="recipe-projection-second-test",
    ).run_once(stages=[PipelineStage.SEGMENT])
    second = postgres_repo.get_job(str(child["id"]), project_id=environment.project_id)
    assert second["status"] == "succeeded"
    finalized = service.finalize_job(
        project_id=environment.project_id, job_id=str(second["id"])
    )
    assert finalized["preferred_initialized"] is False
    assert RefinementProfileRepository(postgres_repo).preferred(
        project_id=environment.project_id, asset_id=environment.asset_id
    ) == first

    other_project = postgres_repo.create_project(f"recipe-projection-other-{uuid4()}")["id"]
    assert service.backfill(project_id=other_project)["examined_jobs"] == 0


def test_recipe_projection_backfill_cursor_advances_past_failure_and_preserves_annotations(
    postgres_repo, tmp_path
):
    environment, first = _completed_recipe(postgres_repo, tmp_path)
    second = _complete_recipe_again(
        environment, first, worker_id="recipe-page-second"
    )
    third = _complete_recipe_again(
        environment, first, worker_id="recipe-page-third",
    )
    assert len({str(first["id"]), str(second["id"]), str(third["id"])}) == 3
    generations = RefinementGenerationRepository(postgres_repo)
    second_generation = projected_ids(environment.project_id, second["id"])["generation_id"]
    second_observations = generations.list_outputs(
        second_generation, project_id=environment.project_id, limit=250
    )
    observation_ids = [row["id"] for row in second_observations]
    label = postgres_repo.create_curation_label(
        project_id=environment.project_id, name="paged-backfill-preserved"
    )
    annotation = ObservationAnnotationRepository(postgres_repo).assign(
        project_id=environment.project_id,
        observation_id=str(second_observations[0]["id"]),
        label_id=str(label["id"]),
        expected_current_id=None,
        actor_user_id=None,
        actor_username="paged-backfill-test",
    )

    changed = deepcopy(first["payload"])
    changed["registered_preset_recipe"]["binding"]["checksum"] = "sha256:" + "0" * 64
    with postgres_repo.connect() as connection:
        connection.execute(
            f"UPDATE {postgres_repo.schema}.processing_jobs SET payload=%s::jsonb WHERE id=%s",
            (json.dumps(changed), first["id"]),
        )
        connection.commit()

    service = RecipeObservationProjectionService(postgres_repo)
    failed_page = service.backfill(project_id=environment.project_id, limit=1)
    assert failed_page["examined_jobs"] == 1
    assert failed_page["projected_jobs"] == 0
    assert failed_page["failures"][0]["job_id"] == str(first["id"])
    assert failed_page["next_cursor"]
    retried_page = service.backfill(project_id=environment.project_id, limit=1)
    assert retried_page["failures"] == failed_page["failures"]
    assert retried_page["next_cursor"] == failed_page["next_cursor"]

    second_page = service.backfill(
        project_id=environment.project_id, limit=1, cursor=failed_page["next_cursor"]
    )
    assert second_page["completed_jobs"] == 1
    assert second_page["failures"] == []
    assert second_page["next_cursor"]
    third_page = service.backfill(
        project_id=environment.project_id, limit=1, cursor=second_page["next_cursor"]
    )
    assert third_page["completed_jobs"] == 1
    assert third_page["failures"] == []
    assert third_page["next_cursor"] is None
    assert [
        row["id"] for row in generations.list_outputs(
            second_generation, project_id=environment.project_id, limit=250
        )
    ] == observation_ids
    assert ObservationAnnotationRepository(postgres_repo).list_for_observation(
        str(second_observations[0]["id"]), project_id=environment.project_id
    )[0]["id"] == annotation["id"]


def test_recipe_projection_rejects_changed_frozen_source_contract(postgres_repo, tmp_path):
    environment, job = _completed_recipe(postgres_repo, tmp_path)
    changed = deepcopy(job["payload"])
    changed["registered_preset_recipe"]["binding"]["checksum"] = "sha256:" + "0" * 64
    with postgres_repo.connect() as connection:
        connection.execute(
            f"UPDATE {postgres_repo.schema}.processing_jobs SET payload=%s::jsonb WHERE id=%s",
            (json.dumps(changed), job["id"]),
        )
        connection.commit()
    with pytest.raises(ValueError, match="metadata differs"):
        RecipeObservationProjectionService(postgres_repo).finalize_job(
            project_id=environment.project_id, job_id=job["id"]
        )


def test_segmentation_only_recipe_does_not_create_observation_generation(postgres_repo, tmp_path):
    environment, _ = _setup(postgres_repo, tmp_path)
    settings = _settings()
    settings.pop("roi_refinement")
    preset = ProcessingPresetService(environment.context).create(
        project_id=environment.project_id,
        name="Segmentation only",
        description=None,
        pipeline_version=PRESET_PIPELINE_VERSION,
        settings=settings,
        compatibility={},
        actor_user_id=None,
        actor_username="test",
    )
    population = ProcessingPopulationService(postgres_repo)
    submission = population.submit(
        project_id=environment.project_id,
        request_id=str(uuid4()),
        request={
            "operation": "preset",
            "preset_revision_id": str(preset["current_revision"]["id"]),
            "selection": {"mode": "explicit", "asset_ids": [environment.asset_id]},
        },
    )
    director = ProcessingSubmissionService(environment.context)
    director.dispatch(limit=1)
    director.dispatch(limit=1)
    [child] = population.status(
        project_id=environment.project_id, submission_id=str(submission["id"])
    )["child_runs"]
    Worker(
        environment.context, default_handler_registry(), worker_id="segmentation-only-test"
    ).run_once(stages=[PipelineStage.SEGMENT])
    job = postgres_repo.get_job(str(child["id"]), project_id=environment.project_id)
    assert job["status"] == "succeeded"
    identities = projected_ids(environment.project_id, job["id"])
    assert RefinementGenerationRepository(postgres_repo).get(
        identities["generation_id"], project_id=environment.project_id
    ) is None
    assert RefinementProfileRepository(postgres_repo).preferred(
        project_id=environment.project_id, asset_id=environment.asset_id
    ) is None
