"""Project finalization seals exact inputs, persists analyses, and thaws safely."""

from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from threading import Event
from time import monotonic
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes.v2 import router
from Pelagia.api.routes.jobs import router as jobs_router
from Pelagia.domain import PipelineStage
from Pelagia.services.context import AppContext
from Pelagia.storage.project_finalization import (
    ProjectFinalizationRepository,
    _worker_application_name,
)
from Pelagia.storage.postgres import ProjectAssetsFinalized
from test_api_v2 import _authorization
from test_postgres import postgres_repo  # noqa: F401
from test_refinement_generations import _candidate, _worker


def _finalizable_client(repository, *, observation_count=2):
    project, asset, _, record = _candidate(repository)
    records = [record]
    if observation_count > 1:
        records.append(replace(
            record, roi_index=1, area=9, perimeter=12,
            major_axis_length=4, minor_axis_length=3, mean_gray_value=12,
        ))
    repository.replace_detections(record.run_id, str(asset), records)
    manager = _authorization(repository, project, "manager")
    editor = _authorization(repository, project, "editor")
    viewer = _authorization(repository, project, "viewer")
    app = FastAPI()
    app.include_router(router)
    app.include_router(jobs_router)
    app.state.context = AppContext(config=repository.config, repository=repository)
    client = TestClient(app)
    accepted = client.post("/v2/processing-runs", headers=manager, json={
        "request_id": str(uuid4()), "asset_ids": [str(asset)], "policy": "experiment",
    })
    assert accepted.status_code == 202, accepted.text
    assert _worker(repository).run_once(stages=[PipelineStage.VERSIONED_ROI_REFINEMENT]) == 1
    run = client.get(f"/v2/processing-runs/{accepted.json()['id']}", headers=viewer)
    [generation] = run.json()["generations"]
    promoted = client.put(
        f"/v2/profiles/production/assets/{asset}", headers=manager,
        json={"generation_id": generation["id"], "expected_revision": 0},
    )
    assert promoted.status_code == 200, promoted.text
    with repository.connect() as connection:
        connection.execute(
            f"""UPDATE {repository.schema}.versioned_refined_rois
            SET area = CASE roi_index WHEN 0 THEN 4 ELSE 9 END,
                perimeter = CASE roi_index WHEN 0 THEN 8 ELSE 12 END,
                major_axis_length = CASE roi_index WHEN 0 THEN 2 ELSE 4 END,
                minor_axis_length = CASE roi_index WHEN 0 THEN 1 ELSE 3 END,
                mean_gray_value = CASE roi_index WHEN 0 THEN 6 ELSE 12 END
            WHERE project_id = %s AND generation_id = %s""",
            (project, generation["id"]),
        )
        connection.commit()
    return client, project, asset, generation, manager, editor, viewer


