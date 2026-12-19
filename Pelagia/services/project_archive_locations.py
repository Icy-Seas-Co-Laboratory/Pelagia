"""Register archive locations and rebuild the local UUID index from verified sidecars."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from datetime import datetime
from pathlib import Path
from uuid import UUID

from ..storage.archive_catalog import ArchiveCatalogSource, rebuild_catalog
from ..storage.instance_administration import instance_state_directory
from .project_archive_verify import verify_project_snapshot


def catalog_directory(config) -> Path:
    return config.artifacts.local_root / "archive-catalog" / instance_state_directory(config).name


def _archive_root(config) -> Path:
    return (config.artifacts.project_archive_root or config.artifacts.local_root / "project-archives").resolve()


def _sha256(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _sibling(root: Path, directory: Path, name: str) -> Path:
    if not name or name in {".", ".."} or Path(name).name != name or "\\" in name:
        raise ValueError("An archive asset must be named by a single filename.")
    path = (directory / name).resolve(strict=True)
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError("Archive assets must be files inside the configured archives directory.")
    return path


def _read_manifest(root: Path, manifest_path: Path) -> dict:
    manifest_path = manifest_path.resolve(strict=True)
    if not manifest_path.is_relative_to(root) or not manifest_path.is_file():
        raise ValueError("The manifest must be a file inside the configured archives directory.")
    with manifest_path.open("rb") as file:
        encoded = file.read(65537)
    if len(encoded) > 65536:
        raise ValueError("The archive location manifest exceeds 64 KiB.")
    value = json.loads(encoded)
    if not isinstance(value, dict) or value.get("format") != "pelagia.archive-location.v1":
        raise ValueError("Unsupported archive location manifest format.")
    fields = ("archive_id", "project_id", "exported_at", "artifact", "catalog", "artifact_sha256", "catalog_sha256")
    if any(not isinstance(value.get(field), str) for field in fields):
        raise ValueError("The manifest requires UUIDs, an export timestamp, artifact and catalog filenames, and SHA-256 digests.")
    for field in ("artifact_sha256", "catalog_sha256"):
        if not re.fullmatch(r"[a-f0-9]{64}", value[field]):
            raise ValueError(f"{field} must be a lowercase SHA-256 digest.")
    exported_at = datetime.fromisoformat(value["exported_at"])
    if exported_at.utcoffset() is None:
        raise ValueError("The export timestamp must include a time zone.")
    return {
        "archive_id": UUID(value["archive_id"]),
        "project_id": UUID(value["project_id"]),
        "exported_at": exported_at,
        "artifact": _sibling(root, manifest_path.parent, value["artifact"]),
        "catalog": _sibling(root, manifest_path.parent, value["catalog"]),
        "artifact_sha256": value["artifact_sha256"],
        "catalog_sha256": value["catalog_sha256"],
    }


def _registered_sources(cursor, schema: str, directory: Path) -> list[ArchiveCatalogSource]:
    cursor.execute(f"SELECT id, catalog_sha256 FROM {schema}.project_archives ORDER BY id")
    return [
        ArchiveCatalogSource(directory, f"{row['id']}.sqlite", row["catalog_sha256"], row["id"])
        for row in cursor.fetchall()
    ]


def _lock(cursor, schema: str) -> None:
    cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"{schema}:archive-catalog",))


def register_archive_location(repository, manifest_path: Path) -> UUID:
    """Verify an operator-supplied archive and publish its searchable breadcrumbs."""
    root = _archive_root(repository.config)
    manifest = _read_manifest(root, manifest_path)
    if _sha256(manifest["artifact"]) != manifest["artifact_sha256"]:
        raise ValueError("Archive artifact checksum does not match its manifest.")
    return _register_verified_location(repository, root, manifest, artifact_kind="file")


def register_project_snapshot(repository, directory: Path) -> UUID:
    """Verify a native project snapshot before exposing its locations in search."""
    root = _archive_root(repository.config)
    snapshot = directory.resolve(strict=True)
    if snapshot == root or not snapshot.is_relative_to(root):
        raise ValueError("The snapshot must be inside the configured archives directory.")
    manifest = verify_project_snapshot(snapshot)
    return _register_verified_location(repository, root, manifest, artifact_kind="directory")


def _register_verified_location(repository, root: Path, manifest: dict, *, artifact_kind: str) -> UUID:
    artifact = manifest["artifact"]
    archive_id = manifest["archive_id"]
    state = catalog_directory(repository.config)
    sidecars = state / "sidecars"
    sidecars.mkdir(parents=True, exist_ok=True)
    locator = artifact.relative_to(root).as_posix()
    with repository.connect() as db, db.cursor() as cursor:
        _lock(cursor, repository.schema)
        cursor.execute(f"""INSERT INTO {repository.schema}.project_archives
            (id, project_id, catalog_sha256, exported_at) VALUES (%s, %s, %s, %s)
            ON CONFLICT (id) DO NOTHING
        """, (archive_id, manifest["project_id"], manifest["catalog_sha256"], manifest["exported_at"]))
        cursor.execute(f"""SELECT project_id, catalog_sha256, exported_at
            FROM {repository.schema}.project_archives WHERE id = %s""", (archive_id,))
        if cursor.fetchone() != {key: manifest[key] for key in ("project_id", "catalog_sha256", "exported_at")}:
            raise ValueError("That archive UUID is already registered with different metadata.")
        cursor.execute(f"""INSERT INTO {repository.schema}.project_archive_locations
            (archive_id, locator, artifact_sha256, artifact_kind) VALUES (%s, %s, %s, %s)
            ON CONFLICT (locator) DO NOTHING
        """, (archive_id, locator, manifest["artifact_sha256"], artifact_kind))
        cursor.execute(f"""SELECT archive_id, artifact_sha256, artifact_kind
            FROM {repository.schema}.project_archive_locations WHERE locator = %s""", (locator,))
        if cursor.fetchone() != {"archive_id": archive_id, "artifact_sha256": manifest["artifact_sha256"], "artifact_kind": artifact_kind}:
            raise ValueError("That location is already registered with a different archive or checksum.")
        cursor.execute(f"""UPDATE {repository.schema}.project_archive_locations
            SET availability = 'available', checked_at = now() WHERE locator = %s""", (locator,))
        with tempfile.NamedTemporaryFile(dir=sidecars, prefix=".catalog-", delete=False) as staging:
            temporary = Path(staging.name)
        try:
            shutil.copyfile(manifest["catalog"], temporary)
            if _sha256(temporary) != manifest["catalog_sha256"]:
                raise ValueError("Archive catalog checksum does not match its manifest.")
            with temporary.open("rb") as file:
                os.fsync(file.fileno())
            os.replace(temporary, sidecars / f"{archive_id}.sqlite")
            rebuild_catalog(state / "locations.sqlite", _registered_sources(cursor, repository.schema, sidecars))
        finally:
            temporary.unlink(missing_ok=True)
    return archive_id


def rebuild_archive_search(repository) -> None:
    """Rebuild from the retained local catalogs even with archive storage offline."""
    state = catalog_directory(repository.config)
    with repository.connect() as db, db.cursor() as cursor:
        _lock(cursor, repository.schema)
        rebuild_catalog(state / "locations.sqlite", _registered_sources(cursor, repository.schema, state / "sidecars"))


def check_archive_locations(repository, archive_id: UUID) -> list[dict]:
    """Check registered copies outside of the interactive UUID search path."""
    root = _archive_root(repository.config)
    with repository.connect() as db:
        rows = db.execute(f"""SELECT id, locator, artifact_sha256, artifact_kind
            FROM {repository.schema}.project_archive_locations WHERE archive_id = %s ORDER BY locator
        """, (archive_id,)).fetchall()
    if not rows:
        raise ValueError("No locations are registered for that archive UUID.")
    results = []
    for row in rows:
        path = root / row["locator"]
        try:
            resolved = path.resolve(strict=True)
            valid = resolved.is_relative_to(root) and resolved.is_file()
            if valid and row["artifact_kind"] == "directory":
                manifest = verify_project_snapshot(resolved.parent)
                valid = manifest["artifact_sha256"] == row["artifact_sha256"]
            elif valid:
                valid = _sha256(resolved) == row["artifact_sha256"]
            availability = "available" if valid else "unknown"
        except FileNotFoundError:
            availability = "offline"
        except (OSError, ValueError, KeyError, TypeError):
            availability = "unknown"
        with repository.connect() as db:
            result = db.execute(f"""UPDATE {repository.schema}.project_archive_locations
                SET availability = %s, checked_at = now() WHERE id = %s
                RETURNING locator, availability, checked_at
            """, (availability, row["id"])).fetchone()
        results.append(result)
    return results


def record_project_archive_restore(repository, receipt) -> None:
    """Record proof from a completed isolated restore of a registered archive."""
    if any(value is None for value in (
        receipt.archive_fence_id, receipt.project_updated_at, receipt.lifecycle_revision, receipt.content_sha256,
    )):
        raise ValueError("Only an independently restored frozen snapshot can authorize local detach.")
    schema = repository.schema
    with repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute(f"""INSERT INTO {schema}.project_archive_restore_receipts (
            archive_id,project_id,fence_id,lifecycle_revision,project_updated_at,
            manifest_sha256,content_sha256,catalog_sha256,catalog_entry_count,
            catalog_entries_sha256,verifier_version
        )
        SELECT %s,f.project_id,f.id,f.lifecycle_revision,f.project_updated_at,%s,%s,%s,%s,%s,%s
        FROM {schema}.project_archive_fences f
        JOIN {schema}.project_archives a ON a.project_id=f.project_id AND a.id=%s AND a.catalog_sha256=%s
        JOIN {schema}.project_archive_locations l ON l.archive_id=a.id AND l.artifact_kind='directory'
        WHERE f.project_id=%s AND f.id=%s AND f.lifecycle_revision=%s AND f.project_updated_at=%s
          AND l.artifact_sha256=%s AND l.availability='available'
        LIMIT 1
        ON CONFLICT (archive_id) DO UPDATE SET restored_at=now()
            WHERE {schema}.project_archive_restore_receipts.fence_id=EXCLUDED.fence_id
              AND {schema}.project_archive_restore_receipts.manifest_sha256=EXCLUDED.manifest_sha256""",
            (
                receipt.archive_id, receipt.manifest_sha256, receipt.content_sha256, receipt.catalog_sha256,
                receipt.catalog_entry_count, receipt.catalog_entries_sha256, "pelagia.native-restore.v1",
                receipt.archive_id, receipt.catalog_sha256, receipt.project_id, receipt.archive_fence_id,
                receipt.lifecycle_revision, receipt.project_updated_at, receipt.manifest_sha256,
            ),
        )
        if cursor.rowcount != 1:
            raise ValueError("The restored snapshot does not match an available registration and its active archive fence.")
        connection.commit()
