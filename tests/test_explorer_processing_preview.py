"""Bounded, storage-free Explorer recipe preview tests."""

from __future__ import annotations

import base64
import time
import os
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import cv2
import numpy as np
import pytest

from Pelagia.domain import DetectionRecord
from Pelagia.services import explorer_processing_preview
from Pelagia.services import explorer_preview_worker
from Pelagia.services.explorer_processing_preview import (
    AuthorizedExplorerCorrectionInput,
    ExplorerPreviewBusy,
    ExplorerProcessingPreviewService,
)
from Pelagia.services.explorer_ram_runtime import explorer_ram_runtime
from Pelagia.services.source_explorer_preview import ResolvedExplorerSource
from Pelagia.processing.detection_refinement import (
    DetectionRefinementResult,
    identity_refine_detections,
)
from Pelagia.services.explorer_preview_worker import (
    _RenderBudget,
    _refinement_population,
    _refinement_view,
)


def _source(tmp_path: Path) -> ResolvedExplorerSource:
    image = np.zeros((24, 32), dtype=np.uint8)
    image[6:16, 8:22] = 20
    path = tmp_path / "registered.png"
    assert cv2.imwrite(str(path), image)
    return ResolvedExplorerSource(
        path=path,
        asset={
            "id": str(uuid4()), "filename": path.name, "kind": "image",
            "checksum": "sha256:" + "0" * 64, "size_bytes": path.stat().st_size,
            "metadata": {
                "source_scan_mode": "area_scan",
                "source_foreground_polarity": "dark",
            },
        },
        frame_index=0,
    )


def _settings() -> dict:
    return {
        "preprocessing": {
            "correction_mode": "none", "apply_mask": False, "crop_enabled": False,
        },
        "segmentation": {
            "threshold_method": "manual", "manual_threshold": 100,
            "roi_assembly_method": "connected_components", "roi_assembly_connectivity": 8,
            "padding": 0,
        },
    }


def _complete(process):
    deadline = time.monotonic() + 12
    while True:
        value = process.poll()
        if value is not None:
            return value
        if time.monotonic() > deadline:
            process.cancel()
            pytest.fail("Explorer preview child exceeded its test deadline.")
        time.sleep(0.02)


def _decode_data_url(value: str, *, unchanged: bool = False) -> np.ndarray:
    payload = base64.b64decode(value.split(",", 1)[1])
    flag = cv2.IMREAD_UNCHANGED if unchanged else cv2.IMREAD_GRAYSCALE
    decoded = cv2.imdecode(np.frombuffer(payload, dtype=np.uint8), flag)
    assert decoded is not None
    return decoded


def test_preview_runs_source_decode_and_real_recipe_only_in_bounded_child(tmp_path):
    source = _source(tmp_path)
    before = source.path.read_bytes()

    result = _complete(ExplorerProcessingPreviewService().start(
        source=source, settings=_settings(), provenance={"draft": False},
    ))

    assert source.path.read_bytes() == before
    assert result["source"]["registered_asset_id"] == source.asset["id"]
    assert "path" not in repr(result)
    assert result["preview"]["counts"]["recorded_detection_count"] >= 1
    stages = {stage["id"]: stage for stage in result["preview"]["stages"]}
    assert stages["source"]["coordinate_space"] == "source_pixels"
    assert stages["preprocessed"]["coordinate_space"] == "processed_frame_pixels_with_source_origin"
    assert stages["preprocessed"]["width_px"] == 32
    assert stages["preprocessed"]["height_px"] == 24
    assert stages["threshold_mask"]["image_data_url"].startswith("data:image/png;base64,")
    assert result["preview"]["candidates"]
    assert result["preview"]["candidates"][0]["coordinate_space"] == "processed_frame_pixels_with_source_origin"


def test_preview_refuses_admission_when_memory_is_unavailable(tmp_path, monkeypatch):
    source = _source(tmp_path)
    monkeypatch.setattr(
        explorer_processing_preview,
        "available_memory",
        lambda: SimpleNamespace(available_bytes=explorer_processing_preview.MIN_AVAILABLE_BYTES - 1),
    )

    with pytest.raises(ExplorerPreviewBusy, match="available memory"):
        ExplorerProcessingPreviewService().start(source=source, settings=_settings(), provenance={})


def test_segmentation_frame_bundle_keeps_registered_pixels_masks_and_geometry_without_crop_renditions(tmp_path):
    source = _source(tmp_path)
    result = _complete(ExplorerProcessingPreviewService().start(
        source=source, settings=_settings(), provenance={},
        target_stage="segmentation", target_product="segmentation_frame",
    ))
    stages = {stage["id"]: stage for stage in result["preview"]["stages"]}
    assert set(stages) == {"preprocessed", "threshold_mask", "augmented_mask"}
    assert all(stage["available"] and stage["width_px"] == 32 and stage["height_px"] == 24 for stage in stages.values())
    candidates = result["preview"]["candidates"]
    assert len(candidates) == result["preview"]["counts"]["recorded_detection_count"] > 0
    assert all("roi_data_url" not in item and "mask_data_url" not in item for item in candidates)
    assert candidates[0]["bbox"]["w"] > 0