def test_finalize_without_model_sources_records_unavailable_and_thaws(postgres_repo):
    client, project, asset, generation, manager, editor, viewer = _finalizable_client(postgres_repo)
    preview = client.get("/v2/project-finalization/preview", headers=manager)
    assert preview.status_code == 200, preview.text
    assert preview.json()["ready_to_finalize"] is True
    assert (preview.json()["eligible_asset_count"], preview.json()["observation_count"]) == (1, 2)

    submitted = client.post("/v2/project-finalizations", headers=manager, json={
        "request_id": str(uuid4()),
        "expected_lifecycle_revision": preview.json()["lifecycle"]["revision"],
        "include_embedding_analysis": True,
    })
    assert submitted.status_code == 202, submitted.text
    finalization = submitted.json()["finalization"]
    assert finalization["status"] == "sealing"
    assert (finalization["asset_count"], finalization["observation_count"]) == (0, 0)

    # Shared job submission is guarded while the project population is sealed.
    blocked = client.post("/v2/processing-runs", headers=manager, json={
        "request_id": str(uuid4()), "asset_ids": [str(asset)], "policy": "experiment",
    })
    assert blocked.status_code == 409, blocked.text
    assert "thaw" in blocked.json()["detail"]

    assert _worker(postgres_repo).run_once(stages=[PipelineStage.FEATURE_SPACE_ANALYSIS]) == 1
    status = client.get("/v2/project-finalization", headers=viewer)
    assert status.status_code == 200, status.text
    assert status.json()["lifecycle"]["state"] == "finalized"
    assert status.json()["finalization"]["status"] == "ready"

    # The database boundary also covers legacy v1 frame products, not only v2
    # service entry points.
    with pytest.raises(ProjectAssetsFinalized, match="thaw them"):
        with postgres_repo.connect() as connection:
            connection.execute(
                f"UPDATE {postgres_repo.schema}.frames SET width = width + 1 "
                "WHERE asset_id = %s",
                (asset,),
            )
            connection.commit()
    rejected_job = client.post(
        "/jobs", headers=manager,
        json={"stage": "preprocess_frames", "payload": {}},
    )
    assert rejected_job.status_code == 409, rejected_job.text
    assert "thaw" in rejected_job.json()["detail"]
    products = client.get(
        f"/v2/project-finalizations/{finalization['id']}/products", headers=viewer,
    )
    assert products.status_code == 200, products.text
    [umap] = products.json()["products"]
    assert umap["kind"] == "embedding_umap_hdbscan"
    assert umap["status"] == "unavailable"
    assert "No persisted compatible embedding source" in umap["manifest"]["reason"]
    finalized_manifest = status.json()["finalization"]["manifest"]
    assert finalized_manifest["model_embedding_artifacts"] == {
        "enabled": True,
        "status": "unavailable",
        "reason": "No frozen immutable model source has embedding evidence.",
    }

    # A frozen population remains useful across thaw even when no model source
    # was eligible to produce finalized postprocessing artifacts.
    frozen = client.post("/v2/selections/observations", headers=manager, json={
        "request_id": str(uuid4()),
        "generation_id": generation["id"],
    })
    assert frozen.status_code == 200, frozen.text
    assert frozen.json()["member_count"] == 2
    assert frozen.json()["scope"]["generation_id"] == generation["id"]
    queued_export = client.post(
        f"/v2/selections/{frozen.json()['id']}/geometry-exports", headers=manager,
        json={"request_id": str(uuid4())},
    )
    assert queued_export.status_code == 202, queued_export.text
    # Pure exports remain allowed while scientific assets are finalized.
    assert _worker(postgres_repo).run_once(stages=[PipelineStage.EXPORT_BUNDLE]) == 1
    export_artifact = postgres_repo.get_export_artifact(
        queued_export.json()["export"]["id"], project_id=str(project),
    )
    assert export_artifact["status"] == "succeeded"

    # Annotation is intentionally revisioned over the fixed population.
    label = client.post("/v2/labels", headers=editor, json={"name": "Reviewed"})
    assert label.status_code == 201, label.text
    query = client.post("/v2/query/observations", headers=viewer, json={
        "generation_id": generation["id"],
    })
    observation_id = query.json()["observations"][0]["id"]
    annotation = client.post(
        f"/v2/observations/{observation_id}/annotations", headers=editor,
        json={"label_id": label.json()["id"]},
    )
    assert annotation.status_code == 201, annotation.text

    thaw = client.post(
        f"/v2/project-finalizations/{finalization['id']}/thaw", headers=manager,
        json={"request_id": str(uuid4()),
              "expected_lifecycle_revision": status.json()["lifecycle"]["revision"]},
    )
    assert thaw.status_code == 200, thaw.text
    assert thaw.json()["finalization"]["status"] == "archived"
    reopened = client.get("/v2/project-finalization", headers=viewer).json()
    assert reopened["lifecycle"]["state"] == "open"
    assert reopened["finalization"] is None
    archived_products = client.get(
        f"/v2/project-finalizations/{finalization['id']}/products", headers=viewer,
    ).json()["products"]
    assert [(row["id"], row["status"]) for row in archived_products] == [(umap["id"], "archived")]
    assert client.get(
        f"/v2/selections/{frozen.json()['id']}", headers=manager,
    ).json()["member_count"] == 2

    accepted_again = client.post("/v2/processing-runs", headers=manager, json={
        "request_id": str(uuid4()), "asset_ids": [str(asset)], "policy": "experiment",
    })
    assert accepted_again.status_code == 202, accepted_again.text


