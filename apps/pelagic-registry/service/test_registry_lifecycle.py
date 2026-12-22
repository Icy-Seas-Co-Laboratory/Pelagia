from __future__ import annotations

import importlib.util
import hashlib
import sqlite3
from pathlib import Path

import pytest

from oracle_data_contracts.datasets import (
    initialize_database,
    read_dataset_info,
    validate_database,
)
from oracle_data_contracts.datasets.repository import SQLiteDatasetRepository


MODULE_PATH = Path(__file__).with_name("registry_lifecycle.py")
SPEC = importlib.util.spec_from_file_location("registry_lifecycle", MODULE_PATH)
assert SPEC and SPEC.loader
lifecycle = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(lifecycle)


def _database(
    path: Path, *, frozen: bool = False, ready: bool = False
) -> dict[str, str]:
    with sqlite3.connect(path) as connection:
        info = initialize_database(
            connection, "classification", name="Lifecycle sample"
        )
        if ready:
            repository = SQLiteDatasetRepository(connection)
            asset = repository.add_asset(
                b"\x01", encoding="raw", shape=[1, 1], dtype="uint8"
            )
            item = repository.add_item(source_key="one", image_shape=[1, 1])
            label = repository.add_classification_label(0, "copepod")
            repository.add_classification_item(
                item_id=item, image_asset_id=asset.asset_id, label_id=label
            )
        if frozen:
            connection.execute("UPDATE dataset SET lifecycle='frozen'")
        connection.commit()
    return info


def test_fork_makes_new_working_revision_without_changing_frozen_source(tmp_path: Path):
    source = tmp_path / "release.sqlite"
    source_info = _database(source, frozen=True)
    with sqlite3.connect(source) as connection:
        original_fingerprint = lifecycle.dataset_fingerprint(connection)

    fork = lifecycle.fork_working_copy(
        source,
        tmp_path / "fork.sqlite",
        actor="curator",
        reason="Correct labels",
        expected_fingerprint=original_fingerprint,
    )

    assert fork["lifecycle"] == "working"
    assert fork["parent_revision_id"] == source_info["revision_id"]
    assert fork["reason"] == "Correct labels"
    with sqlite3.connect(source) as connection:
        assert read_dataset_info(connection)["lifecycle"] == "frozen"
        assert lifecycle.dataset_fingerprint(connection) == original_fingerprint
    with sqlite3.connect(fork["path"]) as connection:
        assert validate_database(connection)["valid"] is True


