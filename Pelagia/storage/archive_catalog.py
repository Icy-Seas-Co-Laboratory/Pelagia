"""A small, rebuildable catalog for locating records in project archives.

The production database remains authoritative for archive lifecycle state.  This
catalog deliberately contains only record UUIDs, their kind, and the archive
UUID that holds them.  It can therefore be reconstructed from the verified
sidecars shipped with (or stored beside) archives without putting archive-sized
metadata pressure on PostgreSQL.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import tempfile
import uuid
from collections.abc import Iterable, Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path


_FORMAT_VERSION = "1"
_APPLICATION_ID = 0x50434154  # ``PCAT``
_META_TABLE = "archive_catalog_meta"
_RECORDS_TABLE = "archive_catalog_records"
_ARCHIVES_TABLE = "archive_catalog_archives"
_BATCH_SIZE = 1_000


class ArchiveCatalogError(RuntimeError):
    """Base error for the local archive lookup catalog."""


class ArchiveCatalogUnavailable(ArchiveCatalogError):
    """The local master catalog has not been built yet."""


class ArchiveCatalogIntegrityError(ArchiveCatalogError):
    """A catalog or sidecar is malformed, incomplete, or has been changed."""


@dataclass(frozen=True, slots=True)
class ArchiveCatalogSidecarSummary:
    """Verified identity and coverage of one archive-local SQLite sidecar."""

    archive_id: uuid.UUID
    entry_count: int
    entries_sha256: str
    file_sha256: str


@dataclass(frozen=True, slots=True)
class ArchiveCatalogSource:
    """A sidecar selected by name from one reserved archive-catalog directory.

    ``filename`` must be a single file name.  Keeping the directory separate
    makes it impossible for a source supplied by a database row to escape the
    configured sidecar directory with ``..`` or an absolute path.
    """

    directory: Path
    filename: str
    expected_sha256: str | None = None
    expected_archive_id: uuid.UUID | str | None = None

    def path(self) -> Path:
        if self.expected_sha256 is not None:
            try:
                valid_digest = len(self.expected_sha256) == 64 and bool(bytes.fromhex(self.expected_sha256))
            except (TypeError, ValueError):
                valid_digest = False
            if not valid_digest:
                raise ArchiveCatalogIntegrityError("archive catalog sidecar digest is invalid")
        if self.expected_archive_id is not None:
            _uuid(self.expected_archive_id)
        if not self.filename or Path(self.filename).name != self.filename:
            raise ArchiveCatalogIntegrityError("archive catalog sidecar filename is unsafe")
        directory = Path(self.directory).resolve(strict=True)
        candidate = (directory / self.filename).resolve(strict=True)
        if not candidate.is_file() or not candidate.is_relative_to(directory):
            raise ArchiveCatalogIntegrityError("archive catalog sidecar is outside its reserved directory")
        return candidate


@dataclass(frozen=True, slots=True)
class ArchiveCatalogEntry:
    """One UUID/kind entry to write to a per-archive sidecar."""

    record_id: uuid.UUID
    kind: str


@dataclass(frozen=True, slots=True)
class ArchiveCatalogSummary:
    """Coverage information for reconciling the local catalog with the registry."""

    entry_count: int
    archive_ids: frozenset[uuid.UUID]
    source_manifest_sha256: str


def _uuid(value: uuid.UUID | str) -> uuid.UUID:
    try:
        return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
    except (TypeError, ValueError, AttributeError) as error:
        raise ArchiveCatalogIntegrityError("archive catalog UUID is invalid") from error


def _entry(value: ArchiveCatalogEntry | tuple[uuid.UUID | str, str]) -> ArchiveCatalogEntry:
    if isinstance(value, ArchiveCatalogEntry):
        record_id, kind = value.record_id, value.kind
    else:
        try:
            record_id, kind = value
        except (TypeError, ValueError) as error:
            raise ArchiveCatalogIntegrityError("archive catalog entry must contain UUID and kind") from error
    if not isinstance(kind, str) or not kind or "\x00" in kind:
        raise ArchiveCatalogIntegrityError("archive catalog entry kind is invalid")
    return ArchiveCatalogEntry(_uuid(record_id), kind)


def _new_digest(archive_id: uuid.UUID):
    digest = hashlib.sha256()
    digest.update(b"pelagia-archive-catalog-sidecar-v1\0")
    digest.update(archive_id.bytes)
    return digest


def _digest_row(digest: hashlib._Hash, record_id: bytes, kind: str) -> None:
    encoded_kind = kind.encode("utf-8")
    digest.update(record_id)
    digest.update(len(encoded_kind).to_bytes(4, "big"))
    digest.update(encoded_kind)


def _sha256_path(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _connect_readonly(path: Path) -> sqlite3.Connection:
    uri = path.resolve().as_uri() + "?mode=ro&immutable=1"
    connection = sqlite3.connect(uri, uri=True)
    connection.execute("PRAGMA trusted_schema = OFF")
    return connection


def _create_schema(connection: sqlite3.Connection, *, master: bool = False) -> None:
    connection.execute(f"PRAGMA application_id = {_APPLICATION_ID}")
    connection.execute("PRAGMA journal_mode = DELETE")
    connection.execute("PRAGMA synchronous = FULL")
    connection.executescript(
        f"""
        CREATE TABLE {_META_TABLE} (
            key TEXT PRIMARY KEY NOT NULL,
            value TEXT NOT NULL
        ) WITHOUT ROWID;
        CREATE TABLE {_RECORDS_TABLE} (
            record_id BLOB NOT NULL CHECK (length(record_id) = 16),
            kind TEXT NOT NULL,
            archive_id BLOB NOT NULL CHECK (length(archive_id) = 16),
            PRIMARY KEY (record_id, kind, archive_id)
        ) WITHOUT ROWID;
        """
    )
    if master:
        connection.execute(
            f"CREATE TABLE {_ARCHIVES_TABLE} (archive_id BLOB PRIMARY KEY NOT NULL CHECK (length(archive_id) = 16), sidecar_sha256 TEXT NOT NULL) WITHOUT ROWID"
        )


def _atomic_sqlite_write(destination: Path, populate, *, master: bool = False) -> None:
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}.", suffix=".tmp", dir=destination.parent
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        with closing(sqlite3.connect(temporary)) as connection:
            _create_schema(connection, master=master)
            populate(connection)
            connection.execute("PRAGMA optimize")
            connection.commit()
        with temporary.open("rb") as output:
            os.fsync(output.fileno())
        os.replace(temporary, destination)
        try:
            directory_fd = os.open(destination.parent, os.O_DIRECTORY)
        except (AttributeError, OSError):  # pragma: no cover - platform dependent
            directory_fd = None
        if directory_fd is not None:
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
    finally:
        temporary.unlink(missing_ok=True)


def write_sidecar(
    path: Path | str,
    archive_id: uuid.UUID | str,
    entries: Iterable[ArchiveCatalogEntry | tuple[uuid.UUID | str, str]],
) -> Path:
    """Write an immutable, self-checking UUID sidecar for one archive.

    The caller supplies only IDs which are already known to be in a verified
    archive.  Duplicate entries are collapsed so retries produce identical
    sidecars and checksums.
    """

    archive_uuid = _uuid(archive_id)
    destination = Path(path)

    def populate(connection: sqlite3.Connection) -> None:
        # SQLite's primary key sorts and de-duplicates on disk; this avoids a
        # second full in-memory copy for multi-million-record archives.
        batch: list[tuple[bytes, str, bytes]] = []
        for entry in entries:
            item = _entry(entry)
            batch.append((item.record_id.bytes, item.kind, archive_uuid.bytes))
            if len(batch) == _BATCH_SIZE:
                connection.executemany(
                    f"INSERT OR IGNORE INTO {_RECORDS_TABLE}(record_id, kind, archive_id) VALUES (?, ?, ?)", batch
                )
                batch.clear()
        if batch:
            connection.executemany(
                f"INSERT OR IGNORE INTO {_RECORDS_TABLE}(record_id, kind, archive_id) VALUES (?, ?, ?)", batch
            )
        digest = _new_digest(archive_uuid)
        count = 0
        cursor = connection.execute(f"SELECT record_id, kind FROM {_RECORDS_TABLE} ORDER BY record_id, kind")
        while rows := cursor.fetchmany(_BATCH_SIZE):
            for record_id, kind in rows:
                _digest_row(digest, record_id, kind)
                count += 1
        connection.executemany(
            f"INSERT INTO {_META_TABLE}(key, value) VALUES (?, ?)",
            [
                ("format_version", _FORMAT_VERSION),
                ("archive_id", str(archive_uuid)),
                ("entry_count", str(count)),
                ("entries_sha256", digest.hexdigest()),
            ],
        )

    _atomic_sqlite_write(destination, populate)
    return destination


def _validate_schema(connection: sqlite3.Connection, *, master: bool = False) -> None:
    application_id = connection.execute("PRAGMA application_id").fetchone()[0]
    if application_id != _APPLICATION_ID:
        raise ArchiveCatalogIntegrityError("archive catalog has an unexpected application id")
    rows = connection.execute(
        "SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    expected = {
        ("table", _META_TABLE),
        ("table", _RECORDS_TABLE),
    }
    if master:
        expected.add(("table", _ARCHIVES_TABLE))
    if set(rows) != expected:
        raise ArchiveCatalogIntegrityError("archive catalog schema is not recognized")
    record_columns = connection.execute(f"PRAGMA table_info({_RECORDS_TABLE})").fetchall()
    if [(row[1], row[2], row[3], row[5]) for row in record_columns] != [
        ("record_id", "BLOB", 1, 1),
        ("kind", "TEXT", 1, 2),
        ("archive_id", "BLOB", 1, 3),
    ]:
        raise ArchiveCatalogIntegrityError("archive catalog record schema is invalid")


def _read_sidecar(
    path: Path, expected_sha256: str | None = None, expected_archive_id: uuid.UUID | str | None = None
) -> tuple[uuid.UUID, int, str]:
    file_digest_before = _sha256_path(path) if expected_sha256 is not None else None
    if expected_sha256 is not None and file_digest_before != expected_sha256.lower():
        raise ArchiveCatalogIntegrityError("archive catalog sidecar file checksum does not match")
    try:
        with closing(_connect_readonly(path)) as connection:
            _validate_schema(connection)
            metadata = dict(connection.execute(f"SELECT key, value FROM {_META_TABLE}"))
            if set(metadata) != {"format_version", "archive_id", "entry_count", "entries_sha256"}:
                raise ArchiveCatalogIntegrityError("archive catalog metadata is incomplete")
            if metadata["format_version"] != _FORMAT_VERSION:
                raise ArchiveCatalogIntegrityError("archive catalog format is unsupported")
            archive_id = _uuid(metadata["archive_id"])
            if expected_archive_id is not None and archive_id != _uuid(expected_archive_id):
                raise ArchiveCatalogIntegrityError("archive catalog sidecar archive UUID does not match registry")
            digest = _new_digest(archive_id)
            count = 0
            cursor = connection.execute(
                f"SELECT record_id, kind, archive_id FROM {_RECORDS_TABLE} ORDER BY record_id, kind, archive_id"
            )
            while rows := cursor.fetchmany(_BATCH_SIZE):
                for record_id, kind, row_archive_id in rows:
                    if not isinstance(record_id, bytes) or len(record_id) != 16 or not isinstance(row_archive_id, bytes) or len(row_archive_id) != 16:
                        raise ArchiveCatalogIntegrityError("archive catalog UUID storage is invalid")
                    if row_archive_id != archive_id.bytes:
                        raise ArchiveCatalogIntegrityError("archive catalog contains multiple archive IDs")
                    _entry((uuid.UUID(bytes=record_id), kind))
                    _digest_row(digest, record_id, kind)
                    count += 1
    except sqlite3.DatabaseError as error:
        raise ArchiveCatalogIntegrityError("archive catalog SQLite data is invalid") from error

    if metadata["entry_count"] != str(count) or metadata["entries_sha256"] != digest.hexdigest():
        raise ArchiveCatalogIntegrityError("archive catalog sidecar checksum does not match")
    if expected_sha256 is not None and _sha256_path(path) != file_digest_before:
        raise ArchiveCatalogIntegrityError("archive catalog sidecar changed while it was read")
    return archive_id, count, metadata["entries_sha256"]


def verify_sidecar(
    path: Path | str,
    *,
    expected_sha256: str | None = None,
    expected_archive_id: uuid.UUID | str | None = None,
) -> ArchiveCatalogSidecarSummary:
    """Validate an archive-local UUID sidecar and return its durable summary.

    Archive verification and a future isolated restore can share this small
    receipt without reaching into the catalog's private SQLite implementation.
    """
    source = Path(path)
    archive_id, entry_count, entries_sha256 = _read_sidecar(
        source, expected_sha256, expected_archive_id,
    )
    return ArchiveCatalogSidecarSummary(
        archive_id=archive_id,
        entry_count=entry_count,
        entries_sha256=entries_sha256,
        file_sha256=_sha256_path(source),
    )


def _copy_sidecar_records(
    connection: sqlite3.Connection, path: Path, archive_id: uuid.UUID, expected_digest: str
) -> None:
    """Stream rows and verify the exact contents inserted into the master."""
    digest = _new_digest(archive_id)
    with closing(_connect_readonly(path)) as source:
        cursor = source.execute(f"SELECT record_id, kind, archive_id FROM {_RECORDS_TABLE} ORDER BY record_id, kind")
        while rows := cursor.fetchmany(_BATCH_SIZE):
            for record_id, kind, row_archive_id in rows:
                if row_archive_id != archive_id.bytes:
                    raise ArchiveCatalogIntegrityError("archive catalog sidecar changed while catalog was rebuilt")
                _digest_row(digest, record_id, kind)
            connection.executemany(
                f"INSERT INTO {_RECORDS_TABLE}(record_id, kind, archive_id) VALUES (?, ?, ?)",
                rows,
            )
    if digest.hexdigest() != expected_digest:
        raise ArchiveCatalogIntegrityError("archive catalog sidecar changed while catalog was rebuilt")


def rebuild_catalog(path: Path | str, sources: Sequence[ArchiveCatalogSource]) -> Path:
    """Validate sidecars and atomically replace the server-local master catalog."""

    sidecars: list[tuple[Path, uuid.UUID, str]] = []
    seen_archives: set[uuid.UUID] = set()
    for source in sources:
        if not isinstance(source, ArchiveCatalogSource):
            raise ArchiveCatalogIntegrityError("archive catalog sources must be ArchiveCatalogSource values")
        source_path = source.path()
        archive_id, _count, digest = _read_sidecar(
            source_path, source.expected_sha256, source.expected_archive_id
        )
        if archive_id in seen_archives:
            raise ArchiveCatalogIntegrityError("archive catalog has duplicate archive sidecars")
        seen_archives.add(archive_id)
        sidecars.append((source_path, archive_id, digest))

    manifest_hash = hashlib.sha256()
    manifest_hash.update(b"pelagia-archive-catalog-master-v1\0")
    for _source_path, archive_id, digest in sorted(sidecars, key=lambda item: item[1].bytes):
        manifest_hash.update(archive_id.bytes)
        manifest_hash.update(bytes.fromhex(digest))
    destination = Path(path)

    def populate(connection: sqlite3.Connection) -> None:
        for source_path, archive_id, digest in sidecars:
            _copy_sidecar_records(connection, source_path, archive_id, digest)
            connection.execute(
                f"INSERT INTO {_ARCHIVES_TABLE}(archive_id, sidecar_sha256) VALUES (?, ?)",
                (archive_id.bytes, digest),
            )
        entry_count = connection.execute(f"SELECT COUNT(*) FROM {_RECORDS_TABLE}").fetchone()[0]
        connection.executemany(
            f"INSERT INTO {_META_TABLE}(key, value) VALUES (?, ?)",
            [
                ("format_version", _FORMAT_VERSION),
                ("catalog_type", "master"),
                ("entry_count", str(entry_count)),
                ("source_count", str(len(sidecars))),
                ("source_manifest_sha256", manifest_hash.hexdigest()),
            ],
        )

    _atomic_sqlite_write(destination, populate, master=True)
    return destination


class ArchiveCatalog:
    """Read-only access to the atomically published local master catalog."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)

    def lookup(self, record_id: uuid.UUID | str) -> list[tuple[str, uuid.UUID]]:
        """Return archive locations for one exact UUID, ordered by kind/archive."""

        if not self.path.is_file():
            raise ArchiveCatalogUnavailable("archive catalog has not been built")
        needle = _uuid(record_id)
        try:
            with closing(_connect_readonly(self.path)) as connection:
                _validate_schema(connection, master=True)
                metadata = dict(connection.execute(f"SELECT key, value FROM {_META_TABLE}"))
                self._validate_master_metadata(metadata)
                rows = connection.execute(
                    f"SELECT kind, archive_id FROM {_RECORDS_TABLE} WHERE record_id = ? ORDER BY kind, archive_id",
                    (needle.bytes,),
                ).fetchall()
        except sqlite3.DatabaseError as error:
            raise ArchiveCatalogIntegrityError("archive catalog SQLite data is invalid") from error
        result: list[tuple[str, uuid.UUID]] = []
        for kind, archive_id in rows:
            if not isinstance(kind, str) or not isinstance(archive_id, bytes) or len(archive_id) != 16:
                raise ArchiveCatalogIntegrityError("archive catalog lookup row is invalid")
            result.append((kind, uuid.UUID(bytes=archive_id)))
        return result

    def summary(self) -> ArchiveCatalogSummary:
        """Return master coverage for comparison with the archive registry.

        Compare the source archive IDs with the authoritative archive registry.
        """

        if not self.path.is_file():
            raise ArchiveCatalogUnavailable("archive catalog has not been built")
        try:
            with closing(_connect_readonly(self.path)) as connection:
                _validate_schema(connection, master=True)
                metadata = dict(connection.execute(f"SELECT key, value FROM {_META_TABLE}"))
                self._validate_master_metadata(metadata)
                archive_rows = connection.execute(f"SELECT archive_id FROM {_ARCHIVES_TABLE} ORDER BY archive_id").fetchall()
        except sqlite3.DatabaseError as error:
            raise ArchiveCatalogIntegrityError("archive catalog SQLite data is invalid") from error
        archive_ids: set[uuid.UUID] = set()
        for (archive_id,) in archive_rows:
            if not isinstance(archive_id, bytes) or len(archive_id) != 16:
                raise ArchiveCatalogIntegrityError("archive catalog archive UUID is invalid")
            archive_ids.add(uuid.UUID(bytes=archive_id))
        return ArchiveCatalogSummary(
            entry_count=int(metadata["entry_count"]),
            archive_ids=frozenset(archive_ids),
            source_manifest_sha256=metadata["source_manifest_sha256"],
        )

    def lookup_with_summary(
        self, record_id: uuid.UUID | str
    ) -> tuple[list[tuple[str, uuid.UUID]], ArchiveCatalogSummary]:
        """Look up one UUID and return coverage from the same SQLite snapshot."""

        if not self.path.is_file():
            raise ArchiveCatalogUnavailable("archive catalog has not been built")
        needle = _uuid(record_id)
        try:
            with closing(_connect_readonly(self.path)) as connection:
                _validate_schema(connection, master=True)
                metadata = dict(connection.execute(f"SELECT key, value FROM {_META_TABLE}"))
                self._validate_master_metadata(metadata)
                record_rows = connection.execute(
                    f"SELECT kind, archive_id FROM {_RECORDS_TABLE} WHERE record_id = ? ORDER BY kind, archive_id",
                    (needle.bytes,),
                ).fetchall()
                archive_rows = connection.execute(f"SELECT archive_id FROM {_ARCHIVES_TABLE} ORDER BY archive_id").fetchall()
        except sqlite3.DatabaseError as error:
            raise ArchiveCatalogIntegrityError("archive catalog SQLite data is invalid") from error
        result: list[tuple[str, uuid.UUID]] = []
        for kind, archive_id in record_rows:
            if not isinstance(kind, str) or not isinstance(archive_id, bytes) or len(archive_id) != 16:
                raise ArchiveCatalogIntegrityError("archive catalog lookup row is invalid")
            result.append((kind, uuid.UUID(bytes=archive_id)))
        archive_ids: set[uuid.UUID] = set()
        for (archive_id,) in archive_rows:
            if not isinstance(archive_id, bytes) or len(archive_id) != 16:
                raise ArchiveCatalogIntegrityError("archive catalog archive UUID is invalid")
            archive_ids.add(uuid.UUID(bytes=archive_id))
        return result, ArchiveCatalogSummary(
            entry_count=int(metadata["entry_count"]),
            archive_ids=frozenset(archive_ids),
            source_manifest_sha256=metadata["source_manifest_sha256"],
        )

    @staticmethod
    def _validate_master_metadata(metadata: dict[str, str]) -> None:
        expected = {
            "format_version", "catalog_type", "entry_count", "source_count", "source_manifest_sha256"
        }
        if set(metadata) != expected or metadata["format_version"] != _FORMAT_VERSION or metadata["catalog_type"] != "master":
            raise ArchiveCatalogIntegrityError("archive catalog is not a master catalog")
        try:
            entry_count, source_count = int(metadata["entry_count"]), int(metadata["source_count"])
        except ValueError as error:
            raise ArchiveCatalogIntegrityError("archive catalog counts are invalid") from error
        if entry_count < 0 or source_count < 0 or len(metadata["source_manifest_sha256"]) != 64:
            raise ArchiveCatalogIntegrityError("archive catalog master metadata is invalid")
        try:
            bytes.fromhex(metadata["source_manifest_sha256"])
        except ValueError as error:
            raise ArchiveCatalogIntegrityError("archive catalog master digest is invalid") from error
