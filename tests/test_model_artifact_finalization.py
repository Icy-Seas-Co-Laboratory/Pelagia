"""Real finalization worker publishes model artifacts and linked Review analyses."""

import hashlib
import io
from uuid import uuid4

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes.v2 import router
from Pelagia.domain import PipelineStage
from Pelagia.services.context import AppContext
from Pelagia.services.refinement_runs import RefinementRunService
from Pelagia.storage.project_finalization import ProjectFinalizationConflict, ProjectFinalizationRepository
from Pelagia.storage.refinement_generations import RefinementGenerationRepository
from Pelagia.storage.refinement_profile import RefinementProfileRepository
from Pelagia.workers.registry import default_handler_registry
from Pelagia.workers.worker import Worker
from test_api_v2 import _authorization
from test_postgres import postgres_repo  # noqa: F401
from test_refinement_generations import _candidate_population, _worker


class NoBundledPca:
    @staticmethod
    def get_pca(_artifact_id, _fingerprint):
        return None


def _npy(store, values: np.ndarray) -> tuple[str, str]:
    stream = io.BytesIO()
    np.save(stream, values)
    payload = stream.getvalue()
    return store.put_store(payload), hashlib.sha256(payload).hexdigest()


def _record_succeeded_items(connection, schema, project, run, observations):
    batch = uuid4()
    connection.execute(
        f"""INSERT INTO {schema}.classification_inference_batches
        (id,project_id,inference_run_id,request_id,batch_index,status,completed_at)
        VALUES (%s,%s,%s,%s,0,'complete',NOW())""",
        (batch, project, run, f"request-{run}"),
    )
    for index, observation in enumerate(observations):
        connection.execute(
            f"""INSERT INTO {schema}.classification_inference_batch_items
            (project_id,inference_run_id,batch_id,versioned_observation_id,
             item_id,input_sha256,status,completed_at)
            VALUES (%s,%s,%s,%s,%s,%s,'succeeded',NOW())""",
            (project, run, batch, observation["id"], f"item-{index}",
             f"{index + 1:064x}"),
        )


