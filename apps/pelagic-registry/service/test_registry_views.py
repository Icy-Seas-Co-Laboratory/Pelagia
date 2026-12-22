from __future__ import annotations

import importlib.util
import sqlite3
from pathlib import Path

from oracle_data_contracts.datasets import initialize_database


MODULE_PATH = Path(__file__).with_name("registry_views.py")
SPEC = importlib.util.spec_from_file_location("registry_views", MODULE_PATH)
assert SPEC and SPEC.loader
views = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(views)


def _connection(path: Path):
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    info = initialize_database(connection, "classification", name="Views")
    for item_id, width in (("one", 2), ("two", 8)):
        connection.execute(
            "INSERT INTO dataset_items(item_id,dataset_id,source_key,metadata_json,created_at,updated_at) VALUES (?,?,?,'{}','now','now')",
            (item_id, info["dataset_id"], f"source-{item_id}"),
        )
        connection.execute(
            "INSERT INTO item_geometry VALUES (?,'image_pixels',0,0,?,1,0,0,?,1,'{}')",
            (item_id, width, width),
        )
    connection.commit()
    return connection, info


def test_saved_views_are_project_local_and_named(tmp_path: Path):
    project = tmp_path / "project"
    project.mkdir()
    _, info = _connection(tmp_path / "data.sqlite")
    saved = views.save_view(
        project,
        info["dataset_id"],
        name="Wide",
        query={"min_width": 5},
        sort="area_desc",
        columns=["source_key"],
    )
    assert (
        views.list_saved_views(project, info["dataset_id"])[0]["view_id"]
        == saved["view_id"]
    )


def test_query_and_snapshot_freeze_exact_ids_and_detect_edits(tmp_path: Path):
    connection, _ = _connection(tmp_path / "data.sqlite")
    query = views.query_items(connection, filters={"min_width": 5}, sort="area_desc")
    assert [row["item_id"] for row in query["items"]] == ["two"]
    snapshot = views.create_selection_snapshot(connection, filters={"min_width": 0})
    assert snapshot["item_ids"] == ["one", "two"]
    assert views.resolve_selection_snapshot(connection, snapshot["selection_token"])[
        "current"
    ]
    connection.execute(
        "UPDATE dataset_items SET updated_at='zz-later' WHERE item_id='one'"
    )
    connection.commit()
    assert not views.resolve_selection_snapshot(
        connection, snapshot["selection_token"]
    )["current"]


def test_dataset_wide_orders_before_pagination_and_freeze(tmp_path: Path):
    from oracle_data_contracts.datasets.repository import SQLiteDatasetRepository

    connection = sqlite3.connect(tmp_path / "display-order.sqlite")
    connection.row_factory = sqlite3.Row
    initialize_database(connection, "classification", name="Display order")
    repo = SQLiteDatasetRepository(connection)
    label_id = repo.add_classification_label(0, "example")
    samples = [
        ("z-inserted-first", 1, 10),
        ("m-brightest", 2, 240),
        ("a-largest", 9, 55),
        ("p-darkest", 3, 0),
    ]
    for item_id, width, level in samples:
        asset = repo.add_asset(
            bytes([level]) * width, encoding="raw", shape=[1, width], dtype="uint8"
        )
        roi = repo.add_item(item_id=item_id, source_key=item_id, image_shape=[1, width])
        repo.add_classification_item(
            item_id=roi, image_asset_id=asset.asset_id, label_id=label_id
        )
    connection.commit()

    def sorted_ids(sort, *, filters=None, limit=4, offset=0):
        page = views.query_items(
            connection, filters=filters, sort=sort, limit=limit, offset=offset
        )
        assert page["total"] == len(samples)
        return [item["item_id"] for item in page["items"]]

    assert sorted_ids("dataset_order") == [row[0] for row in samples]
    assert sorted_ids("area_desc", limit=1) == ["a-largest"]
    assert sorted_ids("bytes_desc", limit=1) == ["a-largest"]
    assert sorted_ids("bytes_asc", limit=1) == ["z-inserted-first"]
    assert sorted_ids("mean_gray_desc", limit=2) == ["m-brightest", "a-largest"]
    assert sorted_ids("mean_gray_asc", limit=1) == ["p-darkest"]

    shuffled = {"random_seed": "repeatable order"}
    full = sorted_ids("random", filters=shuffled)
    assert (
        sorted_ids("random", filters=shuffled, limit=1)
        + sorted_ids("random", filters=shuffled, limit=3, offset=1)
        == full
    )
    assert (
        views.create_selection_snapshot(connection, filters=shuffled, sort="random")[
            "item_ids"
        ]
        == full
    )
