"""Review resolves model evidence by immutable artifact, not execution."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes.v2 import router
from Pelagia.domain import PipelineStage
from Pelagia.services.context import AppContext
from Pelagia.services.refinement_runs import RefinementRunService
from Pelagia.storage.refinement_generations import RefinementGenerationRepository
from Pelagia.storage.scientific_selections import ScientificSelectionRepository
from test_api_v2 import _authorization
from test_postgres import postgres_repo  # noqa: F401
from test_refinement_generations import _candidate_population, _worker


def _completed_observations(repository, *, count: int = 4):
    project, asset = _candidate_population(repository, count=count)
    processing_run = RefinementRunService(repository).submit(
        project_id=project, request_id=uuid4(), asset_ids=[asset],
    )
    assert _worker(repository).run_once(stages=[PipelineStage.VERSIONED_ROI_REFINEMENT]) == 1
    generations = RefinementGenerationRepository(repository)
    [generation] = generations.list_for_run(processing_run, project_id=project)
    observations = generations.list_outputs(generation["id"], project_id=project, limit=10)
    return project, observations


def _artifact(repository, project: UUID, name: str) -> UUID:
    with repository.connect() as connection:
        row = connection.execute(
            f"""INSERT INTO {repository.schema}.model_artifacts
                (project_id,artifact_id,artifact_fingerprint,task,contract_version)
                VALUES (%s,%s,%s,'classification','test-v1') RETURNING id""",
            (project, name, name[0] * 64),
        ).fetchone()
        connection.commit()
    return row["id"]


def _label(repository, project: UUID, name: str) -> UUID:
    with repository.connect() as connection:
        row = connection.execute(
            f"""INSERT INTO {repository.schema}.classification_labels(project_id,name,display_name)
                VALUES (%s,%s,%s) RETURNING id""",
            (project, name.lower(), name),
        ).fetchone()
        connection.commit()
    return row["id"]


def _evidence_run(
    repository, *, project: UUID, artifact: UUID, completed_at: datetime,
    rows: list[tuple[dict, UUID, str, float]],
    prototype_label: str | None = None,
) -> UUID:
    """Insert a sealed run and successful per-observation evidence ledger."""
    run_id = uuid4()
    batch_id = uuid4()
    with repository.connect() as connection:
        fingerprint = connection.execute(
            f"SELECT artifact_fingerprint FROM {repository.schema}.model_artifacts WHERE id=%s AND project_id=%s",
            (artifact, project),
        ).fetchone()["artifact_fingerprint"]
        labels = connection.execute(
            f"SELECT id,name,display_name FROM {repository.schema}.classification_labels WHERE project_id=%s ORDER BY name,id",
            (project,),
        ).fetchall()
        classes = {str(row["id"]): index for index, row in enumerate(labels)}
        named_classes = {(row["display_name"] or row["name"]): index for index, row in enumerate(labels)}
        connection.execute(
            f"""INSERT INTO {repository.schema}.classification_inference_runs
                (id,project_id,model_artifact_id,model_selector,status,evidence_kind,
                 oracle_artifact_fingerprint_sha256,created_at,completed_at)
                VALUES (%s,%s,%s,%s,'complete','classification',%s,%s,%s)""",
            (run_id, project, artifact, f"model-{artifact}", fingerprint,
             completed_at - timedelta(minutes=1), completed_at),
        )
        connection.execute(
            f"""INSERT INTO {repository.schema}.classification_inference_batches
                (id,project_id,inference_run_id,request_id,batch_index,status,completed_at)
                VALUES (%s,%s,%s,%s,0,'complete',%s)""",
            (batch_id, project, run_id, f"request-{run_id}", completed_at),
        )
        for index, (observation, label_id, label_name, confidence) in enumerate(rows):
            item_id = f"{run_id}:{index}"
            input_sha = f"{index + 1:064x}"
            evidence_id = uuid4()
            recorded_prototype_label = prototype_label or label_name
            class_index = classes[str(label_id)]
            prototype_class = named_classes[recorded_prototype_label]
            prototype_similarity = confidence - 0.05
            packet = {
                "recipe_product_sha256": f"{index + 10:064x}",
                "decision": {
                    "class_index": class_index, "label": label_name,
                    "probability": confidence, "abstained": False,
                },
                "classifier": {"label": label_name, "confidence": confidence},
                "evidence": {"prototype": {
                    "predicted_class": prototype_class,
                    "label_name": recorded_prototype_label,
                    "nearest_similarity": prototype_similarity,
                    "similarity_margin": 0.1,
                }},
            }
            connection.execute(
                f"""INSERT INTO {repository.schema}.classification_inference_batch_items
                    (project_id,inference_run_id,batch_id,versioned_observation_id,
                     item_id,input_sha256,status,completed_at)
                    VALUES (%s,%s,%s,%s,%s,%s,'succeeded',%s)""",
                (project, run_id, batch_id, observation["id"], item_id, input_sha, completed_at),
            )
            connection.execute(
                f"""INSERT INTO {repository.schema}.classification_evidence
                    (id,project_id,versioned_observation_id,inference_run_id,
                     predicted_label_id,predicted_class_index,predicted_label_name,
                     confidence,prototype_class_index,prototype_similarity,prototype_margin,
                     probabilities,evidence_packet,oracle_result,created_at)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                            '[]'::jsonb,%s::jsonb,'{{}}'::jsonb,%s)""",
                (evidence_id, project, observation["id"], run_id, label_id, class_index,
                 label_name, confidence, prototype_class, prototype_similarity, 0.1,
                 json.dumps(packet), completed_at),
            )
        connection.commit()
    return run_id


def test_model_source_aggregates_runs_and_resolves_one_evidence_per_roi(postgres_repo):
    project, observations = _completed_observations(postgres_repo)
    artifact_a = _artifact(postgres_repo, project, "a-model")
    artifact_b = _artifact(postgres_repo, project, "b-model")
    alpha = _label(postgres_repo, project, "Alpha")
    beta = _label(postgres_repo, project, "Beta")
    now = datetime.now(timezone.utc)
    first_run = _evidence_run(
        postgres_repo, project=project, artifact=artifact_a,
        completed_at=now - timedelta(hours=2),
        rows=[(observations[0], alpha, "Alpha", .2), (observations[1], alpha, "Alpha", .6)],
    )
    second_run = _evidence_run(
        postgres_repo, project=project, artifact=artifact_a,
        completed_at=now - timedelta(hours=1),
        rows=[(observations[2], beta, "Beta", .8), (observations[0], beta, "Beta", .9)],
        prototype_label="Alpha",
    )
    _evidence_run(
        postgres_repo, project=project, artifact=artifact_b, completed_at=now,
        rows=[(observations[3], alpha, "Alpha", .99)],
    )
    repository = RefinementGenerationRepository(postgres_repo)

    picker_sources = repository.list_model_sources(project_id=project, population="retained")
    assert {source["id"] for source in picker_sources} == {artifact_a, artifact_b}
    assert all(source["observation_count"] is None for source in picker_sources)
    assert all(source["count_status"] == "unknown" for source in picker_sources)

    sources = repository.list_model_sources(
        project_id=project, population="retained", include_coverage=True,
    )
    assert {source["id"] for source in sources} == {artifact_a, artifact_b}
    source_a = next(source for source in sources if source["id"] == artifact_a)
    assert source_a["run_count"] == 2
    assert source_a["observation_count"] == 3

    source_rows = repository.query_outputs(
        project_id=project, population="retained", model_source_id=artifact_a,
        evidence_state="with", sort="ml_confidence", direction="desc", limit=10,
    )
    assert [row["model_sort_confidence"] for row in source_rows] == [.9, .8, .6]
    assert {row["model_evidence"]["model_source_id"] for row in source_rows} == {str(artifact_a)}
    overlap = next(row for row in source_rows if row["id"] == observations[0]["id"])
    assert overlap["model_evidence"]["inference_run_id"] == str(second_run)
    assert overlap["model_evidence"]["decision"]["label"] == "Beta"
    inspector = repository.get_output(
        observations[0]["id"], project_id=project, include_context=True,
        model_source_id=artifact_a,
    )
    assert inspector["model_evidence"]["inference_run_id"] == str(second_run)
    assert inspector["model_evidence"]["evidence"]["prototype"]["label_name"] == "Alpha"
    assert (
        inspector["model_evidence"]["decision"]["class_index"]
        != inspector["model_evidence"]["evidence"]["prototype"]["predicted_class"]
    )

    facets, matching, status = repository.taxonomy_facets_bounded(
        project_id=project, population="retained", model_source_id=artifact_a,
        evidence_state="with",
    )
    assert (matching, status) == (3, "exact")
    assert {row["label_name"]: row["ml_count"] for row in facets} == {"Alpha": 1, "Beta": 2}

    historical = repository.query_outputs(
        project_id=project, population="retained", inference_run_id=first_run, limit=10,
    )
    assert len(historical) == 2
    assert {row["model_evidence"]["inference_run_id"] for row in historical} == {str(first_run)}
    historical_facets, historical_matching, historical_status = repository.taxonomy_facets_bounded(
        project_id=project, population="retained", inference_run_id=first_run,
        evidence_state="with",
    )
    assert (historical_matching, historical_status) == (2, "exact")
    assert {row["label_name"]: row["ml_count"] for row in historical_facets} == {"Alpha": 2}

    automatic = repository.query_outputs(project_id=project, population="retained", limit=10)
    automatic_by_id = {row["id"]: row for row in automatic}
    assert automatic_by_id[observations[0]["id"]]["model_evidence"]["inference_run_id"] == str(second_run)
    assert automatic_by_id[observations[3]["id"]]["model_evidence"]["model_source_id"] == str(artifact_b)

    # Recorded Review pagination resolves membership before hydrating its ML
    # sidecars. Its cursor remains exact when the evidence filter is active.
    first_page = repository.query_outputs(
        project_id=project, population="retained", evidence_state="with", limit=2,
    )
    second_page = repository.query_outputs(
        project_id=project, population="retained", evidence_state="with", limit=2,
        after=(first_page[-1]["created_at"], first_page[-1]["id"]),
    )
    assert {row["id"] for row in first_page + second_page} == {row["id"] for row in observations}
    assert all(row["model_evidence"] is not None for row in first_page + second_page)

    frozen = ScientificSelectionRepository(postgres_repo).freeze_observations(
        project_id=project, owner_user_id=None, request_id=uuid4(),
        scope={
            "population": "retained", "model_source_id": str(artifact_a),
            "evidence_state": "with",
        },
    )
    assert frozen["member_count"] == 3
    assert frozen["scope"]["model_source_id"] == str(artifact_a)
    model_provenance = frozen["provenance_snapshot"]["model_source"]
    assert model_provenance["model_source_id"] == str(artifact_a)
    assert {
        row["inference_run_id"] for row in model_provenance["inference_runs"]
    } == {str(first_run), str(second_run)}
    frozen_items = ScientificSelectionRepository(postgres_repo).list_items(
        frozen["id"], project_id=project, owner_user_id=None,
        after_position=None, limit=10,
    )
    assert {row["observation_id"] for row in frozen_items} == {
        observations[0]["id"], observations[1]["id"], observations[2]["id"],
    }

    explicit = ScientificSelectionRepository(postgres_repo).freeze_observations(
        project_id=project, owner_user_id=None, request_id=uuid4(),
        scope={"population": "retained", "model_source_id": str(artifact_a)},
        observation_ids=[observations[0]["id"]],
    )
    assert explicit["member_count"] == 1
    assert explicit["scope"]["model_source_id"] == str(artifact_a)
    assert explicit["provenance_snapshot"]["model_source"]["model_source_id"] == str(artifact_a)


def test_successful_evidence_from_nonterminal_run_is_visible_with_run_status(postgres_repo):
    project, observations = _completed_observations(postgres_repo, count=2)
    artifact = _artifact(postgres_repo, project, "partial-model")
    alpha = _label(postgres_repo, project, "Alpha")
    beta = _label(postgres_repo, project, "Beta")
    now = datetime.now(timezone.utc)
    completed_run = _evidence_run(
        postgres_repo, project=project, artifact=artifact,
        completed_at=now - timedelta(hours=1),
        rows=[(observations[0], alpha, "Alpha", .4)],
    )
    running_run = _evidence_run(
        postgres_repo, project=project, artifact=artifact,
        completed_at=now,
        rows=[(observations[0], beta, "Beta", .9), (observations[1], beta, "Beta", .8)],
    )
    with postgres_repo.connect() as connection:
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.classification_inference_runs
                SET status='running', completed_at=NULL
                WHERE id=%s AND project_id=%s""",
            (running_run, project),
        )
        connection.commit()

    repository = RefinementGenerationRepository(postgres_repo)
    rows = repository.query_outputs(
        project_id=project, population="retained", model_source_id=artifact,
        evidence_state="with", sort="ml_confidence", direction="desc", limit=10,
    )
    assert [row["id"] for row in rows] == [observations[0]["id"], observations[1]["id"]]
    assert rows[0]["model_evidence"]["inference_run_id"] == str(running_run)
    assert rows[0]["model_evidence"]["inference_run_status"] == "running"
    assert rows[0]["model_evidence"]["status"] == "complete"

    facets, matching, status = repository.taxonomy_facets_bounded(
        project_id=project, population="retained", model_source_id=artifact,
        evidence_state="with",
    )
    assert (matching, status) == (2, "exact")
    assert {row["label_name"]: row["ml_count"] for row in facets} == {"Beta": 2}

    [source] = repository.list_model_sources(project_id=project, population="retained")
    assert source["id"] == artifact
    assert source["run_count"] == 2
    [covered] = repository.list_model_sources(
        project_id=project, population="retained", include_coverage=True,
    )
    assert covered["observation_count"] == 2
    assert covered["run_count"] == 2

    historical = repository.query_outputs(
        project_id=project, population="retained", inference_run_id=completed_run, limit=10,
    )
    assert historical[0]["model_evidence"]["inference_run_id"] == str(completed_run)


