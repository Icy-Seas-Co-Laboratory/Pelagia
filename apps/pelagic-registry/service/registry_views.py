"""Saved Registry views and reproducible all-matching selection snapshots."""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from oracle_data_contracts.datasets import dataset_fingerprint, read_dataset_info
from oracle_data_contracts.datasets.schema import utc_now


class RegistryViewError(ValueError):
    pass


_SORTS = {
    "dataset_order": "i.rowid ASC",
    "area_asc": "(g.bbox_w * g.bbox_h) ASC NULLS LAST,i.item_id",
    "confidence_asc": "score ASC NULLS LAST,i.item_id",
    "random": "score ASC,i.item_id",
    "mean_gray_asc": "score ASC NULLS LAST,i.item_id",
    "mean_gray_desc": "score DESC NULLS LAST,i.item_id",
    "bytes_asc": "score ASC NULLS LAST,i.item_id",
    "bytes_desc": "score DESC NULLS LAST,i.item_id",
    "updated_desc": "i.updated_at DESC,i.item_id",
    "updated_asc": "i.updated_at,i.item_id",
    "created_desc": "i.created_at DESC,i.item_id",
    "source_key_asc": "coalesce(i.source_key,''),i.item_id",
    "item_id_asc": "i.item_id",
    "area_desc": "(g.bbox_w * g.bbox_h) DESC NULLS LAST,i.item_id",
    "confidence_desc": "score DESC NULLS LAST,i.item_id",
    "prototype_desc": "score DESC NULLS LAST,i.item_id",
}


def _project_database(project_path: str | Path) -> Path:
    project = Path(project_path).expanduser().resolve()
    if not project.is_dir():
        raise RegistryViewError("Project directory does not exist")
    return project / "pelagic-registry-views.sqlite"


def _ensure_view_schema(connection: sqlite3.Connection) -> None:
    connection.execute("""CREATE TABLE IF NOT EXISTS saved_views (
        view_id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL, name TEXT NOT NULL COLLATE NOCASE,
        query_json TEXT NOT NULL, sort_key TEXT NOT NULL, layout_json TEXT NOT NULL,
        columns_json TEXT NOT NULL, collection_id TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
        UNIQUE(dataset_id,name))""")


def list_saved_views(project_path: str | Path, dataset_id: str) -> list[dict[str, Any]]:
    path = _project_database(project_path)
    if not path.exists():
        return []
    with sqlite3.connect(path) as connection:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_schema WHERE type='table'"
            )
        }
        if "saved_views" not in tables:
            return []
        return [
            {
                "view_id": row[0],
                "name": row[1],
                "query": json.loads(row[2]),
                "sort": row[3],
                "layout": json.loads(row[4]),
                "columns": json.loads(row[5]),
                "collection_id": row[6],
                "created_at": row[7],
                "updated_at": row[8],
            }
            for row in connection.execute(
                "SELECT view_id,name,query_json,sort_key,layout_json,columns_json,collection_id,created_at,updated_at FROM saved_views WHERE dataset_id=? ORDER BY name",
                (dataset_id,),
            )
        ]