def test_legacy_geometry_recipe_still_handles_single_constant_observation(postgres_repo):
    client, project, _asset, _generation, manager, _editor, viewer = _finalizable_client(
        postgres_repo, observation_count=1,
    )
    preview = client.get("/v2/project-finalization/preview", headers=manager).json()
    finalization, disposition = ProjectFinalizationRepository(postgres_repo).seal(
        project_id=project, request_id=uuid4(),
        expected_revision=preview["lifecycle"]["revision"],
        requested_by_user_id=None, requested_by_username="legacy-recipe-test",
        recipes={"geometry_pca": {"required": True}, "embedding_umap_hdbscan": False},
    )
    assert disposition == "created"
    assert _worker(postgres_repo).run_once(stages=[PipelineStage.FEATURE_SPACE_ANALYSIS]) == 1
    assert client.get("/v2/project-finalization", headers=viewer).json()["finalization"]["status"] == "ready"
    [product] = client.get(
        f"/v2/project-finalizations/{finalization['id']}/products",
        headers=viewer,
    ).json()["products"]
    assert product["point_count"] == 1
    assert {"bbox_w", "bbox_h"}.issubset(product["manifest"]["constant_features"])


def test_legacy_unknown_runs_do_not_fabricate_model_sources(postgres_repo):
    client, project, _asset, generation, manager, _editor, viewer = _finalizable_client(
        postgres_repo,
    )
    run_ids = [uuid4(), uuid4(), uuid4()]
    with postgres_repo.connect() as connection:
        observations = connection.execute(
            f"SELECT id FROM {postgres_repo.schema}.versioned_refined_rois "
            "WHERE project_id = %s AND generation_id = %s ORDER BY roi_index",
            (project, generation["id"]),
        ).fetchall()
        for index, run_id in enumerate(run_ids):
            connection.execute(
                f"""INSERT INTO {postgres_repo.schema}.classification_inference_runs
                (id, project_id, model_selector, status, evidence_kind, completed_at)
                VALUES (%s, %s, %s, 'complete', 'embedding', NOW())""",
                (run_id, project, f"test-model-{index}"),
            )
            connection.execute(
                f"""INSERT INTO {postgres_repo.schema}.classification_evidence
                (project_id, versioned_observation_id, inference_run_id,
                 embedding_payload_ref, embedding_dtype, embedding_shape, embedding_sha256)
                VALUES (%s, %s, %s, %s, 'float32', '[2]'::jsonb, %s)""",
                (project, observations[index % len(observations)]["id"], run_id,
                 f"missing-test-vector-{index}", f"{index + 1:064x}"),
            )
        connection.commit()

    preview = client.get("/v2/project-finalization/preview", headers=manager).json()
    assert preview["observation_count"] == 2
    assert preview["evidence_count"] == 3
    assert preview["ml_evidence_status"] == "incomplete"
    assert preview["ml_evidence_eligible_model_source_count"] == 0
    assert preview["ready_to_finalize"] is False
    submitted = client.post("/v2/project-finalizations", headers=manager, json={
        "request_id": str(uuid4()),
        "expected_lifecycle_revision": preview["lifecycle"]["revision"],
        "include_embedding_analysis": True,
    })
    assert submitted.status_code == 422, submitted.text
    assert submitted.json()["detail"] == preview["ml_evidence_reason"]
    current = client.get("/v2/project-finalization", headers=viewer).json()
    assert current["lifecycle"]["state"] == "open"
    assert current["finalization"] is None


