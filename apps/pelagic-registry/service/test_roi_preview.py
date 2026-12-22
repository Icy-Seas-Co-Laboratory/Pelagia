import base64
import io

import numpy as np
import pytest
import zstandard

Image = pytest.importorskip("PIL.Image", reason="Pelagic Registry preview dependency")

from roi_preview import preview_data_url


def test_compressed_pelagia_roi_preview_respects_dtype_shape_and_pixel_order():
    raster = np.array([[11, 33, 55], [22, 44, 66]], dtype=np.uint8)
    compressed = zstandard.ZstdCompressor().compress(raster.tobytes())
    result = preview_data_url(compressed, "zstd", "[2,3]", "|u1")
    assert result is not None
    with Image.open(io.BytesIO(base64.b64decode(result.split(",", 1)[1]))) as preview:
        assert preview.size == (3, 2)
        np.testing.assert_array_equal(np.asarray(preview), raster)
    assert preview_data_url(compressed, "zstd", [2, 4], "|u1") is None


def test_encoded_preview_works_without_a_media_type_and_remains_bounded():
    source = io.BytesIO()
    Image.new("L", (150, 100), color=123).save(source, format="PNG")
    result = preview_data_url(source.getvalue(), "png", None, None, max_edge=30)
    assert result is not None
    with Image.open(io.BytesIO(base64.b64decode(result.split(",", 1)[1]))) as preview:
        assert preview.size == (30, 20)
        assert preview.getextrema() == (123, 123)
