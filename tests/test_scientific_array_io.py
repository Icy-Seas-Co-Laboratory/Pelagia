from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from Pelagia.config import CoreConfig
from Pelagia.processing.codec_registry import image_codec_available
from Pelagia.services.scientific_array_io import (
    ArrayEncoding,
    ProjectArrayStoragePolicy,
    ScientificArrayIOError,
    StoredArray,
    read_array,
    write_array,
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


def test_write_requires_opaque_store_readback_verification() -> None:
    class UnverifiedStore:
        def put_store(self, _payload: bytes) -> str:
            return "opaque-ref"

        def get_store(self, _reference: str) -> bytes:
            return b"not the payload"

    with pytest.raises(ScientificArrayIOError, match="verified"):
        write_array(UnverifiedStore(), np.ones((2, 2), dtype=np.uint8), policy=policy(), role="frame")


def test_policy_snapshots_project_settings_and_rejects_disabled_auxiliary_codec() -> None:
    class Repository:
        def get_project(self, project_id: str):
            return {"id": project_id, "settings": {}}

    context = SimpleNamespace(config=CoreConfig(), repository=Repository())
    resolved = ProjectArrayStoragePolicy.from_context(context, "project-1")
    assert resolved.frame.encoding == "jpg"
    assert resolved.mask.encoding == "zstd"
    assert resolved.for_role("profile").encoding == "zstd"
    assert ProjectArrayStoragePolicy.from_dict(resolved.as_dict()) == resolved

    disabled = CoreConfig()
    disabled.image_data_storage.allowed_encodings.remove("zstd")
    context = SimpleNamespace(config=disabled, repository=Repository())
    with pytest.raises(ValueError, match="disabled"):
        ProjectArrayStoragePolicy.from_context(context, "project-1")