def test_explorer_normalizes_complementary_field_polarities_before_augmentation(tmp_path):
    dark_field = np.full((24, 28), 10, dtype=np.uint8)
    dark_field[8:16, 10:18] = 220
    light_field = np.iinfo(np.uint8).max - dark_field

    def source(name: str, image: np.ndarray, polarity: str) -> ResolvedExplorerSource:
        path = tmp_path / name
        assert cv2.imwrite(str(path), image)
        return ResolvedExplorerSource(
            path=path,
            asset={
                "id": str(uuid4()), "filename": name, "kind": "image",
                "checksum": "sha256:" + ("1" if polarity == "bright" else "2") * 64,
                "size_bytes": path.stat().st_size,
                "metadata": {
                    "source_scan_mode": "area_scan",
                    "source_foreground_polarity": polarity,
                },
            },
            frame_index=0,
        )

    settings = _settings()
    settings["segmentation"]["mask_augmentation_layers"] = [{
        "id": "grow", "operation": "dilate", "enabled": True,
        "parameters": {"kernel_w": 3, "kernel_h": 3, "iterations": 1},
    }]
    dark_result = _complete(ExplorerProcessingPreviewService().start(
        source=source("dark-field.png", dark_field, "bright"),
        settings=settings, provenance={}, target_stage="segmentation",
        target_product="segmentation_frame",
    ))
    light_result = _complete(ExplorerProcessingPreviewService().start(
        source=source("light-field.png", light_field, "dark"),
        settings=settings, provenance={}, target_stage="segmentation",
        target_product="segmentation_frame",
    ))

    dark_stages = {item["id"]: item["image_data_url"] for item in dark_result["preview"]["stages"]}
    light_stages = {item["id"]: item["image_data_url"] for item in light_result["preview"]["stages"]}
    assert dark_stages == light_stages
    assert dark_result["preview"]["counts"] == light_result["preview"]["counts"]
    assert dark_result["preview"]["candidates"] == light_result["preview"]["candidates"]
    assert dark_result["preview"]["effective_preprocessing"]["intensity_inverted"] is False
    assert light_result["preview"]["effective_preprocessing"]["intensity_inverted"] is True
    counts = dark_result["preview"]["counts"]
    assert counts["augmented_foreground_pixels"] > counts["threshold_foreground_pixels"]


def test_preview_refuses_unbound_correction_artifacts_in_child(tmp_path):
    source = _source(tmp_path)
    settings = _settings()
    settings["preprocessing"] = {
        "correction_mode": "mean_background", "apply_mask": False, "crop_enabled": False,
        "min_field_value": 1,
    }
    process = ExplorerProcessingPreviewService().start(source=source, settings=settings, provenance={})
    with pytest.raises(Exception, match="correction artifact"):
        _complete(process)


def test_session_generates_reuses_and_invalidates_explicit_mean_background(tmp_path):
    source = _source(tmp_path)
    support_path = tmp_path / "support.bmp"
    assert cv2.imwrite(str(support_path), np.full((24, 32), 10, dtype=np.uint8))
    support = ResolvedExplorerSource(
        path=support_path,
        asset={
            "id": str(uuid4()), "filename": support_path.name, "kind": "image",
            "checksum": "sha256:" + "1" * 64,
            "size_bytes": support_path.stat().st_size,
            "metadata": {
                "source_scan_mode": "area_scan",
                "source_foreground_polarity": "dark",
            },
        },
        frame_index=0,
    )
    correction = AuthorizedExplorerCorrectionInput(
        method="mean_background",
        support_sources=(support,), expectations=({},),
    )
    settings = _settings()
    settings["preprocessing"] = {
        "correction_mode": "mean_background", "apply_mask": False,
        "crop_enabled": False, "min_field_value": 1, "max_field_value": 255,
    }
    scope = {
        "authority_id": "test-correction-app", "user_id": "scientist",
        "project_id": str(uuid4()), "preview_session_id": "correction-cache",
    }
    service = ExplorerProcessingPreviewService()
    first_process = service.start(
        source=source, settings=settings, provenance={},
        correction_input=correction, **scope,
    )
    first = _complete(first_process)
    assert first["reuse"]["correction"] is False
    assert first["correction_input"]["algorithm"] == {
        "name": "arithmetic_mean_background",
        "version": "production_mean_field_v1",
        "source_frame_count": 1,
    }
    assert first["correction_input"]["artifact"]["shape"] == [24, 32]
    assert first["correction_input"]["support_frames"][0]["registered_asset_id"] == support.asset["id"]
    assert len(first["correction_input"]["support_frames"][0]["source_array_hash"]) == 64

    second_process = service.start(
        source=source, settings=settings, provenance={},
        correction_input=correction, **scope,
    )
    second = _complete(second_process)
    assert second["reuse"]["correction"] is True
    assert second["reuse"]["preprocessing"] is True

    # BMP keeps a fixed file size, so this exercises the observed revision and
    # decoded-pixel identities rather than registration-size rejection.
    assert cv2.imwrite(str(support_path), np.full((24, 32), 20, dtype=np.uint8))
    os.utime(support_path, ns=(support_path.stat().st_atime_ns, support_path.stat().st_mtime_ns + 1_000_000))
    third_process = service.start(
        source=source, settings=settings, provenance={},
        correction_input=correction, **scope,
    )
    third = _complete(third_process)
    assert third["reuse"]["correction"] is False
    assert third["reuse"]["preprocessing"] is False
    assert third["reuse"]["operation_keys"]["correction"] != second["reuse"]["operation_keys"]["correction"]
    explorer_ram_runtime.evict(third_process._session_worker)


