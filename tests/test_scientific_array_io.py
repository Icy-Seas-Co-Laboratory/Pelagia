from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest

from Pelagia.config import CoreConfig
from Pelagia.processing.codec_registry import image_codec_available
from Pelagia.processing.roi_codec import ROI_IMAGE_FORMAT, ROI_MASK_FORMAT, pack_roi, roi_plane_format
from Pelagia.services.scientific_array_io import (
    ArrayEncoding,
    ProjectArrayStoragePolicy,
    ScientificArrayIOError,
    StoredArray,
    read_array,
    read_roi_pair,
    write_array,
    write_arrays,
)


class MemoryStore:
    def __init__(self):
        self.payloads: dict[str, bytes] = {}
        self.calls = 0

    def put_store(self, payload: bytes) -> str:
        self.calls += 1
        key = f"opaque-{self.calls}"
        self.payloads[key] = bytes(payload)
        return key

    def get_store(self, reference: str) -> bytes:
        return self.payloads[reference]


class BatchMemoryStore(MemoryStore):
    def __init__(self):
        super().__init__()
        self.batch_calls: list[list[bytes]] = []
        self.reads = 0

    def put_many(self, payloads):
        batch = [bytes(payload) for payload in payloads]
        self.batch_calls.append(batch)
        return [self.put_store(payload) for payload in batch]

    def get_store(self, reference: str) -> bytes:
        self.reads += 1
        return super().get_store(reference)


def policy(*, frame: str = "png", mask: str = "zstd") -> ProjectArrayStoragePolicy:
    return ProjectArrayStoragePolicy(
        project_id="project-1",
        frame=ArrayEncoding(frame, 90 if frame == "jpg" else None),
        small_roi=ArrayEncoding("png"),
        large_roi=ArrayEncoding("png"),
        large_roi_min_pixels=100,
        mask=ArrayEncoding(mask),
        auxiliary=ArrayEncoding("zstd"),
    )


@pytest.mark.parametrize("encoding", ["png", "zstd"])
def test_round_trip_and_json_descriptor(encoding: str) -> None:
    source = np.arange(48, dtype=np.uint8).reshape(6, 8)
    store = MemoryStore()

    stored = write_array(store, source, policy=policy(frame=encoding), role="frame")

    assert stored.payload_ref.startswith("opaque-")
    assert stored.payload_ref != stored.sha256
    assert StoredArray.from_dict(stored.as_dict()) == stored
    np.testing.assert_array_equal(read_array(store, stored), source)


@pytest.mark.skipif(not image_codec_available("jpg"), reason="JPEG imagecodec support is unavailable")
def test_jpg_round_trip_keeps_descriptor_shape_and_dtype() -> None:
    source = np.arange(64, dtype=np.uint8).reshape(8, 8)
    store = MemoryStore()
    stored = write_array(store, source, policy=policy(frame="jpg"), role="frame")

    decoded = read_array(store, stored)

    assert decoded.shape == source.shape
    assert decoded.dtype == source.dtype


def test_mask_round_trip_is_lossless_and_rejects_lossy_policy() -> None:
    source = np.array([[0, 1, 1], [1, 0, 0]], dtype=np.uint8)
    store = MemoryStore()
    stored = write_array(store, source, policy=policy(), role="mask")
    np.testing.assert_array_equal(read_array(store, stored), source)

    with pytest.raises(ScientificArrayIOError, match="lossless"):
        write_array(store, source, policy=policy(mask="jpg"), role="mask")


def test_corrupt_payload_is_rejected_before_decode() -> None:
    store = MemoryStore()
    stored = write_array(store, np.ones((4, 4), dtype=np.uint8), policy=policy(), role="frame")
    store.payloads[stored.payload_ref] = b"x" * len(store.payloads[stored.payload_ref])

    with pytest.raises(ScientificArrayIOError, match="hash"):
        read_array(store, stored)


def test_descriptor_dtype_or_shape_mismatch_is_rejected() -> None:
    store = MemoryStore()
    stored = write_array(store, np.ones((4, 4), dtype=np.uint8), policy=policy(), role="frame")
    invalid = stored.as_dict() | {"dtype": "<u2", "byte_count": 32}

    with pytest.raises(ScientificArrayIOError, match="Decoded scientific array does not match"):
        read_array(store, invalid)


def test_zstd_decode_bound_is_checked_before_store_read() -> None:
    store = MemoryStore()
    stored = write_array(store, np.ones((16, 16), dtype=np.uint8), policy=policy(), role="mask")

    with pytest.raises(ScientificArrayIOError, match="decoded-byte"):
        read_array(store, stored, max_decoded_bytes=8)


def test_failed_write_does_not_return_descriptor_or_run_after_checkpoint() -> None:
    class FailedStore:
        def put_store(self, _payload: bytes) -> str:
            raise OSError("disk full")

    checkpoints: list[str] = []
    with pytest.raises(ScientificArrayIOError, match="Could not write"):
        write_array(
            FailedStore(),
            np.ones((2, 2), dtype=np.uint8),
            policy=policy(),
            role="frame",
            checkpoint=checkpoints.append,
        )
    assert checkpoints == ["before_array_blob_write"]