def save_view(
    project_path: str | Path,
    dataset_id: str,
    *,
    name: str,
    query: dict[str, Any] | None = None,
    sort: str = "updated_desc",
    layout: dict[str, Any] | None = None,
    columns: list[str] | None = None,
    collection_id: str | None = None,
    view_id: str | None = None,
) -> dict[str, Any]:
    if sort not in _SORTS:
        raise RegistryViewError("Unsupported saved-view sort")
    if not str(name).strip():
        raise RegistryViewError("Saved view name is required")
    if (
        not isinstance(query or {}, dict)
        or not isinstance(layout or {}, dict)
        or not isinstance(columns or [], list)
    ):
        raise RegistryViewError("View query/layout/columns have invalid types")
    path, now, identifier = (
        _project_database(project_path),
        utc_now(),
        view_id or str(uuid.uuid4()),
    )
    with sqlite3.connect(path) as connection:
        _ensure_view_schema(connection)
        try:
            connection.execute(
                """INSERT INTO saved_views(view_id,dataset_id,name,query_json,sort_key,layout_json,columns_json,collection_id,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(view_id) DO UPDATE SET
                name=excluded.name,query_json=excluded.query_json,sort_key=excluded.sort_key,layout_json=excluded.layout_json,
                columns_json=excluded.columns_json,collection_id=excluded.collection_id,updated_at=excluded.updated_at""",
                (
                    identifier,
                    dataset_id,
                    str(name).strip(),
                    json.dumps(query or {}, sort_keys=True),
                    sort,
                    json.dumps(layout or {}, sort_keys=True),
                    json.dumps(columns or []),
                    collection_id,
                    now,
                    now,
                ),
            )
            connection.commit()
        except sqlite3.IntegrityError as exc:
            raise RegistryViewError(
                "A saved view with this name already exists"
            ) from exc
    return {"view_id": identifier, "name": str(name).strip(), "updated_at": now}


def _edit_fingerprint(connection: sqlite3.Connection) -> str:
    info = read_dataset_info(connection)
    events = connection.execute(
        "SELECT count(*),coalesce(max(created_at),'') FROM dataset_events"
    ).fetchone()
    item_versions = [
        tuple(row)
        for row in connection.execute(
            "SELECT item_id,updated_at FROM dataset_items ORDER BY item_id"
        )
    ]
    raw = json.dumps(
        [
            info["dataset_id"],
            info["revision_id"],
            dataset_fingerprint(connection),
            *events,
            item_versions,
        ],
        separators=(",", ":"),
    )
    return hashlib.sha256(raw.encode()).hexdigest()


