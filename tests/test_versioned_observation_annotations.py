"""Exercise append-only labels for immutable versioned observations."""

from uuid import uuid4

import pytest

from Pelagia.domain import PipelineStage
from Pelagia.services.refinement_runs import RefinementRunService
from Pelagia.storage.observation_annotations import (
    ObservationAnnotationConflict,
    ObservationAnnotationRepository,
)
from Pelagia.storage.refinement_generations import RefinementGenerationRepository
from test_incremental_processing_submissions import _project_with_frames
from test_refinement_generations import _candidate, _worker
from test_postgres import postgres_repo  # noqa: F401 -- real isolated PostgreSQL fixture


def _observation(repository):
    project, asset, _candidate_id, _record = _candidate(repository)
    run = RefinementRunService(repository).submit(
        project_id=project, request_id=uuid4(), asset_ids=[asset],
    )
    assert _worker(repository).run_once(stages=[PipelineStage.VERSIONED_ROI_REFINEMENT]) == 1
    [generation] = RefinementGenerationRepository(repository).list_for_run(run, project_id=project)
    [observation] = RefinementGenerationRepository(repository).list_outputs(generation["id"], project_id=project)
    return project, observation["id"]


def test_versioned_observation_annotations_keep_current_cas_lineage(postgres_repo):
    project, observation_id = _observation(postgres_repo)
    labels = [
        postgres_repo.create_curation_label(project_id=str(project), name="first"),
        postgres_repo.create_curation_label(project_id=str(project), name="second"),
    ]
    annotations = ObservationAnnotationRepository(postgres_repo)

    first = annotations.assign(
        project_id=str(project), observation_id=str(observation_id), label_id=str(labels[0]["id"]),
        expected_current_id=None, actor_user_id=None, actor_username="analyst-a", notes="first pass",
    )
    second = annotations.assign(
        project_id=str(project), observation_id=str(observation_id), label_id=str(labels[1]["id"]),
        expected_current_id=str(first["id"]), actor_user_id=None, actor_username="analyst-b", notes="corrected",
    )
    history = annotations.list_for_observation(str(observation_id), project_id=str(project))
    assert [row["id"] for row in history] == [second["id"], first["id"]]
    assert history[0]["parent_annotation_id"] == first["id"]
    assert history[0]["is_current"] is True
    assert history[1]["is_current"] is False
    assert history[1]["actor_username"] == "analyst-a"
    with pytest.raises(ObservationAnnotationConflict, match="current observation annotation"):
        annotations.assign(
            project_id=str(project), observation_id=str(observation_id), label_id=str(labels[0]["id"]),
            expected_current_id=str(first["id"]), actor_user_id=None, actor_username="analyst-c",
        )


def test_versioned_observation_annotations_reject_cross_project_targets(postgres_repo):
    project, observation_id = _observation(postgres_repo)
    annotations = ObservationAnnotationRepository(postgres_repo)
    other_project, _other_asset = _project_with_frames(postgres_repo, count=1)
    other_label = postgres_repo.create_curation_label(project_id=other_project, name="other-label")
    local_label = postgres_repo.create_curation_label(project_id=str(project), name="local-label")

    with pytest.raises(KeyError):
        annotations.list_for_observation(str(observation_id), project_id=other_project)
    with pytest.raises(KeyError):
        annotations.assign(
            project_id=other_project, observation_id=str(observation_id), label_id=str(other_label["id"]),
            expected_current_id=None, actor_user_id=None, actor_username="other",
        )
    with pytest.raises(KeyError):
        annotations.assign(
            project_id=str(project), observation_id=str(observation_id), label_id=str(other_label["id"]),
            expected_current_id=None, actor_user_id=None, actor_username="local",
        )
    created = annotations.assign(
        project_id=str(project), observation_id=str(observation_id), label_id=str(local_label["id"]),
        expected_current_id=None, actor_user_id=None, actor_username="local",
    )
    assert created["versioned_observation_id"] == observation_id
