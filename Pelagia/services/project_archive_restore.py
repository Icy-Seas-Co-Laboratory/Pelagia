"""Guarded import of a native project archive into an isolated Pelagia target.

This service deliberately does not register a detach receipt.  The caller must
first provision an independent database/schema and dedicated payload namespace,
then persist the returned proof through the archive-lifecycle service.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import sqlite3
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from itertools import zip_longest
from pathlib import Path
from typing import Any
from uuid import UUID

import zstandard

from ..storage.project_archive_inventory import _TABLE_RULES
from ..storage.project_purge import _deletion_order
from .project_archive_snapshot import _catalog_entries, _ordered_columns, _uuid_columns
from .project_archive_verify import (
    ProjectArchiveVerificationReceipt,
    rehearse_project_snapshot_restore,
    verify_project_snapshot,
)


_DEFERRED_COLUMNS = {
    "processing_presets": ("current_revision_id",),
    "explorer_experiments": ("current_revision_id",),
    "roi_interchange_generations": ("extension_staged_at",),
}


def restore_project_archive_snapshot(
    target_repository: Any,
    target_store: Any,
    directory: Path,
    *,
    source_identity: str,
    target_identity: str,
) -> ProjectArchiveVerificationReceipt:
    """Import a verified snapshot into an empty, independently provisioned target.

    ``source_identity`` and ``target_identity`` are operationally supplied,
    durable database/namespace identities. They must differ; this prevents an
    accidental in-place import. The destination store must already belong only
    to the target project. Payload objects are uploaded and verified before
    metadata is committed, so a database never commits references to missing
    archive payloads. Orphaned target payloads are possible after a database
    failure and are intentionally left for that isolated namespace's GC.
    """
    if not source_identity or not target_identity or source_identity == target_identity:
        raise ValueError("Archive restore requires distinct non-empty source and target identities.")
    rehearsal = rehearse_project_snapshot_restore(directory)
    verification = verify_project_snapshot(directory)
    snapshot = Path(directory).resolve(strict=True)
    manifest = json.loads((snapshot / "manifest.json").read_bytes())
    payloads = manifest["payloads"]
    if not payloads.get("complete"):
        raise ValueError("An incomplete payload archive cannot be restored.")
    if not manifest.get("external_dependencies", {}).get("complete"):
        raise ValueError("An archive with unresolved external dependencies cannot be restored.")
    project_id = verification["project_id"]
    tables = manifest["metadata"]["tables"]
    descriptors = {item["table"]: item for item in tables}
    _preflight_empty_target(target_repository)
    _materialize_payloads(snapshot, payloads, target_store)
    with target_repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE")
        rules = {rule.table: rule for rule in _TABLE_RULES if rule.table in descriptors}
        order = tuple(reversed(_deletion_order(cursor, target_repository.schema, rules)))
        cursor.execute("SET CONSTRAINTS ALL DEFERRED")
        for table in order:
            if table == "project_asset_lifecycle":
                continue
            _copy_csv(
                cursor, target_repository.schema, table, descriptors[table], snapshot,
                null_columns=_DEFERRED_COLUMNS.get(table, ()),
            )
        _restore_lifecycle(cursor, target_repository.schema, descriptors.get("project_asset_lifecycle"), snapshot)
        _restore_deferred_columns(cursor, target_repository.schema, descriptors, snapshot)
        connection.commit()

    verify_restored_project_archive(target_repository, target_store, directory)
    return rehearsal["receipt"]


def _preflight_empty_target(repository: Any) -> None:
    """Reject a non-empty target before copying any payload bytes."""
    with repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute(f"SELECT count(*) AS count FROM {repository.schema}.projects")
        if int(cursor.fetchone()["count"]) != 0:
            raise ValueError("Archive restore requires an empty independent target schema.")


def verify_restored_project_archive(
    target_repository: Any,
    target_store: Any,
    directory: Path,
) -> ProjectArchiveVerificationReceipt:
    """Read-only proof that an isolated target exactly matches archive UUIDs/blobs."""
    verification = verify_project_snapshot(directory)
    snapshot = Path(directory).resolve(strict=True)
    manifest = json.loads((snapshot / "manifest.json").read_bytes())
    project_id = str(verification["project_id"])
    descriptors = {item["table"]: item for item in manifest["metadata"]["tables"]}
    with target_repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        columns = _ordered_columns(cursor, target_repository.schema)
        rules = [rule for rule in _TABLE_RULES if rule.table in descriptors]
        if set(descriptors) != {rule.table for rule in rules}:
            raise ValueError("Target archive table inventory is not supported by this Pelagia version.")
        for rule in rules:
            cursor.execute(
                f"SELECT count(*) AS count FROM {rule.from_sql(target_repository.schema)} WHERE {rule.predicate}",
                (project_id,),
            )
            if int(cursor.fetchone()["count"]) != int(descriptors[rule.table]["row_count"]):
                raise ValueError(f"Restored row count differs for table {rule.table!r}.")
        target_entries = _catalog_entries(
            connection, target_repository.schema, project_id, rules,
            _uuid_columns(cursor, target_repository.schema), Counter(),
        )
        with _archive_entries(verification["catalog"]) as archive_entries:
            for expected, actual in zip_longest(archive_entries, target_entries):
                if expected != actual:
                    raise ValueError("Restored UUID catalog differs from the archive.")
    _verify_restored_payloads(snapshot, manifest["payloads"], target_store)
    return verification["receipt"]


def _copy_csv(
    cursor: Any, schema: str, table: str, descriptor: dict, snapshot: Path,
    *, null_columns: tuple[str, ...] = (),
) -> None:
    columns = descriptor["columns"]
    quoted = ", ".join('"' + column.replace('"', '""') + '"' for column in columns)
    path = snapshot / descriptor["path"]
    with path.open("rb") as raw, zstandard.ZstdDecompressor().stream_reader(raw) as source:
        with cursor.copy(f'COPY {schema}."{table}" ({quoted}) FROM STDIN WITH (FORMAT CSV, HEADER TRUE)') as copy:
            if not null_columns:
                while block := source.read(1024 * 1024):
                    copy.write(block)
                return
            with io.TextIOWrapper(source, encoding="utf-8", newline="") as text:
                reader = csv.DictReader(text)
                if reader.fieldnames != columns:
                    raise ValueError(f"Archive CSV header differs for table {table!r}.")
                output = io.StringIO(newline="")
                writer = csv.DictWriter(output, fieldnames=columns, lineterminator="\n")
                writer.writeheader()
                for row in reader:
                    for column in null_columns:
                        if column not in row:
                            raise ValueError(f"Archive missing deferred column {column!r} in {table!r}.")
                        row[column] = ""
                    writer.writerow(row)
                    if output.tell() >= 1024 * 1024:
                        copy.write(output.getvalue().encode("utf-8"))
                        output.seek(0)
                        output.truncate(0)
                if output.tell():
                    copy.write(output.getvalue().encode("utf-8"))


def _restore_deferred_columns(cursor: Any, schema: str, descriptors: dict[str, dict], snapshot: Path) -> None:
    for table, columns in _DEFERRED_COLUMNS.items():
        descriptor = descriptors.get(table)
        if descriptor is None:
            continue
        if "id" not in descriptor["columns"]:
            raise ValueError(f"Archive is missing row IDs for deferred table {table!r}.")
        path = snapshot / descriptor["path"]
        with path.open("rb") as raw, zstandard.ZstdDecompressor().stream_reader(raw) as source:
            with io.TextIOWrapper(source, encoding="utf-8", newline="") as text:
                for row in csv.DictReader(text):
                    for column in columns:
                        value = row.get(column)
                        cursor.execute(
                            f'UPDATE {schema}."{table}" SET "{column}"=%s WHERE id=%s',
                            (value or None, row["id"]),
                        )
                        if cursor.rowcount != 1:
                            raise ValueError(f"Deferred archive row missing from target table {table!r}.")


def _restore_lifecycle(cursor: Any, schema: str, descriptor: dict | None, snapshot: Path) -> None:
    if descriptor is None:
        return
    path = snapshot / descriptor["path"]
    with path.open("rb") as raw, zstandard.ZstdDecompressor().stream_reader(raw) as source:
        with io.TextIOWrapper(source, encoding="utf-8", newline="") as text:
            rows = list(csv.DictReader(text))
    if len(rows) != 1:
        raise ValueError("Archive must contain exactly one project lifecycle row.")
    row = rows[0]
    cursor.execute(
        f"""UPDATE {schema}.project_asset_lifecycle
            SET revision=%s, state=%s, active_finalization_id=%s, updated_at=%s
            WHERE project_id=%s""",
        (row["revision"], row["state"], row["active_finalization_id"] or None,
         row["updated_at"], row["project_id"]),
    )
    if cursor.rowcount != 1:
        raise ValueError("Archive lifecycle row was not created by project import.")


def _materialize_payloads(snapshot: Path, payloads: dict, target_store: Any) -> None:
    ledger = payloads.get("ledger_path")
    if not isinstance(ledger, str):
        return
    if not hasattr(target_store, "put_stream") and not hasattr(target_store, "put_store"):
        raise TypeError("The target payload store cannot accept archive objects.")
    for entry in _ledger_entries(snapshot / ledger):
        path = snapshot / entry["path"]
        key = path.name
        with path.open("rb") as source:
            if hasattr(target_store, "put_stream"):
                stored_key = target_store.put_stream(source, entry["size_bytes"])
            else:
                stored_key = target_store.put_store(source.read())
        if stored_key != key:
            raise ValueError("Target payload store changed an archive object key; metadata cannot be restored safely.")


def _ledger_entries(path: Path) -> Iterator[dict]:
    with path.open("rb") as source:
        for line in source:
            entry = json.loads(line)
            if not isinstance(entry, dict):
                raise ValueError("Snapshot payload ledger is invalid.")
            yield entry


@contextmanager
def _archive_entries(path: Path) -> Iterator[Iterator[tuple[UUID, str]]]:
    uri = path.resolve().as_uri() + "?mode=ro&immutable=1"
    with sqlite3.connect(uri, uri=True) as connection:
        cursor = connection.execute(
            "SELECT record_id, kind FROM archive_catalog_records ORDER BY record_id, kind"
        )
        yield ((UUID(bytes=record_id), kind) for record_id, kind in cursor)


def _verify_restored_payloads(snapshot: Path, payloads: dict, target_store: Any) -> None:
    ledger = payloads.get("ledger_path")
    if not isinstance(ledger, str):
        return
    for entry in _ledger_entries(snapshot / ledger):
        key = Path(entry["path"]).name
        digest = hashlib.sha256()
        size = 0
        with _open_target_payload(target_store, key) as source:
            while block := source.read(1024 * 1024):
                digest.update(block)
                size += len(block)
        if size != entry["size_bytes"] or digest.hexdigest() != entry["sha256"]:
            raise ValueError("Restored payload bytes differ from the archive ledger.")


@contextmanager
def _open_target_payload(store: Any, key: str):
    if hasattr(store, "open_object"):
        with store.open_object(key) as source:
            yield source
        return
    if hasattr(store, "get_stream"):
        with store.get_stream(key) as source:
            yield source
        return
    raise TypeError("The target payload store cannot be read for restore verification.")
