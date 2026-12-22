"""Compute source-raster intensity for dataset-wide sorting without editing SQLite."""

from __future__ import annotations

import io
import json
import math
from collections import OrderedDict

MAX_CACHED_ASSETS = 50_000
_mean_cache: OrderedDict[tuple, float | None] = OrderedDict()


def mean_grayscale(
    digest: str,
    payload: bytes | None,
    encoding: str,
    shape: str | None,
    dtype: str | None,
    metadata: str | None,
) -> float | None:
    if payload is None:
        return None
    key = (digest, encoding, shape, dtype, metadata)
    if key in _mean_cache:
        _mean_cache.move_to_end(key)
        return _mean_cache[key]
    mean = _calculate_mean(payload, encoding, shape, dtype, metadata)
    _mean_cache[key] = mean
    if len(_mean_cache) > MAX_CACHED_ASSETS:
        _mean_cache.popitem(last=False)
    return mean


def _calculate_mean(payload, encoding, shape, dtype, metadata) -> float | None:
    import numpy as np
    import zstandard as zstd
    from PIL import Image

    from roi_preview import (
        MAX_PREVIEW_PAYLOAD,
        MAX_PREVIEW_PIXELS,
        _ARRAY_ENCODINGS,
        _IMAGE_FORMATS,
        decode_preview_array,
    )

    if not payload or len(payload) > MAX_PREVIEW_PAYLOAD:
        return None
    try:
        if encoding.lower() in _ARRAY_ENCODINGS:
            if not dtype:
                return None
            array = decode_preview_array(payload, encoding.lower(), shape, dtype)
            if array.ndim == 3 and array.shape[2] == 1:
                array = array[:, :, 0]
            elif array.ndim == 3:
                settings = json.loads(metadata or "{}")
                color_order = (
                    str(
                        settings.get(
                            "channel_order", settings.get("color_order", "RGB")
                        )
                    ).upper()
                    if isinstance(settings, dict)
                    else "RGB"
                )
                weights = (
                    (0.114, 0.587, 0.299)
                    if color_order.startswith("BGR")
                    else (0.299, 0.587, 0.114)
                )
                array = array[..., :3] @ np.asarray(weights)
        else:
            with Image.open(io.BytesIO(payload), formats=_IMAGE_FORMATS) as image:
                if image.width * image.height > MAX_PREVIEW_PIXELS:
                    return None
                if image.mode in ("1", "L", "I", "F") or image.mode.startswith("I;16"):
                    array = np.asarray(image)
                else:
                    array = np.asarray(image.convert("L"))
        finite = array[np.isfinite(array)] if array.dtype.kind == "f" else array
        mean = float(finite.mean(dtype=np.float64)) if finite.size else None
        return mean if mean is not None and math.isfinite(mean) else None
    except (
        Image.DecompressionBombError,
        OSError,
        OverflowError,
        TypeError,
        ValueError,
        zstd.ZstdError,
    ):
        return None