def _query(
    connection: sqlite3.Connection,
    filters: dict[str, Any] | None,
    sort: str,
    *,
    limit: int | None = None,
    offset: int = 0,
    count: bool = False,
) -> list[sqlite3.Row]:
    filters = filters or {}
    if not isinstance(filters, dict):
        raise RegistryViewError("Filters must be an object")
    if sort not in _SORTS:
        raise RegistryViewError("Unsupported sort")
    clauses, values = [], []
    tables = {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_schema WHERE type='table'"
        )
    }
    if filters.get("collection_id"):
        if "registry_collection_members" not in tables:
            clauses.append("0")
        else:
            clauses.append(
                "EXISTS (SELECT 1 FROM registry_collection_members cm WHERE cm.collection_id=? AND cm.item_id=i.item_id)"
            )
            values.append(str(filters["collection_id"]))
    has_classification = {
        "classification_labels",
        "classification_annotations",
    } <= tables
    if filters.get("label") and not has_classification:
        clauses.append("0")
    elif filters.get("label"):
        clauses.append(
            "EXISTS (SELECT 1 FROM classification_annotations ca JOIN classification_labels cl ON cl.label_id=ca.label_id WHERE ca.item_id=i.item_id AND ca.is_current=1 AND (cl.label_id=? OR cl.name=?))"
        )
        values += [str(filters["label"]), str(filters["label"])]
    if filters.get("label_path"):
        label_path = filters["label_path"]
        if not isinstance(label_path, str):
            raise RegistryViewError("Taxonomy path must be text")
        if not has_classification:
            clauses.append("0")
        else:

            def taxonomy_path(name: str) -> str:
                return " ".join(re.split(r"[_\s]+", name.strip().casefold()))

            connection.create_function(
                "registry_taxonomy_path", 1, taxonomy_path, deterministic=True
            )
            path = taxonomy_path(label_path)
            clauses.append("""EXISTS (SELECT 1 FROM classification_annotations ca
                JOIN classification_labels cl ON cl.label_id=ca.label_id
                WHERE ca.item_id=i.item_id AND ca.is_current=1 AND
                (registry_taxonomy_path(cl.name)=? OR substr(registry_taxonomy_path(cl.name),1,length(?)+1)=? || ' '))""")
            values.extend([path, path, path])
    if filters.get("text"):
        terms = [
            "i.item_id LIKE ?",
            "coalesce(i.source_key,'') LIKE ?",
            "i.metadata_json LIKE ?",
        ]
        if has_classification:
            terms.append("""EXISTS(SELECT 1 FROM classification_annotations a JOIN classification_labels l ON l.label_id=a.label_id
                    WHERE a.item_id=i.item_id AND a.is_current=1 AND l.name LIKE ?)""")
        if {"item_descriptor_annotations", "descriptor_definitions"} <= tables:
            terms.append("""EXISTS(SELECT 1 FROM item_descriptor_annotations a JOIN descriptor_definitions d ON d.descriptor_id=a.descriptor_id
                      WHERE a.item_id=i.item_id AND a.is_current=1 AND a.status='accepted' AND d.name LIKE ?)""")
        clauses.append(f"({' OR '.join(terms)})")
        escaped = (
            str(filters["text"])
            .replace("!", "!!")
            .replace("%", "!%")
            .replace("_", "!_")
        )
        clauses[-1] = clauses[-1].replace("LIKE ?", "LIKE ? ESCAPE '!'")
        values += [f"%{escaped}%"] * len(terms)
    if filters.get("review") and not has_classification:
        clauses.append("0")
    elif filters.get("review") == "unreviewed":
        clauses.append("""NOT EXISTS (SELECT 1 FROM classification_annotations ca
            JOIN classification_annotation_reviews cr ON cr.annotation_id=ca.annotation_id
            WHERE ca.item_id=i.item_id AND ca.is_current=1)""")
    elif filters.get("review"):
        clauses.append(
            "EXISTS (SELECT 1 FROM classification_annotations ca JOIN classification_annotation_reviews cr ON cr.annotation_id=ca.annotation_id WHERE ca.item_id=i.item_id AND ca.is_current=1 AND cr.review_id=(SELECT r.review_id FROM classification_annotation_reviews r WHERE r.annotation_id=ca.annotation_id ORDER BY r.created_at DESC,r.review_id DESC LIMIT 1) AND cr.decision=?)"
        )
        values.append(str(filters["review"]))
    if (
        filters.get("descriptor")
        and not {"item_descriptor_annotations", "descriptor_definitions"} <= tables
    ):
        clauses.append("0")
    elif filters.get("descriptor"):
        clauses.append(
            "EXISTS (SELECT 1 FROM item_descriptor_annotations da JOIN descriptor_definitions dd ON dd.descriptor_id=da.descriptor_id WHERE da.item_id=i.item_id AND da.is_current=1 AND da.status='accepted' AND (dd.descriptor_id=? OR dd.name=? COLLATE NOCASE))"
        )
        values += [str(filters["descriptor"]), str(filters["descriptor"])]
    run_id = filters.get("model_run")
    has_evidence_table = "model_evidence" in tables
    evidence_filter = filters.get("evidence")
    if evidence_filter in {"present", "absent", "conflict"} or run_id:
        if has_evidence_table:
            run_condition = " AND e.inference_run_id=?" if run_id else ""
            if evidence_filter == "conflict":
                clause = f"""(SELECT count(DISTINCT lower(l.name)) FROM model_evidence e
                    JOIN inference_runs r USING(inference_run_id)
                    JOIN annotation_labels l ON l.label_id=e.predicted_label_id
                    WHERE e.item_id=i.item_id AND r.status='complete'{run_condition}) > 1"""
            else:
                exists = f"EXISTS (SELECT 1 FROM model_evidence e WHERE e.item_id=i.item_id{run_condition})"
                clause = f"NOT {exists}" if evidence_filter == "absent" else exists
            clauses.append(clause)
            if run_id:
                values.append(str(run_id))
        elif evidence_filter != "absent":
            clauses.append("0")
    if isinstance(filters.get("flagged"), bool):
        # Missing flag table means every item is unflagged.
        if "registry_roi_flag_events" not in tables:
            if filters["flagged"]:
                clauses.append("0")
        else:
            clauses.append(
                "coalesce((SELECT flagged FROM registry_roi_flag_events f WHERE f.item_id=i.item_id ORDER BY sequence DESC LIMIT 1),0)=?"
            )
            values.append(int(bool(filters["flagged"])))
    geometry_needed = False
    for key, column, comparator in (
        ("min_width", "g.bbox_w", ">="),
        ("max_width", "g.bbox_w", "<="),
        ("min_height", "g.bbox_h", ">="),
        ("max_height", "g.bbox_h", "<="),
    ):
        if filters.get(key) not in (None, ""):
            geometry_needed = True
            clauses.append(f"{column}{comparator}?")
            number = float(filters[key])
            if not math.isfinite(number) or number < 0:
                raise RegistryViewError(
                    "ROI dimensions must be finite non-negative numbers"
                )
            values.append(number)
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    if count:
        geometry = " LEFT JOIN item_geometry g ON g.item_id=i.item_id" if geometry_needed else ""
        return list(
            connection.execute(
                f"SELECT count(*) FROM dataset_items i{geometry}{where}",
                values,
            )
        )
    score = ""
    if sort in {"confidence_desc", "confidence_asc", "prototype_desc"}:
        score = ",NULL AS score"
        if has_evidence_table:
            from registry_evidence import PROTOTYPE_SCORE

            metric = (
                "e.prediction_confidence"
                if sort in {"confidence_desc", "confidence_asc"}
                else PROTOTYPE_SCORE
            )
            run_condition = " AND e.inference_run_id=?" if run_id else ""
            score = f""",(SELECT max(CASE WHEN typeof({metric}) IN ('integer','real') THEN {metric} END)
                FROM model_evidence e JOIN inference_runs r USING(inference_run_id)
                WHERE e.item_id=i.item_id AND r.status='complete'{run_condition}) AS score"""
            if run_id:
                values.insert(0, str(run_id))
    assets = ""
    if sort == "random":
        # Evaluate a deterministic rank for each matching item before pagination.
        # A fresh seed is chosen only when the user reshuffles.
        connection.create_function(
            "registry_random_rank",
            2,
            lambda seed, item_id: hashlib.blake2b(
                f"{seed}:{item_id}".encode(), digest_size=8
            ).hexdigest(),
            deterministic=True,
        )
        score = ",registry_random_rank(?,i.item_id) AS score"
        values.insert(0, str(filters.get("random_seed") or "registry")[:100])
    elif sort in {"bytes_asc", "bytes_desc", "mean_gray_asc", "mean_gray_desc"}:
        task_table = (
            "classification_items" if has_classification else "mask_refinement_items"
        )
        assets = f" JOIN {task_table} task ON task.item_id=i.item_id JOIN assets a ON a.asset_id=task.image_asset_id"
        if sort.startswith("bytes_"):
            score = ",length(a.payload) AS score"
        else:
            from registry_image_order import mean_grayscale

            connection.create_function(
                "registry_mean_gray", 6, mean_grayscale, deterministic=True
            )
            score = """,registry_mean_gray(a.content_sha256,
                CASE WHEN length(a.payload)<=33554432 THEN a.payload END,
                a.encoding,a.shape_json,a.dtype,a.metadata_json) AS score"""
    sql = f"SELECT i.item_id,i.source_key,i.metadata_json,i.created_at,i.updated_at,g.bbox_w,g.bbox_h{score} FROM dataset_items i LEFT JOIN item_geometry g ON g.item_id=i.item_id{assets}{where} ORDER BY {_SORTS[sort]}"
    if limit is not None:
        sql += " LIMIT ? OFFSET ?"
        values += [max(1, min(int(limit), 1000)), max(0, int(offset))]
    return list(connection.execute(sql, values))


