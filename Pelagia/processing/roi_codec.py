"""Lossless storage for co-registered ROI intensity and mask planes."""

from __future__ import annotations

import numpy as np
import zstandard


ROI_IMAGE_FORMAT = "zstd_roi_image_v1"
ROI_MASK_FORMAT = "zstd_roi_mask_v1"
ROI_ZSTD_LEVEL = 1
_FORMATS = (ROI_IMAGE_FORMAT, ROI_MASK_FORMAT)


def pack_roi(image: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Pack image and mask in channel order without narrowing either input."""
    image, mask = np.asarray(image), np.asarray(mask)
    if image.ndim != 2 or image.shape != mask.shape or not image.size:
        raise ValueError("ROI packing requires a nonempty grayscale image and matching mask.")
    if image.dtype.kind not in "biuf" or mask.dtype.kind not in "biuf":
        raise ValueError("ROI packing requires real numeric arrays.")
    dtype = np.result_type(image.dtype, mask.dtype)
    # NumPy treats int64 to float64 as a safe cast even though full-width
    # integer values cannot all be represented in a floating-point mantissa.
    if dtype.kind == "f":
        for plane in (image, mask):
            if plane.dtype.kind in "iu":
                magnitude_bits = np.iinfo(plane.dtype).bits - (plane.dtype.kind == "i")
                if magnitude_bits > np.finfo(dtype).nmant + 1:
                    raise ValueError("ROI packing would lose integer precision.")
    return np.stack((image, mask), axis=-1)


def encode_packed_roi(packed: np.ndarray) -> bytes:
    if packed.ndim != 3 or packed.shape[-1] != 2 or not packed.size or packed.dtype.kind not in "biuf":
        raise ValueError("Packed ROI must be a nonempty numeric H×W×2 array.")
    return zstandard.ZstdCompressor(level=ROI_ZSTD_LEVEL, threads=1).compress(packed.tobytes(order="C"))


def encode_roi_pair(image: np.ndarray, mask: np.ndarray) -> bytes:
    return encode_packed_roi(pack_roi(image, mask))


def roi_plane_index(format_name: str | None) -> int | None:
    if format_name is None:
        return None
    base = str(format_name).partition(":")[0]
    return _FORMATS.index(base) if base in _FORMATS else None


def roi_plane_format(base: str, packed_dtype: object, logical_dtype: object) -> str:
    if base not in _FORMATS:
        raise ValueError("Unknown packed ROI plane format.")
    physical, logical = np.dtype(packed_dtype), np.dtype(logical_dtype)
    return base if physical == logical else f"{base}:{physical.str}"


def roi_plane_dtype(format_name: str, logical_dtype: object) -> np.dtype:
    logical = np.dtype(logical_dtype)
    _, separator, suffix = format_name.partition(":")
    physical = np.dtype(suffix) if separator else logical
    if (
        (separator and suffix != physical.str)
        or physical.kind not in "biuf"
        or logical.kind not in "biuf"
        or not np.can_cast(logical, physical, casting="safe")
    ):
        raise ValueError("Packed ROI has an invalid physical or logical dtype.")
    return physical


def decode_roi_plane(payload: bytes, format_name: str, dtype: object, shape: object) -> np.ndarray:
    index = roi_plane_index(format_name)
    if index is None:
        raise ValueError("Packed ROI requires a channel format.")
    return decode_packed_roi(payload, roi_plane_dtype(format_name, dtype), shape)[..., index].astype(
        np.dtype(dtype), order="C", copy=True,
    )


def decode_packed_roi(payload: bytes, physical: np.dtype, shape: object) -> np.ndarray:
    if not isinstance(shape, (tuple, list)) or len(shape) != 2:
        raise ValueError("Packed ROI requires a channel format and a two-dimensional shape.")
    if any(not isinstance(size, (int, np.integer)) or isinstance(size, bool) or size < 1 for size in shape):
        raise ValueError("Packed ROI has an invalid logical shape.")
    height, width = map(int, shape)
    expected = height * width * 2 * physical.itemsize
    if zstandard.frame_content_size(payload) != expected:
        raise ValueError("Packed ROI expansion does not match its dimensions.")
    data = zstandard.ZstdDecompressor().decompress(payload, allow_extra_data=False)
    return np.frombuffer(data, dtype=physical).reshape(height, width, 2)
