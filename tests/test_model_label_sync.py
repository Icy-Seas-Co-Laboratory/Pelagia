"""Upgrade repair imports full catalogs without touching ROI populations."""

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

from Pelagia.services.model_labels import sync_used_model_labels
from Pelagia.storage.observation_annotations import ObservationAnnotationRepository
from Pelagia.storage.refinement_generations import RefinementGenerationRepository
from test_model_labels import _artifact, _register
from test_postgres import postgres_repo  # noqa: F401
from test_review_model_sources import _completed_observations, _evidence_run, _label


def test_upgrade_fetches_complete_catalog_once_and_repairs_without_oracle_on_retry(postgres_repo):
    projects = [postgres_repo.create_project(f"catalog-repair-{uuid4().hex}")["id"] for _ in range(2)]
    for project in projects:
        source = _artifact(postgres_repo, project, key="same-sealed-model")
        with postgres_repo.connect() as connection:
            connection.execute(
                f"""INSERT INTO {postgres_repo.schema}.classification_inference_runs
                    (project_id,model_artifact_id,model_selector,status)
                    VALUES (%s,%s,'same-sealed-model','complete')""", (project, source),
            )
            connection.commit()
    calls = []

    def fetch(artifact_id, fingerprint):
        calls.append((artifact_id, fingerprint))
        return {"labels": [{"class_index": 0, "label_id": "one", "name": "Alpha"},
                           {"class_index": 1, "label_id": "two", "name": "Never predicted"}]}

    context = SimpleNamespace(repository=postgres_repo, oracle=SimpleNamespace(get_model_labels=fetch))
    report = sync_used_model_labels(context)
    assert report["models_synced"] == 2 and report["labels_created"] == 4
    assert report["errors"] == [] and report["unavailable"] == []
    assert len(calls) == 1
    for project in projects:
        labels = ObservationAnnotationRepository(postgres_repo).list_labels(project_id=str(project))
        assert {row["name"] for row in labels} == {"Alpha", "Never predicted"}

    def offline(*args):
        raise AssertionError("A persisted sealed catalog must not require another Oracle request")

    context.oracle.get_model_labels = offline
    repeated = sync_used_model_labels(context, project_id=str(projects[0]))
    assert repeated["models_synced"] == 1 and repeated["labels_created"] == 0
    assert repeated["errors"] == []


def test_old_evidence_resolves_taxonomy_counts_through_imported_class_mapping(postgres_repo):
    project, [observation] = _completed_observations(postgres_repo, count=1)
    label = _label(postgres_repo, project, "Alpha")
    source = _artifact(postgres_repo, project, key="class-count-model")
    _evidence_run(postgres_repo, project=project, artifact=source,
                  completed_at=datetime.now(timezone.utc), rows=[(observation, label, "Alpha", .9)])
    with postgres_repo.connect() as connection:
        connection.execute(
            f"UPDATE {postgres_repo.schema}.classification_evidence SET predicted_label_id=NULL WHERE project_id=%s", (project,),
        )
        connection.commit()
    _register(postgres_repo, project, source, [{"class_index": 0, "label_id": "alpha", "name": "alpha"}])
    facets, _, _ = RefinementGenerationRepository(postgres_repo).taxonomy_facets_bounded(project_id=project, population="retained")
    assert any(str(row["label_id"]) == str(label) and row["ml_count"] == 1 for row in facets)
    with postgres_repo.connect() as connection:
        assert connection.execute(
            f"SELECT predicted_label_id FROM {postgres_repo.schema}.classification_evidence WHERE project_id=%s", (project,),
        ).fetchone()["predicted_label_id"] is None
