from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import sqlite3
import tomllib
from pathlib import Path

import pytest

Image = pytest.importorskip(
    "PIL.Image", reason="Pelagic Registry import and preview dependency"
)


SERVICE_PATH = Path(__file__).with_name("pelagic_registry_service.py")
SPEC = importlib.util.spec_from_file_location("pelagic_registry_service", SERVICE_PATH)
assert SPEC and SPEC.loader
service = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(service)


def call(method: str, **params):
    return service.dispatch({"method": method, "params": params})


def make_dataset(path: Path) -> str:
    info = call("create_dataset", path=str(path), name="sample")
    with sqlite3.connect(path) as connection:
        dataset_id = info["dataset_id"]
        connection.execute(
            "INSERT INTO classification_labels(label_id,dataset_id,class_index,name,metadata_json) VALUES ('label-a',?,?,?,'{}')",
            (dataset_id, 0, "copepod"),
        )
        payload = b"\x89PNG"
        connection.execute(
            "INSERT INTO assets(asset_id,dataset_id,content_sha256,payload,encoding,media_type,shape_json,dtype,metadata_json,created_at) VALUES ('asset-a',?,?,?,'png','image/png','[1,1]','uint8','{}','now')",
            (dataset_id, hashlib.sha256(payload).hexdigest(), payload),
        )
        connection.execute(
            "INSERT INTO dataset_items(item_id,dataset_id,source_key,metadata_json,created_at,updated_at) VALUES ('item-a',?,'source-a','{}','now','now')",
            (dataset_id,),
        )
        connection.execute(
            "INSERT INTO classification_items(item_id,image_asset_id) VALUES ('item-a','asset-a')"
        )
        connection.execute(
            "INSERT INTO item_geometry(item_id,coordinate_space,bbox_x,bbox_y,bbox_w,bbox_h,crop_bbox_x,crop_bbox_y,crop_bbox_w,crop_bbox_h,metadata_json) VALUES ('item-a','image_pixels',0,0,1,1,0,0,1,1,'{}')"
        )
    return str(path)


def test_classification_curation_history_and_export(tmp_path: Path):
    path = make_dataset(tmp_path / "source.sqlite")
    assert call("browse_items", path=path)["total"] == 1
    assigned = call(
        "assign_classification",
        path=path,
        item_ids=["item-a"],
        label_id="label-a",
        actor="curator",
    )
    reviewed = call(
        "review_classification",
        path=path,
        annotation_ids=assigned["annotation_ids"],
        reviewer="reviewer",
        decision="verified",
    )
    detail = call("item_detail", path=path, item_id="item-a")
    assert detail["label_name"] == "copepod"
    assert detail["history"][0]["review_decision"] == "verified"
    assert reviewed["review_ids"]
    descriptor = call(
        "assign_descriptor",
        path=path,
        item_ids=["item-a"],
        scope="target",
        name="adult",
        actor="curator",
    )
    assert descriptor["annotation_ids"]
    assert call("item_detail", path=path, item_id="item-a")["target_descriptors"] == [
        "adult"
    ]
    updated = call(
        "update_metadata",
        path=path,
        dataset={"title": "Reviewed sample"},
        actor="curator",
    )
    assert updated["dataset"]["title"] == "Reviewed sample"
    exported = call(
        "export_preservation", path=path, destination=str(tmp_path / "export.sqlite")
    )
    assert exported["fingerprint"] == call("inspect_dataset", path=path)["fingerprint"]


