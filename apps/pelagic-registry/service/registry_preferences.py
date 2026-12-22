"""Read and write portable Registry display and keyboard preferences."""

from __future__ import annotations

import json
import os
import tempfile
import tomllib
from pathlib import Path
from typing import Any

MAX_BYTES = 65_536
SETTING_KEYS = (
    "theme",
    "invert",
    "show_evidence",
    "text_scale",
    "padding_scale",
    "density",
    "pixel_tiles",
    "tile_scale",
    "table_thumbnail_scale",
    "standard_left",
    "standard_right",
    "wide_left",
    "wide_right",
)


def read_preferences(path: Path) -> dict[str, Any]:
    with path.open("rb") as source:
        payload = source.read(MAX_BYTES + 1)
    if len(payload) > MAX_BYTES:
        raise ValueError("Preferences file is too large")
    data = tomllib.loads(payload.decode("utf-8"))
    if data.get("version") != 1 or not isinstance(data.get("display"), dict):
        raise ValueError("Choose a Pelagic Registry preferences TOML file")
    if not isinstance(data.get("shortcuts", {}), dict) or not isinstance(
        data.get("label_shortcuts", {}), dict
    ):
        raise ValueError("Invalid shortcut settings")
    return data


def write_preferences(path: Path, settings: dict[str, Any]) -> None:
    lines = ["version = 1", "", "[display]"]
    for key in SETTING_KEYS:
        value = settings.get(key)
        if type(value) in (str, bool, float, int):
            lines.append(
                f"{key} = {json.dumps(value, ensure_ascii=False, allow_nan=False)}"
            )
    for table in ("shortcuts", "label_shortcuts"):
        values = settings.get(table, {})
        if not isinstance(values, dict):
            raise ValueError("Invalid shortcut settings")
        lines.extend(("", f"[{table}]"))
        for key, value in sorted(values.items()):
            if isinstance(value, str):
                lines.append(
                    f"{json.dumps(key, ensure_ascii=False)} = {json.dumps(value, ensure_ascii=False)}"
                )
    payload = ("\n".join(lines) + "\n").encode()
    if len(payload) > MAX_BYTES:
        raise ValueError("Preferences file is too large")
    # Validate the entire file before reserving the selected destination.
    tomllib.loads(payload.decode())
    fd, name = tempfile.mkstemp(prefix=".registry-preferences-", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(payload)
        os.link(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
