"""Durable Explorer definition lifecycle and project-boundary regressions."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes.v2_explorer_experiments import router as experiments_router
from Pelagia.api.routes.v2_explorer import ExplorerCorrectionInputRequest
from Pelagia.services.context import AppContext
from Pelagia.services.explorer_experiments import ExplorerExperimentService
from Pelagia.services.processing_presets import PRESET_PIPELINE_VERSION, ProcessingPresetService
from Pelagia.storage.explorer_experiments import ExplorerExperimentConflict, ExplorerExperimentRepository
from test_api_v2 import _authorization
from test_postgres import postgres_repo  # noqa: F401 -- shared PostgreSQL fixture
from test_processing_runs import _register_assets


def _context(repository):
    return AppContext(config=repository.config, repository=repository)


def _settings(threshold: int = 100) -> dict:
    return {
        "preprocessing": {"correction_mode": "none", "crop_enabled": False, "apply_mask": False},
        "segmentation": {
            "threshold_method": "manual", "manual_threshold": threshold,
            "roi_assembly_method": "connected_components", "roi_assembly_connectivity": 8, "padding": 20,
        },
    }


def _definition(asset_id, checksum, *, threshold: int = 100, view_state=None, preset_id=None) -> dict:
    reference = {
        "registered_asset_id": str(asset_id), "frame_index": 0, "source_checksum": checksum,
    }
    return {
        "configurations": [{
            "id": "A", "name": "Baseline", "settings": _settings(threshold), "compatibility": {},
            "base_preset_revision_id": preset_id, "locked": True, "is_baseline": True,
        }],
        "active_configuration_id": "A", "focused_input": reference,
        "sample": {"method": "manual", "inputs": [reference]}, "notes": "Keep this frame.",
        "view_state": view_state or {"presentation": "develop", "selected_stage_id": "source"},
    }


def _app(repository):
    app = FastAPI()
    app.include_router(experiments_router, prefix="/v2")
    app.state.context = _context(repository)
    return TestClient(app)


def test_experiment_definitions_are_project_scoped_immutable_and_replay_safe(postgres_repo):
    project = postgres_repo.create_project(f"experiment-owner-{uuid4()}")["id"]
    other = postgres_repo.create_project(f"experiment-other-{uuid4()}")["id"]
    _, assets = _register_assets(postgres_repo, project_id=project, checksums=["asset-identity-a"])
    asset_id = next(iter(assets))
    manager = _authorization(postgres_repo, project, "manager")
    viewer = _authorization(postgres_repo, project, "viewer")
    other_manager = _authorization(postgres_repo, other, "manager")
    client = _app(postgres_repo)
    definition = _definition(asset_id, "asset-identity-a")

    assert client.post("/v2/explorer/experiments", headers=viewer, json={
        "name": "Sample survey", "definition": definition,
    }).status_code == 403
    create_body = {"name": "Sample survey", "request_id": "create-001", "definition": definition}
    created = client.post("/v2/explorer/experiments", headers=manager, json=create_body)
    assert created.status_code == 201, created.text
    experiment = created.json()
    create_replay = client.post("/v2/explorer/experiments", headers=manager, json=create_body)
    assert create_replay.status_code == 201
    assert create_replay.json()["id"] == experiment["id"]
    changed_create = {**create_body, "definition": _definition(asset_id, "asset-identity-a", threshold=111)}
    assert client.post("/v2/explorer/experiments", headers=manager, json=changed_create).status_code == 409
    assert experiment["current_revision"]["definition"]["view_state"]["presentation"] == "develop"
    assert client.get("/v2/explorer/experiments", headers=viewer).json()["experiments"][0]["id"] == experiment["id"]
    assert client.get(f"/v2/explorer/experiments/{experiment['id']}", headers=other_manager).status_code == 404

    revised_definition = _definition(asset_id, "asset-identity-a", threshold=120, view_state={"presentation": "compare"})
    revision_body = {
        "expected_current_revision_id": experiment["current_revision_id"], "request_id": "save-001",
        "definition": revised_definition,
    }
    saved = client.post(f"/v2/explorer/experiments/{experiment['id']}/revisions", headers=manager, json=revision_body)
    assert saved.status_code == 201, saved.text
    revision = saved.json()
    assert revision["revision_number"] == 2
    assert revision["definition"]["view_state"]["presentation"] == "compare"
    replay = client.post(f"/v2/explorer/experiments/{experiment['id']}/revisions", headers=manager, json=revision_body)
    assert replay.status_code == 201
    assert replay.json()["id"] == revision["id"]
    assert len(client.get(f"/v2/explorer/experiments/{experiment['id']}/revisions", headers=viewer).json()["revisions"]) == 2
    mismatched = {**revision_body, "definition": _definition(asset_id, "asset-identity-a", threshold=130)}
    assert client.post(f"/v2/explorer/experiments/{experiment['id']}/revisions", headers=manager, json=mismatched).status_code == 409
    stale = {**revision_body, "request_id": "save-002"}
    assert client.post(f"/v2/explorer/experiments/{experiment['id']}/revisions", headers=manager, json=stale).status_code == 409

    with postgres_repo.connect() as connection:
        with pytest.raises(Exception, match="immutable"):
            connection.execute(
                f"UPDATE {postgres_repo.schema}.explorer_experiment_revisions SET definition = '{{}}'::jsonb WHERE id = %s",
                (revision["id"],),
            )
        connection.rollback()


def test_experiment_save_rejects_cross_project_and_changed_source_identity(postgres_repo):
    project = postgres_repo.create_project(f"experiment-input-{uuid4()}")["id"]
    other = postgres_repo.create_project(f"experiment-input-other-{uuid4()}")["id"]
    _, own_assets = _register_assets(postgres_repo, project_id=project, checksums=["identity-own"])
    _, other_assets = _register_assets(postgres_repo, project_id=other, checksums=["identity-other"])
    own_asset = next(iter(own_assets))
    other_asset = next(iter(other_assets))
    client = _app(postgres_repo)
    manager = _authorization(postgres_repo, project, "manager")

    changed = _definition(own_asset, "wrong-identity")
    response = client.post("/v2/explorer/experiments", headers=manager, json={"name": "Bad checksum", "definition": changed})
    assert response.status_code == 422
    cross_project = _definition(other_asset, "identity-other")
    response = client.post("/v2/explorer/experiments", headers=manager, json={"name": "Foreign source", "definition": cross_project})
    assert response.status_code == 422


def test_experiment_persists_explicit_correction_support_population(postgres_repo):
    project = postgres_repo.create_project(f"experiment-correction-{uuid4()}")["id"]
    other = postgres_repo.create_project(f"experiment-correction-other-{uuid4()}")["id"]
    _, assets = _register_assets(postgres_repo, project_id=project, checksums=["correction-source"])
    _, other_assets = _register_assets(postgres_repo, project_id=other, checksums=["foreign-correction"])
    asset = next(iter(assets))
    foreign = next(iter(other_assets))
    definition = _definition(asset, "correction-source")
    configuration = definition["configurations"][0]
    configuration["settings"]["preprocessing"].update({
        "correction_mode": "flatfield_profile",
        "min_field_value": 1,
        "max_field_value": 255,
    })
    configuration["correction_input"] = {
        "method": "flatfield_profile",
        "flatfield_axis": 1,
        "support_frames": [{
            "registered_asset_id": str(asset),
            "frame_index": 0,
            "expected_source_array_hash": "a" * 64,
        }],
    }
    saved = ExplorerExperimentService(_context(postgres_repo)).create(
        project_id=str(project), name="Explicit correction", definition=definition,
        request_id="correction-save", actor_user_id=None, actor_username="scientist",
    )
    correction = saved["current_revision"]["definition"]["configurations"][0]["correction_input"]
    assert correction["method"] == "flatfield_profile"
    assert correction["flatfield_axis"] == 1
    assert correction["support_frames"][0]["expected_source_array_hash"] == "a" * 64
    # Reopened durable state is the exact DTO accepted by processing-preview;
    # the registered checksum remains a server-side project-validation fact.
    assert "source_checksum" not in correction["support_frames"][0]
    assert ExplorerCorrectionInputRequest.model_validate(correction).model_dump(
        mode="json", exclude_none=True,
    ) == correction

    configuration["correction_input"]["support_frames"][0] = {
        "registered_asset_id": str(foreign),
        "frame_index": 0,
    }
    with pytest.raises(ValueError, match="unavailable in this project"):
        ExplorerExperimentService(_context(postgres_repo)).create(
            project_id=str(project), name="Foreign correction", definition=definition,
            request_id="foreign-correction-save", actor_user_id=None, actor_username="scientist",
        )


def test_experiment_reopens_centered_correction_window_without_expanded_frames(postgres_repo):
    project = postgres_repo.create_project(f"experiment-window-{uuid4()}")["id"]
    _, assets = _register_assets(postgres_repo, project_id=project, checksums=["window-source"])
    asset = next(iter(assets))
    definition = _definition(asset, "window-source")
    configuration = definition["configurations"][0]
    configuration["settings"]["preprocessing"].update({
        "correction_mode": "mean_background",
        "correction_window_size": 3,
        "min_field_value": 1,
        "max_field_value": 255,
    })
    configuration["correction_input"] = {
        "method": "mean_background",
        "window_size": 3,
    }

    saved = ExplorerExperimentService(_context(postgres_repo)).create(
        project_id=str(project), name="Centered window", definition=definition,
        request_id="window-save", actor_user_id=None, actor_username="scientist",
    )
    reopened = saved["current_revision"]["definition"]["configurations"][0]
    assert reopened["settings"]["preprocessing"]["correction_window_size"] == 3
    assert reopened["correction_input"] == {
        "method": "mean_background", "window_size": 3,
    }
    assert ExplorerCorrectionInputRequest.model_validate(reopened["correction_input"])

    # The scientific preset field alone is sufficient; normalization records
    # the same portable window definition rather than expanding current frames.
    configuration.pop("correction_input")
    normalized, _, _ = ExplorerExperimentService(_context(postgres_repo)).normalize_definition(
        project_id=str(project), definition=definition,
    )
    assert normalized["configurations"][0]["correction_input"] == {
        "method": "mean_background", "window_size": 3,
    }


def test_experiment_preserves_observed_source_revision_without_treating_it_as_content_hash(postgres_repo):
    project = postgres_repo.create_project(f"experiment-source-revision-{uuid4()}")["id"]
    _, assets = _register_assets(postgres_repo, project_id=project, checksums=["registered-not-verified"])
    asset = next(iter(assets))
    definition = _definition(asset, "registered-not-verified")
    reference = {
        "registered_asset_id": str(asset), "frame_index": 17, "source_checksum": "registered-not-verified",
        "source_array_hash": "a" * 64,
        "source_revision": {
            "registered_asset_id": str(asset), "registered_checksum": "registered-not-verified",
            "registered_size_bytes": 10, "frame_index": 17, "selected_member": None,
            "source_scan_mode": None, "source_foreground_polarity": None, "line_scan_geometry": None,
            "stat": {
                "device": 1, "inode": "2", "size": "10",
                "mtime_ns": "9007199254740993", "ctime_ns": "9007199254740994",
            },
        },
    }
    definition["focused_input"] = reference
    definition["sample"] = {"method": "manual", "inputs": [reference]}
    saved = ExplorerExperimentService(_context(postgres_repo)).create(
        project_id=str(project), name="Observed source revision", definition=definition,
        request_id="source-revision-save", actor_user_id=None, actor_username="scientist",
    )
    reopened = ExplorerExperimentRepository(postgres_repo).get(saved["id"], project_id=project)
    reopened_reference = reopened["current_revision"]["definition"]["focused_input"]
    assert reopened_reference["frame_index"] == 17  # legacy video media_count=1 is not a frame bound
    assert reopened_reference["source_array_hash"] == "a" * 64
    assert reopened_reference["source_revision"]["stat"]["device"] == "1"
    assert reopened_reference["source_revision"]["stat"]["mtime_ns"] == "9007199254740993"
    unsafe = _definition(asset, "registered-not-verified")
    unsafe_reference = {**reference, "source_revision": {
        **reference["source_revision"],
        "stat": {**reference["source_revision"]["stat"], "mtime_ns": 9007199254740992},
    }}
    unsafe["focused_input"] = unsafe_reference
    unsafe["sample"] = {"method": "manual", "inputs": [unsafe_reference]}
    with pytest.raises(ValueError, match="safe integer range"):
        ExplorerExperimentService(_context(postgres_repo)).create(
            project_id=str(project), name="Unsafe legacy timestamp", definition=unsafe,
            request_id="unsafe-timestamp", actor_user_id=None, actor_username="scientist",
        )


def test_experiment_revision_request_scope_cas_and_view_state_hash(postgres_repo):
    project = postgres_repo.create_project(f"experiment-cas-{uuid4()}")["id"]
    _, assets = _register_assets(postgres_repo, project_id=project, checksums=["cas-source"])
    asset = next(iter(assets))
    service = ExplorerExperimentService(_context(postgres_repo))
    first = service.create(
        project_id=str(project), name="First", definition=_definition(asset, "cas-source"),
        request_id="create-first", actor_user_id="one", actor_username="one",
    )
    second = service.create(
        project_id=str(project), name="Second", definition=_definition(asset, "cas-source"),
        request_id="create-second", actor_user_id="one", actor_username="one",
    )
    # Revision save nonces are scoped to their experiment, not globally to a
    # project and not confused with a first-revision create intent.
    first_revision = service.add_revision(
        project_id=str(project), experiment_id=str(first["id"]),
        expected_current_revision_id=str(first["current_revision_id"]), request_id="shared-save",
        definition=_definition(asset, "cas-source", threshold=110), actor_user_id="one", actor_username="one",
    )
    second_revision = service.add_revision(
        project_id=str(project), experiment_id=str(second["id"]),
        expected_current_revision_id=str(second["current_revision_id"]), request_id="shared-save",
        definition=_definition(asset, "cas-source", threshold=120), actor_user_id="one", actor_username="one",
    )
    assert first_revision["revision_number"] == second_revision["revision_number"] == 2
    view_only = _definition(asset, "cas-source", threshold=110, view_state={"presentation": "compare"})
    view_revision = service.add_revision(
        project_id=str(project), experiment_id=str(first["id"]),
        expected_current_revision_id=str(first_revision["id"]), request_id="view-only",
        definition=view_only, actor_user_id="one", actor_username="one",
    )
    assert view_revision["definition_hash"] == first_revision["definition_hash"]
    with pytest.raises(ExplorerExperimentConflict, match="another project member"):
        service.add_revision(
            project_id=str(project), experiment_id=str(first["id"]),
            expected_current_revision_id=str(view_revision["id"]), request_id="view-only",
            definition=view_only, actor_user_id="two", actor_username="two",
        )

    race = service.create(
        project_id=str(project), name="Race", definition=_definition(asset, "cas-source"),
        request_id="create-race", actor_user_id="one", actor_username="one",
    )
    expected = str(race["current_revision_id"])
    barrier = Barrier(2, timeout=10)

    def save(threshold: int):
        barrier.wait()
        try:
            return service.add_revision(
                project_id=str(project), experiment_id=str(race["id"]),
                expected_current_revision_id=expected, request_id=f"race-{threshold}",
                definition=_definition(asset, "cas-source", threshold=threshold),
                actor_user_id="one", actor_username="one",
            )
        except ExplorerExperimentConflict as exc:
            return exc

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(save, (140, 150)))
    assert sum(isinstance(result, ExplorerExperimentConflict) for result in results) == 1
    assert len(ExplorerExperimentRepository(postgres_repo).list_revisions(race["id"], project_id=project)) == 2


def test_experiment_base_preset_is_immutable_provenance_and_project_scoped(postgres_repo):
    project = postgres_repo.create_project(f"experiment-preset-{uuid4()}")["id"]
    other = postgres_repo.create_project(f"experiment-preset-other-{uuid4()}")["id"]
    _, assets = _register_assets(postgres_repo, project_id=project, checksums=["preset-source"])
    asset = next(iter(assets))
    preset = ProcessingPresetService(_context(postgres_repo)).create(
        project_id=str(project), name="Base", description=None, pipeline_version=PRESET_PIPELINE_VERSION,
        settings=_settings(), compatibility={}, actor_user_id=None, actor_username="scientist",
    )
    foreign = ProcessingPresetService(_context(postgres_repo)).create(
        project_id=str(other), name="Foreign", description=None, pipeline_version=PRESET_PIPELINE_VERSION,
        settings=_settings(), compatibility={}, actor_user_id=None, actor_username="scientist",
    )
    service = ExplorerExperimentService(_context(postgres_repo))
    created = service.create(
        project_id=str(project), name="Exact base", definition=_definition(
            asset, "preset-source", preset_id=str(preset["current_revision_id"]),
        ), request_id=None, actor_user_id=None, actor_username="scientist",
    )
    assert created["current_revision"]["definition"]["configurations"][0]["base_preset_revision_id"] == str(preset["current_revision_id"])
    with pytest.raises(ValueError, match="unavailable in this project"):
        service.create(
            project_id=str(project), name="Foreign base", definition=_definition(
                asset, "preset-source", preset_id=str(foreign["current_revision_id"]),
            ), request_id=None, actor_user_id=None, actor_username="scientist",
        )
    divergent = service.create(
        project_id=str(project), name="Divergent base", definition=_definition(
            asset, "preset-source", threshold=130, preset_id=str(preset["current_revision_id"]),
        ), request_id=None, actor_user_id=None, actor_username="scientist",
    )
    reopened = ExplorerExperimentRepository(postgres_repo).get(divergent["id"], project_id=project)
    configuration = reopened["current_revision"]["definition"]["configurations"][0]
    assert configuration["base_preset_revision_id"] == str(preset["current_revision_id"])
    assert configuration["settings"]["segmentation"]["manual_threshold"] == 130
    assert ExplorerExperimentRepository(postgres_repo).get(created["id"], project_id=other) is None
