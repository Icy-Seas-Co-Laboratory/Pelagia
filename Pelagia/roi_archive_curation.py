"""Safe reconciliation of editable Pelagia ROI archive records.

This module deliberately depends only on the standard library.  It is shared by
the desktop Registry runtime and Pelagia's archive interchange code, without
pulling the server, image, or database dependencies into the desktop bundle.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
import base64
import hashlib
import json
import sqlite3
from collections.abc import Mapping
from typing import Any


class RoiArchiveCurationError(ValueError):
    """A Pelagia archive cannot be reconciled without risking lost provenance."""


_MAX_VALUE_BYTES = 512 * 1024 * 1024


def _json(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return default


def _sqlite_value(value: Any) -> Any:
    if isinstance(value, bytes):
        if len(value) > _MAX_VALUE_BYTES:
            raise RoiArchiveCurationError("Archive value exceeds the reconciliation limit.")
        return {"$binary_base64": base64.b64encode(value).decode("ascii")}
    return value


def _row(row: sqlite3.Row) -> dict[str, Any]:
    return {key: _sqlite_value(row[key]) for key in row.keys()}


def _tables(connection: sqlite3.Connection) -> set[str]:
    return {str(row[0]) for row in connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    )}


def oracle_item_binding(
    connection: sqlite3.Connection, item_id: str, dataset_type: str,
) -> dict[str, str]:
    """Hash the Oracle records that an editable archive record mirrors.

    Version 1 deliberately covers the existing interchange contract.  It is
    retained for backwards compatibility, so an unedited historical archive
    validates with precisely the same binding as prior Pelagia releases.
    """
    task_table = "classification_items" if dataset_type == "classification" else "mask_refinement_items"
    task = connection.execute(f"SELECT * FROM {task_table} WHERE item_id=?", (item_id,)).fetchone()
    item = connection.execute("SELECT * FROM dataset_items WHERE item_id=?", (item_id,)).fetchone()
    geometry = connection.execute("SELECT * FROM item_geometry WHERE item_id=?", (item_id,)).fetchone()
    if task is None or item is None:
        raise RoiArchiveCurationError(f"Oracle item {item_id} is incomplete.")
    asset_ids = [task["image_asset_id"]]
    if dataset_type == "classification":
        annotation = connection.execute(
            """SELECT annotation.*,label.name AS bound_label_name,
                      label.parent_label_id AS bound_parent_label_id,
                      label.metadata_json AS bound_label_metadata
                 FROM classification_annotations annotation
                 JOIN classification_labels label ON label.label_id=annotation.label_id
                WHERE annotation.item_id=? AND annotation.is_current=1""", (item_id,)
        ).fetchone()
    else:
        if task["candidate_mask_asset_id"]:
            asset_ids.append(task["candidate_mask_asset_id"])
        annotation = connection.execute(
            "SELECT * FROM mask_annotations WHERE item_id=? AND is_current=1", (item_id,)
        ).fetchone()
        if annotation is not None:
            asset_ids.append(annotation["mask_asset_id"])
    assets = []
    for asset_id in asset_ids:
        asset = connection.execute(
            """SELECT asset_id,content_sha256,encoding,media_type,shape_json,dtype,
                      original_filename,metadata_json FROM assets WHERE asset_id=?""", (asset_id,)
        ).fetchone()
        if asset is None:
            raise RoiArchiveCurationError(f"Oracle item {item_id} references a missing asset.")
        assets.append(_row(asset))
    tables = _tables(connection)
    histories: dict[str, Any] = {}
    if dataset_type == "classification":
        histories["annotations"] = [_row(row) for row in connection.execute(
            "SELECT * FROM classification_annotations WHERE item_id=? ORDER BY created_at,annotation_id", (item_id,)
        )]
        if "classification_annotation_reviews" in tables:
            histories["annotation_reviews"] = [_row(row) for row in connection.execute(
                """SELECT review.* FROM classification_annotation_reviews review
                   JOIN classification_annotations annotation ON annotation.annotation_id=review.annotation_id
                  WHERE annotation.item_id=? ORDER BY review.created_at,review.review_id""", (item_id,)
            )]
    if "model_evidence" in tables:
        evidence = connection.execute(
            "SELECT * FROM model_evidence WHERE item_id=? ORDER BY created_at,evidence_id", (item_id,)
        ).fetchall()
        histories["model_evidence"] = [_row(row) for row in evidence]
        run_ids = {str(row["inference_run_id"]) for row in evidence}
        histories["inference_runs"] = [_row(connection.execute(
            "SELECT * FROM inference_runs WHERE inference_run_id=?", (run_id,)
        ).fetchone()) for run_id in sorted(run_ids)]
        array_ids = sorted({str(row[column]) for row in evidence for column in (
            "logits_array_id", "embedding_array_id", "output_array_id"
        ) if row[column]})
        histories["evidence_arrays"] = [_row(connection.execute(
            """SELECT array_id,content_sha256,encoding,media_type,shape_json,dtype,
                      created_at,metadata_json FROM evidence_arrays WHERE array_id=?""", (array_id,)
        ).fetchone()) for array_id in array_ids]
    graph = {
        "schema": "pelagia.oracle-item-binding.v1", "dataset_type": dataset_type,
        "item": _row(item), "geometry": None if geometry is None else _row(geometry),
        "task": _row(task), "assets": assets,
        "current_annotation": None if annotation is None else _row(annotation), "histories": histories,
    }
    canonical = json.dumps(graph, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return {"schema": "pelagia.oracle-item-binding.v1", "sha256": hashlib.sha256(canonical.encode()).hexdigest()}


def oracle_item_binding_v2(
    connection: sqlite3.Connection, item_id: str, dataset_type: str,
) -> dict[str, str]:
    """Bind v1 state plus descriptor assertions for post-Registry edits."""
    graph = {
        "schema": "pelagia.oracle-item-binding.v2",
        "v1": oracle_item_binding(connection, item_id, dataset_type),
        "descriptor_history": _descriptor_history(connection, item_id)
        if dataset_type == "classification" else [],
    }
    canonical = json.dumps(graph, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return {"schema": "pelagia.oracle-item-binding.v2", "sha256": hashlib.sha256(canonical.encode()).hexdigest()}


@dataclass(frozen=True)
class PreparedPelagiaBoundItem:
    item_id: str
    dataset_type: str
    position: int
    source_id: str | None
    record: dict[str, Any]


def prepare_pelagia_bound_item(
    connection: sqlite3.Connection, item_id: str, dataset_type: str = "classification",
) -> PreparedPelagiaBoundItem:
    """Locate and validate an archive record before a caller makes an edit.

    The caller must keep its SQLite transaction open through synchronization.
    This intentionally fails closed for missing, malformed, or externally
    diverged records, without modifying any archive data.
    """
    if "pelagia_extension_records" not in _tables(connection):
        raise RoiArchiveCurationError("This dataset is not a Pelagia ROI archive.")
    row = connection.execute(
        """SELECT position,source_id,record_json FROM pelagia_extension_records
           WHERE record_type='observation' AND json_extract(record_json,'$.oracle_item_id')=?""", (item_id,)
    ).fetchone()
    if row is None:
        raise RoiArchiveCurationError(f"Pelagia archive has no record for Oracle item {item_id}.")
    record = _json(row["record_json"], None)
    if not isinstance(record, dict) or record.get("schema") != "pelagia.roi-record.v1":
        raise RoiArchiveCurationError("Pelagia archive observation record is invalid.")
    expected = record.get("oracle_item_binding")
    actual = (
        oracle_item_binding_v2(connection, item_id, dataset_type)
        if isinstance(expected, Mapping) and expected.get("schema") == "pelagia.oracle-item-binding.v2"
        else oracle_item_binding(connection, item_id, dataset_type)
    )
    if not isinstance(expected, Mapping) or expected.get("schema") != actual["schema"] or expected.get("sha256") != actual["sha256"]:
        raise RoiArchiveCurationError(
            f"Pelagia archive record for item {item_id} diverged from its Oracle rows."
        )
    return PreparedPelagiaBoundItem(item_id, dataset_type, int(row["position"]), row["source_id"], record)


def _annotation_history(connection: sqlite3.Connection, item_id: str) -> list[dict[str, Any]]:
    rows = connection.execute(
        """SELECT annotation.*, label.name AS label_name, label.parent_label_id,
                  label.metadata_json AS label_metadata
             FROM classification_annotations annotation
             JOIN classification_labels label ON label.label_id=annotation.label_id
            WHERE annotation.item_id=? ORDER BY annotation.created_at,annotation.annotation_id""", (item_id,)
    ).fetchall()
    result = []
    for row in rows:
        raw = _row(row)
        label_metadata = _json(raw.pop("label_metadata", None), {})
        raw["id"] = raw.pop("annotation_id")
        raw["actor_username"] = raw.pop("annotator")
        raw["method"] = raw.pop("source")
        raw["is_current"] = bool(raw["is_current"])
        raw["label_snapshot"] = {
            "id": raw["label_id"], "label_id": raw["label_id"], "name": raw.pop("label_name"),
            "parent_label_id": raw.pop("parent_label_id"), "metadata": label_metadata,
        }
        raw.pop("confidence", None)
        result.append(raw)
    return result


def _review_history(connection: sqlite3.Connection, item_id: str) -> list[dict[str, Any]]:
    if "classification_annotation_reviews" not in _tables(connection):
        return []
    rows = connection.execute(
        """SELECT review.* FROM classification_annotation_reviews review
             JOIN classification_annotations annotation ON annotation.annotation_id=review.annotation_id
            WHERE annotation.item_id=? ORDER BY review.created_at,review.review_id""", (item_id,)
    ).fetchall()
    return [{
        **_row(row), "id": row["review_id"], "actor_username": row["reviewer"],
        "status": row["decision"], "reviewed_annotation_id": row["annotation_id"],
    } for row in rows]


def _descriptor_history(connection: sqlite3.Connection, item_id: str) -> list[dict[str, Any]]:
    if not {"item_descriptor_annotations", "descriptor_definitions"}.issubset(_tables(connection)):
        return []
    rows = connection.execute(
        """SELECT assignment.*, definition.scope, definition.name, definition.concept_id,
                  concept.display_name, parent.descriptor_id AS parent_descriptor_id,
                  parent.name AS parent_name, parent.concept_id AS parent_concept_id,
                  parent.scope AS parent_scope
             FROM item_descriptor_annotations assignment
             JOIN descriptor_definitions definition ON definition.descriptor_id=assignment.descriptor_id
             LEFT JOIN taxonomy_concepts concept ON concept.concept_id=definition.concept_id
             LEFT JOIN descriptor_definitions parent ON parent.descriptor_id=definition.parent_descriptor_id
            WHERE assignment.item_id=? ORDER BY assignment.created_at,assignment.annotation_id""", (item_id,)
    ).fetchall()
    result = []
    for row in rows:
        tag = {
            "id": row["annotation_id"], "actor_username": row["annotator"], "created_at": row["created_at"],
            "parent_assertion_id": row["parent_annotation_id"],
            "is_current": bool(row["is_current"] and row["status"] == "accepted"),
            "concept": {"stable_concept_id": row["concept_id"] or row["descriptor_id"],
                        "kind": f"{row['scope']}_tag", "name": row["name"],
                        "display_name": row["display_name"]},
        }
        if row["parent_descriptor_id"]:
            tag["parent_concept"] = {"stable_concept_id": row["parent_concept_id"] or row["parent_descriptor_id"],
                                     "kind": f"{row['parent_scope']}_tag", "name": row["parent_name"]}
        result.append(tag)
    return result


def _merge_history(existing: Any, current: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Overlay mutable current-state fields while retaining unknown snapshots."""
    saved = [dict(value) for value in existing if isinstance(value, Mapping)] if isinstance(existing, list) else []
    by_id = {str(value.get("id")): value for value in saved if value.get("id") is not None}
    ordered = []
    seen: set[str] = set()
    for value in current:
        identity = str(value.get("id"))
        base = by_id.get(identity, {})
        base.update(value)
        ordered.append(base)
        seen.add(identity)
    ordered.extend(value for value in saved if str(value.get("id")) not in seen)
    return ordered


