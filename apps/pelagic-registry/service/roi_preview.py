"""Generate bounded display proxies without changing the stored ROI payload."""

from __future__ import annotations

import base64
import io
import json
import math

import numpy as np
import zstandard as zstd
from PIL import Image

MAX_PREVIEW_PAYLOAD = 32 * 1024 * 1024
MAX_PREVIEW_PIXELS = 8 * 1024 * 1024
_ARRAY_ENCODINGS = {
    "raw",
    "raw_ndarray_c_order",
    "zstd",
    "zstandard",
    "zstd_ndarray_c_order",
}
_IMAGE_FORMATS = ("PNG", "JPEG", "TIFF", "WEBP", "BMP", "GIF")


def _display_array(array: np.ndarray) -> np.ndarray:
    if array.dtype == np.uint8:
        return array
    if array.dtype == np.bool_:
        return array.astype(np.uint8) * 255
    values = array.astype(np.float64)
    finite = np.isfinite(values)
    if not finite.any():
        return np.zeros(array.shape, dtype=np.uint8)
    low = np.min(values, where=finite, initial=np.inf)
    high = np.max(values, where=finite, initial=-np.inf)
    if high <= low:
        return np.where(finite, np.clip(low, 0, 255), 0).astype(np.uint8)
    # Divide first so the subtraction stays finite even for extreme float64 values.
    scale = max(abs(low), abs(high))
    values[~finite] = low
    values /= scale
    values -= low / scale
    values *= 255 / (high / scale - low / scale)
    return np.clip(values, 0, 255).astype(np.uint8)


def decode_preview_array(
    payload: bytes, coding: str, shape: object, dtype: str
) -> np.ndarray:
    dimensions = json.loads(shape) if isinstance(shape, str) else shape
    if not isinstance(dimensions, (list, tuple)) or len(dimensions) not in (2, 3):
        raise ValueError("Unsupported ROI raster shape")
    if any(type(value) is not int or value < 1 for value in dimensions):
        raise ValueError("Invalid ROI raster dimensions")
    if len(dimensions) == 3 and dimensions[2] not in (1, 3, 4):
        raise ValueError("Unsupported ROI channel count")
    if math.prod(dimensions[:2]) > MAX_PREVIEW_PIXELS:
        raise ValueError("ROI is too large to preview")
    raster_type = np.dtype(dtype)
    if raster_type.kind not in "biuf" or raster_type.itemsize > 8:
        raise ValueError("Unsupported ROI raster dtype")
    expected_bytes = math.prod(dimensions) * raster_type.itemsize
    if expected_bytes > MAX_PREVIEW_PAYLOAD:
        raise ValueError("ROI is too large to preview")
    if coding.startswith("zst"):
        declared_size = zstd.frame_content_size(payload)
        if declared_size not in (expected_bytes, zstd.CONTENTSIZE_UNKNOWN):
            raise ValueError("Compressed ROI size does not match its raster metadata")
        payload = zstd.ZstdDecompressor().decompress(
            payload, max_output_size=expected_bytes
        )
    if len(payload) != expected_bytes:
        raise ValueError("ROI bytes do not match its raster metadata")
    return np.frombuffer(payload, dtype=raster_type).reshape(dimensions)


def _array_image(
    payload: bytes, coding: str, shape: object, dtype: str, bgr: bool
) -> Image.Image:
    raster = _display_array(decode_preview_array(payload, coding, shape, dtype))
    if raster.ndim == 3 and raster.shape[2] == 1:
        raster = raster[:, :, 0]
    elif raster.ndim == 3 and bgr:
        raster = raster[:, :, [2, 1, 0, 3] if raster.shape[2] == 4 else [2, 1, 0]]
    return Image.fromarray(raster)


def _png_data_url(image: Image.Image, max_edge: int) -> str:
    if image.mode.startswith("I;16") or image.mode in {"I", "F"}:
        image = Image.fromarray(_display_array(np.asarray(image)))
    elif image.mode not in {"L", "RGB", "RGBA"}:
        image = image.convert("RGBA" if image.has_transparency_data else "RGB")
    image.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
    output = io.BytesIO()
    image.save(output, format="PNG")
    return "data:image/png;base64," + base64.b64encode(output.getvalue()).decode(
        "ascii"
    )


def preview_data_url(
    payload: bytes | None,
    encoding: str | None,
    shape: object,
    dtype: str | None,
    *,
    max_edge: int = 768,
    bgr: bool = False,
    exact_size: tuple[int, int] | None = None,
) -> str | None:
    if not payload or len(payload) > MAX_PREVIEW_PAYLOAD:
        return None
    coding = (encoding or "").lower()
    try:
        if coding in _ARRAY_ENCODINGS:
            if dtype is None:
                return None
            with _array_image(payload, coding, shape, dtype, bgr) as image:
                if exact_size is not None and image.size != exact_size:
                    return None
                return _png_data_url(image, max_edge)
        with Image.open(io.BytesIO(payload), formats=_IMAGE_FORMATS) as image:
            if image.width * image.height > MAX_PREVIEW_PIXELS:
                return None
            if exact_size is not None and image.size != exact_size:
                return None
            return _png_data_url(image, max_edge)
    except (
        Image.DecompressionBombError,
        OSError,
        OverflowError,
        TypeError,
        ValueError,
        zstd.ZstdError,
    ):
        return None
