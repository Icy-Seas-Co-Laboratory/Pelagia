from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes.jobs import router as jobs_router
from Pelagia.api.routes.v2 import router as v2_router
from Pelagia.domain import PipelineStage
from Pelagia.services.context import AppContext
from Pelagia.services.dashboard import _encode_cursor
from Pelagia.storage.dashboard import DashboardJobConflict, DashboardRepository
from test_postgres import postgres_repo  # noqa: F401 -- isolated PostgreSQL schema


def _authorization(repository, project_id, role="manager"):
    user = repository.create_user(f"dashboard-{role}-{uuid4()}", password="test-password")
    repository.add_project_member(str(user["id"]), str(project_id), role=role)
    session = repository.create_session(str(user["id"]), str(project_id))
    return {"Authorization": f"Bearer {session['token']}"}


def _client(repository):
    app = FastAPI()
    app.include_router(v2_router)
    app.include_router(jobs_router)
    app.state.context = AppContext(config=repository.config, repository=repository)
    return TestClient(app)


def _asset(repository, project_id, *, collection="science", filename=None):
    with repository.connect() as connection:
        run_id = connection.execute(
            f"""INSERT INTO {repository.schema}.runs
            (project_id, run_key, instrument, source_path, source_type)
            VALUES (%s, %s, 'camera', '/source', 'video') RETURNING id""",
            (project_id, f"dashboard-{uuid4()}"),
        ).fetchone()["id"]
        asset_id = connection.execute(
            f"""INSERT INTO {repository.schema}.raw_assets
            (project_id, run_id, filename, path, kind, checksum, size_bytes, collections)
            VALUES (%s, %s, %s, '/source/test.avi', 'video', 'sha256:test', 10, %s)
            RETURNING id""",
            (project_id, run_id, filename or f"{uuid4()}.avi", [collection]),
        ).fetchone()["id"]
        frame_id = connection.execute(
            f"""INSERT INTO {repository.schema}.frames
            (run_id, asset_id, frame_index, width, height, kvstore_hash, preview_thumbhash)
            VALUES (%s, %s, 0, 8, 8, 'frame-ref', %s) RETURNING id""",
            (run_id, asset_id, b"thumb"),
        ).fetchone()["id"]
        connection.commit()
    return str(run_id), str(asset_id), str(frame_id)


def _checkpoint(repository, *, project_id, run_id, asset_id, frame_id, job_id, stages):
    fingerprint = hashlib.sha256(f"{job_id}:{frame_id}".encode()).hexdigest()
    with repository.connect() as connection:
        connection.execute(
            f"""INSERT INTO {repository.schema}.processing_recipe_checkpoints
            (id, project_id, job_id, frame_id, asset_id, run_id, unit_key,
             recipe_hash, publication_fingerprint, input_binding, storage_policy,
             result_metadata, product_count)
            VALUES (%s, %s, %s, %s, %s, %s, 'source-frame:0', 'recipe-v1', %s,
                    '{{}}'::jsonb, '{{}}'::jsonb, %s::jsonb, 0)""",
            (str(uuid4()), project_id, job_id, frame_id, asset_id, run_id,
             fingerprint, json.dumps({"stages": stages})),
        )
        connection.commit()


def test_dashboard_project_totals_count_registered_frames_for_active_project_assets(postgres_repo):
    project = postgres_repo.create_project(f"dashboard-totals-{uuid4()}")
    other = postgres_repo.create_project(f"dashboard-totals-other-{uuid4()}")
    _, active, _ = _asset(postgres_repo, project["id"])
    _, archived, _ = _asset(postgres_repo, project["id"])
    _, foreign, _ = _asset(postgres_repo, other["id"])
    with postgres_repo.connect() as connection:
        connection.execute(
            f"UPDATE {postgres_repo.schema}.raw_assets SET media_count=250 WHERE id=%s",
            (active,),
        )
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.raw_assets
                SET media_count=57, metadata='{{"asset_archive":{{}}}}'::jsonb WHERE id=%s""",
            (archived,),
        )
        connection.execute(
            f"UPDATE {postgres_repo.schema}.raw_assets SET media_count=720 WHERE id=%s",
            (foreign,),
        )
        connection.commit()
    client = _client(postgres_repo)
    url = "/v2/dashboard/project-totals"
    assert client.get(url).status_code == 401
    response = client.get(url, headers=_authorization(postgres_repo, project["id"], role="viewer"))
    assert response.status_code == 200, response.text
    assert response.json() == {"source_frame_count": 250, "production_roi_count": 0}
    assert client.get(url, headers=_authorization(postgres_repo, other["id"])).json() == {
        "source_frame_count": 720, "production_roi_count": 0,
    }


def test_dashboard_asset_metadata_bulk_update_is_atomic_scoped_and_descriptive(postgres_repo):
    project = postgres_repo.create_project(f"dashboard-metadata-{uuid4()}")
    other = postgres_repo.create_project(f"dashboard-metadata-other-{uuid4()}")
    headers = _authorization(postgres_repo, project["id"])
    viewer_headers = _authorization(postgres_repo, project["id"], role="viewer")
    client = _client(postgres_repo)
    _, first, _ = _asset(postgres_repo, project["id"], collection="existing", filename="one.avi")
    _, second, _ = _asset(postgres_repo, project["id"], collection="other", filename="two.avi")
    _, foreign, _ = _asset(postgres_repo, other["id"], collection="private", filename="private.avi")

    body = {
        "asset_ids": [first, second],
        "collections": {"operation": "add", "values": ["survey-2026"]},
        "metadata": {"set": {"deployment": "glider-4", "operator": "A. User"}},
    }
    assert client.patch(
        "/v2/dashboard/assets/metadata", headers=viewer_headers, json=body
    ).status_code == 403
    response = client.patch("/v2/dashboard/assets/metadata", headers=headers, json=body)
    assert response.status_code == 200, response.text
    assert response.json()["updated_count"] == 2
    by_id = {item["id"]: item for item in response.json()["items"]}
    assert by_id[first]["collections"] == ["existing", "survey-2026"]
    assert by_id[second]["collections"] == ["other", "survey-2026"]
    assert by_id[first]["user_metadata"] == {
        "deployment": "glider-4", "operator": "A. User"
    }
    with postgres_repo.connect() as connection:
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.raw_assets
            SET metadata=metadata || '{{"station":"A01","internal_secret":"hidden"}}'::jsonb
            WHERE id=%s""",
            (first,),
        )
        connection.commit()

    page = client.get("/v2/dashboard/progress?group_by=asset", headers=headers)
    assert page.status_code == 200, page.text
    item = next(item for item in page.json()["items"] if item["id"] == first)
    assert item["checksum"] == "sha256:test"
    assert item["registered_frame_count"] is None  # no recorded source total for this video
    assert item["user_metadata"]["deployment"] == "glider-4"
    assert item["source_metadata"] == {"station": "A01"}
    assert "source_metadata_raw" not in item
    column_ids = {column["id"] for column in page.json()["column_catalog"]}
    assert {"collections", "storage.checksum", "metadata.deployment"} <= column_ids

    failed = client.patch(
        "/v2/dashboard/assets/metadata",
        headers=headers,
        json={
            "asset_ids": [first, foreign],
            "collections": {"operation": "set", "values": ["must-not-commit"]},
        },
    )
    assert failed.status_code == 404
    assert postgres_repo.get_asset(first, project_id=str(project["id"]))["collections"] == [
        "existing", "survey-2026"
    ]

    reserved = client.patch(
        "/v2/dashboard/assets/metadata",
        headers=headers,
        json={"asset_ids": [first], "metadata": {"set": {"source_scan_mode": "line_scan"}}},
    )
    assert reserved.status_code == 422
    assert "read-only" in reserved.json()["detail"]

    removed = client.patch(
        "/v2/dashboard/assets/metadata",
        headers=headers,
        json={
            "asset_ids": [first],
            "collections": {"operation": "remove", "values": ["existing", "survey-2026"]},
            "metadata": {"remove": ["operator"]},
        },
    )
    assert removed.status_code == 200, removed.text
    assert removed.json()["items"][0]["collections"] == ["none"]
    assert removed.json()["items"][0]["user_metadata"] == {"deployment": "glider-4"}