def _only_current(history: list[dict[str, Any]], current_id: str | None) -> list[dict[str, Any]]:
    """Keep immutable history but prevent two current assertions on re-import."""
    for entry in history:
        entry["is_current"] = current_id is not None and str(entry.get("id")) == current_id
    return history


def _current_tags(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A descriptor chain has one current assertion, independent per concept."""
    latest: dict[str, str] = {}
    for entry in history:
        concept = entry.get("concept")
        identity = str(concept.get("stable_concept_id")) if isinstance(concept, Mapping) else ""
        if entry.get("is_current") and identity:
            latest[identity] = str(entry.get("id"))
    for entry in history:
        concept = entry.get("concept")
        identity = str(concept.get("stable_concept_id")) if isinstance(concept, Mapping) else ""
        if identity:
            entry["is_current"] = latest.get(identity) == str(entry.get("id"))
    return history


def _registry_flags(connection: sqlite3.Connection, item_id: str, record: dict[str, Any]) -> list[dict[str, Any]] | None:
    if "registry_roi_flag_events" not in _tables(connection):
        value = record.get("registry_flag_history")
        return value if isinstance(value, list) else None
    rows = connection.execute(
        "SELECT flag_id,item_id,flagged,actor,created_at,notes FROM registry_roi_flag_events WHERE item_id=? ORDER BY sequence", (item_id,)
    ).fetchall()
    return [_row(row) for row in rows]


def synchronize_pelagia_bound_item(
    connection: sqlite3.Connection, prepared: PreparedPelagiaBoundItem, *, action: str,
    actor: str | None = None, details: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Mirror supported post-edit Oracle classification state into its record.

    This must be invoked after the canonical Oracle edit and before the caller
    commits.  It appends an audit event, never replaces unknown record fields,
    and leaves pre-existing historical snapshots in place.
    """
    if prepared.dataset_type != "classification":
        raise RoiArchiveCurationError("Only classification archive reconciliation is supported.")
    record = dict(prepared.record)
    annotations = _merge_history(record.get("annotation_history"), _annotation_history(connection, prepared.item_id))
    reviews = _merge_history(record.get("review_history"), _review_history(connection, prepared.item_id))
    tags = _merge_history(record.get("tag_history"), _descriptor_history(connection, prepared.item_id))
    current_annotation = next((item for item in reversed(annotations) if item.get("is_current")), None)
    current_annotation_id = None if current_annotation is None else str(current_annotation.get("id"))
    _only_current(annotations, current_annotation_id)
    frozen_review = record.get("frozen_review")
    frozen_annotation = record.get("frozen_annotation")
    if isinstance(frozen_review, Mapping) and isinstance(frozen_annotation, Mapping):
        frozen_review_id = str(frozen_review.get("id") or "")
        for review in reviews:
            if str(review.get("id")) == frozen_review_id:
                review.setdefault("reviewed_annotation_id", frozen_annotation.get("id"))
    current_review = next((item for item in reversed(reviews)
                           if str(item.get("reviewed_annotation_id")) == current_annotation_id), None)
    _only_current(reviews, None if current_review is None else str(current_review.get("id")))
    _current_tags(tags)
    record["annotation_history"] = annotations
    record["review_history"] = reviews
    record["tag_history"] = tags
    record["frozen_annotation"] = current_annotation
    record["frozen_review"] = current_review
    record["frozen_tags"] = [tag for tag in tags if tag.get("is_current")]
    flags = _registry_flags(connection, prepared.item_id, record)
    if flags is not None:
        record["registry_flag_history"] = flags
    history = record.get("registry_edit_history")
    edit_history = list(history) if isinstance(history, list) else []
    edit_history.append({
        "schema": "pelagia.registry-edit.v1", "action": action, "actor": actor,
        "created_at": datetime.now(UTC).isoformat(), "details": dict(details or {}),
    })
    record["registry_edit_history"] = edit_history
    record["oracle_item_binding"] = oracle_item_binding_v2(
        connection, prepared.item_id, prepared.dataset_type
    )
    connection.execute(
        "UPDATE pelagia_extension_records SET record_json=? WHERE position=? AND record_type='observation'",
        (json.dumps(record, sort_keys=True, separators=(",", ":"), allow_nan=False), prepared.position),
    )
    return record