def test_finalization_revision_idempotency_and_worker_fencing(postgres_repo):
    client, project, _asset, _generation, manager, _editor, viewer = _finalizable_client(postgres_repo)
    preview = client.get("/v2/project-finalization/preview", headers=manager).json()
    request_id = str(uuid4())
    body = {"request_id": request_id,
            "expected_lifecycle_revision": preview["lifecycle"]["revision"],
            "include_embedding_analysis": False}
    first = client.post("/v2/project-finalizations", headers=manager, json=body)
    assert first.status_code == 202, first.text
    duplicate = client.post("/v2/project-finalizations", headers=manager, json=body)
    assert duplicate.status_code == 202, duplicate.text
    assert duplicate.json()["disposition"] == "existing"
    finalization = first.json()["finalization"]

    lifecycle = client.get("/v2/project-finalization", headers=viewer).json()["lifecycle"]
    thaw_request = str(uuid4())
    thaw_body = {"request_id": thaw_request,
                 "expected_lifecycle_revision": lifecycle["revision"]}
    thawed = client.post(
        f"/v2/project-finalizations/{finalization['id']}/thaw", headers=manager,
        json=thaw_body,
    )
    assert thawed.status_code == 200, thawed.text
    repeated = client.post(
        f"/v2/project-finalizations/{finalization['id']}/thaw", headers=manager,
        json=thaw_body,
    )
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["disposition"] == "existing"

    storage = ProjectFinalizationRepository(postgres_repo)
    try:
        storage.begin_analysis(
            finalization["id"], project_id=project,
            lifecycle_revision=finalization["lifecycle_revision"],
        )
    except ValueError as exc:
        assert "fenced" in str(exc)
    else:  # pragma: no cover - stale workers must never publish
        raise AssertionError("Thaw did not fence the old finalization worker.")


def test_failed_finalization_retry_is_durable_and_idempotent(postgres_repo):
    client, project, _asset, _generation, manager, _editor, viewer = _finalizable_client(postgres_repo)
    preview = client.get("/v2/project-finalization/preview", headers=manager).json()
    submitted = client.post("/v2/project-finalizations", headers=manager, json={
        "request_id": str(uuid4()),
        "expected_lifecycle_revision": preview["lifecycle"]["revision"],
        "include_embedding_analysis": False,
    }).json()["finalization"]
    storage = ProjectFinalizationRepository(postgres_repo)
    storage.capture_snapshot(
        submitted["id"], project_id=project,
        lifecycle_revision=submitted["lifecycle_revision"],
    )
    with postgres_repo.connect() as connection:
        connection.execute(
            f"UPDATE {postgres_repo.schema}.processing_jobs "
            "SET status = 'failed', finished_at = NOW() WHERE id = %s",
            (submitted["job_id"],),
        )
        connection.execute(
            f"UPDATE {postgres_repo.schema}.project_analysis_products "
            "SET status = 'failed' WHERE finalization_id = %s",
            (submitted["id"],),
        )
        connection.execute(
            f"UPDATE {postgres_repo.schema}.project_finalizations "
            "SET status = 'failed', failure_message = 'synthetic failure' WHERE id = %s",
            (submitted["id"],),
        )
        connection.commit()

    request_id = str(uuid4())
    body = {"request_id": request_id,
            "expected_lifecycle_revision": submitted["lifecycle_revision"]}
    retried = client.post(
        f"/v2/project-finalizations/{submitted['id']}/retry", headers=manager, json=body,
    )
    assert retried.status_code == 202, retried.text
    assert retried.json()["finalization"]["status"] == "postprocessing"
    assert retried.json()["finalization"]["job_id"] != submitted["job_id"]
    repeated = client.post(
        f"/v2/project-finalizations/{submitted['id']}/retry", headers=manager, json=body,
    )
    assert repeated.status_code == 202, repeated.text
    assert repeated.json()["disposition"] == "existing"
    current = client.get("/v2/project-finalization", headers=viewer).json()
    assert current["lifecycle"]["state"] == "postprocessing"