def test_dashboard_archive_is_scoped_terminal_reversible_and_fences_retry(postgres_repo):
    project = postgres_repo.create_project(f"dashboard-{uuid4()}")
    other = postgres_repo.create_project(f"dashboard-other-{uuid4()}")
    headers = _authorization(postgres_repo, project["id"])
    other_headers = _authorization(postgres_repo, other["id"])
    client = _client(postgres_repo)
    job = postgres_repo.create_job(PipelineStage.SEGMENT, project_id=str(project["id"]))

    viewer_headers = _authorization(postgres_repo, project["id"], "viewer")
    assert client.get("/v2/dashboard/overview", headers=viewer_headers).status_code == 200
    assert client.post(f"/v2/dashboard/jobs/{job['id']}/archive", headers=viewer_headers, json={}).status_code == 403
    assert client.get(f"/v2/dashboard/jobs/{job['id']}", headers=other_headers).status_code == 404
    active = client.post(f"/v2/dashboard/jobs/{job['id']}/archive", headers=headers, json={})
    assert active.status_code == 409
    failed = postgres_repo.fail_job(str(job["id"]), "test failure")
    assert failed["status"] == "failed"
    assert client.post(
        f"/v2/dashboard/jobs/{job['id']}/archive", headers=other_headers, json={}
    ).status_code == 404

    archived = client.post(
        f"/v2/dashboard/jobs/{job['id']}/archive",
        headers=headers,
        json={"reason": "hide completed experiment"},
    )
    assert archived.status_code == 200, archived.text
    assert archived.json()["job"]["archived"] is True
    assert client.post(f"/v2/dashboard/jobs/{job['id']}/unarchive", headers=viewer_headers, json={}).status_code == 403
    assert client.get("/v2/dashboard/activities", headers=headers).json()["items"] == []
    visible = client.get(
        "/v2/dashboard/activities?include_archived=true", headers=headers
    ).json()["items"]
    assert [row["id"] for row in visible] == [str(job["id"])]
    assert client.post(f"/jobs/{job['id']}/retry", headers=headers, json={}).status_code == 404

    unarchived = client.post(
        f"/v2/dashboard/jobs/{job['id']}/unarchive", headers=headers, json={}
    )
    assert unarchived.status_code == 200
    history = client.get(f"/v2/dashboard/jobs/{job['id']}", headers=headers).json()["events"]
    archive_event = next(event for event in history if event["event_type"] == "job.archived")
    assert archive_event["payload"]["actor_user_id"] == archived.json()["job"]["archived_by_user_id"]
    assert archive_event["payload"]["actor_username"] == archived.json()["job"]["archived_by_username"]
    retried = client.post(f"/jobs/{job['id']}/retry", headers=headers, json={})
    assert retried.status_code == 200
    assert retried.json()["job"]["status"] == "queued"


