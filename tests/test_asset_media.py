from Pelagia.services.asset_media import asset_media_summary


def test_media_projection_keeps_unknowns_distinct_from_recorded_numbers():
    result = asset_media_summary(
        {
            "width": "2048",
            "height": 2048,
            "fps": 30,
            "duration_seconds": 15,
            "pixel_format": "gray",
            "line_scan_geometry": {"scan_axis": "y", "line_rate_hz": 8000},
        },
        "sha256:" + "a" * 64,
        "video",
    )
    assert result["width_px"] == 2048 and result["frame_rate_hz"] == 30
    assert result["scan_rate_hz"] == 8000 and result["color_mode"] == "gray"
    assert result["duration_seconds"] == 15 and result["sha256"] == "a" * 64
    assert result["frame_count"] is None
    missing = asset_media_summary(
        {"width": True, "fps": "nan", "source_frame_count": 0},
        "uncomputed:size=0",
        "video",
    )
    assert all(value is None for value in missing.values())
