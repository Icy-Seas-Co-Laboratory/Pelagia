from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
import registry_transfer
from oracle_data_contracts.datasets.schema import initialize_database

from registry_transfer import preview_transfer, transfer_items
from registry_collections import add_members, create_collection


def _dataset(path: Path, *, item: str = "item") -> None:
    with sqlite3.connect(path) as connection:
        initialize_database(connection, "classification", name=path.stem)
        dataset_id = connection.execute("SELECT dataset_id FROM dataset").fetchone()[0]
        connection.execute(
            "INSERT INTO classification_labels VALUES ('label',?,?, 'copepod',NULL,'{}')",
            (dataset_id, 0),
        )
        connection.execute(
            "INSERT INTO assets(asset_id,dataset_id,content_sha256,payload,encoding,media_type,shape_json,dtype,metadata_json,created_at) VALUES ('asset',?,?,x'0102','raw','application/octet-stream','[2]','|u1','{}','now')",
            (dataset_id, "a" * 64),
        )
        connection.execute(
            "INSERT INTO dataset_items(item_id,dataset_id,source_key,metadata_json,created_at,updated_at) VALUES (?,?,'source','{}','now','now')",
            (item, dataset_id),
        )
        connection.execute(
            "INSERT INTO classification_items VALUES (?, 'asset')", (item,)
        )
        connection.execute(
            "INSERT INTO classification_annotations(annotation_id,item_id,label_id,created_at,status,is_current,metadata_json) VALUES ('annotation',?,'label','now','accepted',1,'{}')",
            (item,),
        )


def test_copy_is_idempotent_and_copies_annotation_graph(tmp_path: Path):
    source, destination = tmp_path / "source.sqlite", tmp_path / "destination.sqlite"
    _dataset(source)
    _dataset(destination, item="destination-item")
    # Use a destination without a colliding source identity for this transfer.
    with sqlite3.connect(destination) as connection:
        connection.execute("UPDATE dataset_items SET source_key='other'")
    preview = preview_transfer(
        {
            "source_path": str(source),
            "destination_path": str(destination),
            "item_ids": ["item"],
        }
    )
    assert preview["safe"]
    result = transfer_items(
        {
            "source_path": str(source),
            "destination_path": str(destination),
            "item_ids": ["item"],
            "transfer_id": "transfer",
        }
    )
    retry = transfer_items(
        {
            "source_path": str(source),
            "destination_path": str(destination),
            "item_ids": ["item"],
            "transfer_id": "transfer",
        }
    )
    assert retry["item_id_map"] == result["item_id_map"]
    with sqlite3.connect(destination) as connection:
        assert (
            connection.execute(
                "SELECT count(*) FROM classification_annotations"
            ).fetchone()[0]
            == 2
        )
        assert (
            connection.execute(
                "SELECT count(*) FROM registry_transfer_receipts"
            ).fetchone()[0]
            == 1
        )


def test_move_recovers_after_destination_commit_before_source_membership_removal(
    tmp_path: Path, monkeypatch
):
    source, destination = tmp_path / "source.sqlite", tmp_path / "destination.sqlite"
    _dataset(source)
    _dataset(destination, item="destination-item")
    with sqlite3.connect(destination) as connection:
        connection.execute("UPDATE dataset_items SET source_key='other'")
    with sqlite3.connect(source) as connection:
        connection.row_factory = sqlite3.Row
        collection = create_collection(connection, name="inbox")
        add_members(connection, collection["collection_id"], ["item"])
    params = {
        "source_path": str(source),
        "destination_path": str(destination),
        "item_ids": ["item"],
        "mode": "move",
        "transfer_id": "move",
        "source_collection_id": collection["collection_id"],
    }

    def interrupt(*args, **kwargs):
        raise RuntimeError("interrupted before source removal")

    with monkeypatch.context() as patch:
        patch.setattr(registry_transfer, "_finish_move", interrupt)
        with pytest.raises(RuntimeError, match="interrupted"):
            transfer_items(params)
    with sqlite3.connect(destination) as connection:
        assert (
            connection.execute(
                "SELECT count(*) FROM registry_transfer_receipts WHERE transfer_id='move'"
            ).fetchone()[0]
            == 1
        )
    with pytest.raises(
        registry_transfer.RegistryTransferError, match="different source"
    ):
        transfer_items({**params, "source_collection_id": "different"})
    transfer_items(params)
    with sqlite3.connect(source) as connection:
        assert (
            connection.execute(
                "SELECT count(*) FROM registry_collection_members"
            ).fetchone()[0]
            == 0
        )