def test_preview_generates_production_flatfield_profile_from_explicit_frame(tmp_path):
    source = _source(tmp_path)
    settings = _settings()
    settings["preprocessing"] = {
        "correction_mode": "flatfield_profile", "apply_mask": False,
        "crop_enabled": False, "min_field_value": 1, "max_field_value": 255,
    }
    correction = AuthorizedExplorerCorrectionInput(
        method="flatfield_profile",
        support_sources=(source,), expectations=({},), flatfield_axis=0,
    )
    result = _complete(ExplorerProcessingPreviewService().start(
        source=source, settings=settings, provenance={}, correction_input=correction,
    ))

    binding = result["correction_input"]
    assert binding["algorithm"]["name"] == "axis_arithmetic_mean_profile"
    assert binding["algorithm"]["flatfield_axis"] == 0
    assert binding["artifact"]["shape"] == [32]
    assert result["preview"]["effective_preprocessing"]["correction_kind"] == "flatfield_profile"


def test_correction_cache_revalidates_new_target_dtype_before_reuse(tmp_path):
    source = _source(tmp_path)
    support_path = tmp_path / "dtype-support.png"
    assert cv2.imwrite(str(support_path), np.full((24, 32), 10, dtype=np.uint8))
    support = ResolvedExplorerSource(
        path=support_path,
        asset={
            "id": str(uuid4()), "filename": support_path.name, "kind": "image",
            "checksum": "sha256:" + "2" * 64, "size_bytes": support_path.stat().st_size,
            "metadata": {"source_scan_mode": "area_scan", "source_foreground_polarity": "dark"},
        },
        frame_index=0,
    )
    correction = AuthorizedExplorerCorrectionInput(
        method="mean_background", support_sources=(support,), expectations=({},),
    )
    settings = _settings()
    settings["preprocessing"] = {
        "correction_mode": "mean_background", "apply_mask": False,
        "crop_enabled": False, "min_field_value": 1, "max_field_value": 65535,
    }
    scope = {
        "authority_id": "test-correction-dtype", "user_id": "scientist",
        "project_id": str(uuid4()), "preview_session_id": "correction-dtype-cache",
    }
    first_process = ExplorerProcessingPreviewService().start(
        source=source, settings=settings, provenance={}, correction_input=correction, **scope,
    )
    _complete(first_process)

    target_path = tmp_path / "uint16-target.png"
    assert cv2.imwrite(str(target_path), np.full((24, 32), 1_000, dtype=np.uint16))
    uint16_source = ResolvedExplorerSource(
        path=target_path,
        asset={
            "id": str(uuid4()), "filename": target_path.name, "kind": "image",
            "checksum": "sha256:" + "3" * 64, "size_bytes": target_path.stat().st_size,
            "metadata": {"source_scan_mode": "area_scan", "source_foreground_polarity": "dark"},
        },
        frame_index=0,
    )
    changed_process = ExplorerProcessingPreviewService().start(
        source=uint16_source, settings=settings, provenance={}, correction_input=correction, **scope,
    )
    with pytest.raises(Exception, match="same decoded dtype"):
        _complete(changed_process)


