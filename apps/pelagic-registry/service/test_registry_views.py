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
