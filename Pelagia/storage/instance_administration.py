"""Private host-local administration persistence; never scientific products."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import socket
import sqlite3
from typing import Any

from ..config import CoreConfig


class InstanceSettingsConflict(ValueError):
    pass


def instance_state_directory(config: CoreConfig) -> Path:
    """Isolate server hosts/catalogs and temporary PostgreSQL test schemas."""
    from psycopg.conninfo import conninfo_to_dict

    connection = conninfo_to_dict(config.database.dsn)
    identity = {key: connection.get(key, "") for key in ("host", "hostaddr", "port", "dbname", "service")}
    identity.update(schema=config.database.schema_name, host_node=socket.gethostname())
    namespace = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:24]
    return config.administration.state_directory.expanduser().resolve() / namespace


class InstanceOracleSettings:
    """Settings and redacted audit changes share one SQLite transaction.

    The directory is private to the service account; tokens never enter API
    responses, operational logs or PostgreSQL scientific metadata. This store
    is shared by API processes and workers on the same host, not a distributed
    configuration service.
    """

    def __init__(self, config: CoreConfig):
        self.directory = instance_state_directory(config)
        self.path = self.directory / "oracle_settings.sqlite3"

    def read(self) -> tuple[str, dict[str, Any]]:
        if not self.path.exists():
            return "0", {}
        with sqlite3.connect(f"{self.path.as_uri()}?mode=ro", uri=True, timeout=5) as connection:
            try:
                row = connection.execute("SELECT revision,settings FROM settings WHERE id=1").fetchone()
            except sqlite3.OperationalError as exc:
                if "no such table: settings" in str(exc):
                    return "0", {}
                raise
        return (str(row[0]), json.loads(row[1])) if row else ("0", {})

    def save(self, *, revision: str, settings: dict[str, Any], actor_id: str) -> str:
        self.directory.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.directory.chmod(0o700)
        with sqlite3.connect(self.path, timeout=10) as connection:
            self.path.chmod(0o600)
            connection.execute("CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY CHECK(id=1),revision INTEGER NOT NULL,settings TEXT NOT NULL)")
            connection.execute("CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY,revision INTEGER NOT NULL,actor_id TEXT NOT NULL,changed_at TEXT NOT NULL,change TEXT NOT NULL)")
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT revision,settings FROM settings WHERE id=1").fetchone()
            current, previous = (int(row[0]), json.loads(row[1])) if row else (0, {})
            if str(current) != revision:
                raise InstanceSettingsConflict("Oracle Builder settings changed; reload before saving.")
            next_revision = current + 1
            connection.execute("INSERT INTO settings VALUES(1,?,?) ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,settings=excluded.settings", (next_revision, json.dumps(settings, allow_nan=False)))
            change = {
                "changed_fields": sorted(key for key in set(settings) | set(previous) if settings.get(key) != previous.get(key)),
                "credential_changed": settings.get("api_token") != previous.get("api_token"),
            }
            connection.execute("INSERT INTO audit(revision,actor_id,changed_at,change) VALUES(?,?,?,?)", (next_revision, actor_id, datetime.now(timezone.utc).isoformat(), json.dumps(change)))
        return str(next_revision)
