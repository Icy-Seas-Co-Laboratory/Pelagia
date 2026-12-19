import hashlib
import sqlite3
import uuid

import pytest

from Pelagia.storage.archive_catalog import (
    ArchiveCatalog,
    ArchiveCatalogIntegrityError,
    ArchiveCatalogSource,
    ArchiveCatalogUnavailable,
    verify_sidecar,
    write_sidecar,
    rebuild_catalog,
)


def test_rebuilds_catalog_from_verified_sidecars_and_exact_lookup(tmp_path):
    sidecars = tmp_path / "archive%20 sidecars"
    archive_a, archive_b, record = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    write_sidecar(sidecars / "a.sqlite", archive_a, [(record, "roi"), (uuid.uuid4(), "frame")])
    write_sidecar(sidecars / "b.sqlite", archive_b, [(record, "roi"), (record, "observation")])

    master = rebuild_catalog(
        tmp_path / "catalog.sqlite",
        [ArchiveCatalogSource(sidecars, "a.sqlite"), ArchiveCatalogSource(sidecars, "b.sqlite")],
    )

    expected_locations = sorted(
        [("observation", archive_b), ("roi", archive_a), ("roi", archive_b)], key=lambda item: (item[0], item[1].bytes)
    )
    assert ArchiveCatalog(master).lookup(record) == expected_locations
    assert ArchiveCatalog(master).lookup(uuid.uuid4()) == []
    summary = ArchiveCatalog(master).summary()
    assert summary.entry_count == 4
    assert summary.archive_ids == frozenset({archive_a, archive_b})
    assert len(summary.source_manifest_sha256) == 64
    assert ArchiveCatalog(master).lookup_with_summary(record)[0] == expected_locations


def test_missing_master_is_unavailable(tmp_path):
    with pytest.raises(ArchiveCatalogUnavailable):
        ArchiveCatalog(tmp_path / "absent.sqlite").lookup(uuid.uuid4())


def test_rebuild_rejects_unsafe_source_name_and_checksum_tampering(tmp_path):
    sidecars = tmp_path / "sidecars"
    sidecar = write_sidecar(sidecars / "good.sqlite", uuid.uuid4(), [(uuid.uuid4(), "roi")])
    with pytest.raises(ArchiveCatalogIntegrityError, match="unsafe"):
        rebuild_catalog(tmp_path / "catalog.sqlite", [ArchiveCatalogSource(sidecars, "../good.sqlite")])

    with sqlite3.connect(sidecar) as connection:
        connection.execute("UPDATE archive_catalog_records SET kind = 'tampered'")
    with pytest.raises(ArchiveCatalogIntegrityError, match="checksum"):
        rebuild_catalog(tmp_path / "catalog.sqlite", [ArchiveCatalogSource(sidecars, "good.sqlite")])


def test_rebuild_does_not_publish_partial_catalog_when_any_sidecar_is_invalid(tmp_path):
    sidecars = tmp_path / "sidecars"
    first, second = uuid.uuid4(), uuid.uuid4()
    write_sidecar(sidecars / "good.sqlite", uuid.uuid4(), [(first, "roi")])
    bad = write_sidecar(sidecars / "bad.sqlite", uuid.uuid4(), [(second, "roi")])
    with sqlite3.connect(bad) as connection:
        connection.execute("DELETE FROM archive_catalog_meta WHERE key = 'entry_count'")

    master = tmp_path / "catalog.sqlite"
    with pytest.raises(ArchiveCatalogIntegrityError):
        rebuild_catalog(master, [ArchiveCatalogSource(sidecars, "good.sqlite"), ArchiveCatalogSource(sidecars, "bad.sqlite")])
    assert not master.exists()


def test_sidecar_deduplicates_retry_entries(tmp_path):
    archive, record = uuid.uuid4(), uuid.uuid4()
    sidecars = tmp_path / "sidecars"
    write_sidecar(sidecars / "one.sqlite", archive, [(record, "roi"), (record, "roi")])
    rebuild_catalog(tmp_path / "catalog.sqlite", [ArchiveCatalogSource(sidecars, "one.sqlite")])
    assert ArchiveCatalog(tmp_path / "catalog.sqlite").lookup(record) == [("roi", archive)]


def test_verify_sidecar_returns_a_durable_coverage_summary(tmp_path):
    archive, first, second = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    sidecar = write_sidecar(
        tmp_path / "archive.sqlite", archive, [(first, "frame"), (second, "frames.asset_id")],
    )

    summary = verify_sidecar(sidecar, expected_archive_id=archive)

    assert summary.archive_id == archive
    assert summary.entry_count == 2
    assert len(summary.entries_sha256) == 64
    assert summary.file_sha256 == hashlib.sha256(sidecar.read_bytes()).hexdigest()


def test_rebuild_checks_registry_sidecar_file_digest(tmp_path):
    sidecars = tmp_path / "sidecars"
    sidecar = write_sidecar(sidecars / "one.sqlite", uuid.uuid4(), [(uuid.uuid4(), "roi")])
    expected = hashlib.sha256(sidecar.read_bytes()).hexdigest()
    rebuild_catalog(tmp_path / "catalog.sqlite", [ArchiveCatalogSource(sidecars, "one.sqlite", expected)])
    with pytest.raises(ArchiveCatalogIntegrityError, match="file checksum"):
        rebuild_catalog(tmp_path / "bad.sqlite", [ArchiveCatalogSource(sidecars, "one.sqlite", "0" * 64)])


def test_rebuild_checks_registry_archive_id(tmp_path):
    sidecars = tmp_path / "sidecars"
    actual = uuid.uuid4()
    write_sidecar(sidecars / "one.sqlite", actual, [(uuid.uuid4(), "roi")])
    with pytest.raises(ArchiveCatalogIntegrityError, match="archive UUID"):
        rebuild_catalog(
            tmp_path / "catalog.sqlite",
            [ArchiveCatalogSource(sidecars, "one.sqlite", expected_archive_id=uuid.uuid4())],
        )