def test_dashboard_overview_prioritizes_project_scoped_retry_and_terminal_failures(postgres_repo):
    project = postgres_repo.create_project(f"dashboard-attention-{uuid4()}")
    other = postgres_repo.create_project(f"dashboard-attention-other-{uuid4()}")
    headers = _authorization(postgres_repo, project["id"], role="viewer")
    client = _client(postgres_repo)
    retrying = postgres_repo.create_job(
        PipelineStage.SEGMENT, project_id=str(project["id"]), summary="Retrying model evidence",
    )
    waiting = postgres_repo.create_job(
        PipelineStage.CLASSIFY, project_id=str(project["id"]), summary="Waiting for model service",
    )
    terminal = postgres_repo.create_job(
        PipelineStage.IO_EXPORT, project_id=str(project["id"]), summary="Exhausted export",
    )
    foreign = postgres_repo.create_job(
        PipelineStage.SEGMENT, project_id=str(other["id"]), summary="Private other project failure",
    )
    with postgres_repo.connect() as connection:
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.processing_jobs
            SET attempt_count=1, available_at=NOW() + INTERVAL '10 minutes',
                failure_category='retryable_error',
                error_message='Oracle Builder request failed: connection refused',
                updated_at=NOW()
            WHERE id=%s""",
            (retrying["id"],),
        )
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.processing_jobs
            SET control_reason='dependency_wait:oracle_builder',
                failure_category='dependency_unavailable:oracle_builder',
                error_message='Oracle Builder request failed: connection refused',
                updated_at=NOW()
            WHERE id=%s""",
            (waiting["id"],),
        )
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.processing_jobs
            SET status='dead_lettered', attempt_count=3, max_attempts=3,
                failure_category='retryable_error', error_message='Export retries exhausted',
                finished_at=NOW(), updated_at=NOW()
            WHERE id=%s""",
            (terminal["id"],),
        )
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.processing_jobs
            SET status='dead_lettered', attempt_count=3,
                error_message='private failure', finished_at=NOW(), updated_at=NOW()
            WHERE id=%s""",
            (foreign["id"],),
        )
        connection.commit()

    response = client.get("/v2/dashboard/overview", headers=headers)

    assert response.status_code == 200, response.text
    overview = response.json()
    assert overview["queue"]["total"]["recorded_failures"] == 1
    assert overview["queue"]["total"]["retrying"] == 1
    assert overview["queue"]["total"]["oracle_dependency_waiting"] == 1
    assert overview["queue"]["health"]["retry_backoff_jobs"] == 1
    assert overview["queue"]["health"]["oracle_dependency_waiting"] == 1
    assert overview["health"]["status"] == "degraded"
    assert set(overview["health"]["reasons"]) >= {
        "retrying_jobs", "oracle_dependency_waiting", "terminal_failures",
    }
    [retry] = overview["queue"]["retrying_jobs"]
    assert retry["id"] == str(retrying["id"])
    assert retry["attempt_count"] == 1 and retry["max_attempts"] == 3
    assert retry["failure_category"] == "retryable_error"
    assert retry["error_message"] == "Oracle Builder request failed: connection refused"
    assert retry["available_at"] is not None
    assert "worker_id" not in retry
    [dependency_wait] = overview["queue"]["dependency_waiting_jobs"]
    assert dependency_wait["id"] == str(waiting["id"])
    assert dependency_wait["attempt_count"] == 0
    assert dependency_wait["control_reason"] == "dependency_wait:oracle_builder"
    assert dependency_wait["failure_category"] == "dependency_unavailable:oracle_builder"
    assert "worker_id" not in dependency_wait
    serialized = json.dumps(overview)
    assert "Private other project failure" not in serialized
    assert "private failure" not in serialized


def test_dashboard_overview_reports_materialized_and_population_backlog_separately(postgres_repo):
    project = postgres_repo.create_project(f"dashboard-backlog-{uuid4()}")
    headers = _authorization(postgres_repo, project["id"], role="viewer")
    run_id, pending_asset, _ = _asset(postgres_repo, project["id"])
    planned_run, planned_asset, planned_frame = _asset(postgres_repo, project["id"])
    root = postgres_repo.create_job(
        PipelineStage.SEGMENT, project_id=str(project["id"]),
        run_id=run_id, asset_id=planned_asset,
    )
    submission_id = uuid4()
    with postgres_repo.connect() as connection:
        connection.execute(
            f"""INSERT INTO {postgres_repo.schema}.processing_submissions
            (id, project_id, request_id, kind, request, request_hash, status, progress)
            VALUES (%s, %s, %s, 'versioned_population', '{{}}'::jsonb, %s, 'planning',
                    '{{"more_jobs_being_prepared":true}}'::jsonb)""",
            (submission_id, project["id"], uuid4(), f"request-{uuid4()}"),
        )
        with connection.cursor() as cursor:
            cursor.executemany(
                f"""INSERT INTO {postgres_repo.schema}.processing_population_assets
                (submission_id, project_id, position, asset_id, acquisition_run_id,
                 source_checksum, source_size_bytes, filename, asset_kind, state, child_job_id)
                SELECT %s, asset.project_id, %s, asset.id, asset.run_id,
                       asset.checksum, asset.size_bytes, asset.filename, asset.kind::text, %s, %s
                FROM {postgres_repo.schema}.raw_assets asset WHERE asset.id = %s""",
                [
                    (submission_id, 1, "pending", None, pending_asset),
                    (submission_id, 2, "planned", root["id"], planned_asset),
                ],
            )
        connection.execute(
            f"""INSERT INTO {postgres_repo.schema}.processing_submission_units
            (submission_id, project_id, stage, unit_id, job_id)
            VALUES (%s, %s, 'segment', %s, %s)""",
            (submission_id, project["id"], planned_frame, root["id"]),
        )
        connection.execute(
            f"""INSERT INTO {postgres_repo.schema}.processing_job_dispatches
            (project_id, parent_job_id, idempotency_key, job_spec, status)
            VALUES (%s, %s, %s, '{{}}'::jsonb, 'pending')""",
            (project["id"], root["id"], f"dispatch-{uuid4()}"),
        )
        with connection.cursor() as cursor:
            cursor.executemany(
                f"""INSERT INTO {postgres_repo.schema}.processing_recipe_checkpoints
                (id, project_id, job_id, frame_id, asset_id, run_id, unit_key,
                 recipe_hash, publication_fingerprint, input_binding, storage_policy,
                 result_metadata, product_count, completed_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, 'recipe-v1', %s,
                        '{{}}'::jsonb, '{{}}'::jsonb, '{{}}'::jsonb, 0, NOW())""",
                [
                    (uuid4(), project["id"], root["id"], planned_frame, planned_asset,
                     planned_run, "source-frame:0", "a" * 64),
                    (uuid4(), project["id"], root["id"], planned_frame, planned_asset,
                     planned_run, "source-frame:0:secondary", "b" * 64),
                ],
            )
        connection.commit()

    response = _client(postgres_repo).get("/v2/dashboard/overview", headers=headers)

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["backlog"] == {
        "materialized_jobs": {
            "queued": 1, "leased": 0, "working": 0, "paused": 0, "active": 1,
        },
        "assets_awaiting_planning": 1,
        "planned_assets": 1,
        "blocked_assets": 0,
        "planning_submissions": 1,
        "deferred_successor_dispatches": 1,
        "active_submission_units": 1,
    }
    assert payload["throughput"]["processing"] == {
        "unit": "frames", "units_per_second": 1 / 300,
        "method": "committed_recipe_checkpoints", "window_seconds": 300,
        "committed_units": 1,
    }
    assert payload["throughput"]["ml"] == {
        "unit": "rois", "units_per_second": 0.0,
        "method": "committed_handoff_units", "window_seconds": 300, "committed_units": 0,
    }


