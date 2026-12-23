from __future__ import annotations

import base64
import io
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from oracle_data_contracts.datasets.repository import SQLiteDatasetRepository
from oracle_data_contracts.datasets.schema import initialize_database, validate_database
from PIL import Image

from pelagic_registry_service import dispatch
from registry_mask_edit import MaskEditError, mask_state, write_accepted_truth_mask

IMAGE = bytes([37, 40, 52, 50, 65, 90])
CANDIDATE = bytes([0, 1, 0, 0, 1, 0])
FIRST = [0, 255, 0, 255, 0, 255]
SECOND = [255, 255, 0, 0, 0, 0]


def png(values: list[int], size=(3, 2)) -> str:
    image = Image.new("L", size)
    image.putdata(values)
    data = io.BytesIO()
    image.save(data, format="PNG")
    return base64.b64encode(data.getvalue()).decode()


def database(path: Path) -> tuple[sqlite3.Connection, str]:
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    initialize_database(connection, "mask_refinement", name="mask")
    repo = SQLiteDatasetRepository(connection)
    image = repo.add_asset(IMAGE, encoding="raw", shape=[2, 3], dtype="uint8")
    candidate = repo.add_asset(CANDIDATE, encoding="raw", shape=[2, 3], dtype="uint8")
    item = repo.add_item(
        source_key="roi",
        image_shape=[2, 3],
        bbox=(11, 8, 3, 2),
        crop_bbox=(11, 8, 3, 2),
        coordinate_space="source_pixels",
        metadata={"calibration": {"um_per_px": 1.6}},
    )
    repo.add_mask_item(
        item_id=item,
        image_asset_id=image.asset_id,
        candidate_mask_asset_id=candidate.asset_id,
    )
    connection.execute(
        """UPDATE item_geometry SET coordinate_space='source_pixels',bbox_x=11,bbox_y=8,
        crop_bbox_x=11,crop_bbox_y=8 WHERE item_id=?""",
        (item,),
    )
    connection.commit()
    return connection, item


def test_truth_mask_is_immutable_revision_and_preserves_candidate(tmp_path: Path):
    path = tmp_path / "mask.sqlite"
    connection, item = database(path)
    with closing(connection):
        before = mask_state(connection, item)

        def save(values):
            return write_accepted_truth_mask(
                connection,
                item,
                png(values),
                coordinate_grid="image_pixels",
                actor="curator",
            )

        first, second, repeat = save(FIRST), save(SECOND), save(SECOND)
        connection.commit()
        assert first["asset_id"] != second["asset_id"]
        assert second["parent_annotation_id"] == first["annotation_id"]
        assert repeat["asset_id"] == second["asset_id"]
        assert repeat["parent_annotation_id"] == second["annotation_id"]
        assert mask_state(connection, item)["candidate"] == before["candidate"]
        assert (
            connection.execute("SELECT count(*) FROM mask_annotations").fetchone()[0]
            == 3
        )


def test_mask_rejects_nonbinary_and_wrong_dimensions(tmp_path: Path):
    connection, item = database(tmp_path / "mask.sqlite")
    with closing(connection):
        with pytest.raises(MaskEditError, match="binary"):
            write_accepted_truth_mask(
                connection,
                item,
                png([0, 2, 0, 255, 0, 0]),
                coordinate_grid="image_pixels",
                actor="curator",
            )
        with pytest.raises(MaskEditError, match="dimensions"):
            write_accepted_truth_mask(
                connection,
                item,
                png([0, 0, 0, 0], (2, 2)),
                coordinate_grid="image_pixels",
                actor="curator",
            )
        assert (
            connection.execute("SELECT count(*) FROM mask_annotations").fetchone()[0]
            == 0
        )