def test_preview_returns_production_refinement_and_crop_safe_coordinates(tmp_path):
    source = _source(tmp_path)
    settings = _settings()
    settings["preprocessing"].update({
        "crop_enabled": True, "crop_x": 4, "crop_y": 3, "crop_w": 24, "crop_h": 18,
    })
    settings["roi_refinement"] = {"method": "identity", "allow_frame_expansion": False}

    result = _complete(ExplorerProcessingPreviewService().start(
        source=source, settings=settings, provenance={},
    ))

    preview = result["preview"]
    assert preview["coordinate_system"]["origin_in_source_pixels"] == {"x": 4, "y": 3}
    stages = {stage["id"]: stage for stage in preview["stages"]}
    assert stages["preprocessed"]["width_px"] == 24
    assert stages["preprocessed"]["height_px"] == 18
    assert stages["refined_mask"]["coordinate_space"] == "processed_frame_pixels_with_source_origin"
    assert stages["refined_mask"]["image_data_url"].startswith("data:image/png;base64,")
    assert preview["counts"]["refined_detection_count"] == len(preview["refinements"])
    assert "roi_refinement" in preview["timings_ms"]
    refinement = preview["refinements"][0]
    candidate_ids = {candidate["candidate_id"] for candidate in preview["candidates"]}
    assert refinement["candidate_id"] in candidate_ids
    assert refinement["refinement_id"] == f"refinement:{refinement['candidate_id']}"
    matching_candidate = next(
        item for item in preview["candidates"]
        if item["candidate_id"] == refinement["candidate_id"]
    )
    assert refinement["roi_index"] == matching_candidate["roi_index"]
    assert refinement["method"] == "identity"
    assert refinement["coordinate_space"] == "processed_frame_pixels_with_source_origin"
    # These are source-frame xywh records.  Consumers place crop-local PNGs
    # at crop_bbox minus this non-zero processed-frame origin.
    for bbox in (refinement["bbox"], refinement["crop_bbox"]):
        assert bbox["x"] >= 4 and bbox["y"] >= 3
        assert bbox["x"] + bbox["w"] <= 28
        assert bbox["y"] + bbox["h"] <= 21
    assert refinement["mask_data_url"].startswith("data:image/png;base64,")
    assert refinement["candidate_mask_data_url"].startswith("data:image/png;base64,")
    assert refinement["change_overlay_data_url"].startswith("data:image/png;base64,")
    assert refinement["mask_change"]["baseline_kind"] == "primary_candidate_mask"
    assert refinement["mask_change"]["added_pixels"] == 0
    assert refinement["mask_change"]["removed_pixels"] == 0
    assert refinement["mask_change"]["unchanged_foreground_pixels"] > 0
    assert not np.any(_decode_data_url(refinement["change_overlay_data_url"], unchanged=True)[..., 3])
    assert refinement["relationships"]["component_evidence_kind"] == "within_roi_component_counts_not_lineage"
    assert preview["refinement_population"] == {
        "candidate_count": len(preview["candidates"]),
        "returned_refinement_count": len(preview["refinements"]),
        "synthetic_refinement_count": 0,
        "recorded_consumed_candidate_count": 0,
        "unresolved_candidate_count": 0,
        "unresolved_candidate_ids": [],
        "status": "complete",
    }


def test_refinement_view_aligns_candidate_support_and_exposes_exact_change_and_lineage():
    detection = SimpleNamespace(
        id="candidate-primary", frame_id="frame-1", roi_index=7,
        bbox_x=10, bbox_y=10, bbox_w=2, bbox_h=2,
        crop_bbox_x=10, crop_bbox_y=10, crop_bbox_w=2, crop_bbox_h=2,
        metadata={"split_from_candidate_detection_id": "candidate-parent"},
    )
    candidate = np.full((2, 2), 255, dtype=np.uint8)
    refined = np.zeros((4, 4), dtype=np.uint8)
    refined[1:3, 1:3] = 255
    refined[2, 2] = 0  # one primary-candidate pixel was removed
    refined[0, 0] = 255  # one pixel was added outside the primary support
    result = DetectionRefinementResult(
        candidate_detection=detection,
        roi=np.arange(16, dtype=np.uint8).reshape(4, 4),
        candidate_mask=candidate,
        refined_mask=refined,
        crop_bbox=(9, 9, 4, 4),
        bbox=(9, 9, 4, 4),
        method="test",
        metadata={
            "split_merge_assessment": {
                "candidate_component_count": 1, "refined_component_count": 2,
                "candidate_pixels": 4, "refined_pixels": 4,
            },
            "residual_generation": 1,
            "residual_component_index": 2,
            "residual_discovery_children": [{"candidate_detection_id": "candidate-child"}],
            "overlap_reconciliation_action": "kept",
            "overlap_reconciliation_consumed": [{
                "candidate_detection_id": "candidate-merged", "iou": 0.75,
            }],
        },
    )

    view = _refinement_view(result, budget=_RenderBudget(10 * 1024 * 1024))

    assert view["candidate_id"] == "candidate-primary"
    assert view["candidate_crop_bbox"] == {"x": 10, "y": 10, "w": 2, "h": 2}
    assert view["mask_change"] == {
        "baseline_kind": "primary_candidate_mask",
        "candidate_pixels": 4, "refined_pixels": 4,
        "added_pixels": 1, "removed_pixels": 1,
        "unchanged_foreground_pixels": 3,
    }
    aligned = _decode_data_url(view["candidate_mask_data_url"])
    assert aligned.shape == (4, 4)
    assert np.count_nonzero(aligned) == 4
    assert np.all(aligned[1:3, 1:3] == 255)
    overlay = _decode_data_url(view["change_overlay_data_url"], unchanged=True)
    assert overlay.shape == (4, 4, 4)
    assert tuple(overlay[0, 0]) == (0, 255, 0, 255)  # BGRA bytes render opaque green
    assert tuple(overlay[2, 2]) == (0, 0, 255, 255)  # BGRA bytes render opaque red
    assert tuple(overlay[1, 1]) == (0, 0, 0, 0)
    relationships = view["relationships"]
    assert relationships["split_parent_candidate_id"] == "candidate-parent"
    assert relationships["split_child_candidate_ids"] == ["candidate-child"]
    assert relationships["split_relationship_kind"] == "recorded_residual_discovery"
    assert relationships["merged_candidate_ids"] == ["candidate-merged"]
    assert relationships["merge_relationship_kind"] == "recorded_overlap_reconciliation_consumption"
    assert relationships["candidate_component_count"] == 1
    assert relationships["refined_component_count"] == 2
    assert relationships["component_evidence_kind"] == "within_roi_component_counts_not_lineage"


