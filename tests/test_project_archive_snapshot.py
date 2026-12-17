"""Native project snapshots are scoped, streamed, verifiable, and non-destructive."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
import zstandard

from Pelagia.domain import PipelineStage
from Pelagia.services.project_archive_locations import catalog_directory, register_project_snapshot
from Pelagia.services.project_archive_snapshot import (
    _copy_payload_object,
    write_project_archive_snapshot,
)
from Pelagia.services.project_archive_verify import verify_project_snapshot
from Pelagia.storage.archive_catalog import ArchiveCatalog
from test_postgres import postgres_repo  # noqa: F401


class _StreamingStore:
    def __init__(self, payloads: dict[str, bytes]):
        self.payloads = payloads
        self.endpoint = "memory://project-archive-test"
        self.root_path = None

    @contextmanager
    def open_object(self, key: str):
        if key not in self.payloads:
            raise KeyError(key)
        yield io.BytesIO(self.payloads[key])


class _Context:
    def __init__(self, repository, root: Path, store: _StreamingStore | None = None):
        self.repository = repository
        self.config = repository.config
        self.config.artifacts.project_archive_root = root
        self.store = store

    def kvstore_for_project(self, _project_id: str, *, initialize: bool = True):
        del initialize
        return self.store

    def hot_storage_for_project(self, _project_id: str):
        return self.store


def _seed_project(repository, *, active: bool, payload_ref: str, legacy_ref: str) -> dict[str, str]:
    project = repository.create_project(f"snapshot-{uuid4().hex}", is_active=active)
    run_id, asset_id, frame_id = str(uuid4()), str(uuid4()), str(uuid4())
    with repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"""INSERT INTO {repository.schema}.runs
                (id,project_id,run_key,instrument,source_path,source_type)
                VALUES (%s,%s,%s,'fixture',%s,'video')""",
            (run_id, project["id"], run_id, "/source/project.avi"),
        )
        cursor.execute(
            f"""INSERT INTO {repository.schema}.raw_assets
                (id,project_id,run_id,filename,path,kind,checksum,size_bytes)
                VALUES (%s,%s,%s,'project.avi',%s,'video',%s,321)""",
            (asset_id, project["id"], run_id, "/source/project.avi", "d" * 64),
        )
        cursor.execute(
            f"""INSERT INTO {repository.schema}.frames
                (id,run_id,asset_id,frame_index,width,height,kvstore_hash,
                 preview_thumbhash,payload_ref)
                VALUES (%s,%s,%s,0,4,3,%s,%s,%s)""",
            (frame_id, run_id, asset_id, legacy_ref, b"preview", payload_ref),
        )
        connection.commit()
    return {
        "project_id": str(project["id"]),
        "run_id": run_id,
        "asset_id": asset_id,
        "frame_id": frame_id,
    }


def _read_zstd(path: Path) -> bytes:
    with path.open("rb") as source:
        with zstandard.ZstdDecompressor().stream_reader(source) as reader:
            return reader.read()


def _sha256(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def test_snapshot_streams_metadata_catalog_payloads_and_verifies(postgres_repo, tmp_path) -> None:
    payload = b"retained-project-payload"
    # Stored object identifiers are opaque: legacy stores may use BLAKE3 while
    # the archive ledger independently records a SHA-256 transport checksum.
    payload_key = "a" * 64
    missing_key = "b" * 64
    ids = _seed_project(
        postgres_repo, active=False, payload_ref=payload_key, legacy_ref=missing_key,
    )
    context = _Context(
        postgres_repo, tmp_path / "archives", _StreamingStore({payload_key: payload}),
    )
    archive_id = uuid4()

    result = write_project_archive_snapshot(
        context, ids["project_id"], archive_id=archive_id,
    )
    directory = Path(result["path"])
    assert directory == (tmp_path / "archives" / str(archive_id)).resolve()
    assert directory.is_dir()
    assert not list(directory.parent.glob(f".{archive_id}.*"))

    verification = verify_project_snapshot(directory)
    assert verification["archive_id"] == archive_id
    assert verification["project_id"] == UUID(ids["project_id"])
    assert verification["artifact"] == directory / "manifest.json"

    context.config.artifacts.local_root = tmp_path / "state"
    assert register_project_snapshot(postgres_repo, directory) == archive_id
    index = ArchiveCatalog(catalog_directory(context.config) / "locations.sqlite")
    assert index.lookup(ids["frame_id"]) == [("frame", archive_id)]

    manifest = json.loads((directory / "manifest.json").read_text())
    assert manifest["detach_eligible"] is False
    assert manifest["restore_supported"] is False
    assert manifest["provenance"]["snapshot_isolation"] == "REPEATABLE READ, READ ONLY"
    assert manifest["coverage"]["complete"] is False
    assert manifest["payloads"]["object_count"] == 1
    assert manifest["payloads"]["unavailable_count"] == 1
    assert manifest["payloads"]["complete"] is False
    assert manifest["payloads"]["ledger_sha256"] == _sha256(
        directory / "payloads" / "checksums.jsonl"
    )

    [payload_record] = [
        json.loads(line)
        for line in (directory / "payloads" / "checksums.jsonl").read_text().splitlines()
    ]
    assert payload_record == {
        "path": f"payloads/objects/{payload_key[:2]}/{payload_key}",
        "sha256": hashlib.sha256(payload).hexdigest(),
        "size_bytes": len(payload),
    }
    assert (directory / payload_record["path"]).read_bytes() == payload
    [unavailable] = [
        json.loads(line)
        for line in (directory / "payloads" / "unavailable.jsonl").read_text().splitlines()
    ]
    assert unavailable["object_key"] == missing_key

    frame_csv = _read_zstd(directory / "metadata" / "frames.csv.zst").decode()
    frames = list(csv.DictReader(io.StringIO(frame_csv)))
    assert [row["id"] for row in frames] == [ids["frame_id"]]
    jobs_header = next(csv.reader(io.StringIO(
        _read_zstd(directory / "metadata" / "processing_jobs.csv.zst").decode()
    )))
    assert "lease_token" not in jobs_header

    with sqlite3.connect(directory / "catalog.sqlite") as catalog:
        entries = {
            (str(UUID(bytes=record_id)), kind)
            for record_id, kind in catalog.execute(
                "SELECT record_id, kind FROM archive_catalog_records"
            )
        }
    assert (ids["project_id"], "project") in entries
    assert (ids["asset_id"], "asset") in entries
    assert (ids["run_id"], "acquisition_run") in entries
    assert (ids["frame_id"], "frame") in entries

    dependencies = [
        json.loads(line)
        for line in (directory / "dependencies" / "external.jsonl").read_text().splitlines()
    ]
    assert any(
        row["kind"] == "raw_asset"
        and row["locator"] == "/source/project.avi"
        and row["availability"] == "unverified"
        for row in dependencies
    )
    assert result["manifest_sha256"] == _sha256(directory / "manifest.json")


def test_snapshot_requires_inactive_idle_project(postgres_repo, tmp_path) -> None:
    key = "c" * 64
    ids = _seed_project(postgres_repo, active=True, payload_ref=key, legacy_ref=key)
    context = _Context(postgres_repo, tmp_path / "archives", _StreamingStore({key: b"x"}))
    with pytest.raises(RuntimeError, match="Deactivate"):
        write_project_archive_snapshot(context, ids["project_id"])

    job = postgres_repo.create_job(PipelineStage.EXTRACT_FRAMES, project_id=ids["project_id"])
    [claimed] = postgres_repo.claim_jobs("archive-test-worker", limit=1)
    assert str(claimed["id"]) == str(job["id"])
    postgres_repo.deactivate_project(ids["project_id"])
    with pytest.raises(RuntimeError, match="leased and working"):
        write_project_archive_snapshot(context, ids["project_id"])
    assert not list((tmp_path / "archives").glob("[0-9a-f]*"))

    with postgres_repo.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"UPDATE {postgres_repo.schema}.processing_jobs "
            "SET lease_expires_at=NOW() - INTERVAL '1 second' WHERE id=%s",
            (job["id"],),
        )
        cursor.execute(
            f"""INSERT INTO {postgres_repo.schema}.processing_submissions
                (project_id,request_id,kind,request,request_hash,status,
                 claim_token,claim_expires_at)
                VALUES (%s,%s,'queue','{{}}'::jsonb,'fixture','planning',%s,
                        NOW() + INTERVAL '5 minutes')""",
            (ids["project_id"], str(uuid4()), str(uuid4())),
        )
        connection.commit()
    with pytest.raises(RuntimeError, match="claimed project submissions"):
        write_project_archive_snapshot(context, ids["project_id"])


def test_snapshot_refuses_unknown_ownership_and_existing_destination(postgres_repo, tmp_path) -> None:
    key = "e" * 64
    ids = _seed_project(postgres_repo, active=False, payload_ref=key, legacy_ref=key)
    context = _Context(postgres_repo, tmp_path / "archives", _StreamingStore({key: b"x"}))
    with postgres_repo.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"CREATE TABLE {postgres_repo.schema}.new_scientific_table "
            "(id uuid PRIMARY KEY, project_id uuid NOT NULL)"
        )
        connection.commit()
    with pytest.raises(RuntimeError, match="new_scientific_table"):
        write_project_archive_snapshot(context, ids["project_id"])

    with postgres_repo.connect() as connection, connection.cursor() as cursor:
        cursor.execute(f"DROP TABLE {postgres_repo.schema}.new_scientific_table")
        connection.commit()
    archive_id = uuid4()
    result = write_project_archive_snapshot(
        context, ids["project_id"], archive_id=archive_id, include_payloads=False,
    )
    verify_project_snapshot(Path(result["path"]))
    with pytest.raises(FileExistsError):
        write_project_archive_snapshot(
            context, ids["project_id"], archive_id=archive_id, include_payloads=False,
        )


def test_payload_destination_write_error_aborts_instead_of_marking_unavailable(
    tmp_path, monkeypatch,
) -> None:
    payload = b"payload"
    key = "f" * 64
    destination = tmp_path / key
    original_open = Path.open

    class _BrokenOutput:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def write(self, _block):
            raise OSError("disk full")

        def flush(self):
            pass

        def fileno(self):
            return -1

    def broken_open(path: Path, mode="r", *args, **kwargs):
        if path == destination and mode == "xb":
            return _BrokenOutput()
        return original_open(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", broken_open)
    with pytest.raises(OSError, match="disk full"):
        _copy_payload_object([_StreamingStore({key: payload})], key, destination)
