"""Conservative, resumable transfers between native Oracle SQLite datasets."""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path
from typing import Any

from oracle_data_contracts.datasets.schema import (
    dataset_fingerprint,
    read_dataset_info,
    utc_now,
)


class RegistryTransferError(ValueError):
    pass


_ORACLE_TABLES = {
    "ob_schema",
    "dataset",
    "assets",
    "dataset_items",
    "item_geometry",
    "metadata_documents",
    "import_events",
    "dataset_events",
    "classification_labels",
    "classification_items",
    "classification_annotations",
    "mask_refinement_items",
    "mask_annotations",
    "annotation_labels",
    "item_label_annotations",
    "annotation_reviews",
    "inference_runs",
    "evidence_arrays",
    "model_evidence",
    "taxonomy_concepts",
    "taxonomy_concept_mappings",
    "classification_label_concepts",
    "classification_annotation_reviews",
    "descriptor_definitions",
    "item_descriptor_annotations",
}
_REGISTRY_SAFE = {
    "registry_collections",
    "registry_collection_members",
    "registry_collection_events",
    "registry_transfer_receipts",
}


def _path(value: Any, field: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise RegistryTransferError(f"{field} is required")
    path = Path(value).expanduser().resolve()
    if not path.is_file():
        raise RegistryTransferError(f"{field} must be an existing SQLite file")
    return path


def _connect(path: Path, *, writable: bool = False) -> sqlite3.Connection:
    connection = sqlite3.connect(
        f"{path.as_uri()}?mode={'rw' if writable else 'ro'}", uri=True
    )
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA trusted_schema=OFF")
    connection.execute("PRAGMA foreign_keys=ON")
    return connection


def _tables(connection: sqlite3.Connection) -> set[str]:
    return {
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_schema WHERE type='table'"
        )
    }


def _assert_native(connection: sqlite3.Connection, *, role: str) -> dict[str, Any]:
    tables = _tables(connection)
    unsupported = tables - _ORACLE_TABLES - _REGISTRY_SAFE
    extension = {
        name
        for name in tables
        if name.startswith("pelagia_extension")
        or name.startswith("registry_")
        and name not in _REGISTRY_SAFE
    }
    if unsupported or extension:
        names = sorted(unsupported | extension)
        raise RegistryTransferError(
            f"{role} has unsupported extension data: {', '.join(names)}"
        )
    info = read_dataset_info(connection)
    if info["lifecycle"] != "working":
        raise RegistryTransferError(f"{role} dataset must be working")
    return info


def _ids(values: Any) -> list[str]:
    if (
        not isinstance(values, list)
        or not values
        or any(not isinstance(value, str) or not value for value in values)
    ):
        raise RegistryTransferError("item_ids must be a non-empty list of item IDs")
    return list(dict.fromkeys(values))


def _json(value: Any) -> Any:
    try:
        return json.loads(value or "{}")
    except (TypeError, ValueError):
        return None


def _metadata_conflict(a: Any, b: Any) -> bool:
    return _json(a) != _json(b)


def _items(
    source: sqlite3.Connection, ids: list[str], dataset_type: str
) -> list[sqlite3.Row]:
    slots = ",".join("?" for _ in ids)
    task = (
        "classification_items"
        if dataset_type == "classification"
        else "mask_refinement_items"
    )
    rows = source.execute(
        f"SELECT item.* FROM dataset_items item JOIN {task} task ON task.item_id=item.item_id "
        f"WHERE item.item_id IN ({slots}) ORDER BY item.item_id",
        ids,
    ).fetchall()
    if len(rows) != len(ids):
        raise RegistryTransferError("One or more selected ROIs are unavailable")
    return rows


