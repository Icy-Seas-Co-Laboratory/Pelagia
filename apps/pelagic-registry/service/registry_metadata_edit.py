"""TOML interchange for the Registry dataset metadata editor."""

from __future__ import annotations

import json
import math
import re
import tomllib
from datetime import date, datetime, time
from typing import Any

CORE_KEYS = {
    "name": ("name", "training_set_name"),
    "title": ("title", "dataset_title"),
    "description": ("description",),
    "version": ("version",),
}
MAX_METADATA_BYTES = 256 * 1024


def parse_editor_toml(text: str) -> dict[str, Any]:
    if not isinstance(text, str) or len(text.encode()) > MAX_METADATA_BYTES:
        raise ValueError("Metadata TOML must be text under 256 KiB")
    parsed = tomllib.loads(text)
    dataset = parsed.get("dataset", {})
    if not isinstance(dataset, dict):
        raise ValueError("Use a [dataset] table for dataset fields")
    fields = {}
    for key, aliases in CORE_KEYS.items():
        supplied = [dataset[name] for name in aliases if name in dataset]
        if not supplied:
            continue
        if any(not isinstance(value, str) for value in supplied):
            raise ValueError(f"Dataset {key} must be quoted text")
        if any(value != supplied[0] for value in supplied):
            raise ValueError(f"Dataset {key} is defined with conflicting aliases")
        if key == "name" and not supplied[0].strip():
            raise ValueError("Dataset name cannot be empty")
        fields[key] = supplied[0]
    details = dict(parsed)
    remaining = {
        key: value
        for key, value in dataset.items()
        if all(key not in aliases for aliases in CORE_KEYS.values())
    }
    if remaining:
        details["dataset"] = remaining
    else:
        details.pop("dataset", None)
    return {"dataset": fields, "details": _json_types(details)}


def _json_types(value: Any) -> Any:
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: _json_types(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_types(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("Metadata numbers must be finite")
    return value


def editor_toml(info: dict[str, Any]) -> str:
    metadata = info.get("metadata") or {}
    dataset = metadata.get("dataset", {})
    fields = (
        {
            key: value
            for key, value in dataset.items()
            if all(key not in aliases for aliases in CORE_KEYS.values())
        }
        if isinstance(dataset, dict)
        else {}
    )
    fields.update({key: info[key] for key in CORE_KEYS if info.get(key) is not None})
    tables = {"dataset": fields, **{key: value for key, value in metadata.items() if key != "dataset"}}
    lines: list[str] = []
    _write_table(lines, tables)
    return "\n".join(lines) + "\n"


def _write_table(
    lines: list[str], values: dict[str, Any], path: tuple[str, ...] = (), *, array: bool = False
) -> None:
    if path:
        if lines:
            lines.append("")
        name = ".".join(_key(part) for part in path)
        lines.append(f"[[{name}]]" if array else f"[{name}]")
    subtables = []
    for key, value in values.items():
        if isinstance(value, dict):
            subtables.append((key, [value], False))
        elif isinstance(value, list) and value and all(isinstance(item, dict) for item in value):
            subtables.append((key, value, True))
        elif (entry := _assignment(key, value)) is not None:
            lines.append(entry)
    for key, tables, is_array in subtables:
        for table in tables:
            _write_table(lines, table, (*path, key), array=is_array)


def _key(key: str) -> str:
    return (
        key
        if re.fullmatch(r"[a-zA-Z0-9_-]+", key)
        else _string(key)
    )


def _assignment(key: str, value: Any) -> str | None:
    try:
        return f"{_key(key)} = {_toml_value(value)}"
    except ValueError:
        # Non-TOML legacy values stay in storage. The editor only sends changes.
        return None


def _toml_value(value: Any) -> str:
    if isinstance(value, dict):
        fields = [
            entry
            for key, item in value.items()
            if (entry := _assignment(key, item)) is not None
        ]
        return "{ " + ", ".join(fields) + " }"
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    if isinstance(value, str):
        return _string(value)
    if type(value) in (bool, int, float):
        return json.dumps(value, allow_nan=False)
    raise ValueError("Value has no TOML representation")


def _string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False).replace("\x7f", r"\u007f")