def query_items(
    connection: sqlite3.Connection,
    *,
    filters: dict[str, Any] | None = None,
    sort: str = "updated_desc",
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    rows = _query(connection, filters, sort, limit=limit, offset=offset)
    return {
        "items": [dict(row) for row in rows],
        "filters": filters or {},
        "sort": sort,
        "offset": offset,
        "total": int(_query(connection, filters, sort, count=True)[0][0]),
    }


def matching_item_ids(
    connection: sqlite3.Connection, filters: dict[str, Any], sort: str
) -> list[str]:
    return [row["item_id"] for row in _query(connection, filters, sort)]


def ensure_selection_schema(connection: sqlite3.Connection) -> None:
    connection.execute("""CREATE TABLE IF NOT EXISTS registry_selection_snapshots (
        selection_token TEXT PRIMARY KEY,dataset_id TEXT NOT NULL,revision_id TEXT NOT NULL,edit_fingerprint TEXT NOT NULL,
        query_json TEXT NOT NULL,sort_key TEXT NOT NULL,created_at TEXT NOT NULL,item_count INTEGER NOT NULL)""")
    connection.execute("""CREATE TABLE IF NOT EXISTS registry_selection_snapshot_items (
        selection_token TEXT NOT NULL REFERENCES registry_selection_snapshots(selection_token) ON DELETE CASCADE,
        ordinal INTEGER NOT NULL,item_id TEXT NOT NULL REFERENCES dataset_items(item_id),PRIMARY KEY(selection_token,ordinal),UNIQUE(selection_token,item_id))""")


def create_selection_snapshot(
    connection: sqlite3.Connection,
    *,
    filters: dict[str, Any] | None = None,
    sort: str = "updated_desc",
    expected_edit_fingerprint: str | None = None,
) -> dict[str, Any]:
    """Freeze every matching item id; callers must act on this token, not a cache."""
    before = _edit_fingerprint(connection)
    if expected_edit_fingerprint is not None and before != expected_edit_fingerprint:
        raise RegistryViewError("Dataset changed since this query was evaluated")
    rows = _query(connection, filters, sort)
    info, token = read_dataset_info(connection), str(uuid.uuid4())
    connection.execute("SAVEPOINT registry_selection")
    try:
        ensure_selection_schema(connection)
        connection.execute(
            "INSERT INTO registry_selection_snapshots VALUES (?,?,?,?,?,?,?,?)",
            (
                token,
                info["dataset_id"],
                info["revision_id"],
                before,
                json.dumps(filters or {}, sort_keys=True),
                sort,
                utc_now(),
                len(rows),
            ),
        )
        connection.executemany(
            "INSERT INTO registry_selection_snapshot_items(selection_token,ordinal,item_id) VALUES (?,?,?)",
            [(token, index, row["item_id"]) for index, row in enumerate(rows)],
        )
        connection.execute("RELEASE SAVEPOINT registry_selection")
    except Exception:
        connection.execute("ROLLBACK TO SAVEPOINT registry_selection")
        connection.execute("RELEASE SAVEPOINT registry_selection")
        raise
    return {
        "selection_token": token,
        "dataset_id": info["dataset_id"],
        "revision_id": info["revision_id"],
        "edit_fingerprint": before,
        "item_count": len(rows),
        "item_ids": [row["item_id"] for row in rows],
    }


def resolve_selection_snapshot(
    connection: sqlite3.Connection, token: str, *, require_current: bool = False
) -> dict[str, Any]:
    row = connection.execute(
        "SELECT * FROM registry_selection_snapshots WHERE selection_token=?", (token,)
    ).fetchone()
    if row is None:
        raise RegistryViewError("Selection snapshot does not exist")
    current = _edit_fingerprint(connection)
    if require_current and current != row["edit_fingerprint"]:
        raise RegistryViewError(
            "Selection snapshot is stale; recreate it before editing"
        )
    ids = [
        item[0]
        for item in connection.execute(
            "SELECT item_id FROM registry_selection_snapshot_items WHERE selection_token=? ORDER BY ordinal",
            (token,),
        )
    ]
    return {
        "selection_token": token,
        "dataset_id": row["dataset_id"],
        "revision_id": row["revision_id"],
        "edit_fingerprint": row["edit_fingerprint"],
        "current": current == row["edit_fingerprint"],
        "item_ids": ids,
    }
