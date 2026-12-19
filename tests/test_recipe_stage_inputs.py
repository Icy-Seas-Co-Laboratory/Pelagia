"""Regression coverage for cross-preset recipe-prefix reuse."""

from __future__ import annotations

import numpy as np
import pytest

from Pelagia.processing.memory_recipe import execute_in_memory_recipe
from Pelagia.processing.recipe_fingerprints import stage_operation_keys


def test_v2b_source_changes_invalidate_processing_implementation(monkeypatch):
    from pathlib import Path
    from Pelagia.processing.recipe_fingerprints import processing_implementation_digest

    read_bytes = Path.read_bytes
    processing_implementation_digest.cache_clear()
    try:
        baseline = processing_implementation_digest()
        with monkeypatch.context() as patch:
            def changed_source(path):
                value = read_bytes(path)
                return value + b'\n# changed v2b implementation\n' if path.name == 'heuristic_refinement_v2b.py' else value
            patch.setattr(Path, 'read_bytes', changed_source)
            processing_implementation_digest.cache_clear()
            assert processing_implementation_digest() != baseline
    finally:
        processing_implementation_digest.cache_clear()
from Pelagia.services.processing_recipe_io import _recipe_hash, execute_frame_recipe, plan_frame_recipe
from Pelagia.services.recipe_stage_inputs import RecipeStageInputError, load_checkpoint_prefix, product_keys_for_stage
from test_processing_recipe_io_integration import _claim_recipe_job, _environment, _execution_source_metadata, _settings
from test_postgres import postgres_repo  # noqa: F401 -- shared isolated PostgreSQL fixture


def _policy() -> dict[str, object]:
    return {
        "project_id": "project-1",
        "frame": {"encoding": "jpg", "quality": 90},
        "small_roi": {"encoding": "jpg", "quality": 90},
        "large_roi": {"encoding": "jpg", "quality": 90},
        "large_roi_min_pixels": 1024,
        "mask": {"encoding": "zstd", "quality": None},
        "auxiliary": {"encoding": "zstd", "quality": None},
    }


def test_stage_keys_are_chained_and_exclude_downstream_settings():
    settings = _settings()
    settings["ml_evidence"] = {
        "enabled": True, "model_ref": "oracle:a", "model_fingerprint_sha256": "a" * 64,
    }
    initial = stage_operation_keys(
        source_binding={"checksum": "sha256:source", "acquisition": {"polarity": "bright"}},
        settings=settings, storage_policy=_policy(), implementation_digest="1" * 64,
    )
    changed_ml = {**settings, "ml_evidence": {**settings["ml_evidence"], "model_ref": "oracle:b"}}
    ml_keys = stage_operation_keys(
        source_binding={"checksum": "sha256:source", "acquisition": {"polarity": "bright"}},
        settings=changed_ml, storage_policy=_policy(), implementation_digest="1" * 64,
    )
    assert initial["source"] == ml_keys["source"]
    assert initial["preprocessing"] == ml_keys["preprocessing"]
    assert initial["segmentation"] == ml_keys["segmentation"]
    assert initial["roi_refinement"] == ml_keys["roi_refinement"]
    assert initial["ml_evidence"] != ml_keys["ml_evidence"]

    changed_segmentation = {**settings, "segmentation": {**settings["segmentation"], "manual_threshold": 101}}
    segmentation_keys = stage_operation_keys(
        source_binding={"checksum": "sha256:source", "acquisition": {"polarity": "bright"}},
        settings=changed_segmentation, storage_policy=_policy(), implementation_digest="1" * 64,
    )
    assert initial["preprocessing"] == segmentation_keys["preprocessing"]
    assert initial["segmentation"] != segmentation_keys["segmentation"]
    assert initial["roi_refinement"] != segmentation_keys["roi_refinement"]
    assert initial["analysis"] == initial["roi_refinement"]

    changed_implementation = stage_operation_keys(
        source_binding={"checksum": "sha256:source", "acquisition": {"polarity": "bright"}},
        settings=settings, storage_policy=_policy(), implementation_digest="2" * 64,
    )
    assert initial["preprocessing"] != changed_implementation["preprocessing"]


