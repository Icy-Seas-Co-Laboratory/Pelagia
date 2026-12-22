"""Focused unit tests for the desktop-safe Pelagia archive reconciler."""

from __future__ import annotations

import json
import sqlite3

import pytest
from oracle_data_contracts.datasets import initialize_database
from oracle_data_contracts.datasets.repository import SQLiteDatasetRepository

from Pelagia.roi_archive_curation import (
    RoiArchiveCurationError,
    oracle_item_binding,
    prepare_pelagia_bound_item,
    synchronize_pelagia_bound_item,
)


def _archive(connection: sqlite3.Connection):
    initialize_database(connection, "classification", name="archive")
    dataset = SQLiteDatasetRepository(connection)
    dataset_id = connection.execute("SELECT dataset_id FROM dataset WHERE singleton=1").fetchone()[0]
    old_label = dataset.add_classification_label(class_index=0, name="old")
    new_label = dataset.add_classification_label(class_index=1, name="new")
    asset = dataset.add_asset(b"pixels", encoding="raw", media_type="application/octet-stream", shape=[6], dtype="|u1")
    item_id = dataset.add_item(source_key="source", metadata={}, image_shape=[6])
    annotation_id = dataset.add_classification_item(item_id=item_id, image_asset_id=asset.asset_id, label_id=old_label, annotator="initial")
    connection.executescript("""
        CREATE TABLE pelagia_extension_manifest(singleton INTEGER PRIMARY KEY, schema_name TEXT, schema_version TEXT, archive_id TEXT, manifest_json TEXT);
        CREATE TABLE pelagia_extension_records(position INTEGER PRIMARY KEY, record_type TEXT NOT NULL, source_id TEXT, record_json TEXT NOT NULL);
    """)
    record = {
        "schema": "pelagia.roi-record.v1", "oracle_item_id": item_id,
        "oracle_item_binding": oracle_item_binding(connection, item_id, "classification"),
        "annotation_history": [{"id": annotation_id, "is_current": True, "unknown": "preserved"}],
        "review_history": [{"id": "historic-review", "status": "verified", "unknown": "preserved"}],
        "tag_history": [], "unknown_record_field": {"keep": True},
    }
    connection.execute("INSERT INTO pelagia_extension_records VALUES (0,'observation','source',?)", (json.dumps(record),))
    return dataset_id, item_id, old_label, new_label, annotation_id


def test_reconciliation_preserves_extension_history_and_demotes_review_on_label_change():
    with sqlite3.connect(":memory:") as connection:
        connection.row_factory = sqlite3.Row
        _dataset_id, item_id, old_label, new_label, old_annotation = _archive(connection)
        prepared = prepare_pelagia_bound_item(connection, item_id)
        connection.execute("UPDATE classification_annotations SET is_current=0 WHERE annotation_id=?", (old_annotation,))
        connection.execute(
            """INSERT INTO classification_annotations
               (annotation_id,item_id,label_id,created_at,annotator,source,confidence,status,is_current,parent_annotation_id,notes,metadata_json)
               VALUES ('new-annotation',?,?,'2099-01-01T00:00:00+00:00','curator','manual',NULL,'accepted',1,?,'changed','{}')""",
            (item_id, new_label, old_annotation),
        )
        record = synchronize_pelagia_bound_item(
            connection, prepared, action="classification", actor="curator",
            details={"annotation_id": "new-annotation"},
        )
        assert record["unknown_record_field"] == {"keep": True}
        assert [entry["id"] for entry in record["annotation_history"]] == [old_annotation, "new-annotation"]
        assert record["annotation_history"][0]["unknown"] == "preserved"
        assert record["annotation_history"][0]["is_current"] is False
        assert record["frozen_annotation"]["id"] == "new-annotation"
        assert record["frozen_review"] is None
        assert record["review_history"][0]["unknown"] == "preserved"
        assert record["registry_edit_history"][-1]["details"] == {"annotation_id": "new-annotation"}
        persisted = json.loads(connection.execute("SELECT record_json FROM pelagia_extension_records").fetchone()[0])
        assert persisted["oracle_item_binding"]["schema"] == "pelagia.oracle-item-binding.v2"


def test_prepare_refuses_externally_diverged_oracle_rows():
    with sqlite3.connect(":memory:") as connection:
        connection.row_factory = sqlite3.Row
        _dataset_id, item_id, old_label, _new_label, _annotation = _archive(connection)
        connection.execute("UPDATE classification_labels SET name='changed elsewhere' WHERE label_id=?", (old_label,))
        with pytest.raises(RoiArchiveCurationError, match="diverged"):
            prepare_pelagia_bound_item(connection, item_id)