def _move_memberships(
    source: sqlite3.Connection, collection_id: str, ids: list[str]
) -> dict[str, str]:
    if "registry_collections" not in _tables(source):
        raise RegistryTransferError("Move requires an explicit source collection")
    row = source.execute(
        "SELECT archived FROM registry_collections WHERE collection_id=?",
        (collection_id,),
    ).fetchone()
    if row is None or row[0]:
        raise RegistryTransferError("Source collection is unavailable for this move")
    slots = ",".join("?" for _ in ids)
    return dict(
        source.execute(
            f"SELECT item_id,added_at FROM registry_collection_members WHERE collection_id=? AND item_id IN ({slots})",
            [collection_id, *ids],
        )
    )


def _preflight_memberships(
    source: sqlite3.Connection,
    destination: sqlite3.Connection,
    params: Mapping[str, Any],
    ids: list[str],
) -> dict[str, str]:
    anchors = {}
    if params.get("mode") == "move":
        anchors = _move_memberships(
            source, str(params.get("source_collection_id") or ""), ids
        )
        if len(anchors) != len(ids):
            raise RegistryTransferError(
                "Every moved ROI must belong to the source collection"
            )
    collection = params.get("destination_collection_id")
    if collection:
        if "registry_collections" not in _tables(destination):
            raise RegistryTransferError("Destination collection is unavailable")
        row = destination.execute(
            "SELECT archived FROM registry_collections WHERE collection_id=?",
            (collection,),
        ).fetchone()
        if row is None or row[0]:
            raise RegistryTransferError("Destination collection is unavailable")
    return anchors


def preview_transfer(params: Mapping[str, Any]) -> dict[str, Any]:
    source_path, destination_path = (
        _path(params.get("source_path"), "source_path"),
        _path(params.get("destination_path"), "destination_path"),
    )
    if source_path == destination_path:
        raise RegistryTransferError("Source and destination must differ")
    ids = _ids(params.get("item_ids"))
    with (
        closing(_connect(source_path)) as source,
        closing(_connect(destination_path)) as destination,
    ):
        source_info, destination_info = (
            _assert_native(source, role="Source"),
            _assert_native(destination, role="Destination"),
        )
        if source_info["dataset_type"] != destination_info["dataset_type"]:
            raise RegistryTransferError(
                "Source and destination dataset types must match"
            )
        rows = _items(source, ids, source_info["dataset_type"])
        _preflight_memberships(source, destination, params, ids)
        conflicts: list[dict[str, Any]] = []
        destination_ids = {
            row[0] for row in destination.execute("SELECT item_id FROM dataset_items")
        }
        destination_keys = {
            row[0]
            for row in destination.execute(
                "SELECT source_key FROM dataset_items WHERE source_key IS NOT NULL"
            )
        }
        for row in rows:
            if row["item_id"] in destination_ids:
                conflicts.append({"item_id": row["item_id"], "kind": "item_id"})
            if row["source_key"] and row["source_key"] in destination_keys:
                conflicts.append(
                    {
                        "item_id": row["item_id"],
                        "kind": "source_key",
                        "value": row["source_key"],
                    }
                )
        source_labels = []
        dest_labels = {}
        if source_info["dataset_type"] == "classification":
            source_labels = source.execute(
                "SELECT name,metadata_json FROM classification_labels WHERE dataset_id=?",
                (source_info["dataset_id"],),
            ).fetchall()
            dest_labels = {
                row["name"]: row
                for row in destination.execute(
                    "SELECT name,metadata_json FROM classification_labels WHERE dataset_id=?",
                    (destination_info["dataset_id"],),
                )
            }
        for label in source_labels:
            existing = dest_labels.get(label["name"])
            if existing and _metadata_conflict(
                existing["metadata_json"], label["metadata_json"]
            ):
                conflicts.append({"kind": "label_metadata", "name": label["name"]})
        if (
            source_labels
            and source.execute(
                "SELECT 1 FROM classification_label_concepts LIMIT 1"
            ).fetchone()
        ):
            conflicts.append(
                {
                    "kind": "classification_taxonomy",
                    "resolution": "This transfer requires explicit mapping for the linked taxonomy concepts.",
                }
            )
        descriptor_rows = source.execute(
            f"""SELECT definition.name,definition.scope,definition.parent_descriptor_id,definition.concept_id
                  FROM item_descriptor_annotations assignment
                  JOIN descriptor_definitions definition ON definition.descriptor_id=assignment.descriptor_id
                 WHERE assignment.item_id IN ({",".join("?" for _ in ids)})""",
            ids,
        ).fetchall()
        for descriptor in descriptor_rows:
            if descriptor["parent_descriptor_id"] or descriptor["concept_id"]:
                conflicts.append(
                    {
                        "kind": "descriptor_dependency",
                        "name": descriptor["name"],
                        "scope": descriptor["scope"],
                        "resolution": "Transfer the taxonomy hierarchy with an explicit mapping before copying this ROI.",
                    }
                )
        return {
            "schema": "pelagic-registry-transfer-preview.v1",
            "transfer_id": str(uuid.uuid4()),
            "source_fingerprint": dataset_fingerprint(source),
            "destination_fingerprint": dataset_fingerprint(destination),
            "dataset_type": source_info["dataset_type"],
            "item_count": len(rows),
            "conflicts": conflicts,
            "safe": not conflicts,
        }


