"""A small, explicit media-fact projection for scientific asset browsers."""

from __future__ import annotations

import math
from typing import Any, Mapping


def asset_media_summary(
    metadata: Mapping[str, Any], checksum: str, kind: str
) -> dict[str, Any]:
    """Expose recorded values without filling unknowns with zeros or guesses."""

    def number(*values: Any, integer: bool = False) -> int | float | None:
        for value in values:
            if value is None or isinstance(value, bool):
                continue
            try:
                parsed = float(value)
            except (ValueError, TypeError, OverflowError):
                continue
            if (
                not math.isfinite(parsed)
                or parsed <= 0
                or (integer and not parsed.is_integer())
            ):
                continue
            return int(parsed) if integer else parsed
        return None

    geometry = metadata.get("line_scan_geometry") or {}
    if not isinstance(geometry, Mapping):
        geometry = {}
    digest = str(checksum).lower().removeprefix("sha256:")
    color = metadata.get("color_mode") or metadata.get("pixel_format")
    return {
        "width_px": number(
            metadata.get("width"), metadata.get("opencv_width"), integer=True
        ),
        "height_px": number(
            metadata.get("height"), metadata.get("opencv_height"), integer=True
        ),
        "frame_count": 1
        if kind == "image"
        else number(
            metadata.get("source_frame_count"),
            metadata.get("opencv_source_frame_count"),
            integer=True,
        ),
        "frame_rate_hz": number(metadata.get("fps"), metadata.get("opencv_fps")),
        "scan_rate_hz": number(
            metadata.get("scan_rate_hz"),
            metadata.get("line_scan_rate_hz"),
            geometry.get("line_rate_hz"),
            geometry.get("scan_rate_hz"),
        ),
        "color_mode": color if isinstance(color, str) else None,
        "duration_seconds": number(metadata.get("duration_seconds")),
        "sha256": digest
        if len(digest) == 64 and all(char in "0123456789abcdef" for char in digest)
        else None,
        "scan_mode": metadata.get("source_scan_mode")
        if isinstance(metadata.get("source_scan_mode"), str)
        and metadata.get("source_scan_mode") in {"area_scan", "line_scan"}
        else None,
        "line_scan_axis": geometry.get("scan_axis")
        if isinstance(geometry.get("scan_axis"), str)
        and geometry.get("scan_axis") in {"x", "y"}
        else None,
        "source_foreground_polarity": metadata.get("source_foreground_polarity")
        if isinstance(metadata.get("source_foreground_polarity"), str)
        and metadata.get("source_foreground_polarity") in {"dark", "bright"}
        else None,
    }
