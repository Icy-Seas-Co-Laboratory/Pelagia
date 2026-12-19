"""Write a native project archive with a compact UUID catalog.

A consistent read captures the declared scientific tables, available payloads
and optionally bundled local dependencies. Frozen archives can be restored
into isolation and verified separately before local removal.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO
from uuid import UUID, uuid4

import zstandard

from ..processing.ingest_analysis import bounded_source_identity, is_bounded_source_identity
from ..storage.archive_catalog import write_sidecar
from ..storage.project_archive_inventory import (
    INVENTORY_FORMAT,
    _DEPENDENCY_RULES,
    _PAYLOAD_RULES,
    _TABLE_RULES,
    build_project_archive_inventory_in_cursor,
)


SNAPSHOT_FORMAT = "pelagia.project-archive.snapshot.v1"
_COPY_FORMAT = "postgresql-csv-v1"
_BLOCK_BYTES = 1024 * 1024
_OBJECT_KEY = re.compile(r"^[0-9a-f]{64}$")
_OMITTED_COLUMNS = {
    "projects": frozenset({"kvstore_root_path"}),
    "processing_jobs": frozenset({"lease_token"}),
    "processing_submissions": frozenset({"claim_token", "claim_expires_at"}),
    "scientific_selection_freeze_requests": frozenset(
        {"backend_pid", "backend_started_at", "backend_application_name"}
    ),
}


class _PayloadSourceUnavailable(Exception):
    """A source store could not provide a complete, valid object stream."""


def write_project_archive_snapshot(
    context: Any,
    project_id: UUID | str,
    *,
    archive_id: UUID | str | None = None,
    archive_fence_id: UUID | str | None = None,
    include_payloads: bool = True,
    bundle_local_dependencies: bool | None = None,
    dependency_sample_limit: int = 20,
) -> dict[str, Any]:
    """Atomically publish a read-only directory snapshot under the archive root.

    The project must already be inactive and have no unexpired worker claims.
    A complete frozen snapshot can be restored into isolation. Detach always
    requires a separate receipt from that restore.
    """

    repository = context.repository
    project = str(UUID(str(project_id)))
    archive = UUID(str(archive_id)) if archive_id is not None else uuid4()
    archive_fence = UUID(str(archive_fence_id)) if archive_fence_id is not None else None
    require_dependency_coverage = archive_fence is not None
    bundle_dependencies = require_dependency_coverage if bundle_local_dependencies is None else bool(bundle_local_dependencies)
    exported_at = datetime.now(UTC)
    exported_text = exported_at.isoformat().replace("+00:00", "Z")
    root = _archive_root(context.config)
    final = root / str(archive)
    if final.exists() or final.is_symlink():
        raise FileExistsError(f"Archive directory already exists: {final}")

    stores, store_limitation = _streaming_project_stores(context, project)
    staging = Path(tempfile.mkdtemp(prefix=f".{archive}.", dir=root))
    try:
        files: list[dict[str, Any]] = []
        with repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            inventory = build_project_archive_inventory_in_cursor(
                repository,
                cursor,
                project,
                dependency_sample_limit=dependency_sample_limit,
            )
            _assert_snapshot_eligible(cursor, repository.schema, inventory)
            cursor.execute(
                f"""SELECT project.updated_at, lifecycle.revision AS lifecycle_revision
                    FROM {repository.schema}.projects project
                    JOIN {repository.schema}.project_asset_lifecycle lifecycle
                      ON lifecycle.project_id=project.id
                    WHERE project.id=%s""",
                (project,),
            )
            source_fence = cursor.fetchone()
            if source_fence is None:
                raise RuntimeError("Project lifecycle state is unavailable for archive snapshot.")
            if archive_fence is not None:
                cursor.execute(
                    f"""SELECT id, project_updated_at, lifecycle_revision
                        FROM {repository.schema}.project_archive_fences
                        WHERE project_id=%s AND id=%s""",
                    (project, archive_fence),
                )
                persisted_fence = cursor.fetchone()
                if (
                    persisted_fence is None
                    or persisted_fence["project_updated_at"] != source_fence["updated_at"]
                    or int(persisted_fence["lifecycle_revision"])
                    != int(source_fence["lifecycle_revision"])
                ):
                    raise RuntimeError("The archive fence does not match the frozen project state.")
            unknown = inventory["tables"]["unknown_ownership"]
            if unknown:
                names = ", ".join(row["table"] for row in unknown)
                raise RuntimeError(f"Archive ownership is undeclared for: {names}")

            columns = _ordered_columns(cursor, repository.schema)
            uuid_columns = _uuid_columns(cursor, repository.schema)
            existing = set(columns)
            table_counts = {
                row["table"]: int(row["row_count"])
                for row in inventory["tables"]["known"]
            }
            ownership = {
                row["table"]: row["ownership"]
                for row in inventory["tables"]["known"]
            }
            active_rules = sorted(
                (rule for rule in _TABLE_RULES if rule.table in existing),
                key=lambda rule: rule.table,
            )
            metadata_tables = []
            for rule in active_rules:
                included_columns = [
                    column for column in columns[rule.table]
                    if column not in _OMITTED_COLUMNS.get(rule.table, ())
                ]
                relative = Path("metadata") / f"{rule.table}.csv.zst"
                entry = _copy_table(
                    cursor,
                    repository.schema,
                    project,
                    rule,
                    included_columns,
                    staging / relative,
                )
                entry.update(
                    {
                        "path": relative.as_posix(),
                        "kind": "postgresql_table",
                        "table": rule.table,
                        "row_count": table_counts[rule.table],
                    }
                )
                files.append(entry)
                metadata_tables.append(
                    {
                        "table": rule.table,
                        "ownership": ownership[rule.table],
                        "row_count": table_counts[rule.table],
                        "columns": included_columns,
                        "omitted_columns": sorted(_OMITTED_COLUMNS.get(rule.table, ())),
                        "path": relative.as_posix(),
                    }
                )

            catalog_path = staging / "catalog.sqlite"
            catalog_counts: Counter[str] = Counter()
            write_sidecar(
                catalog_path,
                archive,
                _catalog_entries(
                    connection, repository.schema, project, active_rules,
                    uuid_columns, catalog_counts,
                ),
            )
            catalog_entry = _file_entry(staging, catalog_path, kind="uuid_catalog")
            files.append(catalog_entry)

            dependencies = _write_dependencies(
                connection, repository.schema, project, existing, staging,
                bundle_local_files=bundle_dependencies,
                require_complete=require_dependency_coverage,
                allowed_roots=_dependency_roots(context.config),
            )
            files.extend(dependencies.pop("files"))

            payloads = _write_payloads(
                connection,
                repository.schema,
                project,
                existing,
                staging,
                stores=stores,
                requested=bool(include_payloads),
                store_limitation=store_limitation,
            )
            files.extend(payloads.pop("files"))

            cursor.execute(
                f"""SELECT migration_id, checksum, applied_at
                    FROM {repository.schema}.schema_migrations ORDER BY migration_id"""
            )
            migrations = [
                {
                    "migration_id": str(row["migration_id"]),
                    "checksum": str(row["checksum"]),
                    "applied_at": row["applied_at"].isoformat(),
                }
                for row in cursor.fetchall()
            ]

        # The consistent snapshot has closed. Refuse publication if the project
        # was reactivated or acquired work while files were being written.
        _assert_still_inactive_and_idle(repository, project)
        files.sort(key=lambda row: row["path"])
        content_binding = {
            "format": SNAPSHOT_FORMAT,
            "archive_id": str(archive),
            "project_id": project,
            "exported_at": exported_text,
            "files": files,
        }
        content_sha256 = hashlib.sha256(_canonical_json(content_binding)).hexdigest()
        restore_supported = bool(payloads["complete"] and dependencies["complete"])
        manifest = {
            "format": SNAPSHOT_FORMAT,
            "archive_id": str(archive),
            "project_id": project,
            "exported_at": exported_text,
            "state": "snapshot",
            "detach_eligible": False,
            "restore_supported": restore_supported,
            "content_sha256": content_sha256,
            "files": files,
            "metadata": {
                "copy_format": _COPY_FORMAT,
                "compression": "zstd",
                "tables": metadata_tables,
            },
            "catalog": {
                "path": "catalog.sqlite",
                "sha256": catalog_entry["sha256"],
                "entry_count": sum(catalog_counts.values()),
                "kinds": dict(sorted(catalog_counts.items())),
                "uuid_columns": {
                    rule.table: sorted(
                        uuid_columns.get(rule.table, set())
                        - _OMITTED_COLUMNS.get(rule.table, frozenset())
                    )
                    for rule in active_rules
                    if uuid_columns.get(rule.table, set())
                },
            },
            "payloads": payloads,
            "external_dependencies": dependencies,
            "coverage": {
                **inventory["coverage"],
                "inventory_format": INVENTORY_FORMAT,
                "inventory": inventory,
                "complete": False,
                "archive_ready": False,
                "detach_eligible": False,
                "restore_supported": restore_supported,
            },
            "provenance": {
                "database_schema": repository.schema,
                "schema_migrations": migrations,
                "project_updated_at": source_fence["updated_at"].isoformat(),
                "lifecycle_revision": int(source_fence["lifecycle_revision"]),
                "archive_fence_id": None if archive_fence is None else str(archive_fence),
                "project_was_inactive": True,
                "unexpired_worker_claims": 0,
                "unexpired_submission_claims": 0,
                "snapshot_isolation": "REPEATABLE READ, READ ONLY",
            },
        }
        manifest_path = staging / "manifest.json"
        manifest_bytes = json.dumps(
            manifest, indent=2, sort_keys=True, ensure_ascii=False,
        ).encode("utf-8") + b"\n"
        _write_durable(manifest_path, manifest_bytes)
        manifest_sha256 = hashlib.sha256(manifest_bytes).hexdigest()
        _fsync_directory(staging)
        os.replace(staging, final)
        _fsync_directory(root)
        return {
            "archive_id": str(archive),
            "project_id": project,
            "exported_at": exported_text,
            "path": str(final),
            "manifest_path": str(final / "manifest.json"),
            "manifest_sha256": manifest_sha256,
            "content_sha256": content_sha256,
            "catalog_sha256": catalog_entry["sha256"],
            "manifest": manifest,
        }
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def _archive_root(config: Any) -> Path:
    configured = config.artifacts.project_archive_root
    root = Path(configured or config.artifacts.local_root / "project-archives").expanduser()
    root.mkdir(parents=True, exist_ok=True)
    resolved = root.resolve(strict=True)
    if not resolved.is_dir():
        raise ValueError("The configured project archive root must be a directory.")
    return resolved


def _assert_snapshot_eligible(cursor: Any, schema: str, inventory: dict[str, Any]) -> None:
    if inventory["project"]["is_active"]:
        raise RuntimeError("Deactivate the project before creating an archive snapshot.")
    cursor.execute(
        f"""SELECT count(*)::bigint AS active_claims
            FROM {schema}.processing_jobs
            WHERE project_id=%s AND status IN ('leased','working')
              AND lease_expires_at > statement_timestamp()""",
        (inventory["project"]["id"],),
    )
    if int(cursor.fetchone()["active_claims"]):
        raise RuntimeError("Wait for leased and working project jobs to finish or expire.")
    cursor.execute(
        f"""SELECT count(*)::bigint AS active_claims
            FROM {schema}.processing_submissions
            WHERE project_id=%s AND claim_token IS NOT NULL
              AND claim_expires_at > statement_timestamp()""",
        (inventory["project"]["id"],),
    )
    if int(cursor.fetchone()["active_claims"]):
        raise RuntimeError("Wait for claimed project submissions to finish or expire.")


def _assert_still_inactive_and_idle(repository: Any, project_id: str) -> None:
    with repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"""SELECT project.is_active,
                       count(job.id) FILTER (
                         WHERE job.status IN ('leased','working')
                           AND job.lease_expires_at > statement_timestamp()
                       )::bigint AS active_claims
                FROM {repository.schema}.projects project
                LEFT JOIN {repository.schema}.processing_jobs job ON job.project_id=project.id
                WHERE project.id=%s GROUP BY project.id""",
            (project_id,),
        )
        row = cursor.fetchone()
        cursor.execute(
            f"""SELECT count(*)::bigint AS active_claims
                FROM {repository.schema}.processing_submissions
                WHERE project_id=%s AND claim_token IS NOT NULL
                  AND claim_expires_at > statement_timestamp()""",
            (project_id,),
        )
        submission_claims = int(cursor.fetchone()["active_claims"])
    if row is None:
        raise RuntimeError("The project disappeared while its snapshot was written.")
    if row["is_active"] or int(row["active_claims"]) or submission_claims:
        raise RuntimeError("The project was reactivated or acquired work while its snapshot was written.")


def _ordered_columns(cursor: Any, schema: str) -> dict[str, list[str]]:
    cursor.execute(
        """SELECT table_name, column_name FROM information_schema.columns
           WHERE table_schema=%s AND is_generated='NEVER'
           ORDER BY table_name, ordinal_position""",
        (schema,),
    )
    result: dict[str, list[str]] = {}
    for row in cursor.fetchall():
        result.setdefault(str(row["table_name"]), []).append(str(row["column_name"]))
    return result


def _uuid_columns(cursor: Any, schema: str) -> dict[str, set[str]]:
    """Return UUID-valued columns in archiveable tables.

    The sidecar indexes every UUID exported in metadata rather than a
    hand-picked entity subset.  This keeps the archive inspectable as new
    project relationships are added over time.
    """
    cursor.execute(
        """SELECT table_name, column_name FROM information_schema.columns
           WHERE table_schema=%s AND data_type='uuid' AND is_generated='NEVER'
           ORDER BY table_name, ordinal_position""",
        (schema,),
    )
    result: dict[str, set[str]] = {}
    for row in cursor.fetchall():
        result.setdefault(str(row["table_name"]), set()).add(str(row["column_name"]))
    return result


def _quoted(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _copy_table(
    cursor: Any,
    schema: str,
    project_id: str,
    rule: Any,
    columns: list[str],
    destination: Path,
) -> dict[str, Any]:
    if not columns:
        raise RuntimeError(f"Archive table {rule.table} has no exportable columns.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    selected = ", ".join(f"item.{_quoted(column)}" for column in columns)
    query = (
        f"COPY (SELECT {selected} FROM {rule.from_sql(schema)} WHERE {rule.predicate}) "
        "TO STDOUT WITH (FORMAT CSV, HEADER TRUE, FORCE_QUOTE *, ENCODING 'UTF8')"
    )
    with destination.open("xb") as raw:
        with zstandard.ZstdCompressor(level=3).stream_writer(raw, closefd=False) as compressed:
            with cursor.copy(query, (project_id,)) as copy:
                while block := copy.read():
                    compressed.write(block)
        raw.flush()
        os.fsync(raw.fileno())
    return {
        "sha256": _sha256_path(destination),
        "size_bytes": destination.stat().st_size,
    }


def _catalog_entries(
    connection: Any,
    schema: str,
    project_id: str,
    rules: list[Any],
    uuid_columns: dict[str, set[str]],
    counts: Counter[str],
) -> Iterator[tuple[UUID, str]]:
    branches: list[str] = []
    parameters: list[str] = []
    primary_kinds = {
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
    for rule in rules:
        # Omitted transient columns are intentionally not part of exported
        # metadata and therefore must not be indexed in its UUID catalog.
        columns = uuid_columns.get(rule.table, set()) - _OMITTED_COLUMNS.get(rule.table, frozenset())
        if not columns:
            continue
        values = []
        for column in sorted(columns):
            kind = primary_kinds.get(rule.table, rule.table) if column == "id" else f"{rule.table}.{column}"
            values.append(f"(item.{_quoted(column)}, %s::text)")
            parameters.append(kind)
        # Project tables can have several UUID fields, so read each table
        # once and expand its exported values within the query.
        branches.append(
            f"SELECT entries.id, entries.kind FROM {rule.from_sql(schema)} "
            f"CROSS JOIN LATERAL (VALUES {', '.join(values)}) entries(id,kind) "
            f"WHERE entries.id IS NOT NULL AND ({rule.predicate})"
        )
        parameters.append(project_id)
    if not branches:
        return
    query = f"SELECT DISTINCT id, kind FROM ({' UNION ALL '.join(branches)}) records ORDER BY id, kind"
    name = f"archive_catalog_{uuid4().hex}"
    with connection.cursor(name=name) as cursor:
        cursor.execute(query, tuple(parameters))
        while rows := cursor.fetchmany(1_000):
            for row in rows:
                kind = str(row["kind"])
                counts[kind] += 1
                yield UUID(str(row["id"])), kind


def _write_dependencies(
    connection: Any,
    schema: str,
    project_id: str,
    existing: set[str],
    staging: Path,
    *,
    bundle_local_files: bool,
    require_complete: bool,
    allowed_roots: tuple[Path, ...],
) -> dict[str, Any]:
    rules = [rule for rule in _DEPENDENCY_RULES if set(rule.required_tables) <= existing]
    if not rules:
        return {"reference_count": 0, "verification": "complete", "bundled": True, "complete": True, "files": []}
    branches = [
        (f"SELECT '{rule.kind}'::text AS kind, '{rule.role}'::text AS role, "
         "dependency.record_id, dependency.locator, dependency.declared_bytes, dependency.checksum "
         f"FROM ({rule.query.format(schema=schema)}) dependency")
        for rule in rules
    ]
    query = (
        f"SELECT * FROM ({' UNION ALL '.join(branches)}) dependencies "
        "WHERE nullif(btrim(locator), '') IS NOT NULL ORDER BY kind, locator, record_id"
    )
    relative = Path("dependencies") / "external.jsonl"
    destination = staging / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    unresolved = 0
    files: list[dict[str, Any]] = []
    with destination.open("xb") as output:
        with connection.cursor(name=f"archive_dependencies_{uuid4().hex}") as cursor:
            cursor.execute(query, tuple(project_id for _ in rules))
            while rows := cursor.fetchmany(1_000):
                for row in rows:
                    locator = str(row["locator"])
                    record = {
                        "kind": str(row["kind"]),
                        "role": str(row["role"]),
                        "record_id": row["record_id"],
                        "locator": locator,
                        "declared_bytes": row["declared_bytes"],
                        "checksum": row["checksum"],
                        "availability": "unverified",
                        "bundled": False,
                    }
                    if bundle_local_files:
                        source = _local_dependency_source(locator, allowed_roots)
                        if source is not None:
                            size = source.stat().st_size
                            declared = row["declared_bytes"]
                            if declared is not None and int(declared) != size:
                                raise ValueError(f"External dependency size differs for {locator!r}.")
                            digest = _sha256_path(source)
                            _verify_dependency_identity(source, row["checksum"], digest)
                            relative_source = Path("dependencies") / "files" / digest
                            destination_source = staging / relative_source
                            if not destination_source.exists():
                                destination_source.parent.mkdir(parents=True, exist_ok=True)
                                shutil.copyfile(source, destination_source)
                                with destination_source.open("rb") as copied:
                                    os.fsync(copied.fileno())
                                copied_entry = _file_entry(staging, destination_source, kind="external_dependency")
                                if copied_entry["sha256"] != digest or copied_entry["size_bytes"] != size:
                                    raise ValueError(f"External dependency changed during export: {locator!r}.")
                                files.append(copied_entry)
                            record.update({
                                "availability": "verified", "bundled": True,
                                "archive_path": relative_source.as_posix(),
                                "sha256": digest, "size_bytes": size,
                            })
                        else:
                            unresolved += 1
                    else:
                        unresolved += 1
                    output.write(_json_line(record))
                    count += 1
        output.flush()
        os.fsync(output.fileno())
    if require_complete and unresolved:
        raise RuntimeError("Archive fence requires every external dependency to be a bundled verified local file.")
    entry = _file_entry(staging, destination, kind="external_dependency_ledger")
    files.append(entry)
    return {
        "reference_count": count,
        "verification": "complete" if unresolved == 0 else "incomplete",
        "bundled": unresolved == 0,
        "complete": unresolved == 0,
        "ledger_path": relative.as_posix(),
        "ledger_sha256": entry["sha256"],
        "files": files,
    }


def _dependency_roots(config: Any) -> tuple[Path, ...]:
    browser = config.file_browser
    roots = [browser.root_path_import_dir, *browser.allowed_root_paths, config.artifacts.local_root]
    return tuple(Path(root).expanduser().resolve() for root in roots)


def _verify_dependency_identity(source: Path, declared: str | None, sha256: str) -> None:
    if declared is None:
        return
    digest = declared.removeprefix("sha256:")
    if re.fullmatch(r"[a-fA-F0-9]{64}", digest) and digest.lower() != sha256:
        raise ValueError(f"External dependency SHA-256 differs for {source!s}.")
    # Only regular files reach this check, so use the single-file variant of
    # the acquisition identity, which does not depend on a frame decoder.
    if is_bounded_source_identity(declared) and bounded_source_identity(source, "video") != declared:
        raise ValueError(f"External dependency source identity differs for {source!s}.")


def _local_dependency_source(locator: str, allowed_roots: tuple[Path, ...]) -> Path | None:
    """Resolve an approved regular local file without interpreting URI schemes."""
    if not locator or "://" in locator:
        return None
    source = Path(locator)
    if not source.is_absolute() or source.is_symlink():
        return None
    try:
        resolved = source.resolve(strict=True)
    except OSError:
        return None
    return resolved if any(resolved.is_relative_to(root) for root in allowed_roots) and resolved.is_file() else None


def _payload_reference_query(schema: str, existing: set[str]) -> tuple[str, tuple[str, ...]]:
    rules = [rule for rule in _PAYLOAD_RULES if set(rule.required_tables) <= existing]
    if not rules:
        return "", ()
    branches = [
        f"SELECT payload.object_key FROM ({rule.query.format(schema=schema)}) payload"
        for rule in rules
    ]
    query = (
        f"SELECT DISTINCT btrim(object_key) AS object_key FROM ({' UNION ALL '.join(branches)}) refs "
        "WHERE nullif(btrim(object_key), '') IS NOT NULL ORDER BY object_key"
    )
    return query, tuple(rule.source for rule in rules)


def _write_payloads(
    connection: Any,
    schema: str,
    project_id: str,
    existing: set[str],
    staging: Path,
    *,
    stores: list[Any],
    requested: bool,
    store_limitation: str | None,
) -> dict[str, Any]:
    query, sources = _payload_reference_query(schema, existing)
    if not requested:
        return {
            "requested": False,
            "included": False,
            "complete": False,
            "object_count": 0,
            "total_bytes": 0,
            "unavailable_count": 0,
            "known_reference_sources": list(sources),
            "limitation": "Payload inclusion was explicitly disabled.",
            "files": [],
        }
    if not query:
        return {
            "requested": True,
            "included": True,
            "complete": True,
            "object_count": 0,
            "total_bytes": 0,
            "unavailable_count": 0,
            "known_reference_sources": [],
            "files": [],
        }

    ledger_relative = Path("payloads") / "checksums.jsonl"
    unavailable_relative = Path("payloads") / "unavailable.jsonl"
    ledger = staging / ledger_relative
    unavailable = staging / unavailable_relative
    ledger.parent.mkdir(parents=True, exist_ok=True)
    copied = 0
    copied_bytes = 0
    unavailable_count = 0
    with ledger.open("xb") as checksum_output, unavailable.open("xb") as unavailable_output:
        with connection.cursor(name=f"archive_payloads_{uuid4().hex}") as cursor:
            cursor.execute(query, tuple(project_id for _source in sources))
            while rows := cursor.fetchmany(1_000):
                for row in rows:
                    key = str(row["object_key"])
                    if _OBJECT_KEY.fullmatch(key) is None:
                        raise ValueError(f"Unsafe or unsupported payload object key {key!r}.")
                    relative = Path("payloads") / "objects" / key[:2] / key
                    destination = staging / relative
                    result = _copy_payload_object(stores, key, destination)
                    if result is None:
                        unavailable_output.write(_json_line({
                            "object_key": key,
                            "reason": "streaming_store_unavailable" if not stores else "not_found_or_unavailable",
                        }))
                        unavailable_count += 1
                        continue
                    checksum_output.write(_json_line({
                        "path": relative.as_posix(),
                        "sha256": result["sha256"],
                        "size_bytes": result["size_bytes"],
                    }))
                    copied += 1
                    copied_bytes += result["size_bytes"]
        for output in (checksum_output, unavailable_output):
            output.flush()
            os.fsync(output.fileno())

    files = [_file_entry(staging, ledger, kind="payload_checksum_ledger")]
    unavailable_path = None
    unavailable_sha256 = None
    if unavailable_count:
        entry = _file_entry(staging, unavailable, kind="unavailable_payload_ledger")
        files.append(entry)
        unavailable_path, unavailable_sha256 = unavailable_relative.as_posix(), entry["sha256"]
    else:
        unavailable.unlink()
    complete = unavailable_count == 0
    return {
        "requested": True,
        "included": copied > 0 or complete,
        "complete": complete,
        "object_count": copied,
        "total_bytes": copied_bytes,
        "unavailable_count": unavailable_count,
        "ledger_path": ledger_relative.as_posix(),
        "ledger_sha256": files[0]["sha256"],
        "unavailable_ledger_path": unavailable_path,
        "unavailable_ledger_sha256": unavailable_sha256,
        "known_reference_sources": list(sources),
        "limitation": store_limitation if unavailable_count else None,
        "files": files,
    }


def _streaming_project_stores(context: Any, project_id: str) -> tuple[list[Any], str | None]:
    stores: list[Any] = []
    errors: list[str] = []
    for method_name in ("kvstore_for_project", "hot_storage_for_project"):
        method = getattr(context, method_name, None)
        if method is None:
            continue
        try:
            store = method(project_id, initialize=False) if method_name == "kvstore_for_project" else method(project_id)
        except Exception as exc:  # Endpoint/config detail is not archive content.
            errors.append(type(exc).__name__)
            continue
        if store is None or not (hasattr(store, "open_object") or hasattr(store, "get_stream")):
            continue
        identity = (getattr(store, "endpoint", None), getattr(store, "root_path", None), id(store))
        if any(
            identity[:2] == (
                getattr(existing, "endpoint", None), getattr(existing, "root_path", None),
            )
            for existing in stores
        ):
            continue
        stores.append(store)
    if stores:
        return stores, None
    detail = f" ({', '.join(sorted(set(errors)))})" if errors else ""
    return [], "No configured project payload store exposes a streaming read API" + detail + "."


@contextmanager
def _open_payload(store: Any, key: str) -> Iterator[BinaryIO]:
    if hasattr(store, "open_object"):
        with store.open_object(key) as stream:
            yield stream
        return
    if hasattr(store, "get_stream"):
        with store.get_stream(key) as stream:
            yield stream
        return
    raise TypeError("Payload store does not support streaming reads.")


def _copy_payload_object(stores: list[Any], key: str, destination: Path) -> dict[str, Any] | None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    for store in stores:
        digest = hashlib.sha256()
        size = 0
        try:
            with destination.open("xb") as output:
                for encoded in _payload_blocks(store, key):
                    digest.update(encoded)
                    size += len(encoded)
                    output.write(encoded)
                output.flush()
                os.fsync(output.fileno())
            return {"sha256": digest.hexdigest(), "size_bytes": size}
        except _PayloadSourceUnavailable:
            # Source-store failures may fall through to a second configured
            # store. Local open, write, flush, fsync, or unlink errors abort.
            if destination.exists() or destination.is_symlink():
                destination.unlink()
            continue
    return None


def _payload_blocks(store: Any, key: str) -> Iterator[bytes]:
    try:
        with _open_payload(store, key) as source:
            declared_size = _content_length(source)
            received = 0
            while True:
                block = source.read(_BLOCK_BYTES)
                if not block:
                    break
                if not isinstance(block, (bytes, bytearray, memoryview)):
                    raise TypeError("Payload streams must yield bytes.")
                encoded = bytes(block)
                received += len(encoded)
                yield encoded
            if declared_size is not None and received != declared_size:
                raise ValueError(
                    f"Payload stream length {received} did not match declared {declared_size}."
                )
    except (KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
        raise _PayloadSourceUnavailable from exc


def _content_length(source: BinaryIO) -> int | None:
    headers = getattr(source, "headers", None)
    value = headers.get("Content-Length") if headers is not None else None
    if value is None:
        return None
    length = int(value)
    if length < 0:
        raise ValueError("Payload Content-Length cannot be negative.")
    return length


def _file_entry(root: Path, path: Path, *, kind: str) -> dict[str, Any]:
    resolved_root = root.resolve(strict=True)
    resolved = path.resolve(strict=True)
    if not resolved.is_relative_to(resolved_root) or not resolved.is_file() or resolved.is_symlink():
        raise ValueError("Archive files must be regular files beneath the staging directory.")
    return {
        "path": resolved.relative_to(resolved_root).as_posix(),
        "sha256": _sha256_path(resolved),
        "size_bytes": resolved.stat().st_size,
        "kind": kind,
    }


def _sha256_path(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(_BLOCK_BYTES), b""):
            digest.update(block)
    return digest.hexdigest()


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    ).encode("utf-8")


def _json_line(value: dict[str, Any]) -> bytes:
    return _canonical_json({key: item for key, item in value.items() if item is not None}) + b"\n"


def _write_durable(path: Path, payload: bytes) -> None:
    with path.open("xb") as output:
        output.write(payload)
        output.flush()
        os.fsync(output.fileno())


def _fsync_directory(path: Path) -> None:
    try:
        descriptor = os.open(path, os.O_DIRECTORY)
    except (AttributeError, OSError):  # pragma: no cover - platform dependent
        return
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