def _receipt_schema(connection: sqlite3.Connection) -> None:
    connection.execute("""CREATE TABLE IF NOT EXISTS registry_transfer_receipts (
        transfer_id TEXT PRIMARY KEY, source_fingerprint TEXT NOT NULL, source_path TEXT NOT NULL,
        destination_fingerprint_before TEXT NOT NULL, item_ids_json TEXT NOT NULL, id_map_json TEXT NOT NULL,
        created_at TEXT NOT NULL, actor TEXT, mode TEXT NOT NULL,
        source_collection_id TEXT,destination_collection_id TEXT,anchors_json TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('pending_source_removal','complete')))""")


def _copy_row(
    destination: sqlite3.Connection, table: str, row: Mapping[str, Any]
) -> None:
    columns = list(row.keys())
    quoted = [f'"{column.replace(chr(34), chr(34) * 2)}"' for column in columns]
    destination.execute(
        f"INSERT INTO {table} ({','.join(quoted)}) VALUES ({','.join('?' for _ in columns)})",
        [row[key] for key in columns],
    )


def _new_id() -> str:
    return str(uuid.uuid4())


def _copy_workspace_labels(
    source: sqlite3.Connection,
    destination: sqlite3.Connection,
    item_map: dict[str, str],
    dest_dataset_id: str,
) -> dict[str, str]:
    item_ids = list(item_map)
    slots = ",".join("?" for _ in item_ids)
    annotations = source.execute(
        f"SELECT * FROM item_label_annotations WHERE item_id IN ({slots})", item_ids
    ).fetchall()
    selected = {row["label_id"] for row in annotations}
    selected.update(
        row[0]
        for row in source.execute(
            f"SELECT predicted_label_id FROM model_evidence WHERE item_id IN ({slots}) AND predicted_label_id IS NOT NULL",
            item_ids,
        )
    )
    labels = {}
    while selected:
        label_id = selected.pop()
        if label_id in labels:
            continue
        row = source.execute(
            "SELECT * FROM annotation_labels WHERE label_id=?", (label_id,)
        ).fetchone()
        if row is None:
            raise RegistryTransferError(
                "An evidence or workspace label is missing from the source"
            )
        labels[label_id] = row
        if row["parent_label_id"]:
            selected.add(row["parent_label_id"])
    existing = {
        row["name"]: row
        for row in destination.execute(
            "SELECT * FROM annotation_labels WHERE dataset_id=?", (dest_dataset_id,)
        )
    }
    mapping = {
        label_id: existing[row["name"]]["label_id"]
        if row["name"] in existing
        else _new_id()
        for label_id, row in labels.items()
    }
    for label_id, label in labels.items():
        parent = mapping.get(label["parent_label_id"])
        if (current := existing.get(label["name"])) is not None:
            fields = ("display_name", "rank", "description", "deprecated_at")
            if (
                any(current[field] != label[field] for field in fields)
                or _metadata_conflict(current["metadata_json"], label["metadata_json"])
                or current["parent_label_id"] != parent
            ):
                raise RegistryTransferError(
                    f"Workspace label conflict for {label['name']!r}"
                )
        else:
            _copy_row(
                destination,
                "annotation_labels",
                {
                    **dict(label),
                    "dataset_id": dest_dataset_id,
                    "label_id": mapping[label_id],
                    "parent_label_id": parent,
                },
            )
    annotation_ids = {row["annotation_id"]: _new_id() for row in annotations}
    for row in annotations:
        _copy_row(
            destination,
            "item_label_annotations",
            {
                **dict(row),
                "item_id": item_map[row["item_id"]],
                "annotation_id": annotation_ids[row["annotation_id"]],
                "label_id": mapping[row["label_id"]],
                "parent_annotation_id": annotation_ids.get(row["parent_annotation_id"]),
            },
        )
    for row in source.execute(
        f"""SELECT review.* FROM annotation_reviews review JOIN item_label_annotations annotation
                               ON annotation.annotation_id=review.annotation_id WHERE annotation.item_id IN ({slots})""",
        item_ids,
    ):
        _copy_row(
            destination,
            "annotation_reviews",
            {
                **dict(row),
                "review_id": _new_id(),
                "annotation_id": annotation_ids[row["annotation_id"]],
            },
        )
    return mapping