def test_native_editor_release_and_geometry_dispatch(tmp_path: Path):
    path = tmp_path / "working.sqlite"
    connection, item = database(path)
    connection.close()

    def call(method, **params):
        return dispatch({"method": method, "params": {"path": str(path), **params}})

    work = call("mask_workspace", item_id=item)
    assert (work["width"], work["height"]) == (3, 2)
    assert work["editable"]

    def decode(name):
        data = base64.b64decode(work[name].split(",")[1])
        with Image.open(io.BytesIO(data)) as image:
            return image.convert("L").tobytes()

    assert decode("image_data_url") == IMAGE
    assert decode("candidate_data_url") == bytes(value * 255 for value in CANDIDATE)
    edit = {
        "item_id": item,
        "truth_png_base64": png(FIRST),
        "coordinate_grid": "image_pixels",
        "actor": "microscopist",
        "expected_fingerprint": work["edit_fingerprint"],
    }
    assert call("save_truth_mask", **edit)["shape"] == [2, 3]
    with pytest.raises(ValueError, match="changed"):
        call("save_truth_mask", **edit)

    release = tmp_path / "released.sqlite"
    info = call("inspect_dataset")
    result = call(
        "create_training_release",
        destination=str(release),
        expected_fingerprint=info["edit_fingerprint"],
    )
    assert result["lifecycle"] == "frozen"
    released = dispatch(
        {"method": "mask_workspace", "params": {"path": str(release), "item_id": item}}
    )
    assert released["truth_data_url"] and not released["editable"]

    original = call("item_detail", item_id=item)
    assert original["candidate_mask_available"] and original["accepted_mask_available"]
    with closing(sqlite3.connect(path)) as edited:
        assert validate_database(edited)["valid"]
        assert (
            edited.execute(
                "SELECT payload FROM assets WHERE asset_id=?", (original["asset_id"],)
            ).fetchone()[0]
            == IMAGE
        )


def test_existing_geometry_history_remains_readable(tmp_path: Path):
    path = tmp_path / "legacy-geometry.sqlite"
    connection, item = database(path)
    with closing(connection), connection:
        connection.execute("""CREATE TABLE registry_geometry_revisions (
            revision_id TEXT PRIMARY KEY,source_item_id TEXT NOT NULL,derived_item_id TEXT NOT NULL,
            actor TEXT NOT NULL,reason TEXT NOT NULL,created_at TEXT NOT NULL,geometry_json TEXT NOT NULL)""")
        connection.execute(
            """INSERT INTO registry_geometry_revisions VALUES
            ('revision',?,'legacy-derived','microscopist','Original correction','2026-01-01','{}')""",
            (item,),
        )
    result = dispatch(
        {"method": "item_detail", "params": {"path": str(path), "item_id": item}}
    )
    assert result["geometry"]["coordinate_space"] == "source_pixels"
    assert result["geometry_history"][0]["reason"] == "Original correction"
    with pytest.raises(ValueError, match="Unknown method"):
        dispatch(
            {
                "method": "revise_geometry",
                "params": {"path": str(path), "item_id": item},
            }
        )


def test_delete_mask_roi_removes_image_candidate_and_truth(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PELAGIC_REGISTRY_HISTORY_DIR", str(tmp_path / "history"))
    path = tmp_path / "mask-delete.sqlite"
    connection, item = database(path)
    with closing(connection), connection:
        write_accepted_truth_mask(connection, item, png(FIRST), coordinate_grid="image_pixels", actor="curator")
    params = {"path": str(path)}
    info = dispatch({"method": "inspect_dataset", "params": params})
    assert info["can_delete_rois"] is True
    result = dispatch({"method": "delete_rois", "params": {
        **params, "item_ids": [item], "expected_count": 1, "expected_fingerprint": info["edit_fingerprint"],
    }})
    assert result["remaining_count"] == 0
    with closing(sqlite3.connect(path)) as connection:
        assert validate_database(connection)["valid"]
        assert connection.execute("SELECT count(*) FROM assets").fetchone()[0] == 0


def test_training_release_rejects_nonbinary_candidate(tmp_path: Path):
    path = tmp_path / "invalid-candidate.sqlite"
    output = tmp_path / "release.sqlite"
    connection, item = database(path)
    with closing(connection), connection:
        write_accepted_truth_mask(
            connection,
            item,
            png(FIRST),
            coordinate_grid="image_pixels",
            actor="curator",
        )
        repo = SQLiteDatasetRepository(connection)
        invalid = repo.add_asset(
            bytes([0, 27, 0, 0, 1, 0]), encoding="raw", shape=[2, 3], dtype="uint8"
        )
        connection.execute(
            "UPDATE mask_refinement_items SET candidate_mask_asset_id=? WHERE item_id=?",
            (invalid.asset_id, item),
        )
    with pytest.raises(ValueError, match="invalid_or_misaligned_rasters"):
        dispatch(
            {
                "method": "create_training_release",
                "params": {
                    "path": str(path),
                    "destination": str(output),
                },
            }
        )
    assert not output.exists()
