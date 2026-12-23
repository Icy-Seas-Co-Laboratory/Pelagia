"""Native SQLite collection state for Pelagic Registry.

Collections are an additive Registry extension: Oracle Builder can ignore these
tables, while Registry can retain explicit ROI membership and its audit trail.
All writers use savepoints and never commit a caller's transaction.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Iterable
from typing import Any

from oracle_data_contracts.datasets.schema import read_dataset_info, utc_now


class RegistryCollectionError(ValueError):
    pass


_TABLES = {
    "registry_collections",
    "registry_collection_members",
    "registry_collection_events",
}


def _json(value: Any) -> str:
    if not isinstance(value, dict):
        raise RegistryCollectionError("Collection metadata must be a JSON object")
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _has_schema(connection: sqlite3.Connection) -> bool:
    present = {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_schema WHERE type='table'"
        )
    }
    return _TABLES <= present


def ensure_collection_schema(connection: sqlite3.Connection) -> None:
    # ``executescript`` commits any open transaction in sqlite3, which would
    # violate the transaction-neutral contract. Execute each DDL statement.
    statements = """
        CREATE TABLE IF NOT EXISTS registry_collections (
            collection_id TEXT PRIMARY KEY,
            dataset_id TEXT NOT NULL REFERENCES dataset(dataset_id),
            name TEXT NOT NULL COLLATE NOCASE,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            archived INTEGER NOT NULL DEFAULT 0 CHECK(archived IN (0,1)),
            revision INTEGER NOT NULL DEFAULT 0 CHECK(revision >= 0),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            archived_at TEXT,
            UNIQUE(dataset_id,name)
        );
        CREATE TABLE IF NOT EXISTS registry_collection_members (
            collection_id TEXT NOT NULL REFERENCES registry_collections(collection_id) ON DELETE CASCADE,
            item_id TEXT NOT NULL REFERENCES dataset_items(item_id),
            position INTEGER NOT NULL CHECK(position >= 0),
            added_at TEXT NOT NULL,
            added_by TEXT,
            PRIMARY KEY(collection_id,item_id),
            UNIQUE(collection_id,position)
        );
        CREATE TABLE IF NOT EXISTS registry_collection_events (
            event_id TEXT PRIMARY KEY,
            operation_id TEXT NOT NULL,
            collection_id TEXT NOT NULL REFERENCES registry_collections(collection_id) ON DELETE CASCADE,
            revision INTEGER NOT NULL,
            event_type TEXT NOT NULL,
            created_at TEXT NOT NULL,
            actor TEXT,
            details_json TEXT NOT NULL,
            inverse_json TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS registry_collection_members_item
            ON registry_collection_members(item_id,collection_id);
        CREATE INDEX IF NOT EXISTS registry_collection_events_collection
            ON registry_collection_events(collection_id,revision);
        """.split(";")
    for statement in statements:
        if statement.strip():
            connection.execute(statement)


def list_collections(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    """Read collections without installing the optional extension schema."""
    if not _has_schema(connection):
        return []
    return [
        {
            **dict(row),
            "metadata": json.loads(row["metadata_json"] or "{}"),
            "archived": bool(row["archived"]),
            "member_count": int(row["member_count"]),
        }
        for row in connection.execute(
            """SELECT c.*, count(m.item_id) AS member_count
               FROM registry_collections c LEFT JOIN registry_collection_members m
                 ON m.collection_id=c.collection_id
               GROUP BY c.collection_id ORDER BY c.archived,c.name,c.collection_id"""
        )
    ]


def _savepoint(connection: sqlite3.Connection, name: str = "registry_collection"):
    class Guard:
        def __enter__(self):
            connection.execute(f"SAVEPOINT {name}")

        def __exit__(self, kind, value, trace):
            if kind is None:
                connection.execute(f"RELEASE SAVEPOINT {name}")
            else:
                connection.execute(f"ROLLBACK TO SAVEPOINT {name}")
                connection.execute(f"RELEASE SAVEPOINT {name}")

    return Guard()


def _collection(
    connection: sqlite3.Connection, collection_id: str, *, editable: bool = False
) -> sqlite3.Row:
    row = connection.execute(
        "SELECT * FROM registry_collections WHERE collection_id=?", (collection_id,)
    ).fetchone()
    if row is None:
        raise RegistryCollectionError("Collection does not exist")
    if editable and row["archived"]:
        raise RegistryCollectionError("Archived collections cannot be changed")
    return row


def _event(
    connection: sqlite3.Connection,
    collection: sqlite3.Row,
    event_type: str,
    actor: str | None,
    details: dict[str, Any],
    inverse: list[dict[str, Any]],
    operation_id: str | None = None,
) -> str:
    revision = int(collection["revision"]) + 1
    now, event_id = utc_now(), str(uuid.uuid4())
    connection.execute(
        "UPDATE registry_collections SET revision=?,updated_at=? WHERE collection_id=?",
        (revision, now, collection["collection_id"]),
    )
    connection.execute(
        """INSERT INTO registry_collection_events
        (event_id,operation_id,collection_id,revision,event_type,created_at,actor,details_json,inverse_json)
        VALUES (?,?,?,?,?,?,?,?,?)""",
        (
            event_id,
            operation_id or str(uuid.uuid4()),
            collection["collection_id"],
            revision,
            event_type,
            now,
            actor,
            _json(details),
            json.dumps(inverse, sort_keys=True),
        ),
    )
    return event_id


def create_collection(
    connection: sqlite3.Connection,
    *,
    name: str,
    metadata: dict[str, Any] | None = None,
    actor: str | None = None,
    collection_id: str | None = None,
) -> dict[str, Any]:
    name = str(name).strip()
    if not name:
        raise RegistryCollectionError("Collection name is required")
    metadata = metadata or {}
    with _savepoint(connection):
        ensure_collection_schema(connection)
        info, now, identifier = (
            read_dataset_info(connection),
            utc_now(),
            collection_id or str(uuid.uuid4()),
        )
        try:
            connection.execute(
                """INSERT INTO registry_collections
                (collection_id,dataset_id,name,metadata_json,created_at,updated_at)
                VALUES (?,?,?,?,?,?)""",
                (identifier, info["dataset_id"], name, _json(metadata), now, now),
            )
        except sqlite3.IntegrityError as exc:
            raise RegistryCollectionError(
                "A collection with this name already exists"
            ) from exc
        row = _collection(connection, identifier)
        event_id = _event(
            connection,
            row,
            "collection.created",
            actor,
            {"name": name, "metadata": metadata},
            [],
        )
    return {"collection_id": identifier, "event_id": event_id, "revision": 1}


def ensure_dataset_collection(
    connection: sqlite3.Connection, *, name: str, actor: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> str:
    """Create the initial containing collection once, preserving later edits."""
    with _savepoint(connection):
        ensure_collection_schema(connection)
        info = read_dataset_info(connection)
        dataset_id = info["dataset_id"]
        identifier = str(uuid.uuid5(uuid.NAMESPACE_URL, f"pelagic-registry:dataset:{dataset_id}"))
        rows = connection.execute(
            "SELECT collection_id,name FROM registry_collections WHERE dataset_id=?", (dataset_id,)
        ).fetchall()
        if any(row["collection_id"] == identifier for row in rows):
            return identifier
        names = {row["name"].casefold() for row in rows}
        title = name
        suffix = 2
        while title.casefold() in names:
            title = f"{name} ({suffix})"
            suffix += 1
        create_collection(connection, name=title, actor=actor, collection_id=identifier, metadata=metadata)
        now = utc_now()
        count = connection.execute(
            """INSERT INTO registry_collection_members(collection_id,item_id,position,added_at,added_by)
               SELECT ?,item_id,row_number() OVER (ORDER BY rowid)-1,?,?
               FROM dataset_items WHERE dataset_id=?""",
            (identifier, now, actor, dataset_id),
        ).rowcount
        _event(
            connection, _collection(connection, identifier), "membership.initialized",
            actor, {"count": count}, [],
        )
        return identifier


def archive_collection(
    connection: sqlite3.Connection,
    collection_id: str,
    *,
    archived: bool = True,
    actor: str | None = None,
) -> dict[str, Any]:
    """Archive or restore a collection without deleting its ROI membership."""
    with _savepoint(connection):
        ensure_collection_schema(connection)
        collection = _collection(connection, collection_id)
        if bool(collection["archived"]) == bool(archived):
            return {
                "collection_id": collection_id,
                "archived": bool(archived),
                "unchanged": True,
            }
        now = utc_now()
        connection.execute(
            "UPDATE registry_collections SET archived=?,archived_at=? WHERE collection_id=?",
            (int(archived), now if archived else None, collection_id),
        )
        # Re-read so the event increments the state transition's revision.
        changed = _collection(connection, collection_id)
        event_id = _event(
            connection,
            changed,
            "collection.archived" if archived else "collection.restored",
            actor,
            {"archived": bool(archived)},
            [],
        )
    return {
        "collection_id": collection_id,
        "archived": bool(archived),
        "event_id": event_id,
    }


def update_collection(
    connection: sqlite3.Connection,
    collection_id: str,
    *,
    name: str | None = None,
    metadata: dict[str, Any] | None = None,
    actor: str | None = None,
) -> dict[str, Any]:
    """Update name/metadata while retaining metadata keys the caller did not send."""
    if metadata is not None and not isinstance(metadata, dict):
        raise RegistryCollectionError("Collection metadata must be a JSON object")
    with _savepoint(connection):
        ensure_collection_schema(connection)
        collection = _collection(connection, collection_id, editable=True)
        prior_metadata = json.loads(collection["metadata_json"] or "{}")
        merged = {**prior_metadata, **(metadata or {})}
        new_name = collection["name"] if name is None else str(name).strip()
        if not new_name:
            raise RegistryCollectionError("Collection name is required")
        if new_name == collection["name"] and merged == prior_metadata:
            return {
                "collection_id": collection_id,
                "unchanged": True,
                "revision": collection["revision"],
            }
        try:
            connection.execute(
                "UPDATE registry_collections SET name=?,metadata_json=? WHERE collection_id=?",
                (new_name, _json(merged), collection_id),
            )
        except sqlite3.IntegrityError as exc:
            raise RegistryCollectionError(
                "A collection with this name already exists"
            ) from exc
        changed = _collection(connection, collection_id)
        event_id = _event(
            connection,
            changed,
            "collection.updated",
            actor,
            {"name": new_name, "metadata": merged},
            [],
        )
    return {
        "collection_id": collection_id,
        "event_id": event_id,
        "revision": int(collection["revision"]) + 1,
        "name": new_name,
        "metadata": merged,
    }


def _assert_items_belong(
    connection: sqlite3.Connection, dataset_id: str, item_ids: Iterable[str]
) -> list[str]:
    ids = list(dict.fromkeys(str(value) for value in item_ids))
    if not ids:
        raise RegistryCollectionError("At least one ROI is required")
    slots = ",".join("?" for _ in ids)
    found = {
        row[0]
        for row in connection.execute(
            f"SELECT item_id FROM dataset_items WHERE dataset_id=? AND item_id IN ({slots})",
            [dataset_id, *ids],
        )
    }
    missing = [item for item in ids if item not in found]
    if missing:
        raise RegistryCollectionError(
            "ROI is missing or belongs to another dataset: " + ", ".join(missing)
        )
    return ids


def _add_members(
    connection: sqlite3.Connection,
    collection: sqlite3.Row,
    item_ids: list[str],
    actor: str | None,
) -> tuple[list[dict[str, Any]], list[str]]:
    maximum = connection.execute(
        "SELECT coalesce(max(position),-1) FROM registry_collection_members WHERE collection_id=?",
        (collection["collection_id"],),
    ).fetchone()[0]
    existing = {
        row[0]
        for row in connection.execute(
            "SELECT item_id FROM registry_collection_members WHERE collection_id=?",
            (collection["collection_id"],),
        )
    }
    added, skipped, now = [], [], utc_now()
    for offset, item_id in enumerate(item_ids):
        if item_id in existing:
            skipped.append(item_id)
            continue
        position = maximum + len(added) + 1
        connection.execute(
            "INSERT INTO registry_collection_members(collection_id,item_id,position,added_at,added_by) VALUES (?,?,?,?,?)",
            (collection["collection_id"], item_id, position, now, actor),
        )
        added.append({"item_id": item_id, "position": position})
    return added, skipped


def add_members(
    connection: sqlite3.Connection,
    collection_id: str,
    item_ids: Iterable[str],
    *,
    actor: str | None = None,
) -> dict[str, Any]:
    with _savepoint(connection):
        ensure_collection_schema(connection)
        collection = _collection(connection, collection_id, editable=True)
        items = _assert_items_belong(connection, collection["dataset_id"], item_ids)
        added, skipped = _add_members(connection, collection, items, actor)
        event_id = _event(
            connection,
            collection,
            "membership.added",
            actor,
            {"added": added, "skipped_existing": skipped},
            [{"action": "remove", **entry} for entry in added],
        )
    return {
        "event_id": event_id,
        "added": [row["item_id"] for row in added],
        "skipped": skipped,
    }


def remove_members(
    connection: sqlite3.Connection,
    collection_id: str,
    item_ids: Iterable[str],
    *,
    actor: str | None = None,
) -> dict[str, Any]:
    with _savepoint(connection):
        ensure_collection_schema(connection)
        collection = _collection(connection, collection_id, editable=True)
        ids = list(dict.fromkeys(str(value) for value in item_ids))
        if not ids:
            raise RegistryCollectionError("At least one ROI is required")
        slots = ",".join("?" for _ in ids)
        rows = list(
            connection.execute(
                f"SELECT item_id,position FROM registry_collection_members WHERE collection_id=? AND item_id IN ({slots})",
                [collection_id, *ids],
            )
        )
        found = {row["item_id"] for row in rows}
        if len(found) != len(ids):
            raise RegistryCollectionError("ROI is not a member of this collection")
        connection.execute(
            f"DELETE FROM registry_collection_members WHERE collection_id=? AND item_id IN ({slots})",
            [collection_id, *ids],
        )
        removed = [
            {"item_id": row["item_id"], "position": row["position"]} for row in rows
        ]
        event_id = _event(
            connection,
            collection,
            "membership.removed",
            actor,
            {"removed": removed},
            [{"action": "add", **entry} for entry in removed],
        )
    return {"event_id": event_id, "removed": ids}


def remove_deleted_roi_memberships(
    connection: sqlite3.Connection, *, actor: str | None
) -> None:
    affected = connection.execute("""SELECT c.*, count(*) AS removed_count
        FROM registry_collections c JOIN registry_collection_members m USING(collection_id)
        JOIN registry_deleted_items d ON d.item_id=m.item_id GROUP BY c.collection_id""").fetchall()
    connection.execute("DELETE FROM registry_collection_members WHERE item_id IN (SELECT item_id FROM registry_deleted_items)")
    for collection in affected:
        _event(connection, collection, "membership.rois_deleted", actor,
               {"item_count": collection["removed_count"]}, [])


def transfer_members(
    connection: sqlite3.Connection,
    source_collection_id: str,
    destination_collection_id: str,
    item_ids: Iterable[str],
    *,
    mode: str,
    actor: str | None = None,
) -> dict[str, Any]:
    if mode not in {"copy", "move"}:
        raise RegistryCollectionError("Transfer mode must be 'copy' or 'move'")
    if source_collection_id == destination_collection_id:
        raise RegistryCollectionError("Source and destination must differ")
    with _savepoint(connection):
        ensure_collection_schema(connection)
        source, destination = (
            _collection(connection, source_collection_id, editable=True),
            _collection(connection, destination_collection_id, editable=True),
        )
        if source["dataset_id"] != destination["dataset_id"]:
            raise RegistryCollectionError("Collections belong to different datasets")
        ids = list(dict.fromkeys(str(value) for value in item_ids))
        source_rows = {
            row["item_id"]: row
            for row in connection.execute(
                "SELECT item_id,position FROM registry_collection_members WHERE collection_id=?",
                (source_collection_id,),
            )
        }
        if not ids or any(item not in source_rows for item in ids):
            raise RegistryCollectionError(
                "Every transferred ROI must belong to the source collection"
            )
        added, skipped = _add_members(connection, destination, ids, actor)
        operation_id = str(uuid.uuid4())
        destination_event = _event(
            connection,
            destination,
            f"membership.{mode}.received",
            actor,
            {
                "source_collection_id": source_collection_id,
                "added": added,
                "skipped_existing": skipped,
            },
            [{"action": "remove", **entry} for entry in added],
            operation_id,
        )
        source_event = None
        if mode == "move":
            connection.executemany(
                "DELETE FROM registry_collection_members WHERE collection_id=? AND item_id=?",
                [(source_collection_id, item) for item in ids],
            )
            removed = [
                {"item_id": item, "position": source_rows[item]["position"]}
                for item in ids
            ]
            source_event = _event(
                connection,
                source,
                "membership.move.sent",
                actor,
                {
                    "destination_collection_id": destination_collection_id,
                    "removed": removed,
                },
                [{"action": "add", **entry} for entry in removed],
                operation_id,
            )
    return {
        "operation_id": operation_id,
        "source_event_id": source_event,
        "destination_event_id": destination_event,
        "added": [row["item_id"] for row in added],
        "skipped": skipped,
        "mode": mode,
    }


def undo_membership_event(
    connection: sqlite3.Connection, event_id: str, *, actor: str | None = None
) -> dict[str, Any]:
    """Undo an event only when neither affected collection has changed since it."""
    with _savepoint(connection):
        ensure_collection_schema(connection)
        initial = connection.execute(
            "SELECT * FROM registry_collection_events WHERE event_id=?", (event_id,)
        ).fetchone()
        if initial is None:
            raise RegistryCollectionError("Collection event does not exist")
        if initial["event_type"] == "membership.rois_deleted":
            raise RegistryCollectionError("Restore deleted ROIs using the dataset checkpoint")
        events = list(
            connection.execute(
                "SELECT * FROM registry_collection_events WHERE operation_id=? ORDER BY collection_id",
                (initial["operation_id"],),
            )
        )
        for event in events:
            collection = _collection(connection, event["collection_id"])
            if int(collection["revision"]) != int(event["revision"]):
                raise RegistryCollectionError(
                    "Cannot undo after an intervening collection change"
                )
            if collection["archived"]:
                raise RegistryCollectionError("Archived collections cannot be changed")
        undone = []
        for event in events:
            collection = _collection(connection, event["collection_id"])
            inverse = json.loads(event["inverse_json"])
            for change in inverse:
                if change["action"] == "remove":
                    connection.execute(
                        "DELETE FROM registry_collection_members WHERE collection_id=? AND item_id=?",
                        (collection["collection_id"], change["item_id"]),
                    )
                elif change["action"] == "add":
                    connection.execute(
                        "INSERT INTO registry_collection_members(collection_id,item_id,position,added_at,added_by) VALUES (?,?,?,?,?)",
                        (
                            collection["collection_id"],
                            change["item_id"],
                            change["position"],
                            utc_now(),
                            actor,
                        ),
                    )
                else:
                    raise RegistryCollectionError(
                        "Unsupported collection event inverse"
                    )
            undone.append(
                _event(
                    connection,
                    collection,
                    "membership.undo",
                    actor,
                    {"undone_event_id": event["event_id"]},
                    [],
                )
            )
    return {
        "undone_event_ids": [event["event_id"] for event in events],
        "undo_event_ids": undone,
    }