def test_seal_waits_for_inflight_scientific_write_and_snapshots_its_commit(postgres_repo):
    client, project, _asset, generation, _manager, _editor, _viewer = _finalizable_client(postgres_repo)
    preview = client.get(
        "/v2/project-finalization/preview",
        headers=_authorization(postgres_repo, project, "manager"),
    ).json()
    started = Event()
    storage = ProjectFinalizationRepository(postgres_repo)
    with postgres_repo.connect() as writer:
        writer.execute(
            f"""UPDATE {postgres_repo.schema}.versioned_refined_rois
            SET area = 1234.5
            WHERE project_id = %s AND generation_id = %s AND roi_index = 0""",
            (project, generation["id"]),
        )

        def seal_after_writer_lock():
            started.set()
            return storage.seal(
                project_id=project, request_id=uuid4(),
                expected_revision=preview["lifecycle"]["revision"],
                requested_by_user_id=None, requested_by_username="concurrency-test",
                recipes={"geometry_pca": {"required": True},
                         "embedding_umap_hdbscan": False},
            )

        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(seal_after_writer_lock)
            assert started.wait(timeout=1)
            with pytest.raises(FutureTimeoutError):
                future.result(timeout=0.1)
            writer.commit()
            finalization, disposition = future.result(timeout=5)

    assert disposition == "created"
    storage.capture_snapshot(
        finalization["id"], project_id=project,
        lifecycle_revision=finalization["lifecycle_revision"],
    )
    with postgres_repo.connect() as connection:
        row = connection.execute(
            f"""SELECT scientific_snapshot ->> 'area' AS area
            FROM {postgres_repo.schema}.project_finalization_observations
            WHERE finalization_id = %s
              AND (scientific_snapshot ->> 'roi_index')::integer = 0""",
            (finalization["id"],),
        ).fetchone()
    assert float(row["area"]) == 1234.5


def test_revoked_manager_cannot_thaw_finalization(postgres_repo):
    client, project, _asset, _generation, manager, _editor, _viewer = _finalizable_client(postgres_repo)
    preview = client.get("/v2/project-finalization/preview", headers=manager).json()
    finalization = client.post("/v2/project-finalizations", headers=manager, json={
        "request_id": str(uuid4()),
        "expected_lifecycle_revision": preview["lifecycle"]["revision"],
        "include_embedding_analysis": False,
    }).json()["finalization"]
    token = manager["Authorization"].removeprefix("Bearer ")
    session = postgres_repo.get_session(token, touch=False)
    postgres_repo.remove_project_member(str(session["user_id"]), str(project))
    denied = client.post(
        f"/v2/project-finalizations/{finalization['id']}/thaw", headers=manager,
        json={"request_id": str(uuid4()),
              "expected_lifecycle_revision": finalization["lifecycle_revision"]},
    )
    assert denied.status_code == 401


def test_thaw_cancels_exact_long_running_finalization_backend(postgres_repo):
    client, project, _asset, _generation, manager, _editor, viewer = _finalizable_client(
        postgres_repo,
    )
    preview = client.get("/v2/project-finalization/preview", headers=manager).json()
    finalization = client.post("/v2/project-finalizations", headers=manager, json={
        "request_id": str(uuid4()),
        "expected_lifecycle_revision": preview["lifecycle"]["revision"],
        "include_embedding_analysis": False,
    }).json()["finalization"]
    started = Event()

    def blocked_worker_query():
        with postgres_repo.connect() as connection:
            connection.execute(
                "SELECT set_config('application_name', %s, true)",
                (_worker_application_name(
                    finalization["id"], finalization["lifecycle_revision"]
                ),),
            )
            connection.execute(
                f"SELECT 1 FROM {postgres_repo.schema}.project_asset_lifecycle "
                "WHERE project_id = %s FOR SHARE",
                (project,),
            )
            started.set()
            connection.execute("SELECT pg_sleep(10)")

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(blocked_worker_query)
        assert started.wait(timeout=2)
        began = monotonic()
        thawed = client.post(
            f"/v2/project-finalizations/{finalization['id']}/thaw", headers=manager,
            json={"request_id": str(uuid4()),
                  "expected_lifecycle_revision": finalization["lifecycle_revision"]},
        )
        elapsed = monotonic() - began
        assert thawed.status_code == 200, thawed.text
        assert elapsed < 3
        with pytest.raises(Exception):
            future.result(timeout=3)

    current = client.get("/v2/project-finalization", headers=viewer).json()
    assert current["lifecycle"]["state"] == "open"
    assert current["finalization"] is None
    with postgres_repo.connect() as connection:
        count = connection.execute(
            f"SELECT count(*) AS count FROM {postgres_repo.schema}.project_finalization_observations "
            "WHERE finalization_id = %s",
            (finalization["id"],),
        ).fetchone()["count"]
    assert count == 0
