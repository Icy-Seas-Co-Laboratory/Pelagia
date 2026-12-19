from __future__ import annotations

import hashlib
from types import SimpleNamespace

import numpy as np
import pytest

from Pelagia.config import CoreConfig
from Pelagia.domain import FrameRecord
from Pelagia.processing.frame_codec import encode_array_payload
from Pelagia.processing.roi_codec import ROI_IMAGE_FORMAT, ROI_MASK_FORMAT
from Pelagia.services.processing_recipe_io import ProcessingRecipeIOError, _stage_products, plan_frame_recipe
from Pelagia.services.scientific_array_io import (
    ROI_PRODUCT_RETENTION,
    ArrayEncoding,
    ProjectArrayStoragePolicy,
    read_array,
)


class Store:
    def __init__(self, payloads):
        self.payloads = payloads
        self.reads = 0

    def get_store(self, key):
        self.reads += 1
        return self.payloads[key]


class Repository:
    def __init__(self, frame):
        self.frame = frame

    def get_project(self, project_id):
        return {"id": project_id, "settings": {}}

    def get_frame_record(self, frame_id, *, project_id):
        return self.frame if frame_id == self.frame.id and project_id == "project-1" else None


def context_for(frame, store):
    return SimpleNamespace(config=CoreConfig(), repository=Repository(frame), kvstore=store, for_project=lambda _project: SimpleNamespace(kvstore=store))


def test_plan_freezes_typed_source_policy_and_one_time_payload_hash() -> None:
    image = np.arange(16, dtype=np.uint8).reshape(4, 4)
    payload, encoding, format_name = encode_array_payload(image, "png")
    frame = FrameRecord(
        id="frame-1", run_id="run-1", asset_id="asset-1", frame_index=0, width=4, height=4,
        preview_thumbhash=b"", kvstore_hash="opaque-source", payload_ref="opaque-source",
        payload_encoding=encoding, payload_format=format_name, payload_dtype=image.dtype.str,
        payload_shape=list(image.shape), metadata={"source_foreground_polarity": "dark"},
    )
    store = Store({"opaque-source": payload})

    manifest = plan_frame_recipe(
        context_for(frame, store), "project-1", "frame-1",
        {"preprocessing": {"correction_mode": "none"}},
        storage_overrides={"frame_encoding": "png"},
    )

    assert manifest["version"] == "pelagia-frame-recipe-io-v1"
    assert manifest["source_binding"]["sha256"] == hashlib.sha256(payload).hexdigest()
    assert manifest["storage_policy"]["frame"]["encoding"] == "png"
    assert store.reads == 1


def test_plan_refuses_legacy_untyped_source_payload() -> None:
    frame = FrameRecord(
        id="frame-1", run_id="run-1", asset_id="asset-1", frame_index=0, width=4, height=4,
        preview_thumbhash=b"", kvstore_hash="legacy", payload_ref="legacy", metadata={},
    )
    with pytest.raises(ProcessingRecipeIOError, match="untyped legacy"):
        plan_frame_recipe(
            context_for(frame, Store({"legacy": b"ignored"})), "project-1", "frame-1",
            {"preprocessing": {"correction_mode": "none"}},
        )


def test_candidate_product_metadata_preserves_zero_crop_origin_and_measurements():
    from Pelagia.domain import DetectionRecord
    from Pelagia.services.processing_recipe_io import _candidate_metadata

    record = DetectionRecord(
        run_id="run", frame_id="frame", roi_index=3,
        bbox_x=2, bbox_y=3, bbox_w=4, bbox_h=5,
        crop_bbox_x=0, crop_bbox_y=0, crop_bbox_w=8, crop_bbox_h=9,
        area=14, perimeter=16, major_axis_length=5, minor_axis_length=4,
        min_gray_value=20, mean_gray_value=60, roi_payload=None,
        metadata={"payloads_encoded": False, "roi_payload_stored": False, "stage_durations_ms": {"x": 2}},
    )
    metadata = _candidate_metadata(record)
    assert metadata["bbox"] == [2, 3, 4, 5]
    assert metadata["crop_bbox"] == [0, 0, 8, 9]
    assert metadata["measurements"]["area"] == 14
    assert metadata["measurements"]["min_gray_value"] == 20
    assert metadata["record_metadata"] == {}


