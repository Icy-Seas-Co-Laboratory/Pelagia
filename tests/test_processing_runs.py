"""PostgreSQL tests for frozen processing targets and the additive upgrade."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from math import copysign
from threading import Barrier
from uuid import UUID, uuid4

import pytest

from Pelagia.domain import AssetKind, DetectionRecord, PlannedRun, RawAssetManifest, RunManifest
from Pelagia.storage import postgres
from Pelagia.storage.processing_runs import ProcessingRunConflict, ProcessingRunRepository
from test_incremental_processing_submissions import _project_with_frames
from test_postgres import postgres_repo  # noqa: F401 -- shared PostgreSQL fixture


def _register_assets(repository, *, project_id, checksums):
    acquisition_run_id = uuid4()
    assets = [
        RawAssetManifest(
            asset_id=str(uuid4()),
            filename=f"asset-{index}.avi",
            path=f"/fixture/asset-{index}.avi",
            kind=AssetKind.VIDEO,
            checksum=checksum,
            size_bytes=10 * (index + 1),
        )
        for index, checksum in enumerate(checksums)
    ]
    repository.register_planned_run(
        PlannedRun(
            manifest=RunManifest(
                run_id=str(acquisition_run_id),
                run_key=f"frozen-targets-{acquisition_run_id}",
                instrument="pytest",
                source_path="/fixture",
                source_type=AssetKind.VIDEO.value,
                created_at=datetime.now(timezone.utc),
                assets=assets,
            ),
            jobs=[],
        ),
        project_id=str(project_id),
    )
    return acquisition_run_id, {UUID(asset.asset_id): asset for asset in assets}


def test_frozen_intent_preserves_registered_source_metadata_and_target_set(postgres_repo):
    project_id = postgres_repo.create_project("target-provenance")["id"]
    acquisition_run_id, assets = _register_assets(
        postgres_repo, project_id=project_id, checksums=["sha256:" + "a" * 64, "uncomputed:size=20"],
    )
    storage = ProcessingRunRepository(postgres_repo)
    request_id = uuid4()
    ordered_ids = sorted(assets)
    run_id = storage.freeze(
        project_id=project_id,
        request_id=request_id,
        pipeline_version="refinement.v1",
        resolved_config={"method": "identity", "options": {"expand": False}},
        asset_ids=[*reversed(ordered_ids), ordered_ids[0]],
    )
    assert run_id != acquisition_run_id
    assert storage.freeze(
        project_id=project_id,
        request_id=request_id,
        pipeline_version="refinement.v1",
        resolved_config={"options": {"expand": False}, "method": "identity"},
        asset_ids=ordered_ids,
    ) == run_id

    frozen_run = storage.get(run_id, project_id=project_id)
    assert frozen_run["id"] == run_id
    assert frozen_run["resolved_config"] == {"method": "identity", "options": {"expand": False}}

    first_page = storage.list_targets(run_id, project_id=project_id, limit=1)
    remaining = storage.list_targets(run_id, project_id=project_id, after_asset_id=first_page[0]["asset_id"])
    rows = first_page + remaining
    assert [row["asset_id"] for row in rows] == ordered_ids
    for row in rows:
        assert row["acquisition_run_id"] == acquisition_run_id
        asset = assets[row["asset_id"]]
        assert row["source_checksum"] == asset.checksum
        assert row["source_size_bytes"] == asset.size_bytes

    _register_assets(postgres_repo, project_id=project_id, checksums=["uncomputed:size=10"])
    postgres_repo.update_asset_collections(str(ordered_ids[0]), ["moved"], project_id=str(project_id))
    assert storage.list_targets(run_id, project_id=project_id) == rows
    with pytest.raises(ValueError, match="frozen processing run"):
        postgres_repo.delete_asset(str(ordered_ids[0]), project_id=str(project_id))
    assert postgres_repo.get_asset(str(ordered_ids[0]), project_id=str(project_id)) is not None
    with pytest.raises(ProcessingRunConflict):
        storage.freeze(
            project_id=project_id, request_id=request_id, pipeline_version="refinement.v1",
            resolved_config={"method": "identity", "options": {"expand": True}}, asset_ids=ordered_ids,
        )


def test_concurrent_requests_converge_on_one_frozen_intent(postgres_repo):
    project_id = postgres_repo.create_project("concurrent-run-intents")["id"]
    _, assets = _register_assets(postgres_repo, project_id=project_id, checksums=["uncomputed:size=10"])
    request_id = uuid4()
    ready = Barrier(2, timeout=10)
    storage = ProcessingRunRepository(postgres_repo)

    def freeze():
        ready.wait()
        return storage.freeze(
            project_id=project_id, request_id=request_id, pipeline_version="refinement.v1",
            resolved_config={"method": "identity", "offset": -0.0}, asset_ids=list(assets),
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = list(pool.map(lambda _: freeze(), range(2)))

    assert first == second
    assert copysign(1, storage.get(first, project_id=project_id)["resolved_config"]["offset"]) == -1
    assert [row["asset_id"] for row in storage.list_targets(first, project_id=project_id)] == list(assets)


def test_missing_and_cross_project_targets_fail_without_consuming_request_id(postgres_repo):
    project_id = postgres_repo.create_project("run-intent-owner")["id"]
    other_id = postgres_repo.create_project("run-intent-other")["id"]
    _, owned_assets = _register_assets(postgres_repo, project_id=project_id, checksums=["uncomputed:size=10"])
    _, other_assets = _register_assets(postgres_repo, project_id=other_id, checksums=["uncomputed:size=10"])
    request_id = uuid4()
    storage = ProcessingRunRepository(postgres_repo)

    def freeze(asset_ids):
        return storage.freeze(
            project_id=project_id, request_id=request_id, pipeline_version="refinement.v1",
            resolved_config={"method": "identity"}, asset_ids=asset_ids,
        )

    with pytest.raises(ValueError) as unknown:
        freeze([*owned_assets, uuid4()])
    with pytest.raises(ValueError) as forbidden:
        freeze([*owned_assets, *other_assets])
    assert str(forbidden.value) == str(unknown.value)

    run_id = freeze(list(owned_assets))
    assert storage.get(run_id, project_id=other_id) is None
    assert storage.list_targets(run_id, project_id=other_id) == []
    assert len(storage.list_targets(run_id, project_id=project_id)) == 1
    with pytest.raises(ValueError, match="finite"):
        storage.freeze(
            project_id=project_id, request_id=uuid4(), pipeline_version="refinement.v1",
            resolved_config={"invalid_threshold": float("nan")}, asset_ids=list(owned_assets),
        )


def test_run_intent_migration_preserves_legacy_identities_and_annotation(request, monkeypatch):
    migrations = postgres.available_migrations
    with monkeypatch.context() as before_upgrade:
        before_upgrade.setattr(postgres, "available_migrations", lambda: [
            migration for migration in migrations() if migration["migration_id"] < "0042"
        ])
        repository = request.getfixturevalue("postgres_repo")
        project_id, asset_id = _project_with_frames(repository, count=1)
        [frame] = repository.list_frames(asset_id)
        run_id = str(frame["run_id"])
        detection = DetectionRecord(
            run_id=run_id, frame_id=str(frame["id"]), roi_index=0,
            bbox_x=0, bbox_y=0, bbox_w=2, bbox_h=2, area=4.0, perimeter=8.0,
            major_axis_length=2.0, minor_axis_length=2.0, min_gray_value=0, mean_gray_value=1.0,
            roi_payload=b"roi", mask_payload=b"mask",
        )
        [candidate] = repository.replace_detections(run_id, asset_id, [detection])
        [refined] = repository.upsert_refined_detections([(str(candidate["id"]), detection)])
        label = repository.create_curation_label(project_id=project_id, name="sample")
        [annotation] = repository.assign_curation_labels(
            project_id=project_id, roi_ids=[str(refined["id"])], label_id=str(label["id"]),
            actor_user_id=None, actor_username="reviewer",
        )

    legacy_assets = repository.list_assets(run_id, project_id=project_id)
    legacy_roi = repository.get_curation_roi(str(refined["id"]), project_id=project_id)
    assert legacy_roi is not None

    # Re-running the normal installer is a no-op for an already-applied migration.
    repository.initialize_schema()
    repository.initialize_schema()

    assert repository.migration_status()["ready"] is True
    assert repository.list_assets(run_id, project_id=project_id) == legacy_assets
    assert repository.list_frames(asset_id) == [frame]
    assert repository.get_detection(str(candidate["id"]), project_id=project_id)["mask_payload"] == b"mask"
    upgraded_roi = repository.get_curation_roi(str(refined["id"]), project_id=project_id)
    # The additive history field must remain unknown for pre-snapshot assertions.
    expected_roi = {**legacy_roi, "annotations": [
        {**item, "label_snapshot": None} for item in legacy_roi["annotations"]
    ]}
    assert upgraded_roi == expected_roi
    with repository.connect() as connection:
        persisted_annotation = connection.execute(
            f"SELECT * FROM {repository.schema}.roi_label_annotations WHERE id = %s", (annotation["id"],),
        ).fetchone()
        assert persisted_annotation.pop("versioned_observation_id") is None
        assert persisted_annotation.pop("label_snapshot") is None
        assert persisted_annotation == annotation
        assert connection.execute(f"SELECT COUNT(*) AS count FROM {repository.schema}.processing_runs").fetchone()["count"] == 0