def test_write_can_diagnostically_verify_opaque_store_readback() -> None:
    class UnverifiedStore:
        def put_store(self, _payload: bytes) -> str:
            return "opaque-ref"

        def get_store(self, _reference: str) -> bytes:
            return b"not the payload"

    with pytest.raises(ScientificArrayIOError, match="verified"):
        write_array(
            UnverifiedStore(), np.ones((2, 2), dtype=np.uint8), policy=policy(), role="frame",
            verify_write=True,
        )


def test_write_arrays_uses_bounded_put_many_without_routine_readbacks() -> None:
    store = BatchMemoryStore()
    source = [
        (np.full((5, 5), value, dtype=np.uint8), "frame")
        for value in range(5)
    ]

    stored = write_arrays(
        store,
        source,
        policy=policy(),
        batch_max_items=2,
        batch_max_bytes=1024 * 1024,
    )

    assert [len(batch) for batch in store.batch_calls] == [2, 2, 1]
    assert store.reads == 0
    assert len(stored) == len(source)
    for descriptor, (expected, _role) in zip(stored, source, strict=True):
        assert descriptor.sha256
        np.testing.assert_array_equal(read_array(store, descriptor), expected)


def test_write_arrays_callback_receives_only_acknowledged_canonical_bytes() -> None:
    store = BatchMemoryStore()
    received = []
    stored = write_arrays(
        store,
        [(np.full((3, 3), value, dtype=np.uint8), "frame") for value in range(2)],
        policy=policy(),
        on_encoded=lambda descriptor, payload: received.append((descriptor, payload)),
    )

    assert [descriptor for descriptor, _payload in received] == stored
    for descriptor, payload in received:
        assert descriptor.payload_byte_count == len(payload)
        assert descriptor.sha256 != descriptor.payload_ref


def test_write_arrays_falls_back_to_single_put_store_for_legacy_store() -> None:
    store = MemoryStore()
    stored = write_arrays(
        store,
        [(np.full((3, 3), value, dtype=np.uint8), "frame") for value in range(3)],
        policy=policy(),
        batch_max_items=3,
    )

    assert store.calls == 3
    assert len(stored) == 3


def test_write_arrays_checks_cancellation_before_submitting_a_batch() -> None:
    store = BatchMemoryStore()
    checkpoints: list[str] = []

    def checkpoint(phase: str) -> None:
        checkpoints.append(phase)
        if len(checkpoints) == 2:
            raise RuntimeError("cancelled")

    with pytest.raises(RuntimeError, match="cancelled"):
        write_arrays(
            store,
            [(np.ones((3, 3), dtype=np.uint8), "frame")] * 2,
            policy=policy(),
            checkpoint=checkpoint,
        )

    assert store.batch_calls == []
    assert checkpoints == ["before_array_blob_write", "before_array_blob_write"]


def test_policy_snapshots_project_settings_and_rejects_disabled_auxiliary_codec() -> None:
    class Repository:
        def get_project(self, project_id: str):
            return {"id": project_id, "settings": {}}

    context = SimpleNamespace(config=CoreConfig(), repository=Repository())
    resolved = ProjectArrayStoragePolicy.from_context(context, "project-1")
    assert resolved.frame.encoding == "jpg"
    assert resolved.mask.encoding == "zstd"
    assert resolved.packed_roi
    assert resolved.for_role("profile").encoding == "zstd"
    assert ProjectArrayStoragePolicy.from_dict(resolved.as_dict()) == resolved

    disabled = CoreConfig()
    disabled.image_data_storage.allowed_encodings.remove("zstd")
    context = SimpleNamespace(config=disabled, repository=Repository())
    with pytest.raises(ValueError, match="disabled"):
        ProjectArrayStoragePolicy.from_context(context, "project-1")


def test_packed_roi_pair_round_trips_with_one_write_and_one_verified_read() -> None:
    image = np.array([[16, 1024], [512, 4095]], dtype=np.uint16)
    mask = np.array([[0, 255], [255, 0]], dtype=np.uint8)
    store = BatchMemoryStore()
    packed = pack_roi(image, mask)
    stored = write_array(store, packed, policy=policy(), role="roi_pair")
    roi = replace(stored, shape=image.shape, dtype=image.dtype.str, byte_count=image.nbytes,
                  format=roi_plane_format(ROI_IMAGE_FORMAT, packed.dtype, image.dtype))
    seg = replace(stored, shape=mask.shape, dtype=mask.dtype.str, byte_count=mask.nbytes,
                  format=roi_plane_format(ROI_MASK_FORMAT, packed.dtype, mask.dtype))
    actual_image, actual_mask = read_roi_pair(store, roi, seg)
    np.testing.assert_array_equal(actual_image, image, strict=True)
    np.testing.assert_array_equal(actual_mask, mask, strict=True)
    assert store.calls == store.reads == 1
    with pytest.raises(ScientificArrayIOError, match="decoded-byte admission limit"):
        read_array(store, seg, max_decoded_bytes=mask.nbytes)
    with pytest.raises(ScientificArrayIOError, match="do not share"):
        read_roi_pair(store, roi, replace(seg, payload_ref="wrong"))
    assert store.reads == 1
