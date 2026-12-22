from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

from oracle_data_contracts.datasets.schema import initialize_database

from registry_comparison import compare, comparison_detail


def make_dataset(path: Path, *, source_key: str, digest: str, label: str) -> None:
    with sqlite3.connect(path) as connection:
        initialize_database(connection, "classification", name=path.stem)
        dataset_id = connection.execute("SELECT dataset_id FROM dataset").fetchone()[0]
        connection.execute(
            "INSERT INTO classification_labels(label_id,dataset_id,class_index,name,metadata_json) VALUES ('label',?,?,?,'{}')",
            (dataset_id, 0, label),
        )
        payload = digest.encode()
        asset_id = "asset"
        connection.execute(
            "INSERT INTO assets(asset_id,dataset_id,content_sha256,payload,encoding,media_type,shape_json,dtype,metadata_json,created_at) VALUES(?,?,?,?, 'png','image/png','[1,1]','uint8','{}','now')",
            (asset_id, dataset_id, hashlib.sha256(payload).hexdigest(), payload),
        )
        connection.execute(
            "INSERT INTO dataset_items(item_id,dataset_id,source_key,metadata_json,created_at,updated_at) VALUES ('item',?,?, '{}','now','now')",
            (dataset_id, source_key),
        )
        connection.execute(
            "INSERT INTO classification_items(item_id,image_asset_id) VALUES ('item',?)",
            (asset_id,),
        )
        connection.execute(
            "INSERT INTO classification_annotations(annotation_id,item_id,label_id,created_at,status,is_current,metadata_json) VALUES ('annotation','item','label','now','accepted',1,'{}')"
        )


def test_source_key_is_not_cross_dataset_identity(tmp_path: Path):
    project = tmp_path / "project"
    project.mkdir()
    a, b = tmp_path / "a.sqlite", tmp_path / "b.sqlite"
    make_dataset(a, source_key="shared-source", digest="pixels-a", label="copepod")
    make_dataset(b, source_key="shared-source", digest="pixels-b", label="detritus")
    result = compare(
        {"project_path": str(project), "path": str(a), "source_path": str(b)}
    )
    assert {row["status"] for row in result["items"]} == {"a_only", "b_only"}


def test_compare_uses_digest_when_source_identity_differs(tmp_path: Path):
    project = tmp_path / "project"
    project.mkdir()
    a, b = tmp_path / "a.sqlite", tmp_path / "b.sqlite"
    make_dataset(a, source_key="a", digest="same-pixels", label="copepod")
    make_dataset(b, source_key="b", digest="same-pixels", label="copepod")
    result = compare(
        {"project_path": str(project), "path": str(a), "source_path": str(b)}
    )
    assert result["items"][0]["status"] == "shared"
    assert result["items"][0]["match_reason"] == "content_sha256"


def test_preserved_identity_with_different_bytes_is_a_conflict(tmp_path: Path):
    project = tmp_path / "project"
    project.mkdir()
    a, b = tmp_path / "a.sqlite", tmp_path / "b.sqlite"
    make_dataset(a, source_key="a", digest="pixels-a", label="copepod")
    make_dataset(b, source_key="b", digest="pixels-b", label="copepod")
    for path in (a, b):
        with sqlite3.connect(path) as connection:
            connection.execute(
                "CREATE TABLE pelagia_extension_records(position INTEGER PRIMARY KEY,record_type TEXT,source_id TEXT,record_json TEXT)"
            )
            connection.execute(
                "INSERT INTO pelagia_extension_records VALUES(0,'observation','source',?)",
                ('{"oracle_item_id":"item","source_observation_id":"preserved"}',),
            )
    result = compare(
        {
            "project_path": str(project),
            "path": str(a),
            "source_path": str(b),
            "filter": "conflicts",
        }
    )
    [row] = result["items"]
    assert row["match_reason"] == "preserved_observation_id"
    assert "content_sha256" in row["differences"]
