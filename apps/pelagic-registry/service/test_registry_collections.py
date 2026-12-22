from __future__ import annotations

import importlib.util
import sqlite3
from pathlib import Path

import pytest

from oracle_data_contracts.datasets import initialize_database


MODULE_PATH = Path(__file__).with_name("registry_collections.py")
SPEC = importlib.util.spec_from_file_location("registry_collections", MODULE_PATH)
assert SPEC and SPEC.loader
collections = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(collections)


def _connection(path: Path):
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    info = initialize_database(connection, "classification", name="Collections")
    for item_id in ("one", "two", "three"):
        connection.execute(
            "INSERT INTO dataset_items(item_id,dataset_id,metadata_json,created_at,updated_at) VALUES (?,?, '{}','now','now')",
            (item_id, info["dataset_id"]),
        )
    connection.commit()
    return connection


def test_collections_are_explicit_and_list_is_read_only_when_absent(tmp_path: Path):
    connection = _connection(tmp_path / "data.sqlite")
    assert collections.list_collections(connection) == []
    created = collections.create_collection(
        connection, name="Keepers", metadata={"cruise": "north"}, actor="curator"
    )
    connection.commit()
    listed = collections.list_collections(connection)
    assert listed[0]["collection_id"] == created["collection_id"]
    assert listed[0]["metadata"] == {"cruise": "north"}
    assert listed[0]["revision"] == 1


def test_copy_move_and_guarded_undo_are_atomic(tmp_path: Path):
    connection = _connection(tmp_path / "data.sqlite")
    source = collections.create_collection(connection, name="Source")["collection_id"]
    destination = collections.create_collection(connection, name="Destination")[
        "collection_id"
    ]
    collections.add_members(connection, source, ["one", "two"], actor="curator")
    copy = collections.transfer_members(
        connection, source, destination, ["one"], mode="copy", actor="curator"
    )
    collections.undo_membership_event(
        connection, copy["destination_event_id"], actor="curator"
    )
    assert (
        connection.execute(
            "SELECT count(*) FROM registry_collection_members WHERE collection_id=?",
            (destination,),
        ).fetchone()[0]
        == 0
    )

    moved = collections.transfer_members(
        connection, source, destination, ["two"], mode="move", actor="curator"
    )
    collections.undo_membership_event(
        connection, moved["source_event_id"], actor="curator"
    )
    assert {
        row[0]
        for row in connection.execute(
            "SELECT item_id FROM registry_collection_members WHERE collection_id=?",
            (source,),
        )
    } == {"one", "two"}
    assert (
        connection.execute(
            "SELECT count(*) FROM registry_collection_members WHERE collection_id=?",
            (destination,),
        ).fetchone()[0]
        == 0
    )

    added = collections.add_members(connection, source, ["three"])
    collections.add_members(connection, source, ["one"])
    with pytest.raises(collections.RegistryCollectionError, match="intervening"):
        collections.undo_membership_event(connection, added["event_id"])


def test_undo_rejects_intervening_change_and_archived_collection(tmp_path: Path):
    connection = _connection(tmp_path / "data.sqlite")
    collection = collections.create_collection(connection, name="Source")[
        "collection_id"
    ]
    event = collections.add_members(connection, collection, ["one"])["event_id"]
    collections.add_members(connection, collection, ["two"])
    with pytest.raises(collections.RegistryCollectionError, match="intervening"):
        collections.undo_membership_event(connection, event)
    connection.execute(
        "UPDATE registry_collections SET archived=1 WHERE collection_id=?",
        (collection,),
    )
    with pytest.raises(collections.RegistryCollectionError, match="Archived"):
        collections.add_members(connection, collection, ["three"])
