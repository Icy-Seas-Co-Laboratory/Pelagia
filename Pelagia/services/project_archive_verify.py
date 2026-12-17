"""Verify the files of a non-destructive Pelagia project snapshot."""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime
from pathlib import Path, PurePosixPath
from uuid import UUID


SNAPSHOT_FORMAT = "pelagia.project-archive.snapshot.v1"


def _file(directory: Path, value: str) -> Path:
    if not isinstance(value, str) or "\\" in value:
        raise ValueError("Snapshot file paths must be relative POSIX paths.")
    relative = PurePosixPath(value)
    if relative.is_absolute() or not relative.parts or ".." in relative.parts or relative.as_posix() != value:
        raise ValueError("Snapshot contains an unsafe file path.")
    path = directory.joinpath(*relative.parts)
    if path.resolve(strict=True) != path or not path.is_file():
        raise ValueError(f"Snapshot file is not a regular file inside the snapshot: {value}")
    return path


def _verify_file(directory: Path, entry: dict) -> tuple[str, Path, int]:
    if not isinstance(entry, dict):
        raise ValueError("Snapshot file entries must be objects.")
    name, checksum, size = entry.get("path"), entry.get("sha256"), entry.get("size_bytes")
    if not isinstance(checksum, str) or not re.fullmatch(r"[a-f0-9]{64}", checksum):
        raise ValueError("Snapshot file entry requires a lowercase SHA-256 digest.")
    if type(size) is not int or size < 0:
        raise ValueError("Snapshot file entry requires a nonnegative size.")
    path = _file(directory, name)
    with path.open("rb") as stream:
        stat = os.fstat(stream.fileno())
        if stat.st_size != size or hashlib.file_digest(stream, "sha256").hexdigest() != checksum:
            raise ValueError(f"Snapshot checksum or size differs for {name}.")
    return name, path, size


def verify_project_snapshot(directory: Path) -> dict:
    """Read the small manifest and verify each declared file against its digest."""
    directory = directory.resolve(strict=True)
    manifest_path = _file(directory, "manifest.json")
    with manifest_path.open("rb") as stream:
        encoded = stream.read(1048577)
    if len(encoded) > 1048576:
        raise ValueError("Snapshot manifest exceeds 1 MiB.")
    manifest = json.loads(encoded)
    if not isinstance(manifest, dict) or manifest.get("format") != SNAPSHOT_FORMAT:
        raise ValueError("Unsupported Pelagia project snapshot format.")

    if manifest.get("detach_eligible") is not False or manifest.get("restore_supported") is not False:
        raise ValueError("Snapshot declares an unsupported restore or detach policy.")
    if any(not isinstance(manifest.get(key), str) for key in ("archive_id", "project_id", "exported_at")):
        raise ValueError("Snapshot is missing its archive UUID, project UUID or export timestamp.")
    if not isinstance(manifest.get("files"), list) or any(
        not isinstance(manifest.get(key), dict) for key in ("catalog", "payloads")
    ):
        raise ValueError("Snapshot is missing its file inventory, catalog, or payload descriptor.")
    archive_id = UUID(manifest["archive_id"])
    project_id = UUID(manifest["project_id"])
    exported_at = datetime.fromisoformat(manifest["exported_at"])
    if exported_at.utcoffset() is None:
        raise ValueError("Snapshot export timestamp must include a time zone.")

    files = {}
    catalog = manifest["catalog"]
    payloads = manifest["payloads"]
    for entry in manifest["files"]:
        name, path, _size = _verify_file(directory, entry)
        if name in files or name == "manifest.json":
            raise ValueError("Snapshot repeats a file entry.")
        files[name] = (path, entry["sha256"])
    if "catalog.sqlite" not in files or files["catalog.sqlite"][1] != catalog.get("sha256") or catalog.get("path") != "catalog.sqlite":
        raise ValueError("Snapshot catalog descriptor does not match its file inventory.")

    ledger_path = payloads.get("ledger_path")
    if ledger_path is not None:
        if not isinstance(ledger_path, str) or ledger_path not in files:
            raise ValueError("Snapshot payload ledger is missing from its file inventory.")
        previous = ""
        count = 0
        total = 0
        with files[ledger_path][0].open("rb") as ledger:
            while line := ledger.readline(16385):
                if len(line) > 16384 or not line.endswith(b"\n"):
                    raise ValueError("Invalid snapshot payload ledger line.")
                entry = json.loads(line)
                if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
                    raise ValueError("Invalid snapshot payload entry.")
                name = entry["path"]
                if name <= previous or not name.startswith("payloads/") or name in files:
                    raise ValueError("Snapshot payload ledger must contain distinct, ascending payload paths.")
                _, _, size = _verify_file(directory, entry)
                previous = name
                count += 1
                total += size
        if count != payloads.get("object_count") or total != payloads.get("total_bytes"):
            raise ValueError("Snapshot payload ledger counts or bytes differ from the manifest.")
    elif payloads.get("object_count") != 0 or payloads.get("total_bytes") != 0:
        raise ValueError("Snapshot omits the payload checksum ledger.")

    return {
        "archive_id": archive_id,
        "project_id": project_id,
        "exported_at": exported_at,
        "artifact": manifest_path,
        "artifact_sha256": hashlib.sha256(encoded).hexdigest(),
        "catalog": files["catalog.sqlite"][0],
        "catalog_sha256": catalog["sha256"],
    }