def test_restore_first_classification_and_reject_stale_history(tmp_path: Path):
    path = make_dataset(tmp_path / "source.sqlite")
    prepared = call("prepare_dataset", path=path)
    collections = call("list_collections", path=path)["collections"]
    assert [(row["name"], row["member_count"]) for row in collections] == [("sample", 1)]
    call("prepare_dataset", path=path)
    assert call("list_collections", path=path)["collections"] == collections
    assert call("select_matching_items", path=path, filters={})["item_ids"] == ["item-a"]
    assigned = call(
        "assign_classification", path=path, item_ids=["item-a"], label_id="label-a",
        expected_fingerprint=prepared["edit_fingerprint"],
    )
    change = assigned["changes"][0]
    assert change["before"] is None
    undone = call(
        "restore_classifications", path=path, direction="undo",
        targets=[{"item_id": "item-a", "annotation_id": change["before"]}],
        expected_fingerprint=assigned["edit_fingerprint"],
    )
    assert call("item_detail", path=path, item_id="item-a")["label_name"] is None
    redo = [{"item_id": "item-a", "annotation_id": change["after"]}]
    with pytest.raises(service.ServiceError, match="changed since"):
        call("restore_classifications", path=path, direction="redo", targets=redo,
             expected_fingerprint=assigned["edit_fingerprint"])
    call("restore_classifications", path=path, direction="redo", targets=redo,
         expected_fingerprint=undone["edit_fingerprint"])
    assert call("item_detail", path=path, item_id="item-a")["label_name"] == "copepod"


def test_collection_file_uses_the_selected_location_and_never_overwrites(tmp_path: Path):
    workspace = tmp_path / "workspace"
    call("create_project", path=str(workspace), name="Project", shortname="p")
    destination = tmp_path / "chosen.sqlite"
    params = {
        "destination": str(destination),
        "project_path": str(workspace),
        "name": "New collection",
        "metadata": {"station": 3},
    }
    created = call("create_collection_file", **params)
    assert created["dataset"]["path"] == str(destination.resolve())
    assert created["project"]["datasets"][0]["path"] == str(destination.resolve())
    assert call("list_collections", path=str(destination))["collections"][0]["metadata"] == {"station": 3}
    original = destination.read_bytes()
    with pytest.raises(service.ServiceError, match="already exists"):
        call("create_collection_file", **params)
    assert destination.read_bytes() == original


def test_restore_session_and_named_checkpoint_as_independent_copies(tmp_path: Path, monkeypatch):
    import uuid

    monkeypatch.setenv("PELAGIC_REGISTRY_HISTORY_DIR", str(tmp_path / "history"))
    path = make_dataset(tmp_path / "source.sqlite")
    session = str(uuid.uuid4())
    assigned = call("assign_classification", path=path, item_ids=["item-a"],
                    label_id="label-a", actor="curator", history_session=session)
    named = call("create_dataset_checkpoint", path=path, name="After labeling", actor="curator")
    call("set_roi_flag", path=path, item_ids=["item-a"], flagged=True, history_session=session)
    history = call("dataset_history", path=path)
    assert {point["checkpoint_id"] for point in history["checkpoints"]} == {session, named["checkpoint_id"]}
    assert any(event["event_type"] == "pelagic_registry.classification_assigned" for event in history["events"])
    for checkpoint, expected_label in ((session, None), (named["checkpoint_id"], "copepod")):
        destination = str(tmp_path / f"{checkpoint}.sqlite")
        result = call("restore_dataset_checkpoint", path=path, destination=destination,
                      checkpoint_id=checkpoint, actor="curator")
        detail = call("item_detail", path=result["path"], item_id="item-a")
        assert detail["label_name"] == expected_label and detail["flagged"] is False
        assert call("dataset_history", path=destination)["events"][0]["event_type"] == "pelagic_registry.checkpoint_restored"
        with pytest.raises(service.ServiceError, match="already exists"):
            call("restore_dataset_checkpoint", path=path, destination=destination, checkpoint_id=checkpoint)
    original = call("item_detail", path=path, item_id="item-a")
    assert original["annotation_id"] == assigned["annotation_ids"][0] and original["flagged"] is True


