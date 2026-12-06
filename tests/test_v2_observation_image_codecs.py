"""Codec-aware image loading for Review observation previews."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest
from fastapi import HTTPException

from Pelagia.api.routes.v2_observation_images import _array_from_output
from Pelagia.processing.codec_registry import image_codec_available
from Pelagia.services.scientific_array_io import ArrayEncoding, ProjectArrayStoragePolicy, write_array


class MemoryStore:
    def __init__(self) -> None:
        self.payloads: dict[str, bytes] = {}
        self._next = 0

    def put_store(self, payload: bytes) -> str:
        self._next += 1
        reference = f"observation-{self._next}"
        self.payloads[reference] = bytes(payload)
        return reference

    def get_store(self, reference: str) -> bytes:
        return self.payloads[reference]


def _policy(encoding: str) -> ProjectArrayStoragePolicy:
    return ProjectArrayStoragePolicy(
        project_id="project-1",
        frame=ArrayEncoding(encoding),
        small_roi=ArrayEncoding(encoding),
        large_roi=ArrayEncoding(encoding),
        large_roi_min_pixels=100,
        mask=ArrayEncoding("zstd"),
        auxiliary=ArrayEncoding("zstd"),
    )


@pytest.mark.parametrize("encoding", ["raw", "png", "zstd"])
def test_recipe_descriptor_decodes_supported_observation_codecs(encoding: str) -> None:
    source = np.arange(24, dtype=np.uint8).reshape(4, 6)
    store = MemoryStore()
    descriptor = write_array(store, source, policy=_policy(encoding), role="roi")
    output = {"metadata": {"recipe_product_descriptors": {"roi": descriptor.as_dict()}}}

    decoded = _array_from_output(output, "roi", SimpleNamespace(hot_store=store))

    np.testing.assert_array_equal(decoded, source)


@pytest.mark.skipif(not image_codec_available("jpg"), reason="JPEG imagecodec support is unavailable")
def test_recipe_descriptor_decodes_jpg_observation_codec() -> None:
    source = np.arange(64, dtype=np.uint8).reshape(8, 8)
    store = MemoryStore()
    descriptor = write_array(store, source, policy=_policy("jpg"), role="roi")
    output = {"metadata": {"recipe_product_descriptors": {"roi": descriptor.as_dict()}}}

    decoded = _array_from_output(output, "roi", SimpleNamespace(hot_store=store))

    assert decoded.shape == source.shape
    assert decoded.dtype == source.dtype


def test_recipe_descriptor_requires_verified_payload_hash() -> None:
    source = np.arange(16, dtype=np.uint8).reshape(4, 4)
    store = MemoryStore()
    descriptor = write_array(store, source, policy=_policy("png"), role="roi")
    store.payloads[descriptor.payload_ref] = b"tampered"
    output = {"metadata": {"recipe_product_descriptors": {"roi": descriptor.as_dict()}}}

    with pytest.raises(HTTPException) as error:
        _array_from_output(output, "roi", SimpleNamespace(hot_store=store))

    assert error.value.status_code == 422


def test_legacy_raw_observation_remains_supported_without_recipe_descriptor() -> None:
    source = np.arange(12, dtype=np.uint8).reshape(3, 4)
    store = MemoryStore()
    store.payloads["legacy-roi"] = source.tobytes()
    output = {
        "roi_payload_ref": "legacy-roi",
        "roi_payload_bytes": source.nbytes,
        "roi_encoding": "raw",
        "roi_format": "raw_ndarray_c_order",
        "roi_dtype": source.dtype.str,
        "roi_shape": list(source.shape),
    }

    decoded = _array_from_output(output, "roi", SimpleNamespace(hot_store=store))

    np.testing.assert_array_equal(decoded, source)
