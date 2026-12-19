"""PostgreSQL integration for frozen in-memory recipe execution and publication."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import numpy as np
import pytest

import Pelagia.services.processing_recipe_io as recipe_io
from Pelagia.domain import FrameRecord, PipelineStage
from Pelagia.processing.frame_codec import encode_array_payload
from Pelagia.processing.roi_codec import ROI_IMAGE_FORMAT, ROI_MASK_FORMAT
from Pelagia.processing.memory_recipe import InMemoryCorrectionArtifacts, execute_in_memory_recipe
from Pelagia.processing.detection_refinement import refinement_measurements
from Pelagia.services.context import AppContext
from Pelagia.services.processing_recipe_io import (
    ProcessingRecipeIOError,
    execute_frame_recipe,
    migrate_frame_recipe_input,
    plan_frame_recipe,
    read_recipe_product,
)
from Pelagia.services.scientific_array_io import ScientificArrayIOError
from Pelagia.storage.postgres import RefinementPublicationLeaseLost
from Pelagia.storage.processing_recipe_products import ProcessingRecipeProductRepository
from test_incremental_processing_submissions import _project_with_frames
from test_postgres import postgres_repo  # noqa: F401 -- shared isolated PostgreSQL fixture


class CountingBlobStore:
    def __init__(self, *, fail_writes: bool = False) -> None:
        self.payloads: dict[str, bytes] = {}
        self.reads = 0
        self.writes = 0
        self.fail_writes = fail_writes

    def put_store(self, payload: bytes) -> str:
        self.writes += 1
        if self.fail_writes:
            raise OSError("simulated blob-store failure")
        value = bytes(payload)
        key = hashlib.sha256(value).hexdigest()
        self.payloads[key] = value
        return key

    def get_store(self, key: str) -> bytes:
        self.reads += 1
        return self.payloads[key]


@dataclass(slots=True)
class RecipeEnvironment:
    project_id: str
    asset_id: str
    frame: dict[str, Any]
    source: np.ndarray
    source_store: CountingBlobStore
    output_store: CountingBlobStore
    context: AppContext


def _source_image(*, foreground: bool = True) -> np.ndarray:
    image = np.zeros((32, 40), dtype=np.uint8)
    if foreground:
        image[8:18, 11:25] = 200
    return image


def _settings(*, correction_mode: str = "none", refinement: bool = True) -> dict[str, Any]:
    settings: dict[str, Any] = {
        "preprocessing": {
            "correction_mode": correction_mode,
            "crop_enabled": False,
            "apply_mask": False,
        },
        "segmentation": {
            "threshold_method": "manual",
            "manual_threshold": 100,
            "mask_augmentation_enabled": False,
            "roi_assembly_method": "connected_components",
            "roi_assembly_connectivity": 8,
            "min_area": 1,
            "min_width": 1,
            "min_height": 1,
            "padding": 2,
        },
    }
    if correction_mode != "none":
        settings["preprocessing"].update({
            "min_field_value": 20,
            "max_field_value": 255,
        })
    if refinement:
        settings["roi_refinement"] = {
            "method": "identity",
            "allow_frame_expansion": False,
        }
    return settings


def _environment(
    repository,
    *,
    source: np.ndarray | None = None,
    database_dtype: str | None = None,
    background: np.ndarray | None = None,
    background_metadata: dict[str, Any] | None = None,
    flatfield_profile: np.ndarray | None = None,
    flatfield_axis: int = 0,
    source_scan_mode: str | None = None,
    source_hash_metadata: bool = True,
) -> RecipeEnvironment:
    project_id, asset_id = _project_with_frames(repository, count=1)
    [old_frame] = repository.list_frames(asset_id, project_id=project_id)
    source_value = np.ascontiguousarray(source if source is not None else _source_image())
    source_payload, source_encoding, source_format = encode_array_payload(source_value, "png")
    source_store = CountingBlobStore()
    source_ref = source_store.put_store(source_payload)
    source_metadata = {
        "source_foreground_polarity": "bright",
        "filename": "recipe-fixture.png",
    }
    if source_scan_mode is not None:
        source_metadata["source_scan_mode"] = source_scan_mode
    if source_hash_metadata:
        source_metadata.update({
            "payload_sha256": hashlib.sha256(source_payload).hexdigest(),
            "payload_byte_count": len(source_payload),
        })
    repository.replace_frames(
        str(old_frame["run_id"]),
        [FrameRecord(
            run_id=str(old_frame["run_id"]),
            asset_id=asset_id,
            frame_index=0,
            width=int(source_value.shape[1]),
            height=int(source_value.shape[0]),
            preview_thumbhash=b"recipe-fixture",
            kvstore_hash=source_ref,
            payload_ref=source_ref,
            payload_encoding=source_encoding,
            payload_format=source_format,
            # Deliberately permit the historical spelling to prove that the
            # publication binding preserves the DB value while array I/O uses
            # canonical NumPy dtype.str.
            payload_dtype=database_dtype or source_value.dtype.str,
            payload_shape=list(source_value.shape),
            metadata=source_metadata,
        )],
    )
    [frame] = repository.list_frames(asset_id, project_id=project_id)
    if flatfield_profile is not None:
        profile = np.ascontiguousarray(flatfield_profile, dtype=np.float32)
        with repository.connect() as connection:
            connection.execute(
                f"""UPDATE {repository.schema}.frames
                SET flatfield_profile = %s,
                    flatfield_metadata = %s::jsonb
                WHERE id = %s""",
                (
                    profile.tolist(),
                    json.dumps({
                        "flatfield_axis": int(flatfield_axis),
                        "calibration_revision": "flatfield-v1",
                    }),
                    frame["id"],
                ),
            )
            connection.commit()
        [frame] = repository.list_frames(asset_id, project_id=project_id)
    if background is not None:
        background_value = np.ascontiguousarray(background)
        payload, encoding, format_name = encode_array_payload(background_value, "zstd")
        background_ref = source_store.put_store(payload)
        with repository.connect() as connection:
            connection.execute(
                f"""UPDATE {repository.schema}.frames
                SET background_kvstore_hash = %s,
                    background_payload_ref = %s,
                    background_payload_encoding = %s,
                    background_payload_format = %s,
                    background_payload_dtype = %s,
                    background_payload_shape = %s::jsonb,
                    background_metadata = %s::jsonb
                WHERE id = %s""",
                (
                    background_ref, background_ref, encoding, format_name,
                    background_value.dtype.str, json.dumps(list(background_value.shape)),
                    json.dumps(background_metadata or {
                        "calibration_revision": "background-v1",
                    }),
                    frame["id"],
                ),
            )
            connection.commit()
        [frame] = repository.list_frames(asset_id, project_id=project_id)
    output_store = CountingBlobStore()
    repository.hot_store = output_store
    context = AppContext(
        config=repository.config,
        repository=repository,
        kvstore=source_store,
        hot_storage=output_store,
        active_project_id=project_id,
    )
    return RecipeEnvironment(
        project_id=project_id,
        asset_id=asset_id,
        frame=frame,
        source=source_value,
        source_store=source_store,
        output_store=output_store,
        context=context,
    )


def _claim_recipe_job(repository, environment: RecipeEnvironment, *, worker_id="recipe-io-worker"):
    job = repository.create_job(
        PipelineStage.SEGMENT,
        project_id=environment.project_id,
        run_id=str(environment.frame["run_id"]),
        asset_id=environment.asset_id,
        payload={"frame_id": str(environment.frame["id"])},
    )
    [claimed] = repository.claim_jobs(
        worker_id, stages=[PipelineStage.SEGMENT], limit=1,
    )
    assert claimed["id"] == job["id"]
    return claimed


def _product_map(checkpoint: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {product["product_key"]: product for product in checkpoint["products"]}


def _products_with_role(checkpoint: dict[str, Any], role: str) -> list[dict[str, Any]]:
    return [product for product in checkpoint["products"] if product["role"] == role]


def _execution_source_metadata(environment: RecipeEnvironment) -> dict[str, Any]:
    return {
        **environment.frame["metadata"],
        "frame_id": str(environment.frame["id"]),
        "asset_id": environment.asset_id,
        "run_id": str(environment.frame["run_id"]),
        "frame_index": int(environment.frame["frame_index"]),
        "bbox_x": int(environment.frame["bbox_x"]),
        "bbox_y": int(environment.frame["bbox_y"]),
    }


def _checkpoint_count(repository, *, project_id: str, job_id: str) -> int:
    with repository.connect() as connection:
        return int(connection.execute(
            f"""SELECT count(*) AS total
            FROM {repository.schema}.processing_recipe_checkpoints
            WHERE project_id = %s AND job_id = %s""",
            (project_id, job_id),
        ).fetchone()["total"])


def test_full_fenced_recipe_uses_packed_lossless_roi_pairs(postgres_repo):
    environment = _environment(postgres_repo, database_dtype="uint8")
    manifest = plan_frame_recipe(
        environment.context,
        environment.project_id,
        str(environment.frame["id"]),
        _settings(),
    )
    claimed = _claim_recipe_job(postgres_repo, environment)

    checkpoint = execute_frame_recipe(
        environment.context, environment.project_id, manifest, claimed,
    )
    products = _product_map(checkpoint)

    assert manifest["source_binding"]["dtype"] == "|u1"
    assert manifest["input_binding"]["dtype"] == "uint8"
    assert manifest["storage_policy"]["frame"]["encoding"] == "jpg"
    assert manifest["storage_policy"]["small_roi"]["encoding"] == "zstd"
    assert manifest["storage_policy"]["large_roi"]["encoding"] == "zstd"
    assert manifest["storage_policy"]["mask"]["encoding"] == "zstd"
    assert manifest["storage_policy"]["packed_roi"] is True
    assert manifest["storage_policy"]["recipe_product_retention"] == "roi_products_v2"
    assert products["preprocessed"]["descriptor"]["encoding"] == "jpg"
    assert "threshold_mask" not in products
    assert "augmented_mask" not in products
    pairs = (
        (_products_with_role(checkpoint, "candidate_roi_image")[0],
         _products_with_role(checkpoint, "candidate_roi_mask")[0]),
        (products["refined/0/image"], products["refined/0/mask"]),
    )
    for image_product, mask_product in pairs:
        image, mask = image_product["descriptor"], mask_product["descriptor"]
        assert image["encoding"] == mask["encoding"] == "zstd"
        assert image["payload_ref"] == mask["payload_ref"]
        assert image["sha256"] == mask["sha256"]
        assert image["payload_byte_count"] == mask["payload_byte_count"]
        assert image["format"].split(":", 1)[0] == ROI_IMAGE_FORMAT
        assert mask["format"].split(":", 1)[0] == ROI_MASK_FORMAT
    assert checkpoint["result_metadata"]["counts"]["recorded_detection_count"] == 1
    assert checkpoint["result_metadata"]["counts"]["refined_detection_count"] == 1
    assert environment.source_store.reads == 1


def test_png_policy_round_trips_every_image_product_exactly(postgres_repo):
    environment = _environment(postgres_repo)
    manifest = plan_frame_recipe(
        environment.context,
        environment.project_id,
        str(environment.frame["id"]),
        _settings(),
        storage_overrides={
            "frame_encoding": "png",
            "small_roi_encoding": "png",
            "large_roi_encoding": "png",
            "mask_encoding": "zstd",
        },
    )
    claimed = _claim_recipe_job(postgres_repo, environment)
    checkpoint = execute_frame_recipe(
        environment.context, environment.project_id, manifest, claimed,
    )
    direct = execute_in_memory_recipe(
        environment.source,
        manifest["settings"],
        source_metadata=_execution_source_metadata(environment),
    )
    candidate_key = f"candidate/{direct.candidates[0].roi_index}"
    expected = {
        "preprocessed": direct.preprocessed,
        f"{candidate_key}/image": direct.candidates[0].transient_roi,
        f"{candidate_key}/mask": direct.candidates[0].transient_mask,
        "refined/0/image": direct.refinements[0].roi,
        "refined/0/mask": direct.refinements[0].refined_mask,
    }
    products = _product_map(checkpoint)
    for product_key, value in expected.items():
        assert np.array_equal(
            read_recipe_product(
                environment.context, environment.project_id, str(checkpoint["id"]), product_key,
            ),
            value,
        )
        expected_encoding = "zstd" if product_key.startswith(("candidate/", "refined/")) or product_key.endswith("mask") else "png"
        assert products[product_key]["descriptor"]["encoding"] == expected_encoding
    assert direct.candidates[0].frame_id == str(environment.frame["id"])
    assert direct.candidates[0].run_id == str(environment.frame["run_id"])


def test_service_passes_durable_source_identity_and_publishes_measured_geometry(
    postgres_repo, monkeypatch,
):
    environment = _environment(postgres_repo)
    manifest = plan_frame_recipe(
        environment.context, environment.project_id, str(environment.frame["id"]), _settings(),
    )
    claimed = _claim_recipe_job(postgres_repo, environment)
    captured: dict[str, Any] = {}
    original_execute = recipe_io.execute_in_memory_recipe

    def inspect_execute(*args, **kwargs):
        result = original_execute(*args, **kwargs)
        captured["candidate"] = result.candidates[0]
        captured["refinement"] = result.refinements[0]
        return result

    monkeypatch.setattr(recipe_io, "execute_in_memory_recipe", inspect_execute)
    checkpoint = execute_frame_recipe(
        environment.context, environment.project_id, manifest, claimed,
    )

    candidate = captured["candidate"]
    assert candidate.frame_id == str(environment.frame["id"])
    assert candidate.run_id == str(environment.frame["run_id"])
    candidate_product = _products_with_role(checkpoint, "candidate_roi_image")[0]
    assert candidate_product["metadata"]["bbox"] == [
        candidate.bbox_x, candidate.bbox_y, candidate.bbox_w, candidate.bbox_h,
    ]
    refinement_product = _products_with_role(checkpoint, "refined_roi_image")[0]
    refined = captured["refinement"]
    assert refinement_product["metadata"]["bbox"] == list(
        refinement_measurements(refined)["bbox"],
    )


def test_owned_mean_background_matches_explicit_in_memory_correction(postgres_repo):
    background = np.full((32, 40), 80, dtype=np.uint8)
    unselected_profile = np.linspace(30, 130, 40, dtype=np.float32)
    environment = _environment(
        postgres_repo,
        background=background,
        flatfield_profile=unselected_profile,
        flatfield_axis=0,
    )
    manifest = plan_frame_recipe(
        environment.context,
        environment.project_id,
        str(environment.frame["id"]),
        _settings(correction_mode="mean_background", refinement=False),
        storage_overrides={"frame_encoding": "png"},
    )
    claimed = _claim_recipe_job(postgres_repo, environment)

    checkpoint = execute_frame_recipe(
        environment.context, environment.project_id, manifest, claimed,
    )
    durable = read_recipe_product(
        environment.context, environment.project_id, str(checkpoint["id"]), "preprocessed",
    )
    direct = execute_in_memory_recipe(
        environment.source,
        manifest["settings"],
        source_metadata=_execution_source_metadata(environment),
        correction_artifacts=InMemoryCorrectionArtifacts(background=background),
    )

    assert manifest["corrections"]["mode"] == "mean_background"
    assert manifest["corrections"]["flatfield_profile"] == []
    assert manifest["corrections"]["background"]["payload_ref"] == environment.frame[
        "background_payload_ref"
    ]
    assert environment.frame["background_metadata"]["calibration_revision"] == "background-v1"
    assert np.array_equal(durable, direct.preprocessed)


@pytest.mark.parametrize("source_scan_mode", ["area_scan", "line_scan"])
def test_owned_flatfield_profile_matches_explicit_in_memory_correction_for_any_scan_mode(
    postgres_repo, source_scan_mode,
):
    profile = np.linspace(40, 140, 40, dtype=np.float32)
    environment = _environment(
        postgres_repo,
        flatfield_profile=profile,
        flatfield_axis=0,
        source_scan_mode=source_scan_mode,
    )
    manifest = plan_frame_recipe(
        environment.context,
        environment.project_id,
        str(environment.frame["id"]),
        _settings(correction_mode="flatfield_profile", refinement=False),
        storage_overrides={"frame_encoding": "png"},
    )
    claimed = _claim_recipe_job(postgres_repo, environment)

    checkpoint = execute_frame_recipe(
        environment.context, environment.project_id, manifest, claimed,
    )
    durable = read_recipe_product(
        environment.context, environment.project_id, str(checkpoint["id"]), "preprocessed",
    )
    stored_profile = np.asarray(environment.frame["flatfield_profile"])
    direct = execute_in_memory_recipe(
        environment.source,
        manifest["settings"],
        source_metadata=_execution_source_metadata(environment),
        correction_artifacts=InMemoryCorrectionArtifacts(
            flatfield_profile=stored_profile,
            flatfield_axis=0,
        ),
    )

    assert manifest["corrections"]["mode"] == "flatfield_profile"
    assert manifest["corrections"]["flatfield_metadata"]["flatfield_axis"] == 0
    assert manifest["input_binding"]["source_metadata"]["source_scan_mode"] == source_scan_mode
    assert np.array_equal(durable, direct.preprocessed)


def test_nominal_background_is_fit_to_partial_source_like_existing_frame_io(postgres_repo):
    source = _source_image()[:20, :28]
    nominal_background = np.arange(32 * 40, dtype=np.uint16).reshape(32, 40)
    nominal_background = (nominal_background % 180 + 40).astype(np.uint8)
    environment = _environment(
        postgres_repo,
        source=source,
        background=nominal_background,
        background_metadata={
            "background_layout": "nominal_frame",
            "calibration_revision": "nominal-background-v1",
            "background_nominal_width": 40,
            "background_nominal_height": 32,
        },
    )
    manifest = plan_frame_recipe(
        environment.context,
        environment.project_id,
        str(environment.frame["id"]),
        _settings(correction_mode="mean_background", refinement=False),
        storage_overrides={"frame_encoding": "png"},
    )
    claimed = _claim_recipe_job(postgres_repo, environment)

    checkpoint = execute_frame_recipe(
        environment.context, environment.project_id, manifest, claimed,
    )
    durable = read_recipe_product(
        environment.context, environment.project_id, str(checkpoint["id"]), "preprocessed",
    )
    direct = execute_in_memory_recipe(
        source,
        manifest["settings"],
        source_metadata=_execution_source_metadata(environment),
        correction_artifacts=InMemoryCorrectionArtifacts(
            background=np.ascontiguousarray(nominal_background[:20, :28]),
        ),
    )

    assert environment.frame["background_metadata"]["background_layout"] == "nominal_frame"
    assert np.array_equal(durable, direct.preprocessed)


@pytest.mark.parametrize(("foreground", "expected_candidates"), [(True, 1), (False, 0)])
def test_positive_and_zero_roi_units_publish_complete_checkpoints(
    postgres_repo, foreground, expected_candidates,
):
    environment = _environment(postgres_repo, source=_source_image(foreground=foreground))
    manifest = plan_frame_recipe(
        environment.context, environment.project_id, str(environment.frame["id"]), _settings(),
    )
    claimed = _claim_recipe_job(postgres_repo, environment)

    checkpoint = execute_frame_recipe(
        environment.context, environment.project_id, manifest, claimed,
    )
    keys = set(_product_map(checkpoint))

    assert checkpoint["result_metadata"]["counts"]["recorded_detection_count"] == expected_candidates
    assert checkpoint["result_metadata"]["counts"]["refined_detection_count"] == expected_candidates
    assert any(key.startswith("candidate/") for key in keys) is bool(expected_candidates)
    assert any(key.startswith("refined/") for key in keys) is bool(expected_candidates)
    assert "preprocessed" in keys
    assert "threshold_mask" not in keys
    assert "augmented_mask" not in keys


def test_execution_uses_frozen_policy_after_project_settings_change(postgres_repo):
    environment = _environment(postgres_repo)
    manifest = plan_frame_recipe(
        environment.context,
        environment.project_id,
        str(environment.frame["id"]),
        _settings(),
        storage_overrides={
            "frame_encoding": "jpg",
            "small_roi_encoding": "jpg",
            "large_roi_encoding": "jpg",
            "mask_encoding": "zstd",
        },
    )
    postgres_repo.update_project(
        environment.project_id,
        settings={
            "storage": {
                "frame": {"encoding": "png"},
                "roi": {
                    "small_encoding": "png",
                    "large_encoding": "png",
                    "mask_encoding": "png",
                },
            },
        },
    )
    claimed = _claim_recipe_job(postgres_repo, environment)

    checkpoint = execute_frame_recipe(
        environment.context, environment.project_id, manifest, claimed,
    )
    products = _product_map(checkpoint)

    assert products["preprocessed"]["descriptor"]["encoding"] == "jpg"
    assert _products_with_role(checkpoint, "candidate_roi_image")[0]["descriptor"]["encoding"] == "zstd"
    assert _products_with_role(checkpoint, "candidate_roi_mask")[0]["descriptor"]["encoding"] == "zstd"
    assert checkpoint["storage_policy"] == manifest["storage_policy"]


def test_exact_retry_reuses_checkpoint_without_source_cpu_or_blob_work(postgres_repo, monkeypatch):
    environment = _environment(postgres_repo)
    manifest = plan_frame_recipe(
        environment.context, environment.project_id, str(environment.frame["id"]), _settings(),
    )
    claimed = _claim_recipe_job(postgres_repo, environment)
    calls = 0
    original_execute = recipe_io.execute_in_memory_recipe

    def counted_execute(*args, **kwargs):
        nonlocal calls
        calls += 1
        return original_execute(*args, **kwargs)

    monkeypatch.setattr(recipe_io, "execute_in_memory_recipe", counted_execute)
    first = execute_frame_recipe(
        environment.context, environment.project_id, manifest, claimed,
    )
    reads, writes = environment.source_store.reads, environment.output_store.writes

    replay = execute_frame_recipe(
        environment.context, environment.project_id, manifest, claimed,
    )

    assert replay["id"] == first["id"]
    assert calls == 1
    assert environment.source_store.reads == reads
    assert environment.output_store.writes == writes
    assert _checkpoint_count(
        postgres_repo, project_id=environment.project_id, job_id=str(claimed["id"]),
    ) == 1


def test_source_binding_change_is_rejected_before_cpu_or_publication(postgres_repo, monkeypatch):
    environment = _environment(postgres_repo)
    manifest = plan_frame_recipe(
        environment.context, environment.project_id, str(environment.frame["id"]), _settings(),
    )
    claimed = _claim_recipe_job(postgres_repo, environment)
    with postgres_repo.connect() as connection:
        connection.execute(
            f"UPDATE {postgres_repo.schema}.frames SET payload_ref = %s WHERE id = %s",
            ("changed-source-ref", environment.frame["id"]),
        )
        connection.commit()
    monkeypatch.setattr(
        recipe_io,
        "execute_in_memory_recipe",
        lambda *_args, **_kwargs: pytest.fail("CPU recipe ran for a changed source binding"),
    )

    with pytest.raises(ProcessingRecipeIOError, match="source frame record changed"):
        execute_frame_recipe(environment.context, environment.project_id, manifest, claimed)
    assert environment.output_store.writes == 0
    assert _checkpoint_count(
        postgres_repo, project_id=environment.project_id, job_id=str(claimed["id"]),
    ) == 0


def test_recipe_product_read_is_project_scoped(postgres_repo):
    environment = _environment(postgres_repo)
    manifest = plan_frame_recipe(
        environment.context, environment.project_id, str(environment.frame["id"]), _settings(),
    )
    claimed = _claim_recipe_job(postgres_repo, environment)
    checkpoint = execute_frame_recipe(
        environment.context, environment.project_id, manifest, claimed,
    )
    other_project = postgres_repo.create_project(f"recipe-other-{uuid4().hex}")

    with pytest.raises(KeyError):
        read_recipe_product(
            environment.context,
            str(other_project["id"]),
            str(checkpoint["id"]),
            "preprocessed",
        )


def test_failed_blob_store_creates_no_database_checkpoint(postgres_repo):
    environment = _environment(postgres_repo)
    manifest = plan_frame_recipe(
        environment.context, environment.project_id, str(environment.frame["id"]), _settings(),
    )
    claimed = _claim_recipe_job(postgres_repo, environment)
    failed_store = CountingBlobStore(fail_writes=True)
    postgres_repo.hot_store = failed_store
    environment.context.hot_storage = failed_store

    with pytest.raises(ScientificArrayIOError, match="write scientific array payload"):
        execute_frame_recipe(environment.context, environment.project_id, manifest, claimed)

    assert _checkpoint_count(
        postgres_repo, project_id=environment.project_id, job_id=str(claimed["id"]),
    ) == 0


def test_cancel_after_blob_staging_prevents_metadata_publication(postgres_repo):
    environment = _environment(postgres_repo)
    manifest = plan_frame_recipe(
        environment.context, environment.project_id, str(environment.frame["id"]), _settings(),
    )
    claimed = _claim_recipe_job(postgres_repo, environment)

    def cancel_before_publish(event: str) -> None:
        if event == "before_recipe_publish":
            cancelled = postgres_repo.cancel_jobs(
                project_id=environment.project_id,
                job_ids=[str(claimed["id"])],
                reason="integration cancellation",
            )
            assert cancelled["cancelled_count"] == 1

    with pytest.raises(RefinementPublicationLeaseLost):
        execute_frame_recipe(
            environment.context,
            environment.project_id,
            manifest,
            claimed,
            checkpoint=cancel_before_publish,
        )

    assert environment.output_store.writes > 0
    assert _checkpoint_count(
        postgres_repo, project_id=environment.project_id, job_id=str(claimed["id"]),
    ) == 0


def test_unused_registered_background_is_not_loaded_or_passed_to_none_recipe(postgres_repo):
    environment = _environment(
        postgres_repo,
        background=np.full((32, 40), 10, dtype=np.uint8),
    )
    manifest = plan_frame_recipe(
        environment.context,
        environment.project_id,
        str(environment.frame["id"]),
        _settings(correction_mode="none"),
    )
    reads_after_plan = environment.source_store.reads
    # Unselected calibration artifacts are not scientific dependencies of a
    # correction_mode=none recipe and must not invalidate its frozen source.
    with postgres_repo.connect() as connection:
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.frames
            SET background_metadata = %s::jsonb WHERE id = %s""",
            ('{"calibration_revision":"unselected-v2"}', environment.frame["id"]),
        )
        connection.commit()
    claimed = _claim_recipe_job(postgres_repo, environment)

    checkpoint = execute_frame_recipe(
        environment.context, environment.project_id, manifest, claimed,
    )

    assert manifest["corrections"].get("background") is None
    assert environment.source_store.reads == reads_after_plan + 1
    assert checkpoint["result_metadata"]["settings"]["preprocessing"]["correction_mode"] == "none"