def test_frozen_and_pelagia_bound_files_reject_writes(tmp_path: Path):
    path = make_dataset(tmp_path / "source.sqlite")
    with sqlite3.connect(path) as connection:
        connection.execute("UPDATE dataset SET lifecycle='frozen'")
    with pytest.raises(service.ServiceError, match="working copy"):
        call(
            "assign_classification", path=path, item_ids=["item-a"], label_id="label-a"
        )
    with sqlite3.connect(path) as connection:
        connection.execute("UPDATE dataset SET lifecycle='working'")
        connection.execute(
            "CREATE TABLE pelagia_extension_manifest(singleton INTEGER PRIMARY KEY)"
        )
    with pytest.raises(service.ServiceError, match="read-only"):
        call(
            "assign_classification", path=path, item_ids=["item-a"], label_id="label-a"
        )


def test_delete_rois_with_snapshot_membership_and_recovery(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PELAGIC_REGISTRY_HISTORY_DIR", str(tmp_path / "history"))
    path = make_dataset(tmp_path / "delete.sqlite")
    with sqlite3.connect(path) as connection:
        connection.execute("""INSERT INTO dataset_items(item_id,dataset_id,source_key,created_at,updated_at)
            SELECT 'item-b',dataset_id,'source-b',created_at,updated_at FROM dataset_items WHERE item_id='item-a'""")
        connection.execute("INSERT INTO classification_items VALUES ('item-b','asset-a')")
        connection.execute("""INSERT INTO item_geometry VALUES
            ('item-b','image_pixels',0,0,1,1,0,0,1,1,'{}')""")
    for name in ("Training", "Review"):
        collection = call("create_collection", path=path, name=name)["collection_id"]
        call("add_collection_members", path=path, collection_id=collection, item_ids=["item-a", "item-b"])
    assigned = call("assign_classification", path=path, label_id="label-a", item_ids=["item-a", "item-b"])
    call("set_roi_flag", path=path, flagged=True, item_ids=["item-a"])
    fingerprint = call("inspect_dataset", path=path)["edit_fingerprint"]
    selection = call("freeze_selection", path=path, filters={"text": "source-a"})["selection_token"]
    params = dict(path=path, expected_fingerprint=fingerprint, selection_token=selection, actor="curator")
    with pytest.raises(service.ServiceError, match="count changed"):
        call("delete_rois", **params, expected_count=2)
    with pytest.raises(service.ServiceError, match="changed since"):
        call("delete_rois", **{**params, "expected_fingerprint": "stale"}, expected_count=1)
    assert not call("dataset_history", path=path)["checkpoints"]

    with sqlite3.connect(path) as connection:
        connection.execute("UPDATE classification_annotations SET parent_annotation_id=? WHERE item_id='item-b'",
                           (assigned["annotation_ids"][0],))
    dependent = call("inspect_dataset", path=path)["edit_fingerprint"]
    with pytest.raises(service.ServiceError, match="surviving record depends"):
        call("delete_rois", path=path, item_ids=["item-a"], expected_count=1, expected_fingerprint=dependent)
    assert [entry["member_count"] for entry in call("list_collections", path=path)["collections"]] == [2, 2]
    assert call("item_detail", path=path, item_id="item-a")["flagged"] is True
    with sqlite3.connect(path) as connection:
        connection.execute("UPDATE classification_annotations SET parent_annotation_id=NULL WHERE item_id='item-b'")

    deleted = call("delete_rois", **params, expected_count=1)
    assert (deleted["count"], deleted["remaining_count"]) == (1, 1)
    assert [entry["member_count"] for entry in call("list_collections", path=path)["collections"]] == [1, 1]
    history = call("dataset_history", path=path)
    assert history["events"][0]["details_json"]["item_ids"] == ["item-a"]
    assert history["events"][0]["event_type"] == "pelagic_registry.rois_deleted"
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT asset_id FROM assets").fetchall() == [("asset-a",)]
        assert connection.execute("SELECT count(*) FROM registry_roi_flag_events").fetchone()[0] == 0
        assert connection.execute("SELECT count(*) FROM registry_selection_snapshots").fetchone()[0] == 0
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []

    destination = str(tmp_path / "recovered.sqlite")
    call("restore_dataset_checkpoint", path=path, destination=destination, checkpoint_id=deleted["checkpoint_id"])
    restored = call("item_detail", path=destination, item_id="item-a")
    assert restored["label_name"] == "copepod" and restored["flagged"] is True
    after = call("inspect_dataset", path=path)["edit_fingerprint"]
    call("delete_rois", path=path, item_ids=["item-b"], expected_count=1, expected_fingerprint=after)
    assert call("browse_items", path=path)["total"] == 0
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT count(*) FROM assets").fetchone()[0] == 0


def test_delete_rois_refuses_pelagia_archive(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PELAGIC_REGISTRY_HISTORY_DIR", str(tmp_path / "history"))
    path = make_dataset(tmp_path / "archive.sqlite")
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE pelagia_extension_manifest(singleton INTEGER PRIMARY KEY)")
    info = call("inspect_dataset", path=path)
    assert info["can_delete_rois"] is False
    with pytest.raises(service.ServiceError, match="native working dataset"):
        call("delete_rois", path=path, item_ids=["item-a"], expected_count=1,
             expected_fingerprint=info["edit_fingerprint"])
    assert call("browse_items", path=path)["total"] == 1


def test_folder_preview_and_managed_class_import(tmp_path: Path):
    project_directory = tmp_path / "project"
    project_directory.mkdir()
    project = call(
        "create_project", path=str(project_directory), name="Project", shortname="p"
    )
    assert project["datasets"] == []
    library = tmp_path / "library"
    (library / "copepod").mkdir(parents=True)
    (library / "detritus").mkdir()
    Image.new("L", (4, 3), 12).save(library / "copepod" / "one.png")
    Image.new("RGB", (2, 5), (1, 2, 3)).save(library / "detritus" / "two.jpg")
    (library / "metadata.toml").write_text(
        "[dataset]\ntitle = 'Folder data'\n", encoding="utf-8"
    )
    preview = call("preview_folder_import", source_path=str(library))
    assert preview["mode"] == "class_folders"
    assert preview["classes"] == ["copepod", "detritus"]
    imported = call(
        "import_folder",
        project_path=str(project_directory),
        source_path=str(library),
        preview_token=preview["preview_token"],
        name="folder-data",
    )
    path = imported["dataset"]["path"]
    assert call("browse_items", path=path)["total"] == 2
    assert [label["name"] for label in call("list_labels", path=path)["labels"]] == [
        "copepod",
        "detritus",
    ]
    assert imported["project"]["datasets"][0]["name"] == "folder-data"
    call("prepare_dataset", path=path, actor="curator")
    assert {
        row["name"]: row["member_count"] for row in call("list_collections", path=path)["collections"]
    } == {"folder-data": 2}


def test_folder_import_rejects_duplicate_content_by_default(tmp_path: Path):
    project_directory = tmp_path / "project"
    project_directory.mkdir()
    call("create_project", path=str(project_directory), name="Project", shortname="p")
    library = tmp_path / "library"
    library.mkdir()
    Image.new("L", (2, 2), 4).save(library / "one.png")
    (library / "two.png").write_bytes((library / "one.png").read_bytes())
    preview = call("preview_folder_import", source_path=str(library))
    with pytest.raises(service.ServiceError, match="duplicate"):
        call(
            "import_folder",
            project_path=str(project_directory),
            source_path=str(library),
            preview_token=preview["preview_token"],
        )


def test_selected_images_collection_move_undo_and_subset(tmp_path: Path):
    project = tmp_path / "project"
    call("create_project", path=str(project), name="Project", shortname="p")
    paths = [tmp_path / "one.png", tmp_path / "two.png"]
    for index, path in enumerate(paths):
        Image.new("L", (2, 3), 42 + index).save(path)
    source_paths = [str(path) for path in paths]
    preview = call("preview_images_import", source_paths=source_paths)
    imported = call(
        "import_images",
        project_path=str(project),
        source_paths=source_paths,
        name="Field ROIs",
        preview_token=preview["preview_token"],
    )
    dataset = imported["dataset"]
    path = dataset["path"]
    [source] = call("list_collections", path=path)["collections"]
    other = call(
        "create_collection", path=path, name="Reviewed", metadata={"station": "A"}
    )
    [first, second] = call(
        "browse_items", path=path, collection_id=source["collection_id"]
    )["items"]
    moved = call(
        "transfer_collection_members",
        path=path,
        source_collection_id=source["collection_id"],
        destination_collection_id=other["collection_id"],
        item_ids=[first["item_id"]],
        mode="move",
    )
    assert (
        call("browse_items", path=path, collection_id=other["collection_id"])["total"]
        == 1
    )
    exported = call(
        "export_preservation",
        path=path,
        destination=str(tmp_path / "subset.sqlite"),
        collection_id=other["collection_id"],
    )
    assert exported["parent_revision_id"] == dataset["revision_id"]
    assert call("browse_items", path=exported["path"])["total"] == 1
    call("undo_collection_operation", path=path, event_id=moved["event_id"])
    assert [
        item["item_id"]
        for item in call(
            "browse_items", path=path, collection_id=source["collection_id"]
        )["items"]
    ] == [first["item_id"], second["item_id"]]
    assert (
        call("browse_items", path=path, collection_id=other["collection_id"])["total"]
        == 0
    )


def test_source_document_revisions_and_nested_metadata_merge(tmp_path: Path):
    path = make_dataset(tmp_path / "metadata.sqlite")
    call(
        "update_metadata",
        path=path,
        details={"imaging": {"polarity": "dark_on_light", "unknown": "retained"}},
    )
    result = call(
        "update_metadata", path=path, details={"imaging": {"polarity": "light_on_dark"}}
    )
    assert result["dataset"]["metadata"]["imaging"] == {
        "polarity": "light_on_dark",
        "unknown": "retained",
    }
    sidecar = tmp_path / "provenance.toml"
    sidecar.write_text('site = "A"\n')
    call(
        "attach_metadata_document",
        path=path,
        document_path=str(sidecar),
        actor="curator",
    )
    sidecar.write_text('site = "B"\n')
    result = call(
        "attach_metadata_document",
        path=path,
        document_path=str(sidecar),
        actor="curator",
    )
    assert result["documents"][0]["parsed_json"] == {"site": "B"}
    newest, older = result["document_revisions"]
    assert newest["previous_revision_id"] == older["revision_id"]
    assert 'site = "A"' in older["snapshot_json"]["raw_text"]


def test_frozen_selection_applies_to_all_matches_and_rejects_later_state(tmp_path: Path):
    path = make_dataset(tmp_path / "views.sqlite")
    with sqlite3.connect(path) as connection:
        dataset_id = connection.execute("SELECT dataset_id FROM dataset").fetchone()[0]
        for index in range(3):
            item_id = f"item-{index}"
            connection.execute("INSERT INTO dataset_items(item_id,dataset_id,source_key,created_at,updated_at) VALUES (?,?,?,'now','now')", (item_id, dataset_id, f"source-{index}"))
            connection.execute("INSERT INTO classification_items(item_id,image_asset_id) VALUES (?,'asset-a')", (item_id,))
            connection.execute("""INSERT INTO item_geometry(item_id,coordinate_space,bbox_x,bbox_y,bbox_w,bbox_h,crop_bbox_x,crop_bbox_y,crop_bbox_w,crop_bbox_h)
                              VALUES (?,'image_pixels',0,0,1,1,0,0,1,1)""", (item_id,))
    query = {"text": "source-"}
    page = call("browse_items", path=path, filters=query, sort="source_key_asc", limit=1)
    assert page["total"] == 4 and len(page["items"]) == 1
    snapshot = call("freeze_selection", path=path, filters=query, sort="source_key_asc")
    assert snapshot["item_count"] == 4 and "item_ids" not in snapshot
    snapshot_with_items = call(
        "freeze_selection", path=path, filters=query, sort="source_key_asc",
        include_item_ids=True,
    )
    assert snapshot_with_items["item_ids"] == ["item-0", "item-1", "item-2", "item-a"]
    result = call("assign_classification", path=path, selection_token=snapshot["selection_token"], label_id="label-a", actor="curator")
    assert result["count"] == 4
    with pytest.raises(ValueError, match="stale"):
        call("set_roi_flag", path=path, selection_token=snapshot["selection_token"], flagged=True, actor="curator")


def test_create_label_enables_unlabeled_dataset_curation(tmp_path: Path):
    path = make_dataset(tmp_path / "unlabeled.sqlite")
    created = call(
        "create_label",
        path=path,
        name="calanus",
        actor="curator",
        concept_node_id="taxon_calanus",
    )
    assert created["label"]["class_index"] == 1
    assert created["mapping"]["vocabulary_node_id"] == "taxon_calanus"
    with pytest.raises(service.ServiceError, match="already exists"):
        call("create_label", path=path, name="Calanus")
    vocabulary = call("list_core_vocabulary")
    assert vocabulary["vocabulary"]["id"] == "pelagia-core"
    assert vocabulary["target_tags"]["nodes"]


def test_mask_dataset_is_read_only_but_browsable(tmp_path: Path):
    path = tmp_path / "masks.sqlite"
    with sqlite3.connect(path) as connection:
        service.initialize_database(connection, "mask_refinement", name="masks")
        info = service.read_dataset_info(connection)
        image = io.BytesIO()
        Image.new("L", (1, 1), 64).save(image, format="PNG")
        payload = image.getvalue()
        image_digest = hashlib.sha256(payload).hexdigest()
        connection.execute(
            "INSERT INTO assets(asset_id,dataset_id,content_sha256,payload,encoding,media_type,shape_json,dtype,metadata_json,created_at) VALUES ('image',?,?,?,'png','image/png','[1,1]','uint8','{}','now')",
            (info["dataset_id"], image_digest, payload),
        )
        connection.execute(
            "INSERT INTO assets(asset_id,dataset_id,content_sha256,payload,encoding,media_type,shape_json,dtype,metadata_json,created_at) VALUES ('candidate',?,?,X'00','raw','application/octet-stream','[1,1]','uint8','{}','now')",
            (info["dataset_id"], hashlib.sha256(bytes(1)).hexdigest()),
        )
        connection.execute(
            "INSERT INTO dataset_items(item_id,dataset_id,source_key,metadata_json,created_at,updated_at) VALUES ('item',?,'roi.png','{}','now','now')",
            (info["dataset_id"],),
        )
        connection.execute(
            "INSERT INTO mask_refinement_items(item_id,image_asset_id,candidate_mask_asset_id) VALUES ('item','image','candidate')"
        )
        connection.execute(
            "INSERT INTO item_geometry(item_id,coordinate_space,bbox_x,bbox_y,bbox_w,bbox_h,crop_bbox_x,crop_bbox_y,crop_bbox_w,crop_bbox_h,metadata_json) VALUES ('item','image_pixels',0,0,1,1,0,0,1,1,'{}')"
        )
    listing = call("browse_items", path=str(path))
    assert call("inspect_dataset", path=str(path))["editable"] is False
    assert listing["total"] == 1
    assert listing["items"][0]["candidate_mask_available"] == 1
    detail = call("item_detail", path=str(path), item_id="item")
    assert detail["candidate_mask_available"] is True
    assert call("item_preview", path=str(path), item_id="item")[
        "preview_data_url"
    ].startswith("data:image/png;base64,")


def test_batch_undo_and_explicit_subset_use_exact_items(tmp_path: Path):
    path = make_dataset(tmp_path / "batch.sqlite")
    with sqlite3.connect(path) as connection:
        connection.execute(
            """INSERT INTO dataset_items(item_id,dataset_id,source_key,metadata_json,created_at,updated_at)
               SELECT 'item-b',dataset_id,'source-b','{}','now','now' FROM dataset_items WHERE item_id='item-a'"""
        )
        connection.execute(
            "INSERT INTO classification_items(item_id,image_asset_id) VALUES ('item-b','asset-a')"
        )
        connection.execute(
            """INSERT INTO item_geometry(item_id,coordinate_space,bbox_x,bbox_y,bbox_w,bbox_h,crop_bbox_x,crop_bbox_y,crop_bbox_w,crop_bbox_h,metadata_json)
               SELECT 'item-b',coordinate_space,bbox_x,bbox_y,bbox_w,bbox_h,crop_bbox_x,crop_bbox_y,crop_bbox_w,crop_bbox_h,metadata_json
               FROM item_geometry WHERE item_id='item-a'"""
        )
    new_label = call("create_label", path=path, name="detritus")["label"]["label_id"]
    ids = ["item-a", "item-b"]
    call("assign_classification", path=path, item_ids=ids, label_id="label-a")
    batch = call("assign_classification", path=path, item_ids=ids, label_id=new_label)
    assert batch["can_undo"]
    call("assign_classification", path=path, item_ids=["item-b"], label_id="label-a")
    with pytest.raises(ValueError, match="current annotation"):
        call("undo_classification", path=path, annotation_ids=batch["annotation_ids"])
    assert call("item_detail", path=path, item_id="item-a")["label_name"] == "detritus"

    new_batch = call("assign_classification", path=path, item_ids=ids, label_id=new_label)
    restored = call("undo_classification", path=path, annotation_ids=new_batch["annotation_ids"])
    assert len(restored["annotation_ids"]) == 2
    assert call("item_detail", path=path, item_id="item-b")["label_name"] == "copepod"
    assert call("item_detail", path=path, item_id="item-a")["label_name"] == "detritus"

    snapshot = call("freeze_selection", path=path, filters={"label": "detritus"})
    page = call("browse_items", path=path, filters={}, selection_token=snapshot["selection_token"])
    assert {item["item_id"]: item["frozen"] for item in page["items"]} == {"item-a": True, "item-b": False}

    output = str(tmp_path / "exact-selection.sqlite")
    call("export_preservation", path=path, destination=output, item_ids=["item-a"])
    exported = call("browse_items", path=output)["items"]
    assert [item["item_id"] for item in exported] == ["item-a"]
    assert call("browse_items", path=path)["total"] == 2


def test_profile_preferences_toml_roundtrip_excludes_identity(tmp_path: Path):
    output = str(tmp_path / "preferences.toml")
    call(
        "export_preferences",
        destination=output,
        settings={
            "theme": "light",
            "invert": True,
            "text_scale": 1.15,
            "shortcuts": {"verify": "e"},
            "label_shortcuts": {"c": "Copepod – adult"},
            "actor": "Private curator name",
        },
    )
    restored = call("import_preferences", path=output)
    assert restored["display"] == {"theme": "light", "invert": True, "text_scale": 1.15}
    assert restored["shortcuts"] == {"verify": "e"}
    assert restored["label_shortcuts"] == {"c": "Copepod – adult"}
    assert "Private curator name" not in Path(output).read_text()
    with pytest.raises(FileExistsError):
        call("export_preferences", destination=output, settings={})


def test_toml_metadata_preview_save_and_existing_fields(tmp_path: Path):
    path = make_dataset(tmp_path / "metadata-edit.sqlite")
    call("update_metadata", path=path, details={"imaging": {"mode": "monochrome"}})
    invalid = "[dataset"
    with pytest.raises(ValueError):
        call("preview_metadata", metadata_toml=invalid)
    with pytest.raises(ValueError, match="quoted text"):
        call("update_metadata", path=path, metadata_toml="[dataset]\ntitle = 12\n")
    toml = (
        '[dataset]\ndataset_title = "Gulf of Alaska imagery"\n'
        'license = "CC-BY-4.0"\n[collection]\ndepth_min_m = 3.5\n'
    )
    preview = call("preview_metadata", metadata_toml=toml)
    assert preview["dataset"]["title"] == "Gulf of Alaska imagery"
    assert preview["details"]["collection"]["depth_min_m"] == 3.5
    saved = call("update_metadata", path=path, metadata_toml=toml)
    assert saved["dataset"]["metadata"]["imaging"] == {"mode": "monochrome"}
    assert saved["dataset"]["metadata"]["dataset"]["license"] == "CC-BY-4.0"
    assert saved["dataset"]["metadata"]["collection"]["depth_min_m"] == 3.5
    assert call("preview_metadata", metadata_toml=saved["editor_toml"])["dataset"] == {
        "name": "sample", "title": "Gulf of Alaska imagery",
    }


def test_toml_editor_expands_imported_metadata_into_tables(tmp_path: Path):
    path = make_dataset(tmp_path / "metadata-tables.sqlite")
    source = {
        "annotations": {"status": "candidate"},
        "dataset": {"creators": [
            {"name": "Curator one", "contact": {"role": "author"}},
            {"name": "Curator two", "contact": {"role": "editor"}},
        ]},
        "source.site": {"label": "North\x7f"},
    }
    with sqlite3.connect(path) as connection:
        connection.execute("UPDATE dataset SET metadata_json=?", (json.dumps({"source_metadata": source}),))
    document = call("metadata_history", path=path)["editor_toml"]
    assert "[source_metadata.annotations]\n" in document
    assert document.count("[[source_metadata.dataset.creators]]") == 2
    assert '[source_metadata."source.site"]' in document
    assert tomllib.loads(document)["source_metadata"] == source
    assert call("preview_metadata", metadata_toml=document)["details"]["source_metadata"] == source


def test_label_distribution_uses_current_assignments_and_collection_membership(tmp_path: Path):
    path = make_dataset(tmp_path / "label-distribution.sqlite")
    subset = call("create_collection", path=path, name="Subset")["collection_id"]
    with sqlite3.connect(path) as connection:
        dataset_id = connection.execute("SELECT dataset_id FROM dataset").fetchone()[0]
        connection.executemany(
            "INSERT INTO classification_labels(label_id,dataset_id,class_index,name,parent_label_id) VALUES (?,?,?,?,?)",
            [("label-b", dataset_id, 1, "copepod_calanoid", "label-a"), ("label-c", dataset_id, 2, "empty", None)],
        )
        for item_id in ("item-b", "item-c", "item-d"):
            connection.execute("INSERT INTO dataset_items(item_id,dataset_id,created_at,updated_at) VALUES (?,?,'now','now')", (item_id, dataset_id))
            connection.execute("INSERT INTO classification_items(item_id,image_asset_id) VALUES (?,'asset-a')", (item_id,))
        connection.executemany(
            """INSERT INTO classification_annotations(annotation_id,item_id,label_id,created_at,source,status,is_current)
               VALUES (?,?,?,'now','manual',?,?)""",
            [("old", "item-a", "label-c", "accepted", 0), ("current-a", "item-a", "label-a", "accepted", 1),
             ("current-b", "item-b", "label-a", "candidate", 1), ("current-c", "item-c", "label-b", "accepted", 1),
             ("rejected", "item-d", "label-b", "rejected", 1)],
        )
    call("add_collection_members", path=path, collection_id=subset, item_ids=["item-b", "item-d"])

    full = call("label_distribution", path=path, limit=1, filters={"label": "empty"})
    assert (full["total"], full["unlabeled"]) == (4, 1)
    assert [(row["count"], row["candidates"]) for row in full["labels"]] == [(2, 1), (1, 0), (0, 0)]
    assert full["labels"][1]["parent_label_id"] == "label-a"
    scoped = call("label_distribution", path=path, collection_id=subset)
    assert (scoped["total"], scoped["unlabeled"]) == (2, 1)
    assert [row["count"] for row in scoped["labels"]] == [1, 0, 0]