def test_model_source_scope_is_project_isolated(postgres_repo):
    project, observations = _completed_observations(postgres_repo, count=1)
    artifact = _artifact(postgres_repo, project, "isolated-model")
    label = _label(postgres_repo, project, "Isolated")
    _evidence_run(
        postgres_repo, project=project, artifact=artifact,
        completed_at=datetime.now(timezone.utc), rows=[(observations[0], label, "Isolated", .7)],
    )
    other_project, _ = _completed_observations(postgres_repo, count=1)
    context = AppContext(config=postgres_repo.config, repository=postgres_repo)
    app = FastAPI()
    app.include_router(router)
    app.state.context = context
    client = TestClient(app)

    foreign = client.post(
        "/v2/query/observations",
        headers=_authorization(postgres_repo, other_project, "viewer"),
        json={"population": "retained", "model_source_id": str(artifact)},
    )
    assert foreign.status_code == 404

    catalog = client.get(
        "/v2/review/model-sources",
        headers=_authorization(postgres_repo, project, "viewer"),
        params={"population": "retained"},
    )
    assert catalog.status_code == 200, catalog.text
    [source] = catalog.json()["model_sources"]
    assert source["id"] == str(artifact)
    assert source["observation_count"] is None
    assert source["count_status"] == "unknown"
    covered = client.get(
        "/v2/review/model-sources",
        headers=_authorization(postgres_repo, project, "viewer"),
        params={"population": "retained", "include_coverage": "true"},
    )
    assert covered.status_code == 200, covered.text
    assert covered.json()["model_sources"][0]["observation_count"] == 1
    assert covered.json()["model_sources"][0]["count_status"] == "exact"


def test_default_model_source_catalog_sql_never_reads_roi_population():
    class Cursor:
        sql = ""

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def execute(self, sql, _params):
            self.sql = sql

        def fetchall(self):
            return []

    cursor = Cursor()

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def cursor(self):
            return cursor

    class Repository:
        schema = "pelagia"

        @staticmethod
        def connect():
            return Connection()

    rows = RefinementGenerationRepository(Repository()).list_model_sources(
        project_id=uuid4(), population="retained",
    )
    assert rows == []
    assert "versioned_refined_rois" not in cursor.sql
    assert "count(DISTINCT rois.id)" not in cursor.sql
    assert "classification_inference_runs" in cursor.sql
