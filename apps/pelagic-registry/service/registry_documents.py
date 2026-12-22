"""Dataset metadata extensions and source document revisions."""

import json
import sqlite3
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from oracle_data_contracts.datasets.metadata import parse_metadata_document
from oracle_data_contracts.datasets.schema import utc_now


METADATA_FIELDS = frozenset(
    {
        "contributors",
        "license",
        "citation",
        "source",
        "acquisition",
        "instrument",
        "calibration",
        "imaging",
        "curation",
    }
)


def _apply_fields(existing: dict, changes: Mapping) -> dict:
    updated = dict(existing)
    for key, value in changes.items():
        if isinstance(value, dict) and isinstance(updated.get(key), dict):
            updated[key] = _apply_fields(updated[key], value)
        else:
            updated[key] = value
    return updated


def update_dataset_details(
    connection: sqlite3.Connection, changes: Mapping, *, allow_extensions: bool = False
) -> dict[str, Any]:
    if not changes or (not allow_extensions and not changes.keys() <= METADATA_FIELDS):
        raise ValueError("Choose supported dataset metadata fields")
    current = json.loads(
        connection.execute(
            "SELECT metadata_json FROM dataset WHERE singleton=1"
        ).fetchone()[0]
    )
    merged = _apply_fields(current, changes)
    connection.execute(
        "UPDATE dataset SET metadata_json=?,updated_at=? WHERE singleton=1",
        (json.dumps(merged, sort_keys=True), utc_now()),
    )
    return {
        "before": {key: current.get(key) for key in changes},
        "after": {key: merged[key] for key in changes},
    }


def attach_document(
    connection: sqlite3.Connection, path: Path, *, name: str | None, actor: str | None
) -> dict[str, Any]:
    dataset_id = connection.execute(
        "SELECT dataset_id FROM dataset WHERE singleton=1"
    ).fetchone()[0]
    if path.is_symlink() or not path.is_file():
        raise ValueError("Choose a regular metadata file")
    original = path.read_bytes()
    parsed = parse_metadata_document(path, name=name)
    if path.read_bytes() != original:
        raise ValueError("The metadata document changed while it was read")
    current = connection.execute(
        "SELECT * FROM metadata_documents WHERE dataset_id=? AND name=?",
        (dataset_id, parsed["metadata_name"]),
    ).fetchone()
    if current is not None and current["sha256"] == parsed["sha256"]:
        return {
            "document_id": current["document_id"],
            "sha256": current["sha256"],
            "changed": False,
        }
    connection.execute("""
        CREATE TABLE IF NOT EXISTS registry_document_revisions (
            revision_id TEXT PRIMARY KEY, document_id TEXT NOT NULL, previous_revision_id TEXT,
            actor TEXT, created_at TEXT NOT NULL, snapshot_json TEXT NOT NULL,
            FOREIGN KEY(document_id) REFERENCES metadata_documents(document_id),
            FOREIGN KEY(previous_revision_id) REFERENCES registry_document_revisions(revision_id)
        )
    """)
    document_id = current["document_id"] if current is not None else str(uuid.uuid4())
    previous = connection.execute(
        "SELECT revision_id FROM registry_document_revisions WHERE document_id=? ORDER BY rowid DESC LIMIT 1",
        (document_id,),
    ).fetchone()
    parent = previous[0] if previous else None
    if current is not None and parent is None:
        parent = str(uuid.uuid4())
        connection.execute(
            "INSERT INTO registry_document_revisions VALUES (?,?,NULL,NULL,?,?)",
            (
                parent,
                document_id,
                current["created_at"],
                json.dumps(dict(current), sort_keys=True),
            ),
        )
    timestamp = utc_now()
    values = (
        parsed["source_filename"],
        parsed["source_format"],
        parsed["metadata_json"],
        parsed["raw_text"],
        parsed["sha256"],
        timestamp,
    )
    if current is None:
        connection.execute(
            """INSERT INTO metadata_documents(
            document_id,dataset_id,name,source_filename,source_format,parsed_json,raw_text,sha256,created_at)
            VALUES (?,?,?,?,?,?,?,?,?)""",
            (document_id, dataset_id, parsed["metadata_name"], *values),
        )
    else:
        connection.execute(
            """UPDATE metadata_documents SET source_filename=?,source_format=?,parsed_json=?,raw_text=?,sha256=?,created_at=?
            WHERE document_id=?""",
            (*values, document_id),
        )
    snapshot = dict(
        connection.execute(
            "SELECT * FROM metadata_documents WHERE document_id=?", (document_id,)
        ).fetchone()
    )
    revision_id = str(uuid.uuid4())
    connection.execute(
        "INSERT INTO registry_document_revisions VALUES (?,?,?,?,?,?)",
        (
            revision_id,
            document_id,
            parent,
            actor,
            timestamp,
            json.dumps(snapshot, sort_keys=True),
        ),
    )
    return {
        "document_id": document_id,
        "revision_id": revision_id,
        "sha256": parsed["sha256"],
        "changed": True,
    }
