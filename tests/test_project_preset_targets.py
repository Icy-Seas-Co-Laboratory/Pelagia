"""Project Production preset targets are pinned, scoped, and CAS protected."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes.v2_project_preset_targets import router
from Pelagia.services.context import AppContext
from Pelagia.services.processing_readiness import ProcessingReadinessService
from Pelagia.services.processing_presets import PRESET_PIPELINE_VERSION, ProcessingPresetService
from Pelagia.storage.project_preset_targets import (
    ProjectPresetTargetConflict,
    ProjectPresetTargetRepository,
)
from Pelagia.storage import postgres
from test_api_v2 import _authorization
from test_postgres import postgres_repo  # noqa: F401 -- shared PostgreSQL fixture
from test_v2_dashboard import _asset, _client


def _context(repository) -> AppContext:
    return AppContext(config=repository.config, repository=repository)


def _preset(
    repository, project_id, *, name: str = "Production recipe", compatibility=None,
):
    return ProcessingPresetService(_context(repository)).create(
        project_id=str(project_id),
        name=name,
        description=None,
        pipeline_version=PRESET_PIPELINE_VERSION,
        settings={
            "preprocessing": {
                "correction_mode": "none",
                "crop_enabled": False,
                "apply_mask": False,
            },
            "segmentation": {
                "threshold_method": "manual",
                "manual_threshold": 100,
                "roi_assembly_method": "connected_components",
                "roi_assembly_connectivity": 8,
                "padding": 20,
            },
        },
        compatibility=compatibility or {},
        actor_user_id=None,
        actor_username="scientist",
    )


def test_project_target_migration_upgrades_previous_schema_idempotently(postgres_repo):
    migration = next(
        item
        for item in postgres.available_migrations()
        if item["migration_id"] == "0071_project_preset_targets"
    )
    rendered = postgres.render_migration(migration, postgres_repo.schema)
    with postgres_repo.connect() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                f"DROP TABLE {postgres_repo.schema}.project_preset_target_history"
            )
            cursor.execute(f"DROP TABLE {postgres_repo.schema}.project_preset_targets")
            cursor.execute(
                f"DROP FUNCTION IF EXISTS {postgres_repo.schema}.reject_project_preset_target_history_mutation()"
            )
            cursor.execute(rendered)
            cursor.execute(rendered)
            cursor.execute(
                """SELECT table_name FROM information_schema.tables
                WHERE table_schema=%s AND table_name=ANY(%s::text[])""",
                (
                    postgres_repo.schema,
                    ["project_preset_targets", "project_preset_target_history"],
                ),
            )
            assert {row["table_name"] for row in cursor.fetchall()} == {
                "project_preset_targets",
                "project_preset_target_history",
            }
        connection.commit()


def test_project_target_pins_revision_and_reports_available_update(postgres_repo):
    project = postgres_repo.create_project(f"target-{uuid4()}")["id"]
    other = postgres_repo.create_project(f"target-other-{uuid4()}")["id"]
    preset = _preset(postgres_repo, project)
    repository = ProjectPresetTargetRepository(postgres_repo)

    assert repository.get(project_id=project)["revision"] == 0
    target = repository.set(
        project_id=project,
        preset_revision_id=preset["current_revision_id"],
        expected_revision=0,
        actor_user_id="manager-id",
        actor_username="manager",
    )
    assert target["preset_id"] == preset["id"]
    assert target["preset_revision_id"] == preset["current_revision_id"]
    assert target["preset_revision_number"] == 1
    assert target["update_available"] is False
    assert repository.get(project_id=other)["preset_revision_id"] is None
    with pytest.raises(KeyError, match="not found in this project"):
        repository.set(
            project_id=other,
            preset_revision_id=preset["current_revision_id"],
            expected_revision=0,
            actor_user_id=None,
            actor_username="other-manager",
        )

    next_revision = ProcessingPresetService(_context(postgres_repo)).add_revision(
        project_id=str(project),
        preset_id=str(preset["id"]),
        expected_current_revision_id=str(preset["current_revision_id"]),
        pipeline_version=PRESET_PIPELINE_VERSION,
        settings={
            **preset["current_revision"]["settings"],
            "segmentation": {
                **preset["current_revision"]["settings"]["segmentation"],
                "manual_threshold": 120,
            },
        },
        compatibility={},
        actor_user_id=None,
        actor_username="scientist",
    )
    stale = repository.get(project_id=project)
    assert stale["preset_revision_id"] == preset["current_revision_id"]
    assert stale["preset_current_revision_id"] == next_revision["id"]
    assert stale["update_available"] is True

    updated = repository.set(
        project_id=project,
        preset_revision_id=next_revision["id"],
        expected_revision=target["revision"],
        actor_user_id="manager-id",
        actor_username="manager",
    )
    assert updated["revision"] == 2
    assert updated["preset_revision_number"] == 2
    assert updated["update_available"] is False

    cleared = repository.set(
        project_id=project,
        preset_revision_id=None,
        expected_revision=updated["revision"],
        actor_user_id="manager-id",
        actor_username="manager",
    )
    assert cleared["revision"] == 3
    assert cleared["preset_revision_id"] is None
    with postgres_repo.connect() as connection:
        history = connection.execute(
            f"""SELECT revision, preset_revision_id
            FROM {postgres_repo.schema}.project_preset_target_history
            WHERE project_id=%s ORDER BY revision""",
            (project,),
        ).fetchall()
        assert [row["revision"] for row in history] == [1, 2, 3]
        assert history[-1]["preset_revision_id"] is None
        with pytest.raises(Exception, match="immutable"):
            connection.execute(
                f"""DELETE FROM {postgres_repo.schema}.project_preset_target_history
                WHERE project_id=%s AND revision=1""",
                (project,),
            )
        connection.rollback()


def test_concurrent_target_writers_do_not_both_advance(postgres_repo):
    project = postgres_repo.create_project(f"target-cas-{uuid4()}")["id"]
    first = _preset(postgres_repo, project, name="First")
    second = _preset(postgres_repo, project, name="Second")
    repository = ProjectPresetTargetRepository(postgres_repo)
    initial = repository.set(
        project_id=project,
        preset_revision_id=first["current_revision_id"],
        expected_revision=0,
        actor_user_id=None,
        actor_username="manager",
    )
    barrier = Barrier(2, timeout=10)

    def change(revision_id):
        barrier.wait()
        try:
            return ProjectPresetTargetRepository(postgres_repo).set(
                project_id=project,
                preset_revision_id=revision_id,
                expected_revision=initial["revision"],
                actor_user_id=None,
                actor_username="manager",
            )
        except ProjectPresetTargetConflict as exc:
            return exc

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                change,
                (first["current_revision_id"], second["current_revision_id"]),
            )
        )
    assert sum(isinstance(result, ProjectPresetTargetConflict) for result in results) == 1
    assert repository.get(project_id=project)["revision"] == 2


def test_project_target_api_is_readable_but_manager_mutable(postgres_repo):
    project = postgres_repo.create_project(f"target-api-{uuid4()}")["id"]
    other = postgres_repo.create_project(f"target-api-other-{uuid4()}")["id"]
    preset = _preset(postgres_repo, project)
    app = FastAPI()
    app.include_router(router, prefix="/v2")
    app.state.context = _context(postgres_repo)
    client = TestClient(app)
    viewer = _authorization(postgres_repo, project, "viewer")
    editor = _authorization(postgres_repo, project, "editor")
    manager = _authorization(postgres_repo, project, "manager")
    other_manager = _authorization(postgres_repo, other, "manager")
    url = "/v2/project-preset-targets/production"

    assert client.get(url, headers=viewer).json()["revision"] == 0
    body = {"preset_revision_id": str(preset["current_revision_id"]), "expected_revision": 0}
    assert client.patch(url, headers=viewer, json=body).status_code == 403
    assert client.patch(url, headers=editor, json=body).status_code == 403
    assert client.patch(url, headers=other_manager, json=body).status_code == 404
    saved = client.patch(url, headers=manager, json=body)
    assert saved.status_code == 200, saved.text
    assert saved.json()["preset_revision_id"] == str(preset["current_revision_id"])
    assert client.patch(url, headers=manager, json=body).status_code == 409
    assert client.get(url, headers=viewer).json()["updated_by_username"]


def test_readiness_defaults_to_target_but_preserves_explicit_revision(postgres_repo):
    project = postgres_repo.create_project(f"target-readiness-{uuid4()}")["id"]
    _, asset_id, _ = _asset(postgres_repo, str(project))
    target_preset = _preset(postgres_repo, project, name="Target")
    alternate = _preset(postgres_repo, project, name="Alternate")
    ProjectPresetTargetRepository(postgres_repo).set(
        project_id=project,
        preset_revision_id=target_preset["current_revision_id"],
        expected_revision=0,
        actor_user_id=None,
        actor_username="manager",
    )
    service = ProcessingReadinessService(postgres_repo)

    selected = service.assess(project_id=str(project), asset_ids=[asset_id])
    assert selected["preset_revision_id"] == str(target_preset["current_revision_id"])
    assert selected["requested_preset_revision_id"] is None
    assert selected["comparison"]["source"] == "project_production_target"
    assert selected["comparison"]["preset_name"] == "Target"

    progress = _client(postgres_repo).get(
        "/v2/dashboard/progress?group_by=asset",
        headers=_authorization(postgres_repo, project, "viewer"),
    )
    assert progress.status_code == 200, progress.text
    [progress_item] = progress.json()["items"]
    assert progress.json()["target_assessment_scope"] == "loaded_assets"
    assert progress.json()["comparison_target"]["preset_revision_id"] == str(
        target_preset["current_revision_id"]
    )
    assert progress_item["target_readiness"]["ready"] is False

    explicit = service.assess(
        project_id=str(project),
        asset_ids=[asset_id],
        preset_revision_id=str(alternate["current_revision_id"]),
    )
    assert explicit["preset_revision_id"] == str(alternate["current_revision_id"])
    assert explicit["requested_preset_revision_id"] == str(
        alternate["current_revision_id"]
    )
    assert explicit["comparison"]["source"] == "explicit_revision"


def test_target_readiness_reports_asset_compatibility_as_a_hard_gap(postgres_repo):
    project = postgres_repo.create_project(f"target-compatibility-{uuid4()}")["id"]
    _, asset_id, _ = _asset(postgres_repo, str(project))
    with postgres_repo.connect() as connection:
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.raw_assets
            SET metadata=metadata || %s::jsonb WHERE id=%s AND project_id=%s""",
            (
                '{"source_scan_mode":"area_scan","source_foreground_polarity":"dark"}',
                asset_id,
                project,
            ),
        )
        connection.commit()
    preset = _preset(
        postgres_repo,
        project,
        compatibility={"scan_modes": ["line_scan"], "foreground_polarities": ["bright"]},
    )
    ProjectPresetTargetRepository(postgres_repo).set(
        project_id=project,
        preset_revision_id=preset["current_revision_id"],
        expected_revision=0,
        actor_user_id=None,
        actor_username="manager",
    )

    [item] = ProcessingReadinessService(postgres_repo).assess(
        project_id=str(project), asset_ids=[asset_id],
    )["items"]
    assert item["ready"] is False
    assert item["missing_required"] == [
        "preprocessing", "segmentation", "roi_refinement",
    ]
    assert {issue["field"] for issue in item["compatibility"]["issues"]} == {
        "scan_mode", "foreground_polarity",
    }
    assert {stage["state"] for stage in item["stages"]} == {"incompatible"}
