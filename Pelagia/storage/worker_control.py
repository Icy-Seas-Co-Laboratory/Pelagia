"""Host-local ownership ledger for API-managed worker processes.

The PostgreSQL worker registry remains authoritative for cooperative shutdown
and worker health.  This private SQLite ledger only serializes process starts
from multiple API processes and records which host process Pelagia created.
"""

from __future__ import annotations

import os
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


_ACTIVE_STATES = ("reserved", "starting", "running", "draining")


def _now() -> str:
    return datetime.now(UTC).isoformat()


class WorkerControlStore:
    """Cross-process reservations for a single database/host namespace."""

    def __init__(self, directory: Path):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(self.directory, 0o700)
        except OSError:
            pass
        self.path = self.directory / "worker_control.sqlite3"
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 15000")
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                PRAGMA journal_mode = WAL;
                CREATE TABLE IF NOT EXISTS managed_workers (
                    worker_id TEXT PRIMARY KEY,
                    profile TEXT NOT NULL,
                    slot INTEGER NOT NULL,
                    request_id TEXT NOT NULL UNIQUE,
                    state TEXT NOT NULL,
                    pid INTEGER,
                    pid_start_token TEXT,
                    error TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS active_slots (
                    profile TEXT NOT NULL,
                    slot INTEGER NOT NULL,
                    worker_id TEXT NOT NULL UNIQUE
                        REFERENCES managed_workers(worker_id) ON DELETE CASCADE,
                    PRIMARY KEY (profile, slot)
                );
                CREATE INDEX IF NOT EXISTS managed_workers_state_idx
                    ON managed_workers(state, profile);
                """
            )
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    @staticmethod
    def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
        return None if row is None else dict(row)

    def reserve(
        self,
        *,
        profile: str,
        request_id: str,
        profile_limit: int,
        total_limit: int,
    ) -> tuple[dict[str, Any], bool]:
        """Idempotently reserve one bounded slot under ``BEGIN IMMEDIATE``."""

        now = _now()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            replay = connection.execute(
                "SELECT * FROM managed_workers WHERE request_id = ?",
                (request_id,),
            ).fetchone()
            if replay is not None:
                connection.commit()
                return dict(replay), False
            total = connection.execute("SELECT COUNT(*) FROM active_slots").fetchone()[0]
            if total >= total_limit:
                connection.rollback()
                raise ValueError("The local worker limit has been reached.")
            occupied = {
                int(row[0])
                for row in connection.execute(
                    "SELECT slot FROM active_slots WHERE profile = ?",
                    (profile,),
                ).fetchall()
            }
            slot = next((candidate for candidate in range(profile_limit) if candidate not in occupied), None)
            if slot is None:
                connection.rollback()
                raise ValueError(f"The {profile} worker limit has been reached.")
            worker_id = f"managed-{profile}-{uuid.uuid4()}"
            connection.execute(
                """
                INSERT INTO managed_workers
                    (worker_id, profile, slot, request_id, state, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'reserved', ?, ?)
                """,
                (worker_id, profile, slot, request_id, now, now),
            )
            connection.execute(
                "INSERT INTO active_slots(profile, slot, worker_id) VALUES (?, ?, ?)",
                (profile, slot, worker_id),
            )
            row = connection.execute(
                "SELECT * FROM managed_workers WHERE worker_id = ?",
                (worker_id,),
            ).fetchone()
            connection.commit()
            return dict(row), True

    def update(
        self,
        worker_id: str,
        *,
        state: str,
        pid: int | None = None,
        pid_start_token: str | None = None,
        error: str | None = None,
        release: bool = False,
    ) -> dict[str, Any] | None:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            current = connection.execute(
                "SELECT * FROM managed_workers WHERE worker_id = ?",
                (worker_id,),
            ).fetchone()
            if current is None:
                connection.rollback()
                return None
            connection.execute(
                """
                UPDATE managed_workers
                SET state = ?,
                    pid = COALESCE(?, pid),
                    pid_start_token = COALESCE(?, pid_start_token),
                    error = ?,
                    updated_at = ?
                WHERE worker_id = ?
                """,
                (state, pid, pid_start_token, error, _now(), worker_id),
            )
            if release or state not in _ACTIVE_STATES:
                connection.execute("DELETE FROM active_slots WHERE worker_id = ?", (worker_id,))
            row = connection.execute(
                "SELECT * FROM managed_workers WHERE worker_id = ?",
                (worker_id,),
            ).fetchone()
            connection.commit()
            return dict(row)

    def get(self, worker_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            return self._row(
                connection.execute(
                    "SELECT * FROM managed_workers WHERE worker_id = ?",
                    (worker_id,),
                ).fetchone()
            )

    def list(self, *, limit: int = 500) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM managed_workers
                ORDER BY updated_at DESC, worker_id ASC
                LIMIT ?
                """,
                (max(1, min(int(limit), 1000)),),
            ).fetchall()
            return [dict(row) for row in rows]

    def active_ids(self) -> set[str]:
        with self._connect() as connection:
            return {
                str(row[0])
                for row in connection.execute("SELECT worker_id FROM active_slots").fetchall()
            }