def test_stage_products_batches_new_scientific_products_without_changing_product_order(monkeypatch) -> None:
    class BatchStore:
        def __init__(self):
            self.payloads = {}
            self.batch_calls = 0

        def put_many(self, payloads):
            self.batch_calls += 1
            references = []
            for payload in payloads:
                reference = f"product-{len(self.payloads)}"
                self.payloads[reference] = bytes(payload)
                references.append(reference)
            return references

        def get_store(self, reference):
            return self.payloads[reference]

    policy = ProjectArrayStoragePolicy(
        project_id="project-1",
        frame=ArrayEncoding("png"),
        small_roi=ArrayEncoding("png"),
        large_roi=ArrayEncoding("png"),
        large_roi_min_pixels=100,
        mask=ArrayEncoding("zstd"),
        auxiliary=ArrayEncoding("zstd"),
    )
    refinement = SimpleNamespace(
        candidate_detection=SimpleNamespace(id="seed", roi_index=0, frame_id="frame"),
        method="fixture", metadata={}, roi=np.full((2, 2), 5, dtype=np.uint8),
        refined_mask=np.ones((2, 2), dtype=np.uint8),
    )
    monkeypatch.setattr(
        "Pelagia.services.processing_recipe_io.refinement_measurements", lambda _value: {},
    )
    result = SimpleNamespace(
        effective_preprocessing={"origin_in_source_pixels": [0, 0]},
        preprocessed=np.full((4, 4), 9, dtype=np.uint8),
        threshold_mask=np.ones((4, 4), dtype=np.uint8),
        augmented_mask=np.zeros((4, 4), dtype=np.uint8),
        candidates=[],
        refinements=[refinement],
    )
    store = BatchStore()

    canonical_roi_payloads = {}
    products = _stage_products(
        store, result, policy, checkpoint=None,
        canonical_roi_payloads=canonical_roi_payloads,
    )

    assert store.batch_calls == 1
    assert [product["product_key"] for product in products] == [
        "preprocessed", "threshold_mask", "augmented_mask", "refined/0/image", "refined/0/mask",
    ]
    assert [product["role"] for product in products] == [
        "preprocessed_frame", "threshold_mask", "augmented_mask", "refined_roi_image", "refined_roi_mask",
    ]
    np.testing.assert_array_equal(
        read_array(store, products[0]["descriptor"]), result.preprocessed,
    )
    legacy_image = products[-2]["descriptor"]
    legacy_mask = products[-1]["descriptor"]
    assert legacy_image["payload_ref"] != legacy_mask["payload_ref"]
    assert legacy_image["format"] == "png"
    assert legacy_mask["format"] == "zstd_ndarray_c_order"
    assert set(canonical_roi_payloads) == {0}

    omitted = {}
    _stage_products(
        store, result, policy, checkpoint=None, canonical_roi_payloads=omitted,
        canonical_roi_payload_max_bytes=0,
    )
    assert omitted == {}


def test_roi_retention_profile_omits_only_full_frame_segmentation_masks(monkeypatch) -> None:
    class Store:
        def __init__(self):
            self.payloads = {}

        def put_many(self, payloads):
            references = []
            for payload in payloads:
                reference = f"product-{len(self.payloads)}"
                self.payloads[reference] = bytes(payload)
                references.append(reference)
            return references

    policy = ProjectArrayStoragePolicy(
        project_id="project-1",
        frame=ArrayEncoding("png"),
        small_roi=ArrayEncoding("zstd"),
        large_roi=ArrayEncoding("zstd"),
        large_roi_min_pixels=100,
        mask=ArrayEncoding("zstd"),
        auxiliary=ArrayEncoding("zstd"),
        recipe_product_retention=ROI_PRODUCT_RETENTION,
    )
    candidate = SimpleNamespace(
        roi_index=7,
        transient_roi=np.full((2, 2), 4, dtype=np.uint8),
        transient_mask=np.ones((2, 2), dtype=np.uint8),
        bbox_x=0, bbox_y=0, bbox_w=2, bbox_h=2,
        crop_bbox_x=None, crop_bbox_y=None, crop_bbox_w=None, crop_bbox_h=None,
        area=4, perimeter=8.0, major_axis_length=2.0, minor_axis_length=2.0,
        min_gray_value=4.0, mean_gray_value=4.0, centroid_x=0.5, centroid_y=0.5,
        major_axis_center_x=0.5, major_axis_center_y=0.5,
        major_axis_orientation_degrees=0.0, major_axis_direction_degrees=0.0,
        frame_id="frame", metadata={},
    )
    result = SimpleNamespace(
        effective_preprocessing={"origin_in_source_pixels": [0, 0]},
        preprocessed=np.full((4, 4), 9, dtype=np.uint8),
        threshold_mask=np.ones((4, 4), dtype=np.uint8),
        augmented_mask=np.zeros((4, 4), dtype=np.uint8),
        candidates=[candidate], refinements=[],
    )
    products = _stage_products(Store(), result, policy, checkpoint=None)

    keys = {product["product_key"] for product in products}
    assert keys == {"preprocessed", "candidate/7/image", "candidate/7/mask"}


