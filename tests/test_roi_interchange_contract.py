from __future__ import annotations

import hashlib
import sqlite3
import zipfile
from pathlib import Path

import cv2
import numpy as np
import pytest
from oracle_data_contracts.datasets import initialize_database
from oracle_data_contracts.datasets.repository import SQLiteDatasetRepository
from oracle_data_contracts.datasets.transfer import export_dataset

from Pelagia.services.roi_interchange import (
    RoiInterchangeError,
    _descriptor,
    _validated_copy,
    preview_roi_source,
)


def _classification(path: Path, *, external: bool = False) -> None:
    image = np.arange(30, dtype=np.uint8).reshape(5, 6)
    ok, encoded = cv2.imencode(".png", image)
    assert ok
    with sqlite3.connect(path) as connection:
        initialize_database(connection, "classification", name="fixture")
        repository = SQLiteDatasetRepository(connection)
        asset = repository.add_asset(
            None if external else encoded.tobytes(),
            external_uri="https://invalid.example/roi.png" if external else None,
            content_sha256=hashlib.sha256(encoded.tobytes()).hexdigest(),
            encoding="png", media_type="image/png", shape=image.shape,
            dtype=image.dtype.str, original_filename="roi.png",
        )
        item_id = repository.add_item(source_key="source-1", image_shape=image.shape)
        label_id = repository.add_classification_label(class_index=0, name="copepod")
        repository.add_classification_item(item_id=item_id, image_asset_id=asset.asset_id, label_id=label_id)
        connection.commit()


def test_preview_is_read_only_and_reports_unknown_extensions(tmp_path: Path) -> None:
    source = tmp_path / "training.sqlite"
    _classification(source)
    with sqlite3.connect(source) as connection:
        connection.execute("CREATE TABLE future_oracle_extension(id TEXT, payload BLOB)")
        connection.execute("INSERT INTO future_oracle_extension VALUES ('x', x'0102')")
        connection.commit()
    before = source.read_bytes()

    preview = preview_roi_source(source)

    assert source.read_bytes() == before
    assert preview["item_count"] == 1
    assert preview["source_kind"] == "oracle_sqlite"
    assert preview["missing_mask_count"] == 1
    assert preview["unknown_tables"] == ["future_oracle_extension"]


def test_preview_marks_external_only_assets(tmp_path: Path) -> None:
    source = tmp_path / "external.sqlite"
    _classification(source, external=True)
    preview = preview_roi_source(source)
    assert preview["inline_asset_count"] == 0
    assert preview["external_asset_count"] == 1


def test_active_wal_is_rejected_without_touching_source(tmp_path: Path) -> None:
    source = tmp_path / "active.sqlite"
    _classification(source)
    wal = source.with_name(source.name + "-wal")
    wal.write_bytes(b"not checkpointed")
    before = source.read_bytes()
    with pytest.raises(RoiInterchangeError, match="uncheckpointed"):
        _validated_copy(source)
    assert source.read_bytes() == before


def test_portable_archive_rejects_path_traversal(tmp_path: Path) -> None:
    archive = tmp_path / "unsafe.zip"
    with zipfile.ZipFile(archive, "w") as output:
        output.writestr("../dataset.sqlite", b"not sqlite")
    with pytest.raises(RoiInterchangeError, match="unsafe member path"):
        _validated_copy(archive)


def test_portable_archive_is_validated_without_extracting_paths(tmp_path: Path) -> None:
    source = tmp_path / "training.sqlite"
    _classification(source)
    archive = tmp_path / "portable.zip"
    with zipfile.ZipFile(archive, "w") as output:
        output.write(source, "dataset/dataset.sqlite")
    preview = preview_roi_source(archive)
    assert preview["source_kind"] == "pelagia_archive"
    assert preview["archive_member"] == "dataset/dataset.sqlite"
    assert preview["item_count"] == 1


def test_official_oracle_portable_folder_materializes_checked_payloads(tmp_path: Path) -> None:
    source = tmp_path / "training.sqlite"
    _classification(source)
    portable = tmp_path / "portable-folder"
    export_dataset(source, portable)

    preview = preview_roi_source(portable)

    assert preview["source_kind"] == "oracle_portable"
    assert preview["portable_ready"] is True
    assert preview["item_count"] == 1


def test_scientific_descriptor_hashes_original_payload_bytes() -> None:
    payload = b"encoded bytes"
    descriptor = _descriptor(
        payload_ref="store/ref", payload=payload, encoding="raw",
        dtype="<u2", shape=[3, 4],
    )
    assert descriptor == {
        "payload_ref": "store/ref", "encoding": "raw",
        "format": "raw_ndarray_c_order", "dtype": "<u2", "shape": [3, 4],
        "byte_count": 24, "sha256": hashlib.sha256(payload).hexdigest(),
        "quality": None, "payload_byte_count": len(payload),
    }
