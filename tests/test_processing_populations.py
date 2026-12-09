from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes.v2 import router
from Pelagia.config import CoreConfig
from Pelagia.domain import AssetKind, PlannedRun, RawAssetManifest, RunManifest
from Pelagia.services.asset_preparation import AssetPreparationService
from Pelagia.services.context import AppContext
from Pelagia.services.processing_populations import ProcessingPopulationService
from Pelagia.services.processing_queue import ProcessingSubmissionService
from test_incremental_processing_submissions import _project_with_frames
from test_api_v2 import _authorization
from test_postgres import postgres_repo
import pytest


def test_matching_population_is_frozen_before_bounded_planning(postgres_repo):
    project_id, asset_id = _project_with_frames(postgres_repo, count=1)
    population = ProcessingPopulationService(postgres_repo)
    submitted = population.submit(
        project_id=project_id, request_id=str(uuid.uuid4()),
        request={
            "operation": "refine",
            "selection": {
                "mode": "matching",
                "query": {"search": "incremental.avi", "preferred_only": False},
                "include_ids": [], "exclude_ids": [],
            },
            "policy": "complete",
        },
    )
    director = ProcessingSubmissionService(AppContext(config=CoreConfig(), repository=postgres_repo))

    assert director.dispatch(limit=1) == 1
    frozen = population.status(project_id=project_id, submission_id=str(submitted["id"]))
    assert frozen is not None
    assert frozen["status"] == "planning"
    assert frozen["member_count"] == 1

    # A later archive cannot remove a frozen member. It becomes a recorded
    # blocker instead of silently changing the scientific population.
    with postgres_repo.connect() as connection:
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.raw_assets
            SET metadata = COALESCE(metadata, '{{}}'::jsonb) ||
                '{{"asset_archive":{{"reason":"test"}}}}'::jsonb
            WHERE project_id = %s AND id = %s""",
            (project_id, asset_id),
        )
        connection.commit()
    assert director.dispatch(limit=1) == 1
    completed = population.status(project_id=project_id, submission_id=str(submitted["id"]))
    assert completed is not None
    assert completed["status"] == "failed"
    assert completed["member_count"] == 1
    assert completed["planned_count"] == 0
    assert completed["blocked_count"] == 1


def test_matching_preview_unions_sticky_includes_and_applies_excludes(postgres_repo):
    project_id, asset_id = _project_with_frames(postgres_repo, count=1)
    service = ProcessingPopulationService(postgres_repo)
    base = {"operation": "refine", "policy": "complete"}

    included = service.preview(project_id=project_id, request={
        **base,
        "selection": {
            "mode": "matching",
            "query": {"search": "does-not-match", "preferred_only": False},
            "include_ids": [asset_id], "exclude_ids": [],
        },
    })
    assert included["matching_count"] == 1
    assert str(included["sample"][0]["asset_id"]) == asset_id

    excluded = service.preview(project_id=project_id, request={
        **base,
        "selection": {
            "mode": "matching",
            "query": {"search": "incremental.avi", "preferred_only": False},
            "include_ids": [], "exclude_ids": [asset_id],
        },
    })
    assert excluded["matching_count"] == 0


def test_population_preview_pages_members_and_reports_unavailable_requested_ids(postgres_repo):
    project_id, asset_ids = _project_with_asset_rows(postgres_repo, 3)
    unavailable = str(uuid.uuid4())
    service = ProcessingPopulationService(postgres_repo)
    request = {
        "operation": "refine", "policy": "complete",
        "selection": {"mode": "explicit", "asset_ids": [asset_ids[2], unavailable, asset_ids[0], asset_ids[1]]},
    }
    first = service.preview(project_id=project_id, request=request, sample_limit=2)
    assert first["matching_count"] == 3
    assert first["unavailable_asset_ids"] == [unavailable]
    assert len(first["sample"]) == 2
    assert first["next_after_id"] is not None
    second = service.preview(project_id=project_id, request=request, sample_limit=2, after_id=first["next_after_id"])
    assert [str(row["asset_id"]) for row in first["sample"] + second["sample"]] == sorted(asset_ids)
    assert second["next_after_id"] is None

    matching = service.preview(project_id=project_id, request={
        "operation": "refine", "policy": "complete",
        "selection": {
            "mode": "matching", "query": {"search": "does-not-match", "preferred_only": False},
            "include_ids": [asset_ids[0], unavailable], "exclude_ids": [],
        },
    })
    assert matching["matching_count"] == 1
    assert matching["unavailable_asset_ids"] == [unavailable]


def test_large_explicit_population_has_no_small_prototype_cap():
    asset_ids = [uuid.uuid4() for _ in range(1_001)]
    normalized = ProcessingPopulationService.normalize_request({
        "operation": "refine",
        "selection": {"mode": "explicit", "asset_ids": asset_ids},
        "policy": "complete",
    })
    assert len(normalized["selection"]["asset_ids"]) == 1_001


def _project_with_asset_rows(
    repository, count: int, *, preparation_ready: bool = False,
) -> tuple[str, list[str]]:
    project = repository.create_project(f"population-scale-{uuid.uuid4().hex}")
    run_id = str(uuid.uuid4())
    asset_ids = [str(uuid.uuid4()) for _ in range(count)]
    repository.register_planned_run(PlannedRun(manifest=RunManifest(
        run_id=run_id, run_key=f"population-scale-{uuid.uuid4().hex}",
        instrument="synthetic-db-rows", source_path="/synthetic/population",
        source_type="image", created_at=datetime.now(timezone.utc),
        assets=[RawAssetManifest(
            asset_id=asset_id, filename=f"bulk-{index:05d}.jpg",
            path=f"/synthetic/population/bulk-{index:05d}.jpg",
            kind=AssetKind.IMAGE, size_bytes=1,
            checksum=f"sha256:{index:064x}",
            metadata={
                "source_scan_mode": "area_scan",
                "source_foreground_polarity": "bright",
            } if preparation_ready else {},
        ) for index, asset_id in enumerate(asset_ids)],
    )), project_id=str(project["id"]))
    return str(project["id"]), asset_ids


def test_explicit_population_freezes_more_than_sixteen_assets(postgres_repo):
    project_id, asset_ids = _project_with_asset_rows(postgres_repo, 33)
    population = ProcessingPopulationService(postgres_repo)
    submitted = population.submit(
        project_id=project_id, request_id=str(uuid.uuid4()),
        request={
            "operation": "refine",
            "selection": {"mode": "explicit", "asset_ids": asset_ids},
            "policy": "complete",
        },
    )
    director = ProcessingSubmissionService(AppContext(config=CoreConfig(), repository=postgres_repo))
    assert director.dispatch(limit=1) == 1
    frozen = population.status(project_id=project_id, submission_id=str(submitted["id"]))
    assert frozen is not None
    assert frozen["member_count"] == 33
    assert frozen["planned_count"] == 0
    assert frozen["status"] == "planning"


def test_matching_population_freezes_large_db_population_before_bounded_page(postgres_repo):
    project_id, _asset_ids = _project_with_asset_rows(postgres_repo, 1_000)
    population = ProcessingPopulationService(postgres_repo)
    submitted = population.submit(
        project_id=project_id, request_id=str(uuid.uuid4()),
        request={
            "operation": "refine",
            "selection": {
                "mode": "matching", "query": {"search": "bulk-"},
                "include_ids": [], "exclude_ids": [],
            },
            "policy": "complete",
        },
    )
    director = ProcessingSubmissionService(AppContext(config=CoreConfig(), repository=postgres_repo))
    assert director.dispatch(limit=1) == 1
    frozen = population.status(project_id=project_id, submission_id=str(submitted["id"]))
    assert frozen is not None
    assert frozen["member_count"] == 1_000
    assert frozen["planned_count"] == 0

    # The next director pass processes only one bounded page, not the full
    # frozen population. These source-only fixtures are expected to block.
    assert director.dispatch(limit=1) == 1
    planned = population.status(project_id=project_id, submission_id=str(submitted["id"]))
    assert planned is not None
    assert planned["blocked_count"] == 16
    assert planned["status"] == "planning"


def test_population_cancel_endpoint_does_not_mutate_legacy_submission(postgres_repo):
    project = postgres_repo.create_project(f"population-cancel-scope-{uuid.uuid4().hex}")
    project_id = str(project["id"])
    legacy, _created = postgres_repo.create_processing_submission(
        project_id=project_id, request_id=str(uuid.uuid4()), kind="queue",
        request={"stage": "segment", "filters": {}, "options": {}},
    )
    app = FastAPI()
    app.include_router(router)
    app.state.context = AppContext(config=postgres_repo.config, repository=postgres_repo)
    response = TestClient(app).post(
        f"/v2/processing-populations/{legacy['id']}/cancel",
        headers=_authorization(postgres_repo, project["id"], "manager"),
    )
    assert response.status_code == 404
    unchanged = postgres_repo.get_processing_submission(str(legacy["id"]), project_id=project_id)
    assert unchanged is not None and unchanged["status"] == "accepted"


@pytest.mark.parametrize(
    ("child_status", "expected_status"),
    [("succeeded", "succeeded"), ("failed", "failed")],
)
def test_preparation_population_waits_for_successor_batches(
    postgres_repo, child_status, expected_status,
):
    project_id, [asset_id] = _project_with_asset_rows(postgres_repo, 1)
    population = ProcessingPopulationService(postgres_repo)
    submitted = population.submit(
        project_id=project_id, request_id=str(uuid.uuid4()),
        request={"operation": "prepare", "selection": {"mode": "explicit", "asset_ids": [asset_id]}},
    )
    root = postgres_repo.create_job(
        "extract_frames", project_id=project_id, asset_id=asset_id,
        payload={}, idempotency_key=f"test-preparation-root:{submitted['id']}",
    )
    with postgres_repo.connect() as connection:
        asset = connection.execute(
            f"SELECT * FROM {postgres_repo.schema}.raw_assets WHERE id = %s", (asset_id,),
        ).fetchone()
        connection.execute(
            f"""INSERT INTO {postgres_repo.schema}.processing_population_assets
            (submission_id, project_id, position, asset_id, acquisition_run_id,
             source_checksum, source_size_bytes, filename, asset_kind,
             state, child_job_id, planned_at)
            VALUES (%s, %s, 1, %s, %s, %s, %s, %s, %s, 'planned', %s, NOW())""",
            (submitted["id"], project_id, asset_id, asset["run_id"], asset["checksum"],
             asset["size_bytes"], asset["filename"], str(asset["kind"]), root["id"]),
        )
        connection.execute(
            f"""INSERT INTO {postgres_repo.schema}.processing_submission_jobs (submission_id, job_id)
            VALUES (%s, %s)""", (submitted["id"], root["id"]),
        )
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.processing_jobs
            SET status = 'succeeded', finished_at = NOW() WHERE id = %s""", (root["id"],),
        )
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.processing_submissions
            SET status = 'processing', planning_finished_at = NOW(),
                selection_boundary = '{{"membership_frozen":true,"member_count":1}}'::jsonb
            WHERE id = %s""", (submitted["id"],),
        )
        connection.execute(
            f"""INSERT INTO {postgres_repo.schema}.processing_job_dispatches
            (project_id, parent_job_id, idempotency_key, job_spec, status)
            VALUES (%s, %s, %s, '{{}}'::jsonb, 'pending')""",
            (project_id, root["id"], f"test-successor:{submitted['id']}"),
        )
        connection.commit()

    # A succeeded extraction is not completion while its durable segmentation
    # successor is still pending materialization.
    assert postgres_repo.reconcile_processing_submissions() == 0
    waiting = postgres_repo.get_processing_submission(str(submitted["id"]), project_id=project_id)
    assert waiting is not None and waiting["status"] == "processing"
    waiting_view = population.status(project_id=project_id, submission_id=str(submitted["id"]))
    assert waiting_view is not None
    assert waiting_view["child_runs"][0]["status"] == "in_progress"

    child = postgres_repo.create_job(
        "segment", project_id=project_id, asset_id=asset_id,
        payload={}, idempotency_key=f"test-preparation-child:{submitted['id']}",
    )
    with postgres_repo.connect() as connection:
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.processing_job_dispatches
            SET status = 'materialized', child_job_id = %s, materialized_at = NOW()
            WHERE parent_job_id = %s""", (child["id"], root["id"]),
        )
        connection.commit()
    assert postgres_repo.reconcile_processing_submissions() == 0

    with postgres_repo.connect() as connection:
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.processing_jobs
            SET status = %s::{postgres_repo.schema}.job_status, finished_at = NOW()
            WHERE id = %s""", (child_status, child["id"]),
        )
        connection.commit()
    assert postgres_repo.reconcile_processing_submissions() == 1
    completed = postgres_repo.get_processing_submission(str(submitted["id"]), project_id=project_id)
    assert completed is not None and completed["status"] == expected_status
    completed_view = population.status(project_id=project_id, submission_id=str(submitted["id"]))
    assert completed_view is not None
    assert completed_view["child_runs"][0]["status"] == child_status


def test_preparation_population_recovers_its_job_after_precheckpoint_crash(postgres_repo):
    project_id, [asset_id] = _project_with_asset_rows(postgres_repo, 1)
    with postgres_repo.connect() as connection:
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.raw_assets
            SET metadata = '{{"source_scan_mode":"area_scan",'
                           '"source_foreground_polarity":"bright"}}'::jsonb
            WHERE id = %s""", (asset_id,),
        )
        connection.commit()
    population = ProcessingPopulationService(postgres_repo)
    submitted = population.submit(
        project_id=project_id, request_id=str(uuid.uuid4()),
        request={"operation": "prepare", "selection": {"mode": "explicit", "asset_ids": [asset_id]}},
    )
    director = ProcessingSubmissionService(AppContext(config=CoreConfig(), repository=postgres_repo))
    assert director.dispatch(limit=1) == 1  # freeze membership

    deterministic_request = uuid.uuid5(
        uuid.UUID(str(submitted["id"])), f"prepare:{asset_id}",
    )
    queued = AssetPreparationService(postgres_repo).submit(
        project_id=project_id, request_id=deterministic_request, asset_ids=[asset_id],
    )
    assert queued["assets"][0]["decision"] == "queue"

    # This is the recovery pass after a hypothetical crash between the child
    # commit above and the population checkpoint. It must adopt its own
    # deterministic job, not mark it as foreign/blocked or create a duplicate.
    assert director.dispatch(limit=1) == 1
    recovered = population.status(project_id=project_id, submission_id=str(submitted["id"]))
    assert recovered is not None
    assert recovered["blocked_count"] == 0
    assert recovered["planned_count"] == 1, recovered["error"]
    jobs = postgres_repo.list_jobs(project_id=project_id, asset_id=asset_id)
    assert len([job for job in jobs if job["stage"] == "extract_frames"]) == 1