def test_refinement_view_prioritizes_primary_roi_before_optional_masks(monkeypatch):
    detection = SimpleNamespace(
        id="candidate-budget", frame_id="frame-1", roi_index=1,
        bbox_x=0, bbox_y=0, bbox_w=2, bbox_h=2,
        crop_bbox_x=0, crop_bbox_y=0, crop_bbox_w=2, crop_bbox_h=2,
        metadata={},
    )
    roi = np.arange(4, dtype=np.uint8).reshape(2, 2)
    candidate = np.full((2, 2), 255, dtype=np.uint8)
    result = DetectionRefinementResult(
        candidate_detection=detection, roi=roi,
        candidate_mask=candidate, refined_mask=candidate.copy(),
        crop_bbox=(0, 0, 2, 2), bbox=(0, 0, 2, 2), method="identity",
        metadata={"split_merge_assessment": {
            "candidate_component_count": 1, "refined_component_count": 1,
        }},
    )
    calls: list[str] = []

    def bounded_renderer(array, *, maximum_bytes, budget):
        del maximum_bytes
        value = np.asarray(array)
        label = (
            "roi" if array is roi else
            "change" if value.ndim == 3 and value.shape[2] == 4 else
            "refined" if array is result.refined_mask else
            "candidate"
        )
        calls.append(label)
        return f"data:{label}" if budget.reserve(1) else None

    monkeypatch.setattr(explorer_preview_worker, "_png_data_url", bounded_renderer)
    view = _refinement_view(result, budget=_RenderBudget(1))

    assert calls == ["roi", "change", "candidate", "refined"]
    assert view["roi_data_url"] == "data:roi"
    assert view["change_overlay_presentation_reason"] == "render_budget_or_dtype_unsupported"
    assert view["candidate_mask_presentation_reason"] == "render_budget_or_dtype_unsupported"
    assert view["mask_presentation_reason"] == "render_budget_or_dtype_unsupported"


def test_refinement_population_records_consumed_and_synthetic_results_without_hiding_dropouts():
    def candidate(candidate_id: str, roi_index: int):
        return SimpleNamespace(
            id=candidate_id, frame_id="frame-1", roi_index=roi_index, metadata={},
        )

    primary, consumed, dropped = candidate("candidate-a", 1), candidate("candidate-b", 2), candidate("candidate-c", 3)
    synthetic = candidate("candidate-a:residual:1:1", 1101)
    refinements = [
        SimpleNamespace(candidate_detection=primary, metadata={
            "overlap_reconciliation_consumed": [{"candidate_detection_id": "candidate-b"}],
        }),
        SimpleNamespace(candidate_detection=synthetic, metadata={
            "synthetic_candidate": True,
            "split_from_candidate_detection_id": "candidate-a",
        }),
    ]

    assert _refinement_population([primary, consumed, dropped], refinements) == {
        "candidate_count": 3,
        "returned_refinement_count": 2,
        "synthetic_refinement_count": 1,
        "recorded_consumed_candidate_count": 1,
        "unresolved_candidate_count": 1,
        "unresolved_candidate_ids": ["candidate-c"],
        "status": "partial_unresolved",
    }


def test_refinement_product_includes_candidate_identity_without_duplicate_crop_renditions(tmp_path):
    source = _source(tmp_path)
    settings = _settings()
    settings["roi_refinement"] = {"method": "identity", "allow_frame_expansion": False}

    result = _complete(ExplorerProcessingPreviewService().start(
        source=source, settings=settings, provenance={},
        target_stage="roi_refinement", target_product="refinements",
    ))

    candidates = result["preview"]["candidates"]
    refinements = result["preview"]["refinements"]
    assert candidates and refinements
    assert {item["candidate_id"] for item in refinements} <= {
        item["candidate_id"] for item in candidates
    }
    assert all("roi_data_url" not in item and "mask_data_url" not in item for item in candidates)
    assert result["preview"]["refinement_population"]["candidate_count"] == len(candidates)


