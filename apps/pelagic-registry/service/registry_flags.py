"""ROI flags are independent of classification and annotation review."""

import json
import sqlite3
import uuid

from oracle_data_contracts.datasets.schema import utc_now


def flag_history(connection: sqlite3.Connection, item_id: str) -> list[dict]:
    tables = {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_schema WHERE type='table'"
        )
    }
    history = []
    if "pelagia_extension_records" in tables:
        columns = {
            row[1]
            for row in connection.execute(
                "PRAGMA table_info(pelagia_extension_records)"
            )
        }
        if {"record_type", "record_json"} <= columns:
            row = connection.execute(
                """SELECT json_extract(record_json,'$.registry_flag_history')
                   FROM pelagia_extension_records
                   WHERE record_type='observation' AND json_extract(record_json,'$.oracle_item_id')=?""",
                (item_id,),
            ).fetchone()
            if row is not None and row[0] is not None:
                imported = json.loads(row[0])
                if isinstance(imported, list):
                    history.extend(
                        entry for entry in imported if isinstance(entry, dict)
                    )
    if "registry_roi_flag_events" in tables:
        history.extend(
            dict(row)
            for row in connection.execute(
                """SELECT flag_id,flagged,actor,created_at,notes FROM registry_roi_flag_events
                   WHERE item_id=? ORDER BY sequence""",
                (item_id,),
            )
        )
    seen = set()
    distinct = []
    for entry in history:
        flag_id = entry.get("flag_id")
        if flag_id and flag_id in seen:
            continue
        if flag_id:
            seen.add(flag_id)
        distinct.append(entry)
    return distinct


def flag_states(connection: sqlite3.Connection, item_ids: list[str]) -> dict[str, bool]:
    if not item_ids:
        return {}
    tables = {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_schema WHERE type='table'"
        )
    }
    states = {}
    # Pelagia archives carry flag provenance with each preservation record.
    if "pelagia_extension_records" in tables:
        columns = {
            row[1]
            for row in connection.execute(
                "PRAGMA table_info(pelagia_extension_records)"
            )
        }
        if {"record_type", "record_json"} <= columns:
            slots = ",".join("?" for _ in item_ids)
            for item_id, flagged in connection.execute(
                f"""SELECT json_extract(record_json,'$.oracle_item_id'),
                           json_extract(record_json,'$.registry_flag_history[#-1].flagged')
                    FROM pelagia_extension_records WHERE record_type='observation'
                    AND json_extract(record_json,'$.oracle_item_id') IN ({slots})""",
                item_ids,
            ):
                states[item_id] = bool(flagged)
    if "registry_roi_flag_events" in tables:
        states.update(
            (item_id, bool(row[0]))
            for item_id in item_ids
            if (
                row := connection.execute(
                    "SELECT flagged FROM registry_roi_flag_events WHERE item_id=? ORDER BY sequence DESC LIMIT 1",
                    (item_id,),
                ).fetchone()
            )
            is not None
        )
    return states


def append_flags(
    connection: sqlite3.Connection,
    item_ids: list[str],
    *,
    flagged: bool,
    actor: str | None,
    notes: str | None,
) -> list[str]:
    connection.execute("""
        CREATE TABLE IF NOT EXISTS registry_roi_flag_events (
          sequence INTEGER PRIMARY KEY,
          flag_id TEXT NOT NULL UNIQUE,
          item_id TEXT NOT NULL REFERENCES dataset_items(item_id),
          flagged INTEGER NOT NULL CHECK(flagged IN (0,1)),
          actor TEXT,
          created_at TEXT NOT NULL,
          notes TEXT
        )
    """)
    connection.execute(
        "CREATE INDEX IF NOT EXISTS registry_roi_flags_item ON registry_roi_flag_events(item_id,sequence)"
    )
    ids = [str(uuid.uuid4()) for _ in item_ids]
    timestamp = utc_now()
    connection.executemany(
        "INSERT INTO registry_roi_flag_events(flag_id,item_id,flagged,actor,created_at,notes) VALUES (?,?,?,?,?,?)",
        [
            (flag_id, item_id, int(flagged), actor, timestamp, notes)
            for flag_id, item_id in zip(ids, item_ids, strict=True)
        ],
    )
    return ids