def test_population_planning_applies_inflight_backpressure_and_resumes(postgres_repo):
    project_id, asset_ids = _project_with_asset_rows(
        postgres_repo, 80, preparation_ready=True,
    )
    population = ProcessingPopulationService(postgres_repo)
    submitted = population.submit(
        project_id=project_id, request_id=str(uuid.uuid4()),
        request={
            "operation": "prepare",
            "selection": {"mode": "explicit", "asset_ids": asset_ids},
        },
    )
    director = ProcessingSubmissionService(AppContext(config=CoreConfig(), repository=postgres_repo))
    assert director.dispatch(limit=1) == 1  # freeze all 80 memberships
    assert director.dispatch(limit=1) == 1  # first 16 active roots
    assert director.dispatch(limit=1) == 1  # second 16 active roots
    assert len(postgres_repo.list_jobs(project_id=project_id, limit=250)) == 32

    # Repeated eligible director passes cannot expand the remaining frozen
    # membership while the active-member window is full.
    for _ in range(4):
        with postgres_repo.connect() as connection:
            connection.execute(
                f"""UPDATE {postgres_repo.schema}.processing_submissions
                SET next_plan_at = NOW() - INTERVAL '1 second'
                WHERE id = %s""", (submitted["id"],),
            )
            connection.commit()
        assert director.dispatch(limit=1) == 1
        assert len(postgres_repo.list_jobs(project_id=project_id, limit=250)) == 32

    waiting = population.status(project_id=project_id, submission_id=str(submitted["id"]))
    assert waiting is not None
    assert waiting["planned_count"] == 32
    assert waiting["progress"]["capacity_limited"] is True
    assert waiting["progress"]["active_member_count"] == 32

    # Terminal work releases capacity; the next pass plans only the next page,
    # rather than eagerly expanding every remaining member.
    with postgres_repo.connect() as connection:
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.processing_jobs
            SET status = 'succeeded', finished_at = NOW()
            WHERE project_id = %s AND stage = 'extract_frames'""", (project_id,),
        )
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.processing_submissions
            SET next_plan_at = NOW() - INTERVAL '1 second'
            WHERE id = %s""", (submitted["id"],),
        )
        connection.commit()
    assert director.dispatch(limit=1) == 1
    resumed_jobs = postgres_repo.list_jobs(project_id=project_id, limit=250)
    assert len(resumed_jobs) == 48
    resumed = population.status(project_id=project_id, submission_id=str(submitted["id"]))
    assert resumed is not None
    assert resumed["planned_count"] == 48