def test_release_is_frozen_and_does_not_change_working_source(tmp_path: Path):
    source = tmp_path / "working.sqlite"
    source_info = _database(source, ready=True)
    with sqlite3.connect(source) as connection:
        original_fingerprint = lifecycle.dataset_fingerprint(connection)

    released = lifecycle.create_training_release(
        source,
        tmp_path / "release.sqlite",
        actor="curator",
        reason="v1",
        expected_fingerprint=original_fingerprint,
        name="Release v1",
    )

    assert released["lifecycle"] == "frozen"
    assert released["dataset_id"] == source_info["dataset_id"]
    assert released["source_fingerprint"] == original_fingerprint
    with sqlite3.connect(source) as connection:
        assert read_dataset_info(connection)["lifecycle"] == "working"
        assert lifecycle.dataset_fingerprint(connection) == original_fingerprint
    with sqlite3.connect(released["path"]) as connection:
        assert validate_database(connection)["valid"] is True
        assert read_dataset_info(connection)["name"] == "Lifecycle sample"
        event = connection.execute(
            "SELECT details_json FROM dataset_events "
            "WHERE event_type='lifecycle.frozen' ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
        assert '"registry_release_reason": "v1"' in event[0]


def test_preflight_rejects_stale_fingerprint_and_wrong_lifecycle(tmp_path: Path):
    source = tmp_path / "working.sqlite"
    _database(source)
    with pytest.raises(lifecycle.RegistryLifecycleError, match="changed"):
        lifecycle.create_training_release(
            source, tmp_path / "release.sqlite", expected_fingerprint="stale"
        )
    with pytest.raises(lifecycle.RegistryLifecycleError, match="requires a 'frozen'"):
        lifecycle.fork_working_copy(source, tmp_path / "fork.sqlite")
    assert not (tmp_path / "release.sqlite").exists()
    assert not (tmp_path / "fork.sqlite").exists()


def test_fork_retains_pelagia_extension_as_opaque_provenance(tmp_path: Path):
    source = tmp_path / "archive.sqlite"
    _database(source, frozen=True)
    with sqlite3.connect(source) as connection:
        connection.execute(
            "CREATE TABLE pelagia_extension_manifest(singleton INTEGER PRIMARY KEY, note TEXT)"
        )
        connection.execute(
            "INSERT INTO pelagia_extension_manifest VALUES (1, 'preserve me')"
        )
        connection.commit()

    fork = lifecycle.fork_working_copy(source, tmp_path / "fork.sqlite")

    assert fork["pelagia_extension_preserved"] is True
    with sqlite3.connect(fork["path"]) as connection:
        assert (
            connection.execute(
                "SELECT note FROM pelagia_extension_manifest"
            ).fetchone()[0]
            == "preserve me"
        )


def test_checkpoint_release_preserves_descriptor_and_raw_evidence(tmp_path: Path):
    source = tmp_path / "working.sqlite"
    info = _database(source, ready=True)
    with sqlite3.connect(source) as connection:
        connection.execute(
            """INSERT INTO descriptor_definitions
            (descriptor_id,dataset_id,scope,name,selectable,exclusive_within_parent,preferred,metadata_json,created_at)
            VALUES ('descriptor-1',?,'target','adult',1,0,0,'{}','now')""",
            (info["dataset_id"],),
        )
        connection.execute(
            """INSERT INTO evidence_arrays
            (array_id,content_sha256,payload,encoding,media_type,shape_json,dtype,created_at,metadata_json)
            VALUES ('array-1',?,x'0102','raw','application/octet-stream','[2]','uint8','now','{}')""",
            (hashlib.sha256(b"\x01\x02").hexdigest(),),
        )
        connection.commit()

    released = lifecycle.create_training_release(source, tmp_path / "release.sqlite")

    with sqlite3.connect(released["path"]) as connection:
        assert (
            connection.execute(
                "SELECT count(*) FROM descriptor_definitions"
            ).fetchone()[0]
            == 1
        )
        assert (
            connection.execute(
                "SELECT payload FROM evidence_arrays WHERE array_id='array-1'"
            ).fetchone()[0]
            == b"\x01\x02"
        )


def test_release_requires_current_accepted_classification_label(tmp_path: Path):
    source = tmp_path / "working.sqlite"
    info = _database(source)
    with sqlite3.connect(source) as connection:
        connection.execute(
            "INSERT INTO assets(asset_id,dataset_id,content_sha256,payload,encoding,media_type,shape_json,dtype,metadata_json,created_at) VALUES ('asset',?,? ,x'01','raw','application/octet-stream','[1]','uint8','{}','now')",
            (info["dataset_id"], hashlib.sha256(b"\x01").hexdigest()),
        )
        connection.execute(
            "INSERT INTO dataset_items(item_id,dataset_id,metadata_json,created_at,updated_at) VALUES ('item',?,'{}','now','now')",
            (info["dataset_id"],),
        )
        connection.execute(
            "INSERT INTO classification_items(item_id,image_asset_id) VALUES ('item','asset')"
        )
        connection.execute(
            "INSERT INTO item_geometry(item_id,coordinate_space,bbox_x,bbox_y,bbox_w,bbox_h,crop_bbox_x,crop_bbox_y,crop_bbox_w,crop_bbox_h,metadata_json) VALUES ('item','image_pixels',0,0,1,1,0,0,1,1,'{}')"
        )
        connection.commit()
    with pytest.raises(lifecycle.RegistryLifecycleError, match="not ready"):
        lifecycle.create_training_release(source, tmp_path / "release.sqlite")
    assert not (tmp_path / "release.sqlite").exists()