def test_legacy_storage_policy_keeps_its_original_fingerprint_document() -> None:
    legacy = {
        "project_id": "project-1",
        "frame": {"encoding": "png", "quality": None},
        "small_roi": {"encoding": "zstd", "quality": None},
        "large_roi": {"encoding": "zstd", "quality": None},
        "large_roi_min_pixels": 100,
        "mask": {"encoding": "zstd", "quality": None},
        "auxiliary": {"encoding": "zstd", "quality": None},
    }

    rehydrated = ProjectArrayStoragePolicy.from_dict(legacy)

    assert rehydrated.retains_full_frame_masks is True
    assert rehydrated.as_dict() == legacy


def test_stage_products_share_one_lossless_packed_roi_object(monkeypatch) -> None:
    class BatchStore:
        def __init__(self):
            self.payloads = {}

        def put_many(self, payloads):
            result = []
            for payload in payloads:
                reference = f"product-{len(self.payloads)}"
                self.payloads[reference] = bytes(payload)
                result.append(reference)
            return result

        def get_store(self, reference):
            return self.payloads[reference]

    policy = ProjectArrayStoragePolicy(
        project_id="project-1",
        frame=ArrayEncoding("png"),
        small_roi=ArrayEncoding("zstd"),
        large_roi=ArrayEncoding("zstd"),
        large_roi_min_pixels=100,
        mask=ArrayEncoding("zstd"),
        auxiliary=ArrayEncoding("zstd"),
        packed_roi=True,
    )
    image = np.full((2, 3), 5, dtype=np.uint16)
    mask = np.array([[0, 255, 0], [255, 255, 0]], dtype=np.uint8)
    refinement = SimpleNamespace(
        candidate_detection=SimpleNamespace(id="seed", roi_index=0, frame_id="frame"),
        method="fixture", metadata={}, roi=image, refined_mask=mask,
    )
    monkeypatch.setattr(
        "Pelagia.services.processing_recipe_io.refinement_measurements", lambda _value: {},
    )
    result = SimpleNamespace(
        effective_preprocessing={"origin_in_source_pixels": [0, 0]},
        preprocessed=np.full((4, 4), 9, dtype=np.uint8), threshold_mask=None,
        augmented_mask=None, candidates=[], refinements=[refinement],
    )
    store = BatchStore()
    products = {
        product["product_key"]: product
        for product in _stage_products(store, result, policy, checkpoint=None)
    }
    image_descriptor = products["refined/0/image"]["descriptor"]
    mask_descriptor = products["refined/0/mask"]["descriptor"]

    assert image_descriptor["payload_ref"] == mask_descriptor["payload_ref"]
    assert image_descriptor["sha256"] == mask_descriptor["sha256"]
    assert image_descriptor["payload_byte_count"] == mask_descriptor["payload_byte_count"]
    assert image_descriptor["format"] == ROI_IMAGE_FORMAT
    assert mask_descriptor["format"] == f"{ROI_MASK_FORMAT}:{image.dtype.str}"
    assert image_descriptor["dtype"] == image.dtype.str
    assert image_descriptor["shape"] == list(image.shape)
    assert mask_descriptor["dtype"] == mask.dtype.str
    assert mask_descriptor["shape"] == list(mask.shape)
    np.testing.assert_array_equal(read_array(store, image_descriptor), image)
    np.testing.assert_array_equal(read_array(store, mask_descriptor), mask)
