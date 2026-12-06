"""Durable project preset revisions, validation, and non-executing resolution."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
import numpy as np
from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes.v2_processing_presets import router as preset_router
from Pelagia.services.context import AppContext
from Pelagia.services.processing_presets import (
    PRESET_PIPELINE_VERSION,
    ProcessingPresetService,
    normalize_preset_settings,
    preset_option_capabilities,
)
from Pelagia.processing.mask_augmentation import augment_mask
from Pelagia.storage.processing_presets import ProcessingPresetConflict, ProcessingPresetRepository
from test_api_v2 import _authorization
from test_postgres import postgres_repo  # noqa: F401 -- shared PostgreSQL fixture
from test_processing_runs import _register_assets


def _context(repository) -> AppContext:
    return AppContext(config=repository.config, repository=repository)


def _settings(threshold: float = 100) -> dict:
    return {
        "preprocessing": {
            "correction_mode": "none", "crop_enabled": False, "apply_mask": False,
        },
        "segmentation": {
            "threshold_method": "manual",
            "manual_threshold": threshold,
            "roi_assembly_method": "connected_components",
            "roi_assembly_connectivity": 8,
            "padding": 20,
        },
    }


def _create(repository, project_id, *, name="Survey preset"):
    return ProcessingPresetService(_context(repository)).create(
        project_id=str(project_id), name=name, description="Fixture",
        pipeline_version=PRESET_PIPELINE_VERSION, settings=_settings(),
        compatibility={"scan_modes": ["area_scan"], "foreground_polarities": ["dark"]},
        actor_user_id=None, actor_username="scientist",
    )


def _flatten_defaults(value):
    result = {}
    for key, item in value.items():
        if isinstance(item, dict):
            result.update(_flatten_defaults(item))
        else:
            result[key] = item
    return result


def test_ml_evidence_stage_requires_an_exact_artifact_pin(postgres_repo):
    context = _context(postgres_repo)
    base = {
        **_settings(),
        "roi_refinement": {"method": "identity"},
    }
    fingerprint = "a" * 64
    normalized = normalize_preset_settings({
        **base,
        "ml_evidence": {
            "enabled": True,
            "model_ref": " oracle-artifact ",
            "model_fingerprint_sha256": fingerprint,
        },
    }, context)
    assert normalized["ml_evidence"] == {
        "enabled": True,
        "model_ref": "oracle-artifact",
        "model_fingerprint_sha256": fingerprint,
    }
    assert normalize_preset_settings({
        **base, "ml_evidence": {"enabled": False},
    }, context)["ml_evidence"] == {"enabled": False}

    with pytest.raises(ValueError, match="requires the ROI refinement stage"):
        normalize_preset_settings({
            **_settings(),
            "ml_evidence": {
                "enabled": True,
                "model_ref": "oracle-artifact",
                "model_fingerprint_sha256": fingerprint,
            },
        }, context)
    with pytest.raises(ValueError, match="lowercase SHA-256"):
        normalize_preset_settings({
            **base,
            "ml_evidence": {
                "enabled": True,
                "model_ref": "oracle-artifact",
                "model_fingerprint_sha256": "A" * 64,
            },
        }, context)
    with pytest.raises(ValueError, match="must not retain model fields"):
        normalize_preset_settings({
            **base,
            "ml_evidence": {"enabled": False, "model_ref": "stale"},
        }, context)


def test_preset_options_are_filtered_and_round_trip_normalized_revisions(postgres_repo):
    context = _context(postgres_repo)
    configured_apply_mask = context.config.processing.preprocessing.apply_mask
    context.config.processing.preprocessing.apply_mask = True
    try:
        capabilities = preset_option_capabilities(context)
        safe_preprocessing = normalize_preset_settings(
            {"preprocessing": {"correction_mode": "none"}}, context,
        )
    finally:
        context.config.processing.preprocessing.apply_mask = configured_apply_mask
    assert safe_preprocessing["preprocessing"]["apply_mask"] is False

    settings = {}
    rejected_fields = {
        "mask_path", "store", "response_format", "encoding", "dry_run",
        "small_roi_encoding", "large_roi_encoding", "mask_encoding",
        "large_roi_min_pixels", "roi_quality", "threshold",
    }
    for stage, document in capabilities.items():
        field_keys = {
            field["key"]
            for fields in document["fields"].values()
            for field in fields
        }
        assert not field_keys & rejected_fields
        if stage == "preprocessing":
            assert "apply_mask" not in field_keys
        defaults = _flatten_defaults(document["defaults"])
        assert set(defaults) <= field_keys
        settings[stage] = defaults
    settings["preprocessing"]["correction_mode"] = "none"

    normalized = normalize_preset_settings(settings, context)
    assert normalized["preprocessing"]["apply_mask"] is False
    for stage, values in settings.items():
        assert all(normalized[stage][key] == value for key, value in values.items())
    project = postgres_repo.create_project(f"preset-options-{uuid4()}")["id"]
    created = ProcessingPresetService(context).create(
        project_id=str(project), name="Capability round trip", description=None,
        pipeline_version=PRESET_PIPELINE_VERSION, settings=settings, compatibility={},
        actor_user_id=None, actor_username="scientist",
    )
    repeated = ProcessingPresetService(context).add_revision(
        project_id=str(project), preset_id=str(created["id"]),
        expected_current_revision_id=str(created["current_revision_id"]),
        pipeline_version=PRESET_PIPELINE_VERSION,
        settings=created["current_revision"]["settings"],
        compatibility=created["current_revision"]["compatibility"],
        actor_user_id=None, actor_username="scientist",
    )
    assert repeated["config_hash"] == created["current_revision"]["config_hash"]


def test_preset_mask_augmentation_layers_are_explicit_ordered_and_capability_driven(postgres_repo):
    context = _context(postgres_repo)
    capabilities = preset_option_capabilities(context)["segmentation"]
    layer_field = capabilities["fields"]["mask_augmentation"][0]
    assert layer_field["key"] == "mask_augmentation_layers"
    assert layer_field["type"] == "ordered-layer-list"
    assert capabilities["defaults"]["segmentation"]["mask_augmentation_layers"] == []
    operation_fields = {
        item["operation"]: {field["key"]: field for field in item["parameters"]}
        for item in layer_field["operations"]
    }
    assert operation_fields["dilate"]["kernel_w"]["default"] == 3
    assert operation_fields["dilate"]["iterations"]["default"] == 1
    assert operation_fields["remove_small_components"]["min_component_area"]["default"] == 1

    layers = [
        {
            "id": "first", "operation": "dilate", "enabled": True,
            "parameters": {"kernel_w": 5, "kernel_h": 3, "iterations": 2},
        },
        {
            "id": "second", "operation": "dilate", "enabled": False,
            "parameters": {"kernel_w": 3, "kernel_h": 3, "iterations": 1},
        },
    ]
    normalized = normalize_preset_settings({
        "preprocessing": {"correction_mode": "none"},
        "segmentation": {"mask_augmentation_layers": layers},
    }, context)
    assert normalized["segmentation"]["mask_augmentation_layers"] == layers
    assert not set(normalized["segmentation"]) & {
        "mask_augmentation_enabled", "mask_augmentation_steps", "dilate_kernel_w",
    }
    assert normalize_preset_settings(normalized, context) == normalized

    with pytest.raises(ValueError, match="cannot be combined with legacy"):
        normalize_preset_settings({
            "preprocessing": {"correction_mode": "none"},
            "segmentation": {
                "mask_augmentation_layers": [], "mask_augmentation_enabled": True,
            },
        }, context)


def test_legacy_mask_augmentation_preset_migrates_without_pixel_change(postgres_repo):
    context = _context(postgres_repo)
    legacy = {
        "mask_augmentation_enabled": True,
        "mask_augmentation_steps": ["dilate", "erode", "dilate"],
        "dilate_kernel_w": 3, "dilate_kernel_h": 3, "dilate_iterations": 1,
        "erode_kernel_w": 3, "erode_kernel_h": 3, "erode_iterations": 1,
        "fill_holes": True,
    }
    normalized = normalize_preset_settings({
        "preprocessing": {"correction_mode": "none"},
        "segmentation": legacy,
    }, context)
    layers = normalized["segmentation"]["mask_augmentation_layers"]
    assert [layer["operation"] for layer in layers] == [
        "dilate", "erode", "dilate", "fill_holes",
    ]
    assert [layer["id"] for layer in layers] == [
        "legacy-001-dilate", "legacy-002-erode", "legacy-003-dilate",
        "legacy-004-fill_holes",
    ]

    mask = np.zeros((9, 9), dtype=np.uint8)
    mask[4, 4] = 255
    expected = augment_mask(
        mask, enabled=True, steps=legacy["mask_augmentation_steps"],
        dilate_kernel_size=(3, 3), dilate_iterations=1,
        erode_kernel_size=(3, 3), erode_iterations=1,
        fill_holes=True,
    )
    assert np.array_equal(augment_mask(mask, layers=layers), expected)


def test_preset_capabilities_mark_refinement_method_applicability(postgres_repo):
    fields = preset_option_capabilities(_context(postgres_repo))["roi_refinement"]["fields"]
    by_group = {
        group: {field["key"]: field for field in values}
        for group, values in fields.items()
    }

    assert by_group["heuristic_edge"]["heuristic_max_growth_pixels"]["refinement_methods"] == ["heuristic_edge_v1"]
    assert by_group["heuristic_v2"]["v2_threshold_step"]["refinement_methods"] == ["heuristic_v2"]
    assert by_group["heuristic_v2b"]["v2_threshold_step"]["refinement_methods"] == ["heuristic_v2b"]
    assert by_group["heuristic_v3"]["v3_gradient_sigma"]["refinement_methods"] == ["heuristic_v3"]
    assert by_group["model_selection"]["model_ref"]["refinement_methods"] == ["oracle"]
    assert "identity" not in by_group["expansion"]["allow_frame_expansion"]["refinement_methods"]
    assert "identity" not in by_group["residual_discovery"]["residual_discovery_enabled"]["refinement_methods"]
    # identity promotion still calls overlap reconciliation; expose that fact.
    assert "identity" in by_group["reconciliation"]["overlap_reconciliation_enabled"]["refinement_methods"]


def test_preset_accepts_v2b_without_changing_v2_parameters(postgres_repo):
    normalized = normalize_preset_settings({
        **_settings(),
        "roi_refinement": {"method": "heuristic_v2b", "v2_threshold_step": 3.0},
    }, _context(postgres_repo))

    assert normalized["roi_refinement"]["method"] == "heuristic_v2b"
    assert normalized["roi_refinement"]["v2_threshold_step"] == 3.0


def test_new_v2_preset_defaults_to_v2b_without_reinterpreting_explicit_methods(postgres_repo):
    context = _context(postgres_repo)
    configured_default = context.config.processing.roi_refinement.default_method

    capabilities = preset_option_capabilities(context)
    new_draft = normalize_preset_settings({
        **_settings(), "roi_refinement": {},
    }, context)
    historical_v2 = normalize_preset_settings({
        **_settings(), "roi_refinement": {"method": "heuristic_v2"},
    }, context)

    assert capabilities["roi_refinement"]["defaults"]["roi_refinement"]["method"] == "heuristic_v2b"
    assert new_draft["roi_refinement"]["method"] == "heuristic_v2b"
    assert historical_v2["roi_refinement"]["method"] == "heuristic_v2"
    assert context.config.processing.roi_refinement.default_method == configured_default


def test_preset_capabilities_keep_auto_otsu_maximum_visible(postgres_repo):
    segmentation = preset_option_capabilities(_context(postgres_repo))["segmentation"]
    fields = segmentation["fields"]
    thresholding = {field["key"]: field for field in fields["thresholding"]}

    # In immutable presets the transient ``threshold`` input is absent, so
    # frame_threshold's auto dispatch takes the Otsu branch and consumes this.
    assert "auto" in thresholding["thresholding_maximum_value"]["threshold_methods"]
    assert segmentation["defaults"]["segmentation"]["thresholding_maximum_value"] == 255.0


def test_new_preset_uses_full_otsu_ceiling_but_preserves_explicit_existing_value(postgres_repo):
    context = _context(postgres_repo)
    configured_ceiling = context.config.processing.thresholding.thresholding_maximum_value
    context.config.processing.thresholding.thresholding_maximum_value = 100.0
    try:
        new_settings = normalize_preset_settings(_settings(), context)
        existing_settings = _settings()
        existing_settings["segmentation"]["thresholding_maximum_value"] = 100.0
        preserved = normalize_preset_settings(existing_settings, context)
    finally:
        context.config.processing.thresholding.thresholding_maximum_value = configured_ceiling

    assert new_settings["segmentation"]["thresholding_maximum_value"] == 255.0
    assert new_settings["segmentation"]["manual_threshold"] == 100
    assert preserved["segmentation"]["thresholding_maximum_value"] == 100.0


def test_preset_validation_resolves_scientific_defaults_but_rejects_source_and_storage_settings(postgres_repo):
    context = _context(postgres_repo)
    resolved = normalize_preset_settings(_settings(), context)

    assert resolved["preprocessing"]["crop_enabled"] is False
    assert resolved["preprocessing"]["correction_mode"] == "none"
    assert resolved["preprocessing"]["correction_window_size"] == 1
    assert resolved["segmentation"]["threshold_method"] == "manual"
    assert resolved["segmentation"]["manual_threshold"] == 100
    assert resolved["segmentation"]["padding"] == 20
    assert "roi_encoding" not in resolved["segmentation"]
    assert "mask_encoding" not in resolved["segmentation"]

    with pytest.raises(ValueError, match="Unsupported segmentation"):
        normalize_preset_settings({
            "preprocessing": {"correction_mode": "none"},
            "segmentation": {"roi_encoding": "png"},
        }, context)
    with pytest.raises(ValueError, match="Unsupported pipeline stage"):
        normalize_preset_settings({"source": {"scan_mode": "area_scan"}}, context)
    with pytest.raises(ValueError, match="correction_mode must be explicitly set"):
        normalize_preset_settings({"preprocessing": {}}, context)
    with pytest.raises(ValueError, match="explicit min_field_value"):
        normalize_preset_settings({
            "preprocessing": {"correction_mode": "mean_background"},
        }, context)
    with pytest.raises(ValueError, match="correction_window_size must be a positive integer"):
        normalize_preset_settings({
            "preprocessing": {
                "correction_mode": "none", "correction_window_size": 0,
            },
        }, context)
    with pytest.raises(ValueError, match="immutable mask artifact"):
        normalize_preset_settings({"preprocessing": {
            "correction_mode": "none", "apply_mask": True,
        }}, context)
    with pytest.raises(ValueError, match="model_ref is required"):
        normalize_preset_settings({"roi_refinement": {"method": "oracle", "model_ref": None}}, context)


def test_preset_revisions_are_project_scoped_immutable_and_compare_and_swap(postgres_repo):
    project = postgres_repo.create_project(f"preset-owner-{uuid4()}")["id"]
    other = postgres_repo.create_project(f"preset-other-{uuid4()}")["id"]
    created = _create(postgres_repo, project)
    repository = ProcessingPresetRepository(postgres_repo)

    assert repository.get(created["id"], project_id=other) is None
    assert repository.list(project_id=other) == []
    listed = repository.list(project_id=project)
    assert [row["id"] for row in listed] == [created["id"]]
    assert listed[0]["current_revision"]["config_hash"] == created["current_revision"]["config_hash"]

    next_revision = ProcessingPresetService(_context(postgres_repo)).add_revision(
        project_id=str(project), preset_id=str(created["id"]),
        expected_current_revision_id=str(created["current_revision_id"]),
        pipeline_version=PRESET_PIPELINE_VERSION, settings=_settings(120), compatibility={},
        actor_user_id=None, actor_username="scientist",
    )
    assert next_revision["revision_number"] == 2
    assert next_revision["config_hash"] != created["current_revision"]["config_hash"]
    history = repository.list_revisions(created["id"], project_id=project)
    assert [row["revision_number"] for row in history] == [2, 1]
    assert history[1]["settings"]["segmentation"]["manual_threshold"] == 100

    with pytest.raises(ProcessingPresetConflict, match="changed after it was opened"):
        ProcessingPresetService(_context(postgres_repo)).add_revision(
            project_id=str(project), preset_id=str(created["id"]),
            expected_current_revision_id=str(created["current_revision_id"]),
            pipeline_version=PRESET_PIPELINE_VERSION, settings=_settings(130), compatibility={},
            actor_user_id=None, actor_username="other-scientist",
        )
    with postgres_repo.connect() as connection:
        with pytest.raises(Exception, match="immutable"):
            connection.execute(
                f"UPDATE {postgres_repo.schema}.processing_preset_revisions SET settings = '{{}}'::jsonb WHERE id = %s",
                (next_revision["id"],),
            )
        connection.rollback()


def test_concurrent_revision_writers_do_not_both_advance_current_pointer(postgres_repo):
    project = postgres_repo.create_project(f"preset-cas-{uuid4()}")["id"]
    created = _create(postgres_repo, project)
    expected = created["current_revision_id"]
    barrier = Barrier(2, timeout=10)

    def revise(threshold):
        barrier.wait()
        try:
            return ProcessingPresetService(_context(postgres_repo)).add_revision(
                project_id=str(project), preset_id=str(created["id"]),
                expected_current_revision_id=str(expected), pipeline_version=PRESET_PIPELINE_VERSION,
                settings=_settings(threshold), compatibility={}, actor_user_id=None,
                actor_username=f"scientist-{threshold}",
            )
        except ProcessingPresetConflict as exc:
            return exc

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(revise, (110, 120)))
    assert sum(isinstance(result, ProcessingPresetConflict) for result in results) == 1
    assert len(ProcessingPresetRepository(postgres_repo).list_revisions(
        created["id"], project_id=project,
    )) == 2


def test_v2_preset_api_resolves_read_only_storage_and_blocks_declared_asset_mismatch(postgres_repo):
    project = postgres_repo.create_project(f"preset-api-{uuid4()}")["id"]
    other = postgres_repo.create_project(f"preset-api-other-{uuid4()}")["id"]
    _, assets = _register_assets(postgres_repo, project_id=project, checksums=["uncomputed:size=10"])
    asset_id = next(iter(assets))
    with postgres_repo.connect() as connection:
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.raw_assets
            SET metadata = metadata || %s::jsonb WHERE id = %s AND project_id = %s""",
            ('{"source_scan_mode":"line_scan","source_foreground_polarity":"bright"}', asset_id, project),
        )
        connection.commit()
    manager = _authorization(postgres_repo, project, "manager")
    viewer = _authorization(postgres_repo, project, "viewer")
    other_manager = _authorization(postgres_repo, other, "manager")
    app = FastAPI()
    app.include_router(preset_router, prefix="/v2")
    app.state.context = _context(postgres_repo)
    client = TestClient(app)
    body = {
        "name": "Area survey",
        "settings": _settings(),
        "compatibility": {"scan_modes": ["area_scan"], "foreground_polarities": ["dark"]},
    }

    options_response = client.get("/v2/preset-options", headers=viewer)
    assert options_response.status_code == 200
    assert set(options_response.json()) == {
        "preprocessing", "segmentation", "roi_refinement", "ml_evidence",
    }
    correction_fields = {
        item["key"]: item
        for item in options_response.json()["preprocessing"]["fields"]["correction"]
    }
    assert correction_fields["correction_window_size"]["min"] == 1
    assert client.post("/v2/presets", headers=viewer, json=body).status_code == 403
    created = client.post("/v2/presets", headers=manager, json=body)
    assert created.status_code == 201, created.text
    preset = created.json()
    assert len(preset["current_revision"]["config_hash"]) == 64
    assert client.get("/v2/presets", headers=viewer).json()["presets"][0]["id"] == preset["id"]
    assert client.get(f"/v2/presets/{preset['id']}", headers=other_manager).status_code == 404

    before = postgres_repo.list_jobs(project_id=str(project))
    resolved = client.post(
        f"/v2/preset-revisions/{preset['current_revision_id']}/resolve",
        headers=viewer, json={"asset_ids": [str(asset_id)]},
    )
    assert resolved.status_code == 200, resolved.text
    payload = resolved.json()
    assert payload["compatibility"]["compatible"] is False
    assert {issue["field"] for issue in payload["compatibility"]["issues"]} == {
        "scan_mode", "foreground_polarity",
    }
    assert payload["execution"]["supported"] is False
    assert all(stage["supported"] is True for stage in payload["execution"]["stages"])
    assert all(stage["explorer_preview_supported"] is True for stage in payload["execution"]["stages"])
    # The compatibility result remains a hard production applicability fact,
    # while Explorer may deliberately evaluate the mismatched operation and
    # present the issues as warnings.
    assert payload["compatibility"]["compatible"] is False
    assert payload["explorer_preview"]["supported"] is True
    assert payload["explorer_preview"]["reason"] is None
    unscoped_preview = client.post(
        f"/v2/preset-revisions/{preset['current_revision_id']}/resolve",
        headers=viewer, json={},
    ).json()
    assert unscoped_preview["explorer_preview"]["supported"] is True
    assert unscoped_preview["execution"]["supported"] is True
    assert unscoped_preview["execution"]["review_projection"] is False
    assert payload["storage"]["frame"]["encoding"]
    assert payload["storage"]["roi"]["mask_encoding"]
    assert postgres_repo.list_jobs(project_id=str(project)) == before

    archived = client.post(f"/v2/presets/{preset['id']}/archive", headers=manager)
    assert archived.status_code == 200
    assert client.get("/v2/presets", headers=viewer).json() == {"presets": []}
    assert len(client.get("/v2/presets?include_archived=true", headers=viewer).json()["presets"]) == 1