def test_checkpoint_prefix_reads_original_source_and_candidate_arrays(postgres_repo):
    environment = _environment(postgres_repo)
    settings = _settings()
    settings["preprocessing"].update({
        "crop_enabled": True, "crop_x": 4, "crop_y": 5, "crop_w": 28, "crop_h": 20,
    })
    manifest = plan_frame_recipe(environment.context, environment.project_id, str(environment.frame["id"]), settings)
    checkpoint = execute_frame_recipe(
        environment.context, environment.project_id, manifest,
        _claim_recipe_job(postgres_repo, environment),
    )
    loaded = load_checkpoint_prefix(environment.context, environment.project_id, checkpoint, "segmentation")

    np.testing.assert_array_equal(loaded.source, environment.source)
    assert loaded.source.shape != loaded.preprocessed.shape
    assert loaded.threshold_mask is None
    assert loaded.augmented_mask is None
    assert len(loaded.candidates) == 1
    assert loaded.candidates[0].transient_roi is not None
    assert loaded.candidates[0].transient_mask is not None
    needed = product_keys_for_stage(
        "segmentation", {item["product_key"]: item for item in checkpoint["products"]},
    )
    assert "preprocessed" in needed
    assert "threshold_mask" not in needed
    assert "augmented_mask" not in needed
    assert any(key.startswith("candidate/") and key.endswith("/image") for key in needed)
    assert any(key.startswith("candidate/") and key.endswith("/mask") for key in needed)

    resumed = execute_in_memory_recipe(
        environment.source, settings, source_metadata=_execution_source_metadata(environment),
        reuse_segmentation=loaded,
    )
    assert len(resumed.refinements) == len(loaded.candidates)


def test_legacy_checkpoint_masks_remain_readable_for_prefix_reuse(postgres_repo):
    environment = _environment(postgres_repo)
    manifest = plan_frame_recipe(
        environment.context, environment.project_id, str(environment.frame["id"]), _settings(),
    )
    # This is the exact pre-retention-profile serialization used by published
    # checkpoints.  It must still select legacy mask retention when retried.
    legacy = {
        **manifest,
        "storage_policy": {
            key: value
            for key, value in manifest["storage_policy"].items()
            if key != "recipe_product_retention"
        },
    }
    legacy["recipe_hash"] = _recipe_hash({
        key: value for key, value in legacy.items() if key != "recipe_hash"
    })
    claimed = _claim_recipe_job(postgres_repo, environment)
    checkpoint = execute_frame_recipe(
        environment.context, environment.project_id, legacy, claimed,
    )

    loaded = load_checkpoint_prefix(
        environment.context, environment.project_id, checkpoint, "segmentation",
    )

    assert loaded.threshold_mask is not None
    assert loaded.augmented_mask is not None

    # A retry of a legacy frozen manifest must match the already-published
    # document byte-for-byte; rehydration must not add a retention field and
    # thereby change its publication fingerprint.
    replay = execute_frame_recipe(
        environment.context, environment.project_id, legacy, claimed,
    )
    assert replay["id"] == checkpoint["id"]
    assert replay["publication_fingerprint"] == checkpoint["publication_fingerprint"]
    assert replay["storage_policy"] == legacy["storage_policy"]


def test_checkpoint_prefix_rejects_missing_source_hash(postgres_repo):
    environment = _environment(postgres_repo)
    manifest = plan_frame_recipe(environment.context, environment.project_id, str(environment.frame["id"]), _settings())
    checkpoint = execute_frame_recipe(
        environment.context, environment.project_id, manifest,
        _claim_recipe_job(postgres_repo, environment),
    )
    checkpoint["input_binding"] = {
        **checkpoint["input_binding"], "source_metadata": {},
    }
    with pytest.raises(RecipeStageInputError, match="source payload hash"):
        load_checkpoint_prefix(environment.context, environment.project_id, checkpoint, "preprocessing")


def test_stage_keys_preserve_numeric_meaning_across_browser_json_roundtrip():
    source = {'checksum': 'sha256:source', 'scientific_metadata': {'source_foreground_polarity': 'dark'}}
    settings = _settings()
    settings['roi_refinement'].update({'v2_threshold_step': 4.0, 'v3_boundary_weight': 3.0})
    browser = {**settings, 'roi_refinement': {**settings['roi_refinement'], 'v2_threshold_step': 4, 'v3_boundary_weight': 3}}
    first = stage_operation_keys(source_binding=source, settings=settings, storage_policy=_policy(), implementation_digest='1' * 64)
    second = stage_operation_keys(source_binding=source, settings=browser, storage_policy=_policy(), implementation_digest='1' * 64)
    assert first == second
    changed = {**browser, 'roi_refinement': {**browser['roi_refinement'], 'v2_threshold_step': 4.001}}
    assert stage_operation_keys(source_binding=source, settings=changed, storage_policy=_policy(), implementation_digest='1' * 64)['roi_refinement'] != first['roi_refinement']