def _copy_graph(
    source: sqlite3.Connection,
    destination: sqlite3.Connection,
    source_info: dict[str, Any],
    dest_info: dict[str, Any],
    item_ids: list[str],
) -> dict[str, str]:
    """Copy only declared Oracle graph dependencies, with fresh local identities."""
    item_rows = _items(source, item_ids, source_info["dataset_type"])
    item_map = {row["item_id"]: _new_id() for row in item_rows}
    label_map: dict[str, str] = {}
    source_labels = []
    existing_labels = {}
    next_index = 0
    if source_info["dataset_type"] == "classification":
        source_labels = source.execute(
            "SELECT * FROM classification_labels WHERE dataset_id=?",
            (source_info["dataset_id"],),
        ).fetchall()
        existing_labels = {
            row["name"]: row
            for row in destination.execute(
                "SELECT * FROM classification_labels WHERE dataset_id=?",
                (dest_info["dataset_id"],),
            )
        }
        next_index = int(
            destination.execute(
                "SELECT coalesce(max(class_index),-1)+1 FROM classification_labels WHERE dataset_id=?",
                (dest_info["dataset_id"],),
            ).fetchone()[0]
        )
    for label in source_labels:
        existing = existing_labels.get(label["name"])
        if existing:
            if _metadata_conflict(existing["metadata_json"], label["metadata_json"]):
                raise RegistryTransferError(
                    f"Label metadata conflict for {label['name']!r}"
                )
            label_map[label["label_id"]] = existing["label_id"]
        else:
            label_map[label["label_id"]] = _new_id()
    for label in source_labels:
        if (existing := existing_labels.get(label["name"])) is not None:
            if existing["parent_label_id"] != label_map.get(label["parent_label_id"]):
                raise RegistryTransferError(
                    f"Label hierarchy conflict for {label['name']!r}"
                )
            continue
        copied = dict(label)
        copied.update(
            {
                "label_id": label_map[label["label_id"]],
                "dataset_id": dest_info["dataset_id"],
                "class_index": next_index,
                "parent_label_id": label_map.get(label["parent_label_id"]),
            }
        )
        next_index += 1
        _copy_row(destination, "classification_labels", copied)
    task = (
        "classification_items"
        if source_info["dataset_type"] == "classification"
        else "mask_refinement_items"
    )
    tasks = {
        row["item_id"]: row
        for row in source.execute(
            f"SELECT * FROM {task} WHERE item_id IN ({','.join('?' for _ in item_ids)})",
            item_ids,
        )
    }
    asset_ids = {tasks[item]["image_asset_id"] for item in item_ids}
    if source_info["dataset_type"] == "mask_refinement":
        asset_ids.update(
            row["candidate_mask_asset_id"]
            for row in tasks.values()
            if row["candidate_mask_asset_id"]
        )
        asset_ids.update(
            row["mask_asset_id"]
            for row in source.execute(
                f"SELECT mask_asset_id FROM mask_annotations WHERE item_id IN ({','.join('?' for _ in item_ids)})",
                item_ids,
            )
        )
    asset_map: dict[str, str] = {}
    for asset_id in asset_ids:
        row = source.execute(
            "SELECT * FROM assets WHERE asset_id=?", (asset_id,)
        ).fetchone()
        existing = destination.execute(
            "SELECT asset_id FROM assets WHERE content_sha256=? AND encoding=? AND shape_json=? AND dtype=?",
            (row["content_sha256"], row["encoding"], row["shape_json"], row["dtype"]),
        ).fetchone()
        if existing:
            asset_map[asset_id] = existing["asset_id"]
            continue
        copied = dict(row)
        copied.update({"asset_id": _new_id(), "dataset_id": dest_info["dataset_id"]})
        _copy_row(destination, "assets", copied)
        asset_map[asset_id] = copied["asset_id"]
    for row in item_rows:
        source_metadata = _json(row["metadata_json"])
        if not isinstance(source_metadata, dict):
            raise RegistryTransferError(
                "ROI metadata must be a JSON object to record transfer lineage"
            )
        source_metadata.setdefault(
            "registry_copied_from",
            {"dataset_id": source_info["dataset_id"], "item_id": row["item_id"]},
        )
        copied = dict(row)
        copied.update(
            {
                "item_id": item_map[row["item_id"]],
                "dataset_id": dest_info["dataset_id"],
                "metadata_json": json.dumps(source_metadata, sort_keys=True),
            }
        )
        _copy_row(destination, "dataset_items", copied)
        geometry = source.execute(
            "SELECT * FROM item_geometry WHERE item_id=?", (row["item_id"],)
        ).fetchone()
        if geometry:
            copied_geometry = dict(geometry)
            copied_geometry["item_id"] = item_map[row["item_id"]]
            _copy_row(destination, "item_geometry", copied_geometry)
        task_row = dict(tasks[row["item_id"]])
        task_row["item_id"] = item_map[row["item_id"]]
        task_row["image_asset_id"] = asset_map[task_row["image_asset_id"]]
        if (
            "candidate_mask_asset_id" in task_row
            and task_row["candidate_mask_asset_id"]
        ):
            task_row["candidate_mask_asset_id"] = asset_map[
                task_row["candidate_mask_asset_id"]
            ]
        _copy_row(destination, task, task_row)
    if source_info["dataset_type"] == "classification":
        annotation_map: dict[str, str] = {}
        annotations = source.execute(
            f"SELECT * FROM classification_annotations WHERE item_id IN ({','.join('?' for _ in item_ids)}) ORDER BY created_at,annotation_id",
            item_ids,
        ).fetchall()
        for row in annotations:
            annotation_map[row["annotation_id"]] = _new_id()
        for row in annotations:
            copied = dict(row)
            copied.update(
                {
                    "annotation_id": annotation_map[row["annotation_id"]],
                    "item_id": item_map[row["item_id"]],
                    "label_id": label_map[row["label_id"]],
                    "parent_annotation_id": annotation_map.get(
                        row["parent_annotation_id"]
                    ),
                }
            )
            _copy_row(destination, "classification_annotations", copied)
        if "classification_annotation_reviews" in _tables(source):
            for row in source.execute(
                f"SELECT review.* FROM classification_annotation_reviews review JOIN classification_annotations annotation ON annotation.annotation_id=review.annotation_id WHERE annotation.item_id IN ({','.join('?' for _ in item_ids)})",
                item_ids,
            ):
                copied = dict(row)
                copied.update(
                    {
                        "review_id": _new_id(),
                        "annotation_id": annotation_map[row["annotation_id"]],
                    }
                )
                _copy_row(destination, "classification_annotation_reviews", copied)
    else:
        masks = source.execute(
            f"SELECT * FROM mask_annotations WHERE item_id IN ({','.join('?' for _ in item_ids)})",
            item_ids,
        ).fetchall()
        mask_map = {row["annotation_id"]: _new_id() for row in masks}
        for row in masks:
            copied = dict(row)
            copied.update(
                {
                    "annotation_id": mask_map[row["annotation_id"]],
                    "item_id": item_map[row["item_id"]],
                    "mask_asset_id": asset_map[row["mask_asset_id"]],
                    "parent_annotation_id": mask_map.get(row["parent_annotation_id"]),
                }
            )
            _copy_row(destination, "mask_annotations", copied)
    # Descriptor definitions are copied only when selected items reference them.
    descriptor_rows = source.execute(
        f"SELECT annotation.* FROM item_descriptor_annotations annotation WHERE annotation.item_id IN ({','.join('?' for _ in item_ids)}) ORDER BY annotation.created_at,annotation.annotation_id",
        item_ids,
    ).fetchall()
    descriptor_map: dict[str, str] = {}
    for assignment in descriptor_rows:
        definition = source.execute(
            "SELECT * FROM descriptor_definitions WHERE descriptor_id=?",
            (assignment["descriptor_id"],),
        ).fetchone()
        if definition["parent_descriptor_id"] or definition["concept_id"]:
            raise RegistryTransferError(
                "Descriptor taxonomy dependencies require an explicit transfer mapping"
            )
        existing = destination.execute(
            "SELECT descriptor_id,metadata_json FROM descriptor_definitions WHERE dataset_id=? AND scope=? AND name=?",
            (dest_info["dataset_id"], definition["scope"], definition["name"]),
        ).fetchone()
        if existing:
            if _metadata_conflict(
                existing["metadata_json"], definition["metadata_json"]
            ):
                raise RegistryTransferError(
                    f"Descriptor metadata conflict for {definition['name']!r}"
                )
            descriptor_map[definition["descriptor_id"]] = existing["descriptor_id"]
        elif definition["descriptor_id"] not in descriptor_map:
            descriptor_map[definition["descriptor_id"]] = _new_id()
            copied = dict(definition)
            copied.update(
                {
                    "descriptor_id": descriptor_map[definition["descriptor_id"]],
                    "dataset_id": dest_info["dataset_id"],
                    "parent_descriptor_id": None,
                }
            )
            _copy_row(destination, "descriptor_definitions", copied)
    assertion_map = {row["annotation_id"]: _new_id() for row in descriptor_rows}
    for row in descriptor_rows:
        copied = dict(row)
        copied.update(
            {
                "annotation_id": assertion_map[row["annotation_id"]],
                "item_id": item_map[row["item_id"]],
                "descriptor_id": descriptor_map[row["descriptor_id"]],
                "parent_annotation_id": assertion_map.get(row["parent_annotation_id"]),
            }
        )
        _copy_row(destination, "item_descriptor_annotations", copied)
    # Evidence is a complete item-local provenance graph: arrays, runs, then records.
    workspace_labels = _copy_workspace_labels(
        source, destination, item_map, dest_info["dataset_id"]
    )
    evidence_rows = source.execute(
        f"SELECT * FROM model_evidence WHERE item_id IN ({','.join('?' for _ in item_ids)})",
        item_ids,
    ).fetchall()
    run_map: dict[str, str] = {}
    array_map: dict[str, str] = {}
    for evidence in evidence_rows:
        old_run = evidence["inference_run_id"]
        if old_run not in run_map:
            run = source.execute(
                "SELECT * FROM inference_runs WHERE inference_run_id=?", (old_run,)
            ).fetchone()
            if run is None:
                raise RegistryTransferError(
                    "Model evidence references a missing inference run"
                )
            run_map[old_run] = _new_id()
            copied = dict(run)
            copied.update(
                {
                    "inference_run_id": run_map[old_run],
                    "dataset_id": dest_info["dataset_id"],
                }
            )
            _copy_row(destination, "inference_runs", copied)
        for column in ("logits_array_id", "embedding_array_id", "output_array_id"):
            old_array = evidence[column]
            if not old_array or old_array in array_map:
                continue
            array = source.execute(
                "SELECT * FROM evidence_arrays WHERE array_id=?", (old_array,)
            ).fetchone()
            if array is None:
                raise RegistryTransferError(
                    "Model evidence references a missing evidence array"
                )
            existing = destination.execute(
                "SELECT array_id FROM evidence_arrays WHERE content_sha256=?",
                (array["content_sha256"],),
            ).fetchone()
            if existing:
                array_map[old_array] = existing["array_id"]
            else:
                array_map[old_array] = _new_id()
                copied = dict(array)
                copied["array_id"] = array_map[old_array]
                _copy_row(destination, "evidence_arrays", copied)
    for evidence in evidence_rows:
        copied = dict(evidence)
        copied.update(
            {
                "evidence_id": _new_id(),
                "inference_run_id": run_map[evidence["inference_run_id"]],
                "item_id": item_map[evidence["item_id"]],
                "predicted_label_id": workspace_labels.get(
                    evidence["predicted_label_id"]
                ),
                **{
                    column: array_map.get(evidence[column])
                    for column in (
                        "logits_array_id",
                        "embedding_array_id",
                        "output_array_id",
                    )
                },
            }
        )
        _copy_row(destination, "model_evidence", copied)
    return item_map