def test_refinement_view_serializes_production_recorded_reconciliation_lineage():
    roi = np.full((4, 4), 20, dtype=np.uint8)
    mask = np.full((4, 4), 255, dtype=np.uint8)

    def detection(identifier: str, roi_index: int) -> DetectionRecord:
        return DetectionRecord(
            id=identifier, run_id="run-1", frame_id="frame-1", roi_index=roi_index,
            bbox_x=0, bbox_y=0, bbox_w=4, bbox_h=4,
            crop_bbox_x=0, crop_bbox_y=0, crop_bbox_w=4, crop_bbox_h=4,
            area=16, perimeter=16, major_axis_length=4, minor_axis_length=4,
            min_gray_value=20, mean_gray_value=20,
            roi_payload=roi.tobytes(order="C"), mask_payload=mask.tobytes(order="C"),
            roi_encoding="raw", roi_format="raw_ndarray_c_order",
            roi_dtype=str(roi.dtype), roi_shape=list(roi.shape),
            mask_encoding="raw", mask_format="raw_ndarray_c_order",
            mask_dtype=str(mask.dtype), mask_shape=list(mask.shape),
        )

    candidates = [detection("keeper", 1), detection("consumed", 2)]
    refinements = identity_refine_detections(candidates)
    assert len(refinements) == 1

    view = _refinement_view(refinements[0], budget=_RenderBudget(10 * 1024 * 1024))
    assert view["candidate_id"] == "keeper"
    assert view["relationships"]["merged_candidate_ids"] == ["consumed"]
    assert view["relationships"]["merge_relationship_kind"] == "recorded_overlap_reconciliation_consumption"
    assert view["relationships"]["recorded_merge_evidence"][0]["candidate_detection_id"] == "consumed"
    assert _refinement_population(candidates, refinements)["status"] == "complete"


def test_preview_cancel_releases_capacity_and_reaps_child(tmp_path):
    source = _source(tmp_path)
    process = ExplorerProcessingPreviewService().start(source=source, settings=_settings(), provenance={})
    process.cancel()
    assert process.process.poll() is not None

    # A cancellation must not strand the shared bounded execution slot.
    retry = ExplorerProcessingPreviewService().start(source=source, settings=_settings(), provenance={})
    _complete(retry)


def test_preview_cancel_is_safe_after_child_exits_but_before_route_cleanup(tmp_path):
    source = _source(tmp_path)
    process = ExplorerProcessingPreviewService().start(source=source, settings=_settings(), provenance={})
    _complete(process)

    # Route cleanup calls cancel unconditionally so an exited child/closed
    # stdin cannot turn a successful response into a cleanup failure.
    process.cancel()
    assert process.process.poll() is not None


def test_preview_transport_guard_kills_child_when_stdout_exceeds_parent_bound(tmp_path, monkeypatch):
    source = _source(tmp_path)
    # Keep this unit test tiny while exercising the same parent reader path;
    # the fresh child imports its operational 64 MiB default independently.
    monkeypatch.setattr(explorer_processing_preview, "MAX_RESPONSE_BYTES", 1)
    process = ExplorerProcessingPreviewService().start(source=source, settings=_settings(), provenance={})
    deadline = time.monotonic() + 12
    while True:
        try:
            value = process.poll()
        except Exception as exc:
            assert "transport budget" in str(exc)
            break
        if value is not None:
            pytest.fail("Expected the tiny parent transport limit to reject the response.")
        if time.monotonic() > deadline:
            process.cancel()
            pytest.fail("Explorer preview child exceeded its test deadline.")
        time.sleep(0.02)
    assert process.process.poll() is not None


def test_preview_deadline_and_rss_guards_are_observable_and_cleanup(tmp_path, monkeypatch):
    source = _source(tmp_path)
    process = ExplorerProcessingPreviewService().start(source=source, settings=_settings(), provenance={})
    monkeypatch.setattr(explorer_processing_preview, "WALL_CLOCK_SECONDS", 0)
    assert process.deadline_exceeded()

    class _MemoryInfo:
        rss = explorer_processing_preview.MAX_CHILD_RSS_BYTES + 1

    monkeypatch.setattr(
        explorer_processing_preview.psutil, "Process",
        lambda _pid: SimpleNamespace(memory_info=lambda: _MemoryInfo()),
    )
    assert process.rss_exceeded()
    process.cancel()
    assert process.process.poll() is not None