def test_archive_and_retry_race_cannot_create_archived_queued_job(postgres_repo):
    project = postgres_repo.create_project(f"dashboard-race-{uuid4()}")
    project_id = str(project["id"])
    job = postgres_repo.create_job(PipelineStage.SEGMENT, project_id=project_id)
    postgres_repo.fail_job(str(job["id"]), "test failure")
    dashboard = DashboardRepository(postgres_repo)

    def archive():
        try:
            return dashboard.set_job_archived(
                str(job["id"]), project_id=project_id, archived=True,
                actor_user_id="test", actor_username="test", reason="race",
            )
        except DashboardJobConflict:
            return None

    with ThreadPoolExecutor(max_workers=2) as executor:
        archived, retried = executor.submit(archive), executor.submit(
            postgres_repo.retry_job, str(job["id"]), project_id=project_id, reason="race"
        )
        archived_result, retry_result = archived.result(), retried.result()

    current = postgres_repo.get_job(str(job["id"]), project_id=project_id)
    assert not (current["status"] == "queued" and current["archived_at"] is not None)
    assert (archived_result is None) != (retry_result is None)


def test_dashboard_working_pause_is_cooperative_and_preserves_lease(postgres_repo):
    project = postgres_repo.create_project(f"dashboard-pause-{uuid4()}")
    headers = _authorization(postgres_repo, project["id"])
    client = _client(postgres_repo)
    job = postgres_repo.create_job(PipelineStage.SEGMENT, project_id=str(project["id"]))
    [claimed] = postgres_repo.claim_jobs("dashboard-worker", stages=[PipelineStage.SEGMENT], limit=1)
    with postgres_repo.connect() as connection:
        connection.execute(
            f"UPDATE {postgres_repo.schema}.processing_jobs SET status='working' WHERE id=%s",
            (job["id"],),
        )
        connection.commit()

    response = client.post(
        "/jobs/control", headers=headers,
        json={"action": "pause", "ids": [str(job["id"])], "reason": "user review"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["pause_requested_count"] == 1
    current = postgres_repo.get_job(str(job["id"]), project_id=str(project["id"]))
    assert current["status"] == "working"
    assert current["lease_token"] == claimed["lease_token"]
    assert current["control_reason"] == "pause_requested:user review"


def test_dashboard_recipe_progress_uses_checkpoint_stages_and_known_denominator(postgres_repo):
    project = postgres_repo.create_project(f"dashboard-recipe-{uuid4()}")
    headers = _authorization(postgres_repo, project["id"])
    client = _client(postgres_repo)
    run_id, asset_id, frame_id = _asset(postgres_repo, str(project["id"]))
    payload = {"registered_preset_recipe": {"preset": {"settings": {
        "preprocessing": {}, "segmentation": {}, "roi_refinement": {},
    }}}}
    job = postgres_repo.create_job(
        PipelineStage.SEGMENT, project_id=str(project["id"]), run_id=run_id,
        asset_id=asset_id, payload=payload,
        progress={"total_known": True, "total": 5, "completed": 1, "unit": "frames"},
    )
    _checkpoint(
        postgres_repo, project_id=str(project["id"]), run_id=run_id,
        asset_id=asset_id, frame_id=frame_id, job_id=str(job["id"]),
        stages=["preprocessing", "segmentation"],
    )

    response = client.get("/v2/dashboard/progress?group_by=asset", headers=headers)
    assert response.status_code == 200, response.text
    item = response.json()["items"][0]
    stages = {row["stage"]: row for row in item["stages"]}
    assert "segment" not in stages
    assert set(stages) == {"preprocessing", "segmentation", "roi_refinement"}
    assert stages["preprocessing"]["evidence_source"] == "recipe_checkpoint"
    assert stages["preprocessing"]["progress"] == {
        "completed_units": 1,
        "total_units": 5,
        "total_known": True,
        "unknown_total_assets": 0,
        "percent": 20.0,
        "unit": "frames",
        "denominator_source": "reported_source_frame_count",
        "reason": None,
    }
    assert stages["roi_refinement"]["progress"]["completed_units"] == 0
    # The decoder's final result confirms the reported total; a live progress
    # total alone must not be described as an already decoded count.
    with postgres_repo.connect() as connection:
        connection.execute(
            f"UPDATE {postgres_repo.schema}.processing_jobs SET result = %s::jsonb WHERE id = %s",
            ('{"frame_count":5}', job["id"]),
        )
        connection.commit()
    confirmed = client.get("/v2/dashboard/progress?group_by=asset", headers=headers).json()["items"][0]
    assert all(stage["progress"]["denominator_source"] == "decoded_frame_count" for stage in confirmed["stages"])


def test_succeeded_recipe_does_not_mark_uncheckpointed_configured_stage_complete(postgres_repo):
    project = postgres_repo.create_project(f"dashboard-checkpoint-{uuid4()}")
    headers = _authorization(postgres_repo, project["id"])
    client = _client(postgres_repo)
    run_id, asset_id, frame_id = _asset(postgres_repo, str(project["id"]))
    job = postgres_repo.create_job(
        PipelineStage.SEGMENT, project_id=str(project["id"]), run_id=run_id,
        asset_id=asset_id, status="succeeded",
        payload={"registered_preset_recipe": {"preset": {"settings": {
            "preprocessing": {}, "segmentation": {}, "roi_refinement": {},
        }}}},
    )
    with postgres_repo.connect() as connection:
        connection.execute(
            f"UPDATE {postgres_repo.schema}.processing_jobs SET result=%s::jsonb WHERE id=%s",
            (json.dumps({"frame_count": 1}), job["id"]),
        )
        connection.commit()
    _checkpoint(
        postgres_repo, project_id=str(project["id"]), run_id=run_id, asset_id=asset_id,
        frame_id=frame_id, job_id=str(job["id"]), stages=["preprocessing", "segmentation"],
    )
    stages = {
        row["stage"]: row for row in client.get(
            "/v2/dashboard/progress", headers=headers
        ).json()["items"][0]["stages"]
    }
    assert stages["preprocessing"]["state"] == "succeeded"
    assert stages["roi_refinement"]["state"] == "incomplete"
    assert stages["roi_refinement"]["progress"]["reason"] == "checkpoint_incomplete"


def test_dashboard_collection_mixed_known_unknown_totals_never_claim_complete(postgres_repo):
    project = postgres_repo.create_project(f"dashboard-mixed-{uuid4()}")
    headers = _authorization(postgres_repo, project["id"])
    client = _client(postgres_repo)
    known = _asset(postgres_repo, str(project["id"]), collection="mixed")
    unknown = _asset(postgres_repo, str(project["id"]), collection="mixed")
    payload = {"registered_preset_recipe": {"preset": {"settings": {"preprocessing": {}}}}}
    known_job = postgres_repo.create_job(
        PipelineStage.SEGMENT, project_id=str(project["id"]), run_id=known[0], asset_id=known[1],
        payload=payload, progress={"total_known": True, "total": 1, "completed": 1},
    )
    unknown_job = postgres_repo.create_job(
        PipelineStage.SEGMENT, project_id=str(project["id"]), run_id=unknown[0], asset_id=unknown[1],
        payload=payload, progress={},
    )
    _checkpoint(
        postgres_repo, project_id=str(project["id"]), run_id=known[0], asset_id=known[1],
        frame_id=known[2], job_id=str(known_job["id"]), stages=["preprocessing"],
    )
    _checkpoint(
        postgres_repo, project_id=str(project["id"]), run_id=unknown[0], asset_id=unknown[1],
        frame_id=unknown[2], job_id=str(unknown_job["id"]), stages=["preprocessing"],
    )

    response = client.get("/v2/dashboard/progress?group_by=collection", headers=headers)
    assert response.status_code == 200, response.text
    item = response.json()["items"][0]
    assert item["asset_count"] == 2
    stage = item["stages"][0]
    assert stage["coverage"] == {
        "recorded_assets": 2, "total_assets": 2, "percent": 100.0, "reason": None,
    }
    assert stage["progress"]["unknown_total_assets"] == 1
    assert stage["progress"]["total_known"] is False
    assert stage["progress"]["percent"] is None
    assert stage["progress"]["reason"] == "source_frame_count_unknown"


def test_dashboard_collection_reports_assets_without_recorded_work(postgres_repo):
    project = postgres_repo.create_project(f"dashboard-coverage-{uuid4()}")
    headers = _authorization(postgres_repo, project["id"])
    client = _client(postgres_repo)
    recorded = _asset(postgres_repo, str(project["id"]), collection="coverage")
    _asset(postgres_repo, str(project["id"]), collection="coverage")
    postgres_repo.create_job(
        PipelineStage.SEGMENT, project_id=str(project["id"]), run_id=recorded[0],
        asset_id=recorded[1], status="succeeded", payload={},
    )
    item = client.get(
        "/v2/dashboard/progress?group_by=collection", headers=headers
    ).json()["items"][0]
    stage = item["stages"][0]
    assert stage["evidence_source"] == "latest_job"
    assert stage["state"] == "unknown"
    assert stage["progress"]["percent"] is None
    assert stage["progress"]["reason"] == "latest_job_not_stage_completeness"
    assert stage["coverage"] == {
        "recorded_assets": 1, "total_assets": 2, "percent": 50.0,
        "reason": "assets_without_recorded_work",
    }


def test_dashboard_aggregates_all_batches_in_latest_submission_cohort(postgres_repo):
    project = postgres_repo.create_project(f"dashboard-batches-{uuid4()}")
    project_id = str(project["id"])
    headers = _authorization(postgres_repo, project["id"])
    client = _client(postgres_repo)
    run_id, asset_id, _ = _asset(postgres_repo, project_id, collection="batches")
    succeeded = postgres_repo.create_job(
        PipelineStage.SEGMENT, project_id=project_id, run_id=run_id,
        asset_id=asset_id, status="succeeded",
        progress={"completed": 5, "total": 5, "total_known": True, "unit": "frames"},
    )
    working = postgres_repo.create_job(
        PipelineStage.SEGMENT, project_id=project_id, run_id=run_id,
        asset_id=asset_id, status="working",
        progress={"completed": 2, "total": 5, "total_known": True, "unit": "frames"},
    )
    with postgres_repo.connect() as connection:
        submission_id = connection.execute(
            f"""INSERT INTO {postgres_repo.schema}.processing_submissions
            (project_id, request_id, kind, request, request_hash, status, planning_finished_at)
            VALUES (%s, %s, 'queue', '{{}}'::jsonb, %s, 'processing', NOW()) RETURNING id""",
            (project_id, str(uuid4()), "f" * 64),
        ).fetchone()["id"]
        with connection.cursor() as cursor:
            cursor.executemany(
                f"""INSERT INTO {postgres_repo.schema}.processing_submission_jobs
                (submission_id, job_id) VALUES (%s, %s)""",
                [(submission_id, succeeded["id"]), (submission_id, working["id"])],
            )
        connection.commit()

    item = client.get("/v2/dashboard/progress", headers=headers).json()["items"][0]
    [stage] = item["stages"]
    assert stage["evidence_source"] == "submission_jobs"
    assert stage["job_count"] == 2
    assert stage["state"] == "mixed"
    assert stage["status_counts"]["succeeded"] == 1
    assert stage["status_counts"]["working"] == 1
    assert stage["progress"]["completed_units"] == 7
    assert stage["progress"]["total_units"] == 10
    assert stage["progress"]["percent"] == 70.0

    with postgres_repo.connect() as connection:
        connection.execute(
            f"UPDATE {postgres_repo.schema}.processing_submissions "
            "SET planning_finished_at=NULL WHERE id=%s",
            (submission_id,),
        )
        connection.commit()
    [planning_stage] = client.get(
        "/v2/dashboard/progress", headers=headers
    ).json()["items"][0]["stages"]
    assert planning_stage["progress"]["total_known"] is False
    assert planning_stage["progress"]["percent"] is None
    assert planning_stage["progress"]["reason"] == "submission_planning_incomplete"

    with postgres_repo.connect() as connection:
        connection.execute(
            f"UPDATE {postgres_repo.schema}.processing_submissions "
            "SET planning_finished_at=NOW() WHERE id=%s",
            (submission_id,),
        )
        connection.execute(
            f"UPDATE {postgres_repo.schema}.processing_jobs "
            "SET progress=progress || %s::jsonb WHERE id=%s",
            (json.dumps({"unit": "rois"}), working["id"]),
        )
        connection.commit()
    [mixed_unit_stage] = client.get(
        "/v2/dashboard/progress", headers=headers
    ).json()["items"][0]["stages"]
    assert mixed_unit_stage["progress"]["total_known"] is False
    assert mixed_unit_stage["progress"]["percent"] is None
    assert mixed_unit_stage["progress"]["reason"] == "mixed_units"


def test_dashboard_inspection_redacts_worker_and_lease_authority(postgres_repo):
    project = postgres_repo.create_project(f"dashboard-safe-{uuid4()}")
    headers = _authorization(postgres_repo, project["id"])
    client = _client(postgres_repo)
    job = postgres_repo.create_job(PipelineStage.SEGMENT, project_id=str(project["id"]))
    postgres_repo.claim_jobs("private-worker-name", stages=[PipelineStage.SEGMENT], limit=1)
    result = client.get(f"/v2/dashboard/jobs/{job['id']}", headers=headers)
    assert result.status_code == 200, result.text
    body = result.json()
    assert "worker_id" not in body["job"]
    serialized = json.dumps(body)
    assert "private-worker-name" not in serialized
    assert "lease_token" not in serialized


def test_dashboard_recovers_the_preset_activity_title_from_an_older_job(postgres_repo):
    project = postgres_repo.create_project(f"dashboard-preset-title-{uuid4()}")
    project_id = str(project["id"])
    headers = _authorization(postgres_repo, project_id)
    client = _client(postgres_repo)
    job = postgres_repo.create_job(
        PipelineStage.SEGMENT, project_id=project_id,
        summary="Verifying registered source for preset processing",
        payload={"registered_preset_recipe": {
            "asset": {"filename": "sample.avi"}, "preset": {"name": "Survey preset"},
        }},
    )
    postgres_repo.create_job(PipelineStage.SEGMENT, project_id=project_id, summary="Export samples")

    response = client.get("/v2/dashboard/activities?sort=summary&direction=asc", headers=headers)
    assert response.status_code == 200, response.text
    assert [item["summary"] for item in response.json()["items"]] == [
        "Apply Survey preset", "Export samples",
    ]
    detail = client.get(f"/v2/dashboard/jobs/{job['id']}", headers=headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["job"]["summary"] == "Apply Survey preset"


def test_dashboard_activity_sort_is_global_and_cursor_is_bound_to_order(postgres_repo):
    project = postgres_repo.create_project(f"dashboard-sort-{uuid4()}")
    project_id = str(project["id"])
    other = postgres_repo.create_project(f"dashboard-sort-other-{uuid4()}")
    headers = _authorization(postgres_repo, project_id)
    client = _client(postgres_repo)
    job_ids = []
    for summary in ("Charlie", "Alpha", "Bravo"):
        job_ids.append(str(postgres_repo.create_job(
            PipelineStage.SEGMENT, project_id=project_id, summary=summary,
        )["id"]))
    postgres_repo.create_job(
        PipelineStage.SEGMENT, project_id=str(other["id"]), summary="Aardvark",
    )

    first = client.get(
        "/v2/dashboard/activities?sort=summary&direction=asc&limit=2",
        headers=headers,
    )
    assert first.status_code == 200, first.text
    assert [row["summary"] for row in first.json()["items"]] == ["Alpha", "Bravo"]
    cursor = first.json()["next_cursor"]
    second = client.get(
        "/v2/dashboard/activities",
        headers=headers,
        params={"sort": "summary", "direction": "asc", "limit": 2, "cursor": cursor},
    )
    assert [row["summary"] for row in second.json()["items"]] == ["Charlie"]
    mismatch = client.get(
        "/v2/dashboard/activities",
        headers=headers,
        params={"sort": "status", "direction": "asc", "cursor": cursor},
    )
    assert mismatch.status_code == 422

    # Equal primary values page by the UUID tie-breaker without duplicates,
    # and the project predicate is applied before either ordering or limiting.
    tied_first = client.get(
        "/v2/dashboard/activities",
        headers=headers,
        params={"sort": "status", "direction": "asc", "limit": 2},
    ).json()
    tied_second = client.get(
        "/v2/dashboard/activities",
        headers=headers,
        params={
            "sort": "status", "direction": "asc", "limit": 2,
            "cursor": tied_first["next_cursor"],
        },
    ).json()
    assert {row["id"] for row in [*tied_first["items"], *tied_second["items"]]} == set(job_ids)


def test_dashboard_activity_progress_sort_pages_known_then_unknown(postgres_repo):
    project = postgres_repo.create_project(f"dashboard-activity-progress-{uuid4()}")
    project_id = str(project["id"])
    headers = _authorization(postgres_repo, project_id)
    client = _client(postgres_repo)
    jobs = {
        name: postgres_repo.create_job(PipelineStage.SEGMENT, project_id=project_id, summary=name)
        for name in ("five", "half", "complete", "unknown", "stale-attempt")
    }
    progress = {
        "five": {"total": 20, "completed": 1, "total_known": True, "attempt_count": 0},
        "half": {"total": 20, "completed": 10, "total_known": True, "attempt_count": 0},
        "complete": {"total": 20, "completed": 99, "total_known": True, "attempt_count": 0},
        # No total must remain unknown rather than being placed with 0% work.
        "unknown": {"completed": 0, "attempt_count": 0},
        # This is durable progress from an earlier attempt and normalize_job()
        # intentionally hides it from the current job's percentage.
        "stale-attempt": {"total": 20, "completed": 19, "total_known": True, "attempt_count": 0},
    }
    with postgres_repo.connect() as connection:
        for name, job in jobs.items():
            connection.execute(
                f"""UPDATE {postgres_repo.schema}.processing_jobs
                SET progress=%s::jsonb, attempt_count=%s, status='working', updated_at=NOW()
                WHERE id=%s""",
                (json.dumps(progress[name]), 1 if name == "stale-attempt" else 0, job["id"]),
            )
        connection.commit()

    first = client.get(
        "/v2/dashboard/activities",
        headers=headers,
        params={"sort": "progress", "direction": "asc", "limit": 2},
    )
    assert first.status_code == 200, first.text
    assert [row["summary"] for row in first.json()["items"]] == ["five", "half"]
    assert [row["progress"]["percent"] for row in first.json()["items"]] == [5.0, 50.0]

    second = client.get(
        "/v2/dashboard/activities",
        headers=headers,
        params={"sort": "progress", "direction": "asc", "limit": 2,
                "cursor": first.json()["next_cursor"]},
    )
    assert second.json()["items"][0]["summary"] == "complete"
    assert second.json()["items"][1]["progress"]["percent"] is None
    third = client.get(
        "/v2/dashboard/activities",
        headers=headers,
        params={"sort": "progress", "direction": "asc", "limit": 2,
                "cursor": second.json()["next_cursor"]},
    )
    assert {row["summary"] for row in [*second.json()["items"][1:], *third.json()["items"]]} == {
        "unknown", "stale-attempt"
    }
    assert third.json()["items"][0]["progress"]["percent"] is None
    unknown_rows = [*second.json()["items"][1:], *third.json()["items"]]
    assert next(row for row in unknown_rows if row["summary"] == "stale-attempt")["progress"]["percent"] is None

    descending = client.get(
        "/v2/dashboard/activities",
        headers=headers,
        params={"sort": "progress", "direction": "desc", "limit": 5},
    )
    assert [row["summary"] for row in descending.json()["items"][:3]] == ["complete", "half", "five"]
    assert {row["summary"] for row in descending.json()["items"][3:]} == {"unknown", "stale-attempt"}


def test_dashboard_activity_progress_sort_treats_waiting_counters_as_unknown(postgres_repo):
    project = postgres_repo.create_project(f"dashboard-activity-waiting-{uuid4()}")
    project_id = str(project["id"])
    headers = _authorization(postgres_repo, project_id)
    client = _client(postgres_repo)
    active = postgres_repo.create_job(PipelineStage.SEGMENT, project_id=project_id, summary="active")
    queued = postgres_repo.create_job(PipelineStage.SEGMENT, project_id=project_id, summary="queued")
    oracle_wait = postgres_repo.create_job(PipelineStage.SEGMENT, project_id=project_id, summary="oracle")
    with postgres_repo.connect() as connection:
        for job, status, reason in (
            (active, "working", None),
            (queued, "queued", None),
            (oracle_wait, "working", "dependency_wait:oracle_builder"),
        ):
            connection.execute(
                f"""UPDATE {postgres_repo.schema}.processing_jobs
                SET progress=%s::jsonb, status=%s, control_reason=%s, updated_at=NOW()
                WHERE id=%s""",
                (json.dumps({"total": 10, "completed": 5, "total_known": True, "attempt_count": 0}),
                 status, reason, job["id"]),
            )
        connection.commit()
    response = client.get(
        "/v2/dashboard/activities",
        headers=headers,
        params={"sort": "progress", "direction": "asc", "limit": 3},
    )
    assert response.status_code == 200, response.text
    assert response.json()["items"][0]["summary"] == "active"
    assert {row["summary"] for row in response.json()["items"][1:]} == {"queued", "oracle"}


def test_dashboard_activity_progress_cursor_rejects_non_finite_value(postgres_repo):
    project = postgres_repo.create_project(f"dashboard-activity-cursor-{uuid4()}")
    headers = _authorization(postgres_repo, project["id"])
    client = _client(postgres_repo)
    cursor = _encode_cursor("activities", {
        "sort": "progress", "direction": "asc", "value": "NaN",
        "value_is_null": False, "id": str(uuid4()),
    })
    response = client.get(
        "/v2/dashboard/activities",
        headers=headers,
        params={"sort": "progress", "direction": "asc", "cursor": cursor},
    )
    assert response.status_code == 422


def test_dashboard_progress_sort_precedes_limit_and_cursor_binds_sort(postgres_repo):
    project = postgres_repo.create_project(f"dashboard-progress-sort-{uuid4()}")
    project_id = str(project["id"])
    other = postgres_repo.create_project(f"dashboard-progress-sort-other-{uuid4()}")
    headers = _authorization(postgres_repo, project_id)
    client = _client(postgres_repo)
    _asset(postgres_repo, project_id, collection="larger", filename="charlie.avi")
    _asset(postgres_repo, project_id, collection="larger", filename="alpha.avi")
    _asset(postgres_repo, project_id, collection="single", filename="bravo.avi")
    _asset(postgres_repo, str(other["id"]), collection="larger", filename="zulu.avi")

    assets = client.get(
        "/v2/dashboard/progress",
        headers=headers,
        params={"group_by": "asset", "sort": "name", "direction": "desc", "limit": 2},
    )
    assert assets.status_code == 200, assets.text
    assert [row["filename"] for row in assets.json()["items"]] == ["charlie.avi", "bravo.avi"]
    cursor = assets.json()["next_cursor"]
    next_assets = client.get(
        "/v2/dashboard/progress",
        headers=headers,
        params={"group_by": "asset", "sort": "name", "direction": "desc", "limit": 2, "cursor": cursor},
    )
    assert [row["filename"] for row in next_assets.json()["items"]] == ["alpha.avi"]
    assert client.get(
        "/v2/dashboard/progress",
        headers=headers,
        params={"group_by": "asset", "sort": "name", "direction": "asc", "cursor": cursor},
    ).status_code == 422

    collections = client.get(
        "/v2/dashboard/progress",
        headers=headers,
        params={"group_by": "collection", "sort": "count", "direction": "desc", "limit": 1},
    )
    assert collections.status_code == 200, collections.text
    assert collections.json()["items"][0]["collection"] == "larger"
    next_collections = client.get(
        "/v2/dashboard/progress",
        headers=headers,
        params={
            "group_by": "collection", "sort": "count", "direction": "desc", "limit": 1,
            "cursor": collections.json()["next_cursor"],
        },
    )
    assert next_collections.json()["items"][0]["collection"] == "single"



def test_dashboard_bounded_pages_with_large_status_history(postgres_repo):
    """Exercise real PostgreSQL paging with synthetic operational history only."""
    import time

    from Pelagia.services.dashboard import DashboardService

    project = postgres_repo.create_project(f"dashboard-scale-{uuid4()}")
    with postgres_repo.connect() as connection:
        run = connection.execute(
            f"""INSERT INTO {postgres_repo.schema}.runs
            (project_id, run_key, instrument, source_path, source_type)
            VALUES (%s, %s, 'status-fixture', '/synthetic-status-only', 'image') RETURNING id""",
            (project["id"], f"scale-{uuid4()}"),
        ).fetchone()["id"]
        connection.execute(
            f"""INSERT INTO {postgres_repo.schema}.raw_assets
            (project_id, run_id, filename, path, kind, checksum, size_bytes, collections)
            SELECT %s, %s, 'status-' || number || '.png', '/synthetic-status-only/' || number,
                'image'::{postgres_repo.schema}.asset_kind, 'synthetic-status-' || number, 0,
                ARRAY['status-scale']::text[]
            FROM generate_series(1, 5000) AS number""",
            (project["id"], run),
        )
        connection.execute(
            f"""INSERT INTO {postgres_repo.schema}.processing_jobs
            (project_id, run_id, asset_id, stage, status, summary)
            SELECT asset.project_id, asset.run_id, asset.id,
                'segment'::{postgres_repo.schema}.stage_name,
                'succeeded'::{postgres_repo.schema}.job_status, 'Synthetic status history'
            FROM {postgres_repo.schema}.raw_assets asset CROSS JOIN generate_series(1, 5)
            WHERE asset.project_id = %s""",
            (project["id"],),
        )
        connection.commit()
    service = DashboardService(postgres_repo)
    timings = {}
    started = time.perf_counter()
    first = service.activities(project_id=str(project["id"]), limit=50, cursor=None)
    timings["activities_ms"] = round((time.perf_counter() - started) * 1000, 1)
    second = service.activities(project_id=str(project["id"]), limit=50, cursor=first["next_cursor"])
    assert len(first["items"]) == len(second["items"]) == 50
    assert not {row["id"] for row in first["items"]}.intersection(row["id"] for row in second["items"])
    started = time.perf_counter()
    assets = service.progress(project_id=str(project["id"]), group_by="asset", limit=50, cursor=None, search=None)
    timings["assets_ms"] = round((time.perf_counter() - started) * 1000, 1)
    assert len(assets["items"]) == 50 and assets["next_cursor"]
    assert all(stage["progress"]["percent"] is None for asset in assets["items"] for stage in asset["stages"])
    started = time.perf_counter()
    collections = service.progress(project_id=str(project["id"]), group_by="collection", limit=50, cursor=None, search=None)
    timings["collections_ms"] = round((time.perf_counter() - started) * 1000, 1)
    assert collections["items"][0]["asset_count"] == 5000
    assert collections["items"][0]["stages"][0]["coverage"]["recorded_assets"] == 5000
    print(json.dumps({"fixture": "synthetic_status_metadata", "assets": 5000, "jobs": 25000, "single_run_timings": timings}))


def test_cooperative_yields_are_not_reported_as_failure_retries(postgres_repo):
    project = postgres_repo.create_project(f'no-false-retry-{uuid4()}')
    headers = _authorization(postgres_repo, project['id'], role='viewer')
    client = _client(postgres_repo)
    yielded = postgres_repo.create_job(PipelineStage.CLASSIFY, project_id=str(project['id']))
    failed = postgres_repo.create_job(PipelineStage.SEGMENT, project_id=str(project['id']))
    with postgres_repo.connect() as connection:
        connection.execute(f'''UPDATE {postgres_repo.schema}.processing_jobs
            SET attempt_count=3,available_at=NOW()+INTERVAL '1 minute',
                summary='More ML evidence remains queued',error_message=NULL,failure_category=NULL
            WHERE id=%s''', (yielded['id'],))
        connection.execute(f'''UPDATE {postgres_repo.schema}.processing_jobs
            SET attempt_count=1,available_at=NOW()+INTERVAL '1 minute',
                error_message='Transient storage failure',failure_category='retryable_error'
            WHERE id=%s''', (failed['id'],))
        connection.commit()
    overview = client.get('/v2/dashboard/overview', headers=headers).json()
    assert overview['queue']['total']['queued'] == 2
    assert overview['queue']['total']['retrying'] == 1
    assert overview['queue']['total']['retry_backoff'] == 1
    assert [row['id'] for row in overview['queue']['retrying_jobs']] == [str(failed['id'])]


def test_storage_health_redacts_shared_metrics_and_counts_a_shared_endpoint_once(postgres_repo, monkeypatch):
    from io import BytesIO

    from Pelagia.storage.skerrykv import SkerryKVStore

    project = postgres_repo.create_project(f"storage-health-{uuid4()}")
    viewer = _authorization(postgres_repo, project["id"], "viewer")
    admin = postgres_repo.create_user(f"storage-admin-{uuid4()}", password="test-password", is_admin=True)
    session = postgres_repo.create_session(str(admin["id"]), str(project["id"]))
    administrator = {"Authorization": f"Bearer {session['token']}"}
    client = _client(postgres_repo)
    context = client.app.state.context
    context.kvstore = SkerryKVStore("http://shared.example:7788/", token="skerry-secret")
    context.hot_storage = SkerryKVStore("http://shared.example:7788", token="skerry-secret")
    calls = []

    def status(request, timeout):
        calls.append((request.full_url, request.get_header("Authorization"), timeout))
        return BytesIO(json.dumps({
            "health": "running",
            "storage": {"physical_bytes": 2048, "index_bytes": 1024, "payload_bytes": 512, "active_segment": "private-id"},
            "cache": {"hits": 75, "misses": 25, "entries": 9, "evictions": 0, "bytes": 512},
            "listen": "private-address",
            "errors": ["private-error"],
        }).encode())

    monkeypatch.setattr("Pelagia.storage.skerrykv.urlopen", status)
    url = "/v2/dashboard/storage-health"
    assert client.get(url).status_code == 401
    assert not calls
    public = client.get(url, headers=viewer).json()
    assert public == {
        "metrics_visible": False, "total_disk_used_bytes": None,
        "instances": [{"roles": ["cold", "hot"], "status": "available", "stats_stale": False, "disk": None, "cache": None}],
    }
    calls.clear()
    response = client.get(url, headers=administrator)
    assert response.status_code == 200, response.text
    assert calls == [("http://shared.example:7788/v1/status", "Bearer skerry-secret", 2.0)]
    result = response.json()
    assert result["metrics_visible"]
    assert result["total_disk_used_bytes"] == 3072
    [instance] = result["instances"]
    assert instance["disk"] == {"used_bytes": 3072, "segment_bytes": 2048, "index_bytes": 1024, "live_payload_bytes": 512}
    assert instance["cache"]["hits"] == 75
    assert instance["cache"]["evictions"] == 0
    assert instance["cache"]["payload_budget_bytes"] is None
    for private in ("private-id", "private-address", "private-error", "skerry-secret", "shared.example"):
        assert private not in response.text