def test_plan_normalizes_settings_and_recipe_hash_is_deterministic(postgres_repo):
    environment = _environment(postgres_repo)

    first = plan_frame_recipe(
        environment.context, environment.project_id, str(environment.frame["id"]), _settings(),
    )
    second = plan_frame_recipe(
        environment.context, environment.project_id, str(environment.frame["id"]), _settings(),
    )

    assert first["settings"] == second["settings"]
    assert first["recipe_hash"] == second["recipe_hash"]
    assert "max_area" in first["settings"]["segmentation"]
    assert first["settings"]["roi_refinement"]["model_ref"] is None


def test_explicit_legacy_png_migration_records_typed_source_provenance(postgres_repo):
    environment = _environment(postgres_repo)
    with postgres_repo.connect() as connection:
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.frames
            SET payload_encoding = NULL, payload_format = NULL, payload_dtype = NULL,
                payload_shape = '[]'::jsonb,
                metadata = metadata - 'payload_sha256' - 'payload_byte_count'
            WHERE id = %s""",
            (environment.frame["id"],),
        )
        connection.commit()

    migrated = migrate_frame_recipe_input(
        environment.context, environment.project_id, str(environment.frame["id"]),
    )
    frame = postgres_repo.get_frame(
        str(environment.frame["id"]), project_id=environment.project_id,
    )

    assert migrated["migrated"] is True
    assert frame["payload_encoding"] == "png"
    assert frame["payload_format"] == "png"
    assert frame["payload_dtype"] == "|u1"
    assert frame["payload_shape"] == [32, 40]
    assert frame["metadata"]["payload_sha256"] == hashlib.sha256(
        environment.source_store.get_store(frame["payload_ref"]),
    ).hexdigest()
