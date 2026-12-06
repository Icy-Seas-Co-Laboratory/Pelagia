"""Model-level finalized embedding artifacts stay batched and source-pure."""

from uuid import uuid4

from Pelagia.storage.project_finalization import ProjectFinalizationRepository
from test_project_finalization import _finalizable_client
from test_postgres import postgres_repo  # noqa: F401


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


def test_model_source_products_stream_latest_rows_and_publish_batch_refs(postgres_repo):
    client, project, _asset, generation, manager, _editor, viewer = _finalizable_client(postgres_repo)
    artifact_id = uuid4()
    first_run, second_run = uuid4(), uuid4()
    with postgres_repo.connect() as connection:
        observations = connection.execute(
            f"SELECT id FROM {postgres_repo.schema}.versioned_refined_rois "
            "WHERE project_id=%s AND generation_id=%s ORDER BY roi_index",
            (project, generation["id"]),
        ).fetchall()
        model_source = connection.execute(
            f"""INSERT INTO {postgres_repo.schema}.model_artifacts
            (project_id,artifact_id,artifact_fingerprint,task,contract_version)
            VALUES (%s,%s,%s,'embedding','oracle-v2') RETURNING id""",
            (project, str(artifact_id), "a" * 64),
        ).fetchone()["id"]
        for run_id, completed_offset in ((first_run, "2 hours"), (second_run, "1 hour")):
            connection.execute(
                f"""INSERT INTO {postgres_repo.schema}.classification_inference_runs
                (id,project_id,model_artifact_id,model_selector,status,evidence_kind,
                 oracle_artifact_fingerprint_sha256,created_at,completed_at)
                VALUES (%s,%s,%s,'embedding-model','complete','embedding',%s,
                        NOW() - %s::interval,NOW() - %s::interval)""",
                (run_id, project, model_source, "a" * 64, completed_offset, completed_offset),
            )
        evidence_rows = [
            (observations[0]["id"], first_run, "first-0", "1" * 64),
            (observations[0]["id"], second_run, "second-0", "2" * 64),
            (observations[1]["id"], second_run, "second-1", "3" * 64),
        ]
        for observation_id, run_id, payload_ref, digest in evidence_rows:
            connection.execute(
                f"""INSERT INTO {postgres_repo.schema}.classification_evidence
                (project_id,versioned_observation_id,inference_run_id,
                 embedding_payload_ref,embedding_dtype,embedding_shape,embedding_sha256)
                VALUES (%s,%s,%s,%s,'float32','[64]'::jsonb,%s)""",
                (project, observation_id, run_id, payload_ref, digest),
            )
        _record_succeeded_items(
            connection, postgres_repo.schema, project, first_run, observations[:1],
        )
        _record_succeeded_items(
            connection, postgres_repo.schema, project, second_run, observations,
        )
        mismatched_source = connection.execute(
            f"""INSERT INTO {postgres_repo.schema}.model_artifacts
            (project_id,artifact_id,artifact_fingerprint,task,contract_version)
            VALUES (%s,%s,%s,'classification','oracle-v2') RETURNING id""",
            (project, str(uuid4()), "b" * 64),
        ).fetchone()["id"]
        mismatched_run = uuid4()
        connection.execute(
            f"""INSERT INTO {postgres_repo.schema}.classification_inference_runs
            (id,project_id,model_artifact_id,model_selector,status,evidence_kind,completed_at)
            VALUES (%s,%s,%s,'mismatched-task','complete','embedding',NOW())""",
            (mismatched_run, project, mismatched_source),
        )
        connection.execute(
            f"""INSERT INTO {postgres_repo.schema}.classification_evidence
            (project_id,versioned_observation_id,inference_run_id,
             embedding_payload_ref,embedding_dtype,embedding_shape,embedding_sha256)
            VALUES (%s,%s,%s,'mismatched-task-vector','float32','[64]'::jsonb,%s)""",
            (project, observations[0]["id"], mismatched_run, "4" * 64),
        )
        _record_succeeded_items(
            connection, postgres_repo.schema, project, mismatched_run, observations[:1],
        )
        connection.commit()

    preview = client.get("/v2/project-finalization/preview", headers=manager).json()
    submitted = client.post("/v2/project-finalizations", headers=manager, json={
        "request_id": str(uuid4()),
        "expected_lifecycle_revision": preview["lifecycle"]["revision"],
        "include_embedding_analysis": True,
    })
    assert submitted.status_code == 202, submitted.text
    finalization = submitted.json()["finalization"]
    storage = ProjectFinalizationRepository(postgres_repo)
    storage.capture_snapshot(
        finalization["id"], project_id=project,
        lifecycle_revision=finalization["lifecycle_revision"],
    )
    products = storage.list_products(finalization["id"], project_id=project)
    model_products = [row for row in products if row["kind"].startswith("model_")]
    assert {row["kind"] for row in model_products} == {
        "model_embedding_pca", "model_neighbor_graph",
    }
    assert {str(row["manifest"]["model_source_id"]) for row in model_products} == {str(model_source)}
    assert all(row["manifest"]["config"] == {
        "dimensions": 32, "pca_sample_count": 10_000, "neighbors": 15, "seed": 42,
    } for row in model_products)
    graph = next(row for row in model_products if row["kind"] == "model_neighbor_graph")
    assert graph["manifest"]["artifact"] == {
        "schema": "pelagia.neighbor-adjacency-batches.v1",
        "metric": "euclidean", "space": "32d_projection",
        "ids": "uuid-bytes", "neighbor_ids": "uuid-bytes", "stores_distances": False,
    }

    # The chosen evidence order and immutable source identity are copied into
    # the freeze rather than being reconstructed from mutable run metadata.
    with postgres_repo.connect() as connection:
        snapshots = connection.execute(
            f"""SELECT evidence_snapshot
            FROM {postgres_repo.schema}.project_finalization_evidence
            WHERE finalization_id=%s AND project_id=%s""",
            (finalization["id"], project),
        ).fetchall()
    assert all(row["evidence_snapshot"]["run_completed_at"] for row in snapshots)
    assert {row["evidence_snapshot"]["model_artifact_id"] for row in snapshots} == {
        str(model_source), str(mismatched_source),
    }
    assert {row["evidence_snapshot"]["artifact_task"] for row in snapshots} == {
        "embedding", "classification",
    }

    streamed = [
        row
        for batch in storage.iter_model_embedding_rows(
            finalization["id"], project_id=project,
            model_source_id=model_source, batch_size=1,
        )
        for row in batch
    ]
    assert len(streamed) == 2
    by_observation = {row["observation_id"]: row for row in streamed}
    assert by_observation[observations[0]["id"]]["inference_run_id"] == second_run
    assert by_observation[observations[0]["id"]]["embedding_payload_ref"] == "second-0"

    projection = next(row for row in model_products if row["kind"] == "model_embedding_pca")
    published = storage.publish_analysis_artifact(
        projection["id"], project_id=project, finalization_id=finalization["id"],
        lifecycle_revision=finalization["lifecycle_revision"], point_count=2,
        batches=[{
            "ordinal": 0, "payload_ref": "projection-batch-ref", "format": "npz",
            "dtype": "float32", "shape": [2, 32], "item_count": 2,
            "byte_count": 512, "sha256": "f" * 64,
            "metadata": {
                "first_observation_id": str(observations[0]["id"]),
                "last_observation_id": str(observations[1]["id"]),
            },
        }], manifest={**projection["manifest"], "transform_source": "project_fit"},
    )
    assert published["status"] == "ready"
    response = client.get(
        f"/v2/analysis-products/{projection['id']}/artifact-batches", headers=viewer,
    )
    assert response.status_code == 200, response.text
    assert response.json()["batches"][0]["payload_ref"] == "projection-batch-ref"