def test_finalization_builds_projection_and_id_only_graph_per_model_source(postgres_repo):
    project, asset = _candidate_population(postgres_repo, count=34)
    processing_run = RefinementRunService(postgres_repo).submit(
        project_id=project, request_id=uuid4(), asset_ids=[asset],
    )
    assert _worker(postgres_repo).run_once(stages=[PipelineStage.VERSIONED_ROI_REFINEMENT]) == 1
    generations = RefinementGenerationRepository(postgres_repo)
    [generation] = generations.list_for_run(processing_run, project_id=project)
    RefinementProfileRepository(postgres_repo).promote(
        project_id=project, asset_id=asset, generation_id=generation["id"],
        expected_revision=0, promoted_by="model-artifact-test",
    )
    observations = generations.list_outputs(generation["id"], project_id=project, limit=100)

    context = AppContext(config=postgres_repo.config, repository=postgres_repo)
    context.oracle = NoBundledPca()
    store = context.kvstore_for_project(str(project), initialize=True)
    rng = np.random.default_rng(7)
    with postgres_repo.connect() as connection:
        sources = []
        for name, dimension in (("model-32", 32), ("model-48", 48)):
            source = connection.execute(
                f"""INSERT INTO {postgres_repo.schema}.model_artifacts
                (project_id,artifact_id,artifact_fingerprint,task,contract_version)
                VALUES (%s,%s,%s,'embedding','oracle-v2') RETURNING id""",
                (project, name, ("a" if dimension == 32 else "b") * 64),
            ).fetchone()["id"]
            run = uuid4()
            connection.execute(
                f"""INSERT INTO {postgres_repo.schema}.classification_inference_runs
                (id,project_id,model_artifact_id,model_selector,status,evidence_kind,
                 oracle_artifact_fingerprint_sha256,completed_at)
                VALUES (%s,%s,%s,%s,'complete','embedding',%s,NOW() - interval '2 hours')""",
                (run, project, source, name, ("a" if dimension == 32 else "b") * 64),
            )
            sources.append((source, run, dimension))
            _record_succeeded_items(
                connection, postgres_repo.schema, project, run, observations,
            )
        for source, run, dimension in sources:
            for index, observation in enumerate(observations):
                values = rng.normal(scale=0.05, size=dimension).astype(np.float32)
                values[0] += -1 if index < len(observations) // 2 else 1
                payload_ref, digest = _npy(store, values)
                connection.execute(
                    f"""INSERT INTO {postgres_repo.schema}.classification_evidence
                    (project_id,versioned_observation_id,inference_run_id,
                     embedding_payload_ref,embedding_dtype,embedding_shape,embedding_sha256,evidence_packet)
                    VALUES (%s,%s,%s,%s,'float32',%s::jsonb,%s,
                            jsonb_build_object('recipe_product_sha256', %s::text))""",
                    (project, observation["id"], run, payload_ref,
                     f"[{dimension}]", digest, digest),
                )
        # A later execution of the same 32-D artifact overlaps one ROI. It must
        # replace that ROI's older evidence without creating a third source.
        source_32, _first_32_run, _ = sources[0]
        later_run = uuid4()
        connection.execute(
            f"""INSERT INTO {postgres_repo.schema}.classification_inference_runs
            (id,project_id,model_artifact_id,model_selector,status,evidence_kind,
             oracle_artifact_fingerprint_sha256,completed_at)
            VALUES (%s,%s,%s,'model-32','complete','embedding',%s,NOW() - interval '1 hour')""",
            (later_run, project, source_32, "a" * 64),
        )
        payload_ref, digest = _npy(store, rng.normal(size=32).astype(np.float32))
        connection.execute(
            f"""INSERT INTO {postgres_repo.schema}.classification_evidence
            (project_id,versioned_observation_id,inference_run_id,
             embedding_payload_ref,embedding_dtype,embedding_shape,embedding_sha256,evidence_packet)
            VALUES (%s,%s,%s,%s,'float32','[32]'::jsonb,%s,
                    jsonb_build_object('recipe_product_sha256', %s::text))""",
            (project, observations[0]["id"], later_run, payload_ref, digest, digest),
        )
        _record_succeeded_items(
            connection, postgres_repo.schema, project, later_run, observations[:1],
        )
        connection.commit()

    app = FastAPI()
    app.include_router(router)
    app.state.context = context
    client = TestClient(app)
    manager = _authorization(postgres_repo, project, "manager")
    viewer = _authorization(postgres_repo, project, "viewer")
    preview = client.get("/v2/project-finalization/preview", headers=manager).json()
    submitted = client.post("/v2/project-finalizations", headers=manager, json={
        "request_id": str(uuid4()),
        "expected_lifecycle_revision": preview["lifecycle"]["revision"],
    })
    assert submitted.status_code == 202, submitted.text
    finalization = submitted.json()["finalization"]
    worker = Worker(context, default_handler_registry(), worker_id="model-artifact-finalization")
    assert worker.run_once(stages=[PipelineStage.FEATURE_SPACE_ANALYSIS]) == 1
    current = client.get("/v2/project-finalization", headers=viewer).json()
    assert current["finalization"]["status"] == "ready", current
    products = client.get(
        f"/v2/project-finalizations/{finalization['id']}/products", headers=viewer,
    ).json()["products"]
    model_products = [row for row in products if row["kind"] != "embedding_umap_hdbscan"]
    assert len(model_products) == 4
    assert {row["kind"] for row in model_products} == {"model_embedding_pca", "model_neighbor_graph"}
    assert {row["point_count"] for row in model_products} == {34}
    assert {row["manifest"]["model_source_id"] for row in model_products} == {
        str(sources[0][0]), str(sources[1][0]),
    }
    umap_products = {
        row["manifest"]["inference_run_id"]: row for row in products
        if row["kind"] == "embedding_umap_hdbscan"
    }
    assert set(umap_products) == {str(sources[0][1]), str(sources[1][1]), str(later_run)}
    assert umap_products[str(later_run)]["status"] == "unavailable"
    for _, run, _ in sources:
        assert umap_products[str(run)]["status"] == "ready", umap_products[str(run)]["manifest"]
        assert umap_products[str(run)]["point_count"] == 34

    umap = umap_products[str(sources[0][1])]
    scatter_request = {
        "scope": {"analysis_product_id": umap["id"]},
        "x": "analysis_component_1", "y": "analysis_component_2",
    }
    scatter = client.post("/v2/analysis/scatter", headers=viewer, json=scatter_request)
    assert scatter.status_code == 200, scatter.text
    points = scatter.json()["points"]
    assert len(points) == 34
    assert all(point["cluster"] is not None for point in points)
    chosen = next(point for point in points if point["cluster"] == 0)
    scoped_query = {
        **scatter_request["scope"],
        "analysis_cluster_labels": [chosen["cluster"]],
        "limit": 1,
    }
    clustered = client.post("/v2/query/observations", headers=viewer, json=scoped_query)
    assert clustered.status_code == 200, clustered.text
    assert clustered.json()["matching_count"] == sum(point["cluster"] == chosen["cluster"] for point in points)

    rectangle = [
        {"axis": axis, "minimum": chosen[coordinate] - 1e-8, "maximum": chosen[coordinate] + 1e-8}
        for axis, coordinate in ((scatter_request["x"], "x"), (scatter_request["y"], "y"))
    ]
    brushed = client.post(
        "/v2/query/observations", headers=viewer, json={**scoped_query, "plot_filters": rectangle},
    )
    assert brushed.status_code == 200, brushed.text
    assert [row["id"] for row in brushed.json()["observations"]] == [chosen["observation_id"]]

    repository = ProjectFinalizationRepository(postgres_repo)
    projection = next(row for row in products if row["kind"] == "model_embedding_pca")
    [projection_batch] = repository.list_artifact_batches(projection["id"], project_id=project)
    projection_content = client.get(
        f"/v2/analysis-products/{projection['id']}/artifact-batches/0/content",
        headers=viewer,
    )
    assert projection_content.status_code == 200, projection_content.text
    assert projection_content.headers["content-type"] == "application/x-npz"
    assert projection_content.headers["x-pelagia-artifact-sha256"] == projection_batch["sha256"]
    with np.load(io.BytesIO(projection_content.content)) as payload:
        assert payload["observation_ids"].shape == (34, 16)
        assert payload["coordinates"].shape == (34, 32)
    graph = next(row for row in products if row["kind"] == "model_neighbor_graph")
    [graph_batch] = repository.list_artifact_batches(graph["id"], project_id=project)
    with np.load(io.BytesIO(store.get_store(graph_batch["payload_ref"]))) as payload:
        assert set(payload.files) == {"observation_ids", "neighbors"}
        assert payload["observation_ids"].shape == (34, 16)
        assert payload["neighbors"].shape == (34, 15, 16)

    other_project = postgres_repo.create_project(f"artifact-other-{uuid4().hex}")["id"]
    other_viewer = _authorization(postgres_repo, other_project, "viewer")
    assert client.get(
        f"/v2/analysis-products/{projection['id']}/artifact-batches/0/content",
        headers=other_viewer,
    ).status_code == 404
    assert client.post(
        "/v2/analysis/scatter", headers=other_viewer, json=scatter_request,
    ).status_code == 404

    lifecycle = current["lifecycle"]
    thawed = client.post(
        f"/v2/project-finalizations/{finalization['id']}/thaw", headers=manager,
        json={"request_id": str(uuid4()), "expected_lifecycle_revision": lifecycle["revision"]},
    )
    assert thawed.status_code == 200, thawed.text
    assert client.post(
        "/v2/query/observations", headers=viewer, json=scoped_query,
    ).status_code == 404
    with pytest.raises(ProjectFinalizationConflict, match="fenced"):
        repository.publish_analysis_artifact(
            projection["id"], project_id=project, finalization_id=finalization["id"],
            lifecycle_revision=finalization["lifecycle_revision"], batches=[],
            point_count=0, manifest={},
        )