def _finish_move(
    source_path: Path,
    collection_id: str,
    item_ids: list[str],
    anchors: dict[str, str],
    source_fingerprint: str,
    actor: str | None,
) -> None:
    from registry_collections import remove_members
    from registry_history import before_edit

    with closing(_connect(source_path, writable=True)) as source, source:
        source.execute("BEGIN IMMEDIATE")
        if dataset_fingerprint(source) != source_fingerprint:
            raise RegistryTransferError(
                "Source changed after copy. The destination is safe; review source membership before moving it"
            )
        present = _move_memberships(source, collection_id, item_ids)
        if any(
            anchors.get(item_id) != added_at for item_id, added_at in present.items()
        ):
            raise RegistryTransferError(
                "Source collection membership changed after copy. The destination is safe"
            )
        if present:
            before_edit(source_path, source)
            remove_members(source, collection_id, sorted(present), actor=actor)


def transfer_items(params: Mapping[str, Any]) -> dict[str, Any]:
    from registry_history import before_edit

    source_path = _path(params.get("source_path"), "source_path")
    destination_path = _path(params.get("destination_path"), "destination_path")
    if source_path == destination_path:
        raise RegistryTransferError("Source and destination must differ")
    item_ids, mode = _ids(params.get("item_ids")), str(params.get("mode", "copy"))
    if mode not in {"copy", "move"}:
        raise RegistryTransferError("Mode must be copy or move")
    source_collection = (
        str(params.get("source_collection_id") or "") if mode == "move" else ""
    )
    target_collection = str(params.get("destination_collection_id") or "")
    if mode == "move" and not source_collection:
        raise RegistryTransferError("Move requires an explicit source collection")
    transfer_id = str(params.get("transfer_id") or uuid.uuid4())
    with (
        closing(_connect(source_path)) as source,
        closing(_connect(destination_path, writable=True)) as destination,
        destination,
    ):
        source.execute("BEGIN")
        destination.execute("BEGIN IMMEDIATE")
        destination.execute("PRAGMA defer_foreign_keys=ON")
        source_info = _assert_native(source, role="Source")
        dest_info = _assert_native(destination, role="Destination")
        if source_info["dataset_type"] != dest_info["dataset_type"]:
            raise RegistryTransferError(
                "Source and destination dataset types must match"
            )
        before_edit(destination_path, destination)
        _receipt_schema(destination)
        prior = destination.execute(
            "SELECT * FROM registry_transfer_receipts WHERE transfer_id=?",
            (transfer_id,),
        ).fetchone()
        if prior is not None:
            if (
                prior["source_path"],
                json.loads(prior["item_ids_json"]),
                prior["mode"],
                prior["source_collection_id"],
                prior["destination_collection_id"],
            ) != (
                str(source_path),
                item_ids,
                mode,
                source_collection,
                target_collection,
            ):
                raise RegistryTransferError(
                    "Transfer ID belongs to a different source, collection, or selection"
                )
            mapping = json.loads(prior["id_map_json"])
            anchors = json.loads(prior["anchors_json"])
            fingerprint = prior["source_fingerprint"]
            state = prior["state"]
        else:
            preview = preview_transfer(params)
            if preview["conflicts"]:
                raise RegistryTransferError("Transfer has unresolved conflicts")
            fingerprint = dataset_fingerprint(source)
            destination_fingerprint = dataset_fingerprint(destination)
            if (
                fingerprint != preview["source_fingerprint"]
                or destination_fingerprint != preview["destination_fingerprint"]
            ):
                raise RegistryTransferError(
                    "A dataset changed during transfer preparation. Refresh the preview"
                )
            if params.get("expected_source_fingerprint") not in (
                None,
                fingerprint,
            ) or params.get("expected_destination_fingerprint") not in (
                None,
                destination_fingerprint,
            ):
                raise RegistryTransferError(
                    "A dataset changed since preview. Refresh before transferring"
                )
            anchors = _preflight_memberships(source, destination, params, item_ids)
            mapping = _copy_graph(source, destination, source_info, dest_info, item_ids)
            if target_collection:
                from registry_collections import add_members

                add_members(
                    destination,
                    target_collection,
                    list(mapping.values()),
                    actor=params.get("actor"),
                )
            state = "pending_source_removal" if mode == "move" else "complete"
            destination.execute(
                "INSERT INTO registry_transfer_receipts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    transfer_id,
                    fingerprint,
                    str(source_path),
                    destination_fingerprint,
                    json.dumps(item_ids),
                    json.dumps(mapping, sort_keys=True),
                    utc_now(),
                    params.get("actor"),
                    mode,
                    source_collection,
                    target_collection,
                    json.dumps(anchors, sort_keys=True),
                    state,
                ),
            )
    if state == "pending_source_removal":
        with (
            closing(_connect(destination_path, writable=True)) as destination,
            destination,
        ):
            destination.execute("BEGIN IMMEDIATE")
            for item in mapping.values():
                if not destination.execute(
                    "SELECT 1 FROM dataset_items WHERE item_id=?", (item,)
                ).fetchone():
                    raise RegistryTransferError(
                        "A destination ROI was removed. Source membership was retained"
                    )
            _finish_move(
                source_path,
                source_collection,
                item_ids,
                anchors,
                fingerprint,
                params.get("actor"),
            )
            destination.execute(
                "UPDATE registry_transfer_receipts SET state='complete' WHERE transfer_id=?",
                (transfer_id,),
            )
    return {
        "schema": "pelagic-registry-transfer-receipt.v1",
        "transfer_id": transfer_id,
        "mode": mode,
        "item_id_map": mapping,
        "state": "complete",
    }


def pending_transfers(path: str) -> list[dict[str, Any]]:
    source = _path(path, "path")
    with closing(_connect(source)) as connection:
        if "registry_transfer_receipts" not in _tables(connection):
            return []
        return [
            {
                "source_path": row["source_path"],
                "destination_path": str(source),
                "item_ids": json.loads(row["item_ids_json"]),
                "transfer_id": row["transfer_id"],
                "mode": row["mode"],
                "source_collection_id": row["source_collection_id"],
                "destination_collection_id": row["destination_collection_id"],
            }
            for row in connection.execute(
                "SELECT * FROM registry_transfer_receipts WHERE state='pending_source_removal' ORDER BY created_at"
            )
        ]
