from __future__ import annotations

import hashlib
import importlib.util
import sqlite3
from pathlib import Path

from oracle_data_contracts.datasets import initialize_database, validate_database


EXPORT_PATH = Path(__file__).with_name("registry_collection_export.py")
EXPORT_SPEC = importlib.util.spec_from_file_location(
    "registry_collection_export", EXPORT_PATH
)
assert EXPORT_SPEC and EXPORT_SPEC.loader
exporter = importlib.util.module_from_spec(EXPORT_SPEC)
EXPORT_SPEC.loader.exec_module(exporter)
COLLECTION_PATH = Path(__file__).with_name("registry_collections.py")
COLLECTION_SPEC = importlib.util.spec_from_file_location(
    "registry_collections_export", COLLECTION_PATH
)
assert COLLECTION_SPEC and COLLECTION_SPEC.loader
collections = importlib.util.module_from_spec(COLLECTION_SPEC)
COLLECTION_SPEC.loader.exec_module(collections)


def _source(path: Path):
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    info = initialize_database(connection, "classification", name="Subset")
    for item_id, payload in (("one", b"1"), ("two", b"2")):
        asset = f"asset-{item_id}"
        connection.execute(
            "INSERT INTO assets(asset_id,dataset_id,content_sha256,payload,encoding,media_type,shape_json,dtype,metadata_json,created_at) VALUES (?,?,?,?,?,'application/octet-stream','[1]','uint8','{}','now')",
            (
                asset,
                info["dataset_id"],
                hashlib.sha256(payload).hexdigest(),
                payload,
                "raw",
            ),
        )
        connection.execute(
            "INSERT INTO dataset_items(item_id,dataset_id,metadata_json,created_at,updated_at) VALUES (?,?,'{}','now','now')",
            (item_id, info["dataset_id"]),
        )
        connection.execute(
            "INSERT INTO classification_items VALUES (?,?)", (item_id, asset)
        )
        connection.execute(
            "INSERT INTO item_geometry VALUES (?,'image_pixels',0,0,1,1,0,0,1,1,'{}')",
            (item_id,),
        )
    created = collections.create_collection(connection, name="selected")
    collections.add_members(connection, created["collection_id"], ["one"])
    connection.commit()
    connection.close()
    return created["collection_id"]


def test_collection_subset_is_valid_and_preserves_selected_bytes(tmp_path: Path):
    source = tmp_path / "source.sqlite"
    collection_id = _source(source)
    result = exporter.export_collection_subset(
        source, tmp_path / "subset.sqlite", collection_id=collection_id
    )
    assert result["item_count"] == 1
    with sqlite3.connect(result["path"]) as connection:
        assert validate_database(connection)["valid"] is True
        assert (
            connection.execute("SELECT item_id FROM dataset_items").fetchone()[0]
            == "one"
        )
        assert connection.execute("SELECT payload FROM assets").fetchone()[0] == b"1"


def test_subset_rejects_populated_unknown_or_bound_archive_tables(tmp_path: Path):
    source = tmp_path / "source.sqlite"
    collection_id = _source(source)
    with sqlite3.connect(source) as connection:
        connection.execute("CREATE TABLE unknown_extension(value TEXT)")
        connection.execute("INSERT INTO unknown_extension VALUES ('opaque')")
        connection.commit()
    try:
        exporter.export_collection_subset(
            source, tmp_path / "subset.sqlite", collection_id=collection_id
        )
    except exporter.RegistryCollectionExportError as exc:
        assert "unknown populated" in str(exc)
    else:
        raise AssertionError("expected safe rejection")