def test_session_worker_reuses_exact_upstream_operations_and_reports_topology(tmp_path):
    source = _source(tmp_path)
    service = ExplorerProcessingPreviewService()
    scope = {
        "authority_id": "test-app-a",
        "user_id": "scientist-a", "project_id": str(uuid4()),
        "preview_session_id": "develop-session-a",
    }
    first_process = service.start(
        source=source, settings=_settings(), provenance={}, **scope,
    )
    first = _complete(first_process)
    assert first["reuse"]["cache_status"] == "cold"
    assert first["reuse"]["source"] is False
    assert first["reuse"]["topology"] == "api_process_local_worker_owned"

    changed = _settings()
    changed["segmentation"]["manual_threshold"] = 80
    second_process = service.start(source=source, settings=changed, provenance={}, **scope)
    second = _complete(second_process)
    assert second["reuse"]["source"] is True
    assert second["reuse"]["preprocessing"] is True
    assert second["reuse"]["segmentation"] is False

    third_process = service.start(source=source, settings=changed, provenance={}, **scope)
    third = _complete(third_process)
    assert third["reuse"]["segmentation"] is True
    assert third["reuse"]["operation_keys"]["preprocessing"] == second["reuse"]["operation_keys"]["preprocessing"]
    assert third["reuse"]["operation_keys"]["segmentation"] == second["reuse"]["operation_keys"]["segmentation"]
    explorer_ram_runtime.evict(third_process._session_worker)


def test_upstream_stage_navigation_preserves_deepest_coherent_chain(tmp_path):
    source = _source(tmp_path)
    settings = _settings()
    settings["roi_refinement"] = {"method": "identity", "allow_frame_expansion": False}
    scope = {
        "authority_id": "test-app-navigation", "user_id": "scientist",
        "project_id": str(uuid4()), "preview_session_id": "stage-navigation",
    }
    service = ExplorerProcessingPreviewService()
    full_process = service.start(source=source, settings=settings, provenance={}, **scope)
    full = _complete(full_process)
    assert full_process._session_worker is not None
    full_resident_bytes = full_process._session_worker.resident_bytes

    source_process = service.start(
        source=source, settings=settings, provenance={}, target_stage="source", **scope,
    )
    source_view = _complete(source_process)
    assert source_view["reuse"]["source"] is True
    assert source_view["reuse"]["operation_keys"]["source"] == full["reuse"]["operation_keys"]["source"]
    assert source_process._session_worker is not None
    assert source_process._session_worker.resident_bytes == full_resident_bytes

    preprocessing_process = service.start(
        source=source, settings=settings, provenance={}, target_stage="preprocessing", **scope,
    )
    preprocessing_view = _complete(preprocessing_process)
    assert preprocessing_view["reuse"]["preprocessing"] is True
    assert preprocessing_view["preview"]["candidates"] == []
    assert preprocessing_view["preview"]["refinements"] == []
    assert preprocessing_view["preview"]["counts"] == {}
    assert set(preprocessing_view["preview"]["timings_ms"]) == {"preprocessing"}
    assert {item["id"] for item in preprocessing_view["preview"]["stages"]} == {
        "source", "preprocessed",
    }

    resumed_process = service.start(source=source, settings=settings, provenance={}, **scope)
    resumed = _complete(resumed_process)
    assert resumed["reuse"]["source"] is True
    assert resumed["reuse"]["preprocessing"] is True
    assert resumed["reuse"]["segmentation"] is True
    assert resumed["reuse"]["roi_refinement"] is True
    explorer_ram_runtime.evict(resumed_process._session_worker)


def test_session_worker_error_evicts_unledgered_cache_before_recovery(tmp_path):
    source = _source(tmp_path)
    scope = {
        "authority_id": "test-app-errors", "user_id": "scientist",
        "project_id": str(uuid4()), "preview_session_id": "error-recovery",
    }
    service = ExplorerProcessingPreviewService()
    initial_process = service.start(source=source, settings=_settings(), provenance={}, **scope)
    _complete(initial_process)

    invalid = _settings()
    invalid["preprocessing"] = {
        "correction_mode": "mean_background", "apply_mask": False, "crop_enabled": False,
        "min_field_value": 1,
    }
    failed_process = service.start(source=source, settings=invalid, provenance={}, **scope)
    with pytest.raises(Exception, match="correction artifact"):
        _complete(failed_process)
    assert failed_process.process.poll() is not None

    recovered_process = service.start(source=source, settings=_settings(), provenance={}, **scope)
    recovered = _complete(recovered_process)
    assert recovered["reuse"]["cache_lost"] is True
    assert recovered["reuse"]["cache_status"] == "rehydrated"
    assert recovered["reuse"]["source"] is False
    explorer_ram_runtime.evict(recovered_process._session_worker)


