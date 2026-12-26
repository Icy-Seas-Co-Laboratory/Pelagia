"""Recoverable SQLite checkpoints for the local desktop workspace."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
import uuid
from contextlib import closing
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from oracle_data_contracts.datasets.schema import read_dataset_info, utc_now
from registry_sqlite import connect_existing

capture_session: ContextVar[tuple[str, str | None] | None] = ContextVar(
    "registry_history_session", default=None
)


def available() -> bool:
    return bool(os.environ.get("PELAGIC_REGISTRY_HISTORY_DIR"))


def _directory(path: Path, dataset_id: str) -> Path:
    root = os.environ.get("PELAGIC_REGISTRY_HISTORY_DIR")
    if not root:
        raise ValueError("Checkpoint storage is unavailable in this Registry session.")
    key = hashlib.sha256(f"{os.path.normcase(str(path))}\0{dataset_id}".encode()).hexdigest()
    return Path(root) / key


def _identifier(value: str) -> str:
    try:
        return str(uuid.UUID(value))
    except (TypeError, ValueError, AttributeError) as exc:
        raise ValueError("Invalid history checkpoint ID.") from exc


def _load(directory: Path) -> dict[str, Any]:
    return json.loads((directory / "checkpoint.json").read_text(encoding="utf-8"))


def checkpoint(
    path: Path,
    connection: sqlite3.Connection,
    *,
    name: str,
    actor: str | None,
    session_id: str | None = None,
) -> dict[str, Any]:
    """Back up the supplied stable snapshot and publish its receipt atomically."""
    dataset_id = read_dataset_info(connection)["dataset_id"]
    parent = _directory(path, dataset_id)
    parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    identifier = _identifier(session_id) if session_id else str(uuid.uuid4())
    destination = parent / identifier
    if session_id and destination.is_dir():
        return _load(destination)

    event = connection.execute(
        "SELECT event_id FROM dataset_events ORDER BY rowid DESC LIMIT 1"
    ).fetchone()
    receipt = {
        "checkpoint_id": identifier,
        "kind": "session_start" if session_id else "manual",
        "name": name,
        "actor": actor,
        "created_at": utc_now(),
        "event_id": event[0] if event else None,
    }
    with tempfile.TemporaryDirectory(prefix=".checkpoint-", dir=parent) as temporary:
        staged = Path(temporary) / "point"
        staged.mkdir(mode=0o700)
        with closing(sqlite3.connect(staged / "snapshot.sqlite")) as target:
            connection.backup(target)
        (staged / "checkpoint.json").write_text(json.dumps(receipt), encoding="utf-8")
        staged.rename(destination)
    return receipt


def before_edit(path: Path, writer: sqlite3.Connection) -> None:
    """Capture the first pre-edit state while the writer reserves the database."""
    session = capture_session.get()
    if session is None or not available():
        return
    session_id, actor = session
    dataset_id = writer.execute("SELECT dataset_id FROM dataset").fetchone()[0]
    if (_directory(path, dataset_id) / _identifier(session_id)).is_dir():
        return
    checkpoint_before_write(path, name="Session start", actor=actor, session_id=session_id)


def checkpoint_before_write(
    path: Path, *, name: str, actor: str | None, session_id: str | None = None
) -> dict[str, Any]:
    """Copy the committed state while the caller holds a BEGIN IMMEDIATE lock."""
    # A second, read-only connection can back up committed pages while the
    # writer's BEGIN IMMEDIATE prevents an intervening write to the source.
    with closing(connect_existing(path)) as reader:
        reader.execute("PRAGMA trusted_schema=OFF")
        reader.execute("BEGIN")
        return checkpoint(path, reader, name=name, actor=actor, session_id=session_id)


def list_checkpoints(path: Path, dataset_id: str) -> list[dict[str, Any]]:
    if not available():
        return []
    directory = _directory(path, dataset_id)
    if not directory.is_dir():
        return []
    points = [
        _load(point)
        for point in directory.iterdir()
        if not point.name.startswith(".")
        and (point / "checkpoint.json").is_file()
        and (point / "snapshot.sqlite").is_file()
    ]
    return sorted(points, key=lambda point: point["created_at"], reverse=True)


def checkpoint_source(path: Path, dataset_id: str, checkpoint_id: str) -> Path:
    directory = _directory(path, dataset_id) / _identifier(checkpoint_id)
    snapshot = directory / "snapshot.sqlite"
    if not snapshot.is_file() or not (directory / "checkpoint.json").is_file():
        raise ValueError("The requested checkpoint is unavailable for this dataset.")
    return snapshot
