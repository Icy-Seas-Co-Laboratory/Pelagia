"""HTTP acceptance tests for the storage-free Explorer recipe preview."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import cv2
from fastapi import FastAPI
from fastapi.testclient import TestClient
import numpy as np
import pytest

from Pelagia.api.routes.v2 import router
from Pelagia.domain import AssetKind, PlannedRun, RawAssetManifest, RunManifest
from Pelagia.services.context import AppContext
from Pelagia.services.explorer_processing_preview import ExplorerProcessingPreviewService
from Pelagia.services.processing_presets import PRESET_PIPELINE_VERSION, ProcessingPresetService
from test_api_v2 import _authorization
from test_postgres import postgres_repo  # noqa: F401 -- isolated PostgreSQL fixture
from scientific_fixture_support import write_tiny_mjpeg_video


class _NoPreviewStorage:
    """Fail loudly if a preview accidentally reaches either blob-store boundary."""

    def put_store(self, _payload):  # pragma: no cover - failure path
        raise AssertionError("Explorer memory preview must not write a blob-store payload.")

    def get_store(self, _key):  # pragma: no cover - failure path
        raise AssertionError("Explorer memory preview must not read a blob-store payload.")


def _settings(*, threshold: int = 100) -> dict:
    return {
        "preprocessing": {
            "correction_mode": "none", "crop_enabled": False, "apply_mask": False,
        },
        "segmentation": {
            "threshold_method": "manual", "manual_threshold": threshold,
            "roi_assembly_method": "connected_components", "roi_assembly_connectivity": 8,
            "padding": 0, "min_area": 1,
        },
        "roi_refinement": {
            "method": "heuristic_v2", "allow_frame_expansion": False,
            "v2_max_growth_pixels": 4,
        },
    }


def _register_image(
    repository, project_id, path, *, polarity: str | None = "dark",
    scan_mode: str | None = "area_scan",
    kind: AssetKind = AssetKind.IMAGE,
) -> str:
    asset_id, run_id = uuid4(), uuid4()
    repository.register_planned_run(
        PlannedRun(
            manifest=RunManifest(
                run_id=str(run_id), run_key=f"explorer-preview-{run_id}", instrument="pytest",
                source_path=str(path.parent), source_type=kind.value,
                created_at=datetime.now(timezone.utc),
                assets=[RawAssetManifest(
                    asset_id=str(asset_id), filename=path.name, path=str(path), kind=kind,
                    checksum="sha256:" + "0" * 64, size_bytes=path.stat().st_size,
                    metadata={
                        **({"source_scan_mode": scan_mode} if scan_mode is not None else {}),
                        **(
                            {"source_foreground_polarity": polarity}
                            if polarity is not None else {}
                        ),
                    },
                )],
            ),
            jobs=[],
        ),
        project_id=str(project_id),
    )
    return str(asset_id)


def _counts(repository, project_id) -> dict[str, int]:
    schema = repository.schema
    queries = {
        "frames": f"SELECT COUNT(*) AS n FROM {schema}.frames frames JOIN {schema}.raw_assets assets ON assets.id = frames.asset_id WHERE assets.project_id = %s",
        "candidates": f"SELECT COUNT(*) AS n FROM {schema}.detection_candidate candidate JOIN {schema}.frames frames ON frames.id = candidate.frame_id JOIN {schema}.raw_assets assets ON assets.id = frames.asset_id WHERE assets.project_id = %s",
        "refinements": f"SELECT COUNT(*) AS n FROM {schema}.detections_refined refined JOIN {schema}.frames frames ON frames.id = refined.frame_id JOIN {schema}.raw_assets assets ON assets.id = frames.asset_id WHERE assets.project_id = %s",
        "jobs": f"SELECT COUNT(*) AS n FROM {schema}.processing_jobs WHERE project_id = %s",
        "generations": f"SELECT COUNT(*) AS n FROM {schema}.refinement_generations WHERE project_id = %s",
    }
    with repository.connect() as connection:
        return {name: int(connection.execute(query, (project_id,)).fetchone()["n"]) for name, query in queries.items()}


def _client(repository) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.state.context = AppContext(
        config=repository.config, repository=repository,
        kvstore=_NoPreviewStorage(), hot_storage=_NoPreviewStorage(),
    )
    return TestClient(app)


def _preset(repository, project_id, settings, *, compatibility=None, name=None):
    return ProcessingPresetService(AppContext(config=repository.config, repository=repository)).create(
        project_id=str(project_id), name=name or f"Explorer HTTP recipe {uuid4().hex}", description=None,
        pipeline_version=PRESET_PIPELINE_VERSION, settings=settings,
        compatibility=compatibility or {}, actor_user_id=None, actor_username="pytest",
    )


def test_memory_preview_api_runs_scoped_recipe_without_persisting_products(postgres_repo, tmp_path):
    project = postgres_repo.create_project(f"preview-api-{uuid4().hex}")
    image = np.full((24, 32), 220, dtype=np.uint8)
    image[6:18, 9:23] = 20  # dark registered foreground becomes bright for the production path
    source = tmp_path / "registered-source.png"
    assert cv2.imwrite(str(source), image)
    asset_id = _register_image(postgres_repo, project["id"], source)
    preset = _preset(postgres_repo, project["id"], _settings())
    viewer = _authorization(postgres_repo, project["id"], "viewer")
    client = _client(postgres_repo)
    before = _counts(postgres_repo, project["id"])

    response = client.post("/v2/explorer/processing-preview", headers=viewer, json={
        "registered_asset_id": asset_id,
        "frame_index": 0,
        "preset_revision_id": str(preset["current_revision_id"]),
    })

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["sandbox"] == {
        "process_isolated": True, "durable_writes": False,
        "source_read": "one_authorized_frame", "max_array_bytes": 192 * 1024 * 1024,
        "max_response_bytes": 64 * 1024 * 1024, "max_candidates": None,
    }
    assert payload["source"]["registered_asset_id"] == asset_id
    assert payload["source"]["source_foreground_polarity"] == "dark"
    assert len(payload["provenance"]["source_array_hash"]) == 64
    assert payload["provenance"]["resolved_settings"]["segmentation"]["manual_threshold"] == 100
    assert payload["provenance"]["resolved_settings"]["roi_refinement"]["allow_frame_expansion"] is False
    assert payload["provenance"]["compatibility"] == {"scan_modes": [], "foreground_polarities": []}
    assert payload["provenance"]["source_revision"]["registered_asset_id"] == asset_id
    assert "path" not in repr(payload["provenance"]["source_revision"]).lower()
    assert payload["provenance"]["draft"] is False
    assert {stage["id"] for stage in payload["preview"]["stages"]} >= {
        "source", "preprocessed", "threshold_mask", "augmented_mask", "refined_mask",
    }
    assert payload["preview"]["candidates"]
    assert payload["preview"]["refinements"]
    assert payload["preview"]["refinements"][0]["method"] == "heuristic_v2"
    refinement = payload["preview"]["refinements"][0]
    assert refinement["candidate_id"]
    assert refinement["refinement_id"] == f"refinement:{refinement['candidate_id']}"
    assert refinement["candidate_crop_bbox"]
    assert refinement["candidate_mask_data_url"].startswith("data:image/png;base64,")
    assert refinement["change_overlay_data_url"].startswith("data:image/png;base64,")
    changes = refinement["mask_change"]
    assert changes["baseline_kind"] == "primary_candidate_mask"
    assert changes["candidate_pixels"] == changes["unchanged_foreground_pixels"] + changes["removed_pixels"]
    assert changes["refined_pixels"] == changes["unchanged_foreground_pixels"] + changes["added_pixels"]
    assert refinement["relationships"]["component_evidence_kind"] == "within_roi_component_counts_not_lineage"
    assert payload["preview"]["refinement_population"]["candidate_count"] == len(payload["preview"]["candidates"])
    assert payload["preview"]["counts"]["refined_detection_count"] >= 1
    # The source fact is dark; production preprocessing inverts it and records
    # the resulting bright-foreground processing convention separately.
    assert payload["preview"]["effective_preprocessing"]["foreground_polarity"] == "bright"
    assert payload["preview"]["effective_preprocessing"]["intensity_inverted"] is True
    assert _counts(postgres_repo, project["id"]) == before

    draft = _settings(threshold=50)
    draft["segmentation"]["min_area"] = 2
    drafted = client.post("/v2/explorer/processing-preview", headers=viewer, json={
        "registered_asset_id": asset_id, "preset_revision_id": str(preset["current_revision_id"]),
        "settings": draft,
    })
    assert drafted.status_code == 200, drafted.text
    assert drafted.json()["provenance"]["draft"] is True
    assert drafted.json()["provenance"]["settings_hash"] != payload["provenance"]["settings_hash"]
    assert _counts(postgres_repo, project["id"]) == before

    unsaved = client.post("/v2/explorer/processing-preview", headers=viewer, json={
        "registered_asset_id": asset_id,
        "settings_draft": draft,
        "compatibility": {
            "scan_modes": ["area_scan"], "foreground_polarities": ["dark"],
        },
        "target_stage": "segmentation",
    })
    assert unsaved.status_code == 200, unsaved.text
    assert unsaved.json()["provenance"]["preset_revision_id"] is None


def test_memory_preview_api_scopes_ids_and_warns_about_incompatible_sources(
    postgres_repo, tmp_path, monkeypatch,
):
    project = postgres_repo.create_project(f"preview-scope-{uuid4().hex}")
    other = postgres_repo.create_project(f"preview-scope-other-{uuid4().hex}")
    source = tmp_path / "source.png"
    assert cv2.imwrite(str(source), np.full((8, 8), 20, dtype=np.uint8))
    asset_id = _register_image(postgres_repo, project["id"], source, polarity="dark")
    other_asset = _register_image(postgres_repo, other["id"], source, polarity="dark")
    incompatible = _preset(
        postgres_repo, project["id"], _settings(),
        compatibility={"scan_modes": ["line_scan"], "foreground_polarities": ["bright"]},
        name="Incompatible recipe",
    )
    compatible = _preset(postgres_repo, project["id"], _settings())
    other_preset = _preset(postgres_repo, other["id"], _settings())
    viewer = _authorization(postgres_repo, project["id"], "viewer")
    other_viewer = _authorization(postgres_repo, other["id"], "viewer")
    client = _client(postgres_repo)
    starts: list[object] = []
    before = _counts(postgres_repo, project["id"])
    original_start = ExplorerProcessingPreviewService.start

    def tracked_start(self, *args, **kwargs):
        starts.append((args, kwargs))
        return original_start(self, *args, **kwargs)

    monkeypatch.setattr(ExplorerProcessingPreviewService, "start", tracked_start)
    base = {"registered_asset_id": asset_id, "preset_revision_id": str(compatible["current_revision_id"])}

    cross_source = client.post("/v2/explorer/processing-preview", headers=other_viewer, json=base)
    assert cross_source.status_code == 404
    cross_preset = client.post("/v2/explorer/processing-preview", headers=viewer, json={
        **base, "preset_revision_id": str(other_preset["current_revision_id"]),
    })
    assert cross_preset.status_code == 404
    incompatible_response = client.post("/v2/explorer/processing-preview", headers=viewer, json={
        **base, "preset_revision_id": str(incompatible["current_revision_id"]),
    })
    assert incompatible_response.status_code == 200, incompatible_response.text
    incompatibility_warnings = incompatible_response.json()["warnings"]
    assert {warning["field"] for warning in incompatibility_warnings} == {
        "scan_mode", "foreground_polarity",
    }
    assert {warning["code"] for warning in incompatibility_warnings} == {
        "declared_compatibility_mismatch",
    }
    incompatible_draft = client.post("/v2/explorer/processing-preview", headers=viewer, json={
        "registered_asset_id": asset_id,
        "settings_draft": _settings(),
        "compatibility": {
            "scan_modes": ["line_scan"], "foreground_polarities": ["bright"],
        },
    })
    assert incompatible_draft.status_code == 200, incompatible_draft.text
    assert len(incompatible_draft.json()["warnings"]) == 2
    assert len(starts) == 2

    allowed = client.post("/v2/explorer/processing-preview", headers=viewer, json=base)
    assert allowed.status_code == 200, allowed.text
    assert len(starts) == 3
    assert client.post("/v2/explorer/processing-preview", headers=viewer, json={
        **base, "registered_asset_id": other_asset,
    }).status_code == 404

    # Archived registrations retain scientific history but cannot become new
    # Explorer source inputs. This is checked before a sandbox child starts.
    with postgres_repo.connect() as connection:
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.raw_assets
            SET metadata = metadata || %s::jsonb WHERE id = %s AND project_id = %s""",
            ('{"asset_archive":{"reason":"pytest"}}', asset_id, project["id"]),
        )
        connection.commit()
    archived = client.post("/v2/explorer/processing-preview", headers=viewer, json=base)
    assert archived.status_code == 404
    assert len(starts) == 3
    assert _counts(postgres_repo, project["id"]) == before