def test_session_cancel_loses_worker_cache_and_never_crosses_user_scope(tmp_path):
    source = _source(tmp_path)
    service = ExplorerProcessingPreviewService()
    common = {
        "authority_id": "test-app-a", "project_id": str(uuid4()),
        "preview_session_id": "same-browser-id",
    }
    cancelled = service.start(
        source=source, settings=_settings(), provenance={}, user_id="user-a", **common,
    )
    cancelled.cancel()
    restarted_process = service.start(
        source=source, settings=_settings(), provenance={}, user_id="user-a", **common,
    )
    restarted = _complete(restarted_process)
    assert restarted["reuse"]["cache_lost"] is True
    assert restarted["reuse"]["cache_status"] == "rehydrated"

    isolated_process = service.start(
        source=source, settings=_settings(), provenance={}, user_id="user-b", **common,
    )
    isolated = _complete(isolated_process)
    assert isolated["reuse"]["cache_status"] == "cold"
    assert isolated["reuse"]["worker_id"] != restarted["reuse"]["worker_id"]
    other_authority_process = service.start(
        source=source, settings=_settings(), provenance={}, user_id="user-a",
        **{**common, "authority_id": "test-app-b"},
    )
    other_authority = _complete(other_authority_process)
    assert other_authority["reuse"]["cache_status"] == "cold"
    assert other_authority["reuse"]["worker_id"] != restarted["reuse"]["worker_id"]
    explorer_ram_runtime.evict(restarted_process._session_worker)
    explorer_ram_runtime.evict(isolated_process._session_worker)
    explorer_ram_runtime.evict(other_authority_process._session_worker)


def test_session_source_snapshot_invalidates_same_size_replacement(tmp_path):
    path = tmp_path / "registered.bmp"
    first_image = np.zeros((20, 24), dtype=np.uint8)
    first_image[4:10, 5:12] = 255
    assert cv2.imwrite(str(path), first_image)
    source = ResolvedExplorerSource(
        path=path,
        asset={
            "id": str(uuid4()), "filename": path.name, "kind": "image",
            "checksum": "sha256:" + "1" * 64, "size_bytes": path.stat().st_size,
            "metadata": {
                "source_scan_mode": "area_scan",
                "source_foreground_polarity": "bright",
            },
        },
        frame_index=0,
    )
    scope = {
        "authority_id": "test-app-a",
        "user_id": "scientist", "project_id": str(uuid4()),
        "preview_session_id": "source-revision-session",
    }
    service = ExplorerProcessingPreviewService()
    first_process = service.start(source=source, settings=_settings(), provenance={}, **scope)
    first = _complete(first_process)

    replacement = np.zeros_like(first_image)
    replacement[12:18, 14:21] = 255
    assert cv2.imwrite(str(path), replacement)
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
    assert path.stat().st_size == source.asset["size_bytes"]
    second_process = service.start(source=source, settings=_settings(), provenance={}, **scope)
    second = _complete(second_process)
    assert second["reuse"]["source"] is False
    assert second["source_array_hash"] != first["source_array_hash"]
    explorer_ram_runtime.evict(second_process._session_worker)


def test_zero_population_is_completed_not_missing_and_candidates_are_not_truncated(tmp_path):
    source = _source(tmp_path)
    empty = _settings()
    empty["segmentation"]["manual_threshold"] = 255
    zero = _complete(ExplorerProcessingPreviewService().start(
        source=source, settings=empty, provenance={},
    ))
    assert zero["preview"]["status"] == "completed_zero"
    assert zero["preview"]["counts"]["recorded_detection_count"] == 0

    image = np.full((80, 80), 255, dtype=np.uint8)
    image[::3, ::3] = 0
    assert cv2.imwrite(str(source.path), image)
    dense = _settings()
    dense["segmentation"].update({
        "manual_threshold": 100, "min_area": 1, "min_perimeter": 0,
        "min_width": 1, "min_height": 1, "min_width_plus_height": 0,
    })
    many = _complete(ExplorerProcessingPreviewService().start(
        source=source, settings=dense, provenance={},
    ))
    assert many["preview"]["counts"]["recorded_detection_count"] > 500
    assert len(many["preview"]["candidates"]) == many["preview"]["counts"]["recorded_detection_count"]


def test_saved_input_expectations_block_silent_source_rebinding(tmp_path):
    from copy import deepcopy
    from Pelagia.services.explorer_processing_preview import ExplorerPreviewError

    source = _source(tmp_path)
    service = ExplorerProcessingPreviewService()
    first = _complete(service.start(source=source, settings=_settings(), provenance={}))
    exact = _complete(service.start(
        source=source, settings=_settings(), provenance={},
        expected_source_array_hash=first['source_array_hash'],
        expected_source_revision=first['source_revision'],
    ))
    assert exact['source_array_hash'] == first['source_array_hash']
    with pytest.raises(ExplorerPreviewError, match='Decoded source pixels differ'):
        _complete(service.start(
            source=source, settings=_settings(), provenance={},
            expected_source_array_hash='0' * 64,
        ))
    changed_revision = deepcopy(first['source_revision'])
    changed_revision['stat']['mtime_ns'] = str(int(changed_revision['stat']['mtime_ns']) + 1)
    with pytest.raises(ExplorerPreviewError, match='source revision differs'):
        _complete(service.start(
            source=source, settings=_settings(), provenance={},
            expected_source_revision=changed_revision,
        ))
