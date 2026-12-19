"""Verify the files of a non-destructive Pelagia project snapshot."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import sqlite3
from datetime import datetime
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from uuid import UUID

import zstandard

from ..storage.archive_catalog import ArchiveCatalogIntegrityError, verify_sidecar


SNAPSHOT_FORMAT = "pelagia.project-archive.snapshot.v1"


@dataclass(frozen=True, slots=True)
class ProjectArchiveVerificationReceipt:
    """Immutable evidence produced by a successful snapshot verification.

    This identifies the bytes and UUID sidecar that were inspected. The source
    instance records detach authorization separately after an isolated restore.
    """

    archive_id: UUID
    project_id: UUID
    exported_at: datetime
    manifest_sha256: str
    content_sha256: str | None
    catalog_sha256: str
    catalog_entry_count: int
    catalog_entries_sha256: str
    project_updated_at: datetime | None
    lifecycle_revision: int | None
    archive_fence_id: UUID | None

    def as_dict(self) -> dict:
        return {
            "archive_id": self.archive_id,
            "project_id": self.project_id,
            "exported_at": self.exported_at,
            "manifest_sha256": self.manifest_sha256,
            "content_sha256": self.content_sha256,
            "catalog_sha256": self.catalog_sha256,
            "catalog_entry_count": self.catalog_entry_count,
            "catalog_entries_sha256": self.catalog_entries_sha256,
            "project_updated_at": self.project_updated_at,
            "lifecycle_revision": self.lifecycle_revision,
            "archive_fence_id": self.archive_fence_id,
            "detach_authorized": False,
        }


_PRIMARY_KINDS = {
    "projects": "project",
    "raw_assets": "asset",
    "runs": "acquisition_run",
    "processing_runs": "processing_run",
    "refinement_generations": "generation",
    "versioned_refined_rois": "observation",
    "frames": "frame",
    "detection_candidate": "candidate_roi",
    "detections_refined": "legacy_refined_roi",
}


def _catalog_kind(table: str, column: str) -> str:
    return _PRIMARY_KINDS.get(table, table) if column == "id" else f"{table}.{column}"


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

    restore_supported = manifest.get("restore_supported")
    if manifest.get("detach_eligible") is not False or type(restore_supported) is not bool:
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
    try:
        catalog_summary = verify_sidecar(
            files["catalog.sqlite"][0],
            expected_sha256=catalog["sha256"],
            expected_archive_id=archive_id,
        )
    except ArchiveCatalogIntegrityError as error:
        raise ValueError("Snapshot UUID catalog is invalid.") from error
    if catalog.get("entry_count") != catalog_summary.entry_count:
        raise ValueError("Snapshot UUID catalog count differs from its manifest.")

    content_sha256 = manifest.get("content_sha256")
    if content_sha256 is not None:
        if not isinstance(content_sha256, str) or not re.fullmatch(r"[a-f0-9]{64}", content_sha256):
            raise ValueError("Snapshot content binding digest is invalid.")
        binding = {
            "format": manifest["format"],
            "archive_id": manifest["archive_id"],
            "project_id": manifest["project_id"],
            "exported_at": manifest["exported_at"],
            "files": manifest["files"],
        }
        actual_content_sha256 = hashlib.sha256(
            json.dumps(binding, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        if actual_content_sha256 != content_sha256:
            raise ValueError("Snapshot content binding digest differs from its manifest.")

    provenance = manifest.get("provenance")
    project_updated_at = None
    lifecycle_revision = None
    archive_fence_id = None
    if isinstance(provenance, dict) and "project_updated_at" in provenance:
        try:
            project_updated_at = datetime.fromisoformat(provenance["project_updated_at"])
        except (TypeError, ValueError) as error:
            raise ValueError("Snapshot project update fence is invalid.") from error
        lifecycle_revision = provenance.get("lifecycle_revision")
        if project_updated_at.utcoffset() is None or type(lifecycle_revision) is not int or lifecycle_revision < 0:
            raise ValueError("Snapshot lifecycle fence is invalid.")
        fence_value = provenance.get("archive_fence_id")
        if fence_value is not None:
            try:
                archive_fence_id = UUID(fence_value)
            except (TypeError, ValueError) as error:
                raise ValueError("Snapshot archive fence is invalid.") from error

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

    dependencies = manifest.get("external_dependencies", {})
    if not isinstance(dependencies, dict):
        raise ValueError("Snapshot external dependency descriptor is invalid.")
    dependency_ledger = dependencies.get("ledger_path")
    if dependency_ledger is not None:
        if not isinstance(dependency_ledger, str) or dependency_ledger not in files:
            raise ValueError("Snapshot external dependency ledger is missing from its file inventory.")
        dependency_count = 0
        with files[dependency_ledger][0].open("rb") as ledger:
            for line in ledger:
                entry = json.loads(line)
                if not isinstance(entry, dict):
                    raise ValueError("Snapshot external dependency entry is invalid.")
                dependency_count += 1
                bundled = entry.get("bundled") is True
                if bundled:
                    name, checksum, size = entry.get("archive_path"), entry.get("sha256"), entry.get("size_bytes")
                    if name not in files or files[name][1] != checksum or not isinstance(size, int) or size < 0:
                        raise ValueError("Snapshot bundled dependency differs from its ledger.")
                elif dependencies.get("complete") is True:
                    raise ValueError("A complete dependency archive contains an unresolved entry.")
        if dependency_count != dependencies.get("reference_count"):
            raise ValueError("Snapshot external dependency count differs from its manifest.")
    elif dependencies.get("reference_count", 0) != 0:
        raise ValueError("Snapshot external dependency ledger is absent.")

    manifest_sha256 = hashlib.sha256(encoded).hexdigest()
    if restore_supported and (payloads.get("complete") is not True or dependencies.get("complete") is not True):
        raise ValueError("Restore support requires a complete dependency and payload archive.")
    receipt = ProjectArchiveVerificationReceipt(
        archive_id=archive_id,
        project_id=project_id,
        exported_at=exported_at,
        manifest_sha256=manifest_sha256,
        content_sha256=content_sha256,
        catalog_sha256=catalog_summary.file_sha256,
        catalog_entry_count=catalog_summary.entry_count,
        catalog_entries_sha256=catalog_summary.entries_sha256,
        project_updated_at=project_updated_at,
        lifecycle_revision=lifecycle_revision,
        archive_fence_id=archive_fence_id,
    )
    return {
        "archive_id": archive_id,
        "project_id": project_id,
        "exported_at": exported_at,
        "artifact": manifest_path,
        "artifact_sha256": manifest_sha256,
        "catalog": files["catalog.sqlite"][0],
        "catalog_sha256": catalog["sha256"],
        "catalog_entry_count": catalog_summary.entry_count,
        "catalog_entries_sha256": catalog_summary.entries_sha256,
        "receipt": receipt,
    }


def verify_project_snapshot_receipt(directory: Path) -> ProjectArchiveVerificationReceipt:
    """Return the verification receipt a detach workflow may persist or audit.

    The caller must perform an isolated restore before using this receipt to
    authorize detachment.
    """
    return verify_project_snapshot(directory)["receipt"]


def rehearse_project_snapshot_restore(directory: Path) -> dict:
    """Perform a no-write restore rehearsal against a verified native snapshot.

    Every compressed metadata CSV is decoded and its UUID coverage is compared
    with the compact SQLite catalog.  It opens no PostgreSQL connection and
    never mutates the archive.  It is not yet an isolated restore contract, so
    it cannot authorize a destructive detach.
    """
    verification = verify_project_snapshot(directory)
    snapshot = Path(directory).resolve(strict=True)
    manifest = json.loads((snapshot / "manifest.json").read_bytes())
    metadata, catalog = manifest.get("metadata"), manifest.get("catalog")
    if not isinstance(metadata, dict) or not isinstance(metadata.get("tables"), list):
        raise ValueError("Snapshot is missing its metadata table inventory.")
    if not isinstance(catalog, dict) or not isinstance(catalog.get("uuid_columns"), dict):
        raise ValueError("Snapshot lacks the UUID column inventory required for restore rehearsal.")

    table_rows: dict[str, int] = {}
    seen_tables: set[str] = set()
    uuid_columns = catalog["uuid_columns"]
    uri = verification["catalog"].resolve().as_uri() + "?mode=ro&immutable=1"
    with sqlite3.connect(uri, uri=True) as index:
        index.execute("PRAGMA trusted_schema = OFF")
        for descriptor in metadata["tables"]:
            if not isinstance(descriptor, dict):
                raise ValueError("Snapshot metadata table descriptor is invalid.")
            table = descriptor.get("table")
            relative = descriptor.get("path")
            columns = descriptor.get("columns")
            expected_rows = descriptor.get("row_count")
            if (
                not isinstance(table, str) or not table or table in seen_tables
                or not isinstance(relative, str) or not isinstance(columns, list)
                or any(not isinstance(column, str) for column in columns)
                or type(expected_rows) is not int or expected_rows < 0
            ):
                raise ValueError("Snapshot metadata table descriptor is invalid.")
            seen_tables.add(table)
            table_uuid_columns = uuid_columns.get(table, [])
            if (
                not isinstance(table_uuid_columns, list)
                or any(not isinstance(column, str) or column not in columns for column in table_uuid_columns)
            ):
                raise ValueError(f"Snapshot UUID metadata is invalid for table {table!r}.")
            path = _file(snapshot, relative)
            try:
                with path.open("rb") as raw, zstandard.ZstdDecompressor().stream_reader(raw) as compressed:
                    with io.TextIOWrapper(compressed, encoding="utf-8", newline="") as text:
                        reader = csv.DictReader(text)
                        if reader.fieldnames != columns:
                            raise ValueError(f"Snapshot CSV header differs for table {table!r}.")
                        row_count = 0
                        for row in reader:
                            row_count += 1
                            for column in table_uuid_columns:
                                if value := row[column]:
                                    record_id = UUID(value).bytes
                                    kind = _catalog_kind(table, column)
                                    found = index.execute(
                                        "SELECT 1 FROM archive_catalog_records "
                                        "WHERE record_id=? AND kind=? LIMIT 1",
                                        (record_id, kind),
                                    ).fetchone()
                                    if found is None:
                                        raise ValueError("Snapshot UUID catalog omits exported metadata.")
            except (OSError, UnicodeError, csv.Error, sqlite3.Error, zstandard.ZstdError, ValueError) as error:
                raise ValueError(f"Snapshot metadata cannot be rehearsed for table {table!r}.") from error
            if row_count != expected_rows:
                raise ValueError(f"Snapshot metadata row count differs for table {table!r}.")
            table_rows[table] = row_count
    return {
        "receipt": verification["receipt"],
        "table_rows": table_rows,
        "uuid_entry_count": verification["catalog_entry_count"],
        "payload_object_count": manifest["payloads"]["object_count"],
        "restore_authorized": False,
    }