def test_memory_preview_warns_for_legacy_missing_scan_mode_but_requires_polarity(
    postgres_repo, tmp_path,
):
    project = postgres_repo.create_project(f"preview-acquisition-{uuid4().hex}")
    source = tmp_path / "source.png"
    assert cv2.imwrite(str(source), np.full((8, 8), 20, dtype=np.uint8))
    asset_id = _register_image(
        postgres_repo, project["id"], source, polarity="bright", scan_mode=None,
    )
    viewer = _authorization(postgres_repo, project["id"], "viewer")
    response = _client(postgres_repo).post(
        "/v2/explorer/processing-preview", headers=viewer,
        json={
            "registered_asset_id": asset_id,
            "settings_draft": {
                "preprocessing": {"correction_mode": "none", "crop_enabled": False},
            },
            "target_stage": "preprocessing",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["warnings"] == [{
        "code": "missing_acquisition_context",
        "field": "scan_mode",
        "message": (
            "Registered source scan mode is missing; preview execution continues because "
            "this operation does not consume it."
        ),
        "actual": None,
        "allowed": ["area_scan", "line_scan"],
    }]

    missing_polarity = _register_image(
        postgres_repo, project["id"], source, polarity=None, scan_mode="area_scan",
    )
    blocked = _client(postgres_repo).post(
        "/v2/explorer/processing-preview", headers=viewer,
        json={
            "registered_asset_id": missing_polarity,
            "settings_draft": {
                "preprocessing": {"correction_mode": "none", "crop_enabled": False},
            },
            "target_stage": "preprocessing",
        },
    )
    assert blocked.status_code == 422
    assert "foreground polarity" in blocked.json()["detail"]


def test_flatfield_preview_uses_explicit_project_scoped_support_and_never_writes(
    postgres_repo, tmp_path,
):
    project = postgres_repo.create_project(f"preview-flatfield-{uuid4().hex}")
    other = postgres_repo.create_project(f"preview-flatfield-other-{uuid4().hex}")
    source = tmp_path / "flatfield-source.png"
    image = np.tile(np.arange(1, 17, dtype=np.uint8), (12, 1))
    assert cv2.imwrite(str(source), image)
    asset_id = _register_image(
        postgres_repo, project["id"], source, polarity="bright", scan_mode="area_scan",
    )
    foreign_id = _register_image(
        postgres_repo, other["id"], source, polarity="bright", scan_mode="line_scan",
    )
    viewer = _authorization(postgres_repo, project["id"], "viewer")
    before = _counts(postgres_repo, project["id"])
    settings = _settings()
    settings["preprocessing"] = {
        "correction_mode": "flatfield_profile", "crop_enabled": False,
        "apply_mask": False, "min_field_value": 1, "max_field_value": 255,
    }
    request = {
        "registered_asset_id": asset_id,
        "settings_draft": settings,
        "target_stage": "preprocessing",
        "correction_input": {
            "method": "flatfield_profile",
            "flatfield_axis": 0,
            "support_frames": [{"registered_asset_id": asset_id, "frame_index": 0}],
        },
    }
    response = _client(postgres_repo).post(
        "/v2/explorer/processing-preview", headers=viewer, json=request,
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["sandbox"]["source_read"] == "authorized_source_and_correction_frames"
    assert payload["sandbox"]["durable_writes"] is False
    assert payload["preview"]["effective_preprocessing"]["correction_kind"] == "flatfield_profile"
    correction = payload["provenance"]["correction_input"]
    assert correction["method"] == "flatfield_profile"
    assert correction["algorithm"]["name"] == "axis_arithmetic_mean_profile"
    assert correction["artifact"]["shape"] == [16]
    assert correction["support_frames"][0]["registered_asset_id"] == asset_id
    assert len(correction["support_frames"][0]["source_array_hash"]) == 64
    assert payload["warnings"] == [{
        "code": "correction_applicability",
        "field": "source.scan_mode",
        "message": (
            "flatfield_profile is normally used with line scan sources; Explorer will run "
            "the explicit experiment binding anyway."
        ),
        "actual": "area_scan",
        "allowed": ["line_scan"],
    }]
    assert _counts(postgres_repo, project["id"]) == before

    foreign = _client(postgres_repo).post(
        "/v2/explorer/processing-preview", headers=viewer,
        json={
            **request,
            "correction_input": {
                **request["correction_input"],
                "support_frames": [{"registered_asset_id": foreign_id, "frame_index": 0}],
            },
        },
    )
    assert foreign.status_code == 404
    assert _counts(postgres_repo, project["id"]) == before


def test_correction_preview_derives_preset_window_and_rejects_mismatched_override(
    postgres_repo, tmp_path,
):
    project = postgres_repo.create_project(f"preview-binding-{uuid4().hex}")
    source = tmp_path / "binding-source.png"
    assert cv2.imwrite(str(source), np.full((8, 10), 20, dtype=np.uint8))
    asset_id = _register_image(postgres_repo, project["id"], source)
    viewer = _authorization(postgres_repo, project["id"], "viewer")
    settings = _settings()
    settings["preprocessing"].update({
        "correction_mode": "mean_background",
        "min_field_value": 1,
        "max_field_value": 255,
    })
    client = _client(postgres_repo)

    derived = client.post("/v2/explorer/processing-preview", headers=viewer, json={
        "registered_asset_id": asset_id,
        "settings_draft": settings,
        "target_stage": "preprocessing",
    })
    assert derived.status_code == 200, derived.text
    correction = derived.json()["provenance"]["correction_input"]
    assert correction["selection"] == {
        "mode": "centered_window",
        "requested_window_size": 1,
        "actual_start_frame": 0,
        "actual_end_frame": 0,
        "actual_frame_count": 1,
    }
    assert correction["support_frames"][0]["frame_index"] == 0

    mismatch = client.post("/v2/explorer/processing-preview", headers=viewer, json={
        "registered_asset_id": asset_id,
        "settings_draft": settings,
        "target_stage": "preprocessing",
        "correction_input": {
            "method": "flatfield_profile", "flatfield_axis": 0,
            "support_frames": [{"registered_asset_id": asset_id, "frame_index": 0}],
        },
    })
    assert mismatch.status_code == 422
    assert "must match" in mismatch.json()["detail"]


def test_flatfield_window_preprocesses_2048_source_without_explicit_support_refs(
    postgres_repo, tmp_path,
):
    project = postgres_repo.create_project(f"preview-2048-{uuid4().hex}")
    source = tmp_path / "source-2048.png"
    image = np.tile(np.arange(2048, dtype=np.uint16), (2048, 1))
    assert cv2.imwrite(str(source), image)
    asset_id = _register_image(
        postgres_repo, project["id"], source, polarity="bright", scan_mode="line_scan",
    )
    viewer = _authorization(postgres_repo, project["id"], "viewer")
    settings = _settings()
    settings["preprocessing"] = {
        "correction_mode": "flatfield_profile",
        "correction_window_size": 1,
        "crop_enabled": False,
        "apply_mask": False,
        "min_field_value": 1,
        "max_field_value": 65535,
    }

    response = _client(postgres_repo).post(
        "/v2/explorer/processing-preview",
        headers=viewer,
        json={
            "registered_asset_id": asset_id,
            "settings_draft": settings,
            "target_stage": "preprocessing",
        },
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["source"]["width_px"] == 2048
    assert payload["source"]["height_px"] == 2048
    assert payload["provenance"]["correction_input"]["artifact"]["shape"] == [2048]
    assert payload["preview"]["effective_preprocessing"]["correction_window_size"] == 1


def test_mean_background_window_keeps_fixed_width_at_video_edge_and_refuses_short_source(
    postgres_repo, tmp_path,
):
    project = postgres_repo.create_project(f"preview-window-video-{uuid4().hex}")
    source = write_tiny_mjpeg_video(tmp_path / "window-source.avi", frame_count=5)
    asset_id = _register_image(
        postgres_repo, project["id"], source,
        polarity="dark", scan_mode="area_scan", kind=AssetKind.VIDEO,
    )
    viewer = _authorization(postgres_repo, project["id"], "viewer")
    settings = _settings()
    settings["preprocessing"].update({
        "correction_mode": "mean_background",
        "correction_window_size": 5,
        "min_field_value": 1,
        "max_field_value": 255,
    })

    response = _client(postgres_repo).post(
        "/v2/explorer/processing-preview",
        headers=viewer,
        json={
            "registered_asset_id": asset_id,
            "frame_index": 0,
            "settings_draft": settings,
            "target_stage": "preprocessing",
        },
    )

    assert response.status_code == 200, response.text
    correction = response.json()["provenance"]["correction_input"]
    assert correction["selection"] == {
        "mode": "centered_window",
        "requested_window_size": 5,
        "actual_start_frame": 0,
        "actual_end_frame": 4,
        "actual_frame_count": 5,
    }
    assert [item["frame_index"] for item in correction["support_frames"]] == [0, 1, 2, 3, 4]
    assert correction["artifact"]["shape"] == [24, 32]

    settings["preprocessing"]["correction_window_size"] = 6
    insufficient = _client(postgres_repo).post(
        "/v2/explorer/processing-preview",
        headers=viewer,
        json={
            "registered_asset_id": asset_id,
            "frame_index": 0,
            "settings_draft": settings,
            "target_stage": "preprocessing",
        },
    )
    assert insufficient.status_code == 422
    assert "fewer than the requested correction window" in insufficient.json()["detail"]
