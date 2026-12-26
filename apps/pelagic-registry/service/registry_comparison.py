"""Bounded, disposable exact comparison indexes for Registry datasets.

The cache stores only lookup keys and curation summaries. SQLite datasets remain
authoritative and their semantic fingerprints are checked before every cached
comparison is served.
"""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Any

from oracle_data_contracts.datasets.schema import dataset_fingerprint, read_dataset_info
from registry_sqlite import connect_existing


CACHE_SCHEMA = "pelagic-registry-comparison-cache.v2"
PAGE_LIMIT = 500


class ComparisonError(ValueError):
    pass


def _path(value: str, field: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise ComparisonError(f"{field} is required")
    return Path(value).expanduser().resolve()


def _cache_path(project_path: str) -> Path:
    project = _path(project_path, "project_path")
    if not project.is_dir():
        raise ComparisonError("project_path must be an existing project directory")
    return project / ".pelagic-registry-comparison-cache.sqlite"


def _cache_connection(project_path: str) -> sqlite3.Connection:
    connection = sqlite3.connect(_cache_path(project_path))
    connection.row_factory = sqlite3.Row
    connection.executescript(
        """
        PRAGMA journal_mode=WAL;
        PRAGMA foreign_keys=ON;
        CREATE TABLE IF NOT EXISTS registry_comparison_cache_meta (
            singleton INTEGER PRIMARY KEY CHECK(singleton=1), schema_name TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS registry_comparison_datasets (
            dataset_path TEXT PRIMARY KEY, dataset_id TEXT NOT NULL, fingerprint TEXT NOT NULL,
            file_size INTEGER NOT NULL, modified_ns INTEGER NOT NULL, indexed_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS registry_comparison_items (
            dataset_path TEXT NOT NULL, item_id TEXT NOT NULL, source_identity TEXT,
            content_sha256 TEXT NOT NULL, summary_json TEXT NOT NULL,
            PRIMARY KEY(dataset_path,item_id),
            FOREIGN KEY(dataset_path) REFERENCES registry_comparison_datasets(dataset_path) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS registry_comparison_identity
            ON registry_comparison_items(dataset_path,source_identity) WHERE source_identity IS NOT NULL;
        CREATE INDEX IF NOT EXISTS registry_comparison_digest
            ON registry_comparison_items(dataset_path,content_sha256);
        """
    )
    row = connection.execute(
        "SELECT schema_name FROM registry_comparison_cache_meta WHERE singleton=1"
    ).fetchone()
    if row is None:
        connection.execute(
            "INSERT INTO registry_comparison_cache_meta(singleton,schema_name) VALUES(1,?)",
            (CACHE_SCHEMA,),
        )
    elif row["schema_name"] != CACHE_SCHEMA:
        # This index is disposable. Rebuild rather than serving mixed identity rules.
        connection.execute("DELETE FROM registry_comparison_items")
        connection.execute("DELETE FROM registry_comparison_datasets")
        connection.execute(
            "UPDATE registry_comparison_cache_meta SET schema_name=? WHERE singleton=1",
            (CACHE_SCHEMA,),
        )
        connection.commit()
    return connection


def _dataset_connection(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise ComparisonError(f"Dataset does not exist: {path}")
    connection = connect_existing(path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA trusted_schema=OFF")
    return connection


def _tables(connection: sqlite3.Connection) -> set[str]:
    return {
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_schema WHERE type='table'"
        )
    }


def _extension_identities(connection: sqlite3.Connection) -> dict[str, str]:
    if "pelagia_extension_records" not in _tables(connection):
        return {}
    identities: dict[str, str] = {}
    try:
        records = connection.execute(
            "SELECT record_json FROM pelagia_extension_records WHERE record_type='observation'"
        )
        for row in records:
            record = json.loads(row["record_json"])
            item_id = record.get("oracle_item_id")
            source_id = record.get("source_observation_id")
            if isinstance(item_id, str) and isinstance(source_id, str) and source_id:
                identities[item_id] = source_id
    except (sqlite3.Error, TypeError, ValueError):
        # A malformed preservation extension cannot contribute a match key. The
        # immutable training records remain available through their content hash.
        return {}
    return identities


def _item_rows(
    connection: sqlite3.Connection, info: dict[str, Any]
) -> list[dict[str, Any]]:
    tables = _tables(connection)
    if info["dataset_type"] == "classification":
        task_table, image_column = "classification_items", "image_asset_id"
        annotation_sql = """SELECT annotation.item_id,label.name FROM classification_annotations annotation
            JOIN classification_labels label ON label.label_id=annotation.label_id WHERE annotation.is_current=1"""
    elif info["dataset_type"] == "mask_refinement":
        task_table, image_column = "mask_refinement_items", "image_asset_id"
        annotation_sql = (
            "SELECT item_id,NULL AS name FROM mask_annotations WHERE is_current=1"
        )
    else:
        raise ComparisonError("Dataset type is unsupported for comparison")
    current_labels = {
        row["item_id"]: row["name"] for row in connection.execute(annotation_sql)
    }
    reviews: dict[str, list[str]] = {}
    if (
        "classification_annotation_reviews" in tables
        and info["dataset_type"] == "classification"
    ):
        for row in connection.execute("""SELECT annotation.item_id,review.decision FROM classification_annotation_reviews review
            JOIN classification_annotations annotation ON annotation.annotation_id=review.annotation_id
            WHERE annotation.is_current=1 ORDER BY review.created_at DESC,review.review_id DESC"""):
            reviews.setdefault(row["item_id"], []).append(row["decision"])
    descriptors: dict[str, dict[str, list[str]]] = {}
    if {"descriptor_definitions", "item_descriptor_annotations"} <= tables:
        for row in connection.execute("""SELECT annotation.item_id,definition.scope,definition.name FROM item_descriptor_annotations annotation
            JOIN descriptor_definitions definition ON definition.descriptor_id=annotation.descriptor_id
            WHERE annotation.is_current=1 AND annotation.status='accepted' ORDER BY definition.name"""):
            entry = descriptors.setdefault(row["item_id"], {"target": [], "image": []})
            entry.setdefault(row["scope"], []).append(row["name"])
    evidence: dict[str, int] = {}
    if "model_evidence" in tables:
        evidence = {
            row["item_id"]: int(row["count"])
            for row in connection.execute(
                "SELECT item_id,count(*) AS count FROM model_evidence GROUP BY item_id"
            )
        }
    identities = _extension_identities(connection)
    collections: dict[str, list[str]] = {}
    if {"registry_collections", "registry_collection_members"} <= tables:
        for membership in connection.execute(
            "SELECT item_id,collection_id FROM registry_collection_members ORDER BY collection_id"
        ):
            collections.setdefault(membership["item_id"], []).append(
                membership["collection_id"]
            )
    rows = connection.execute(f"""SELECT item.item_id,item.source_key,item.metadata_json,asset.content_sha256,
        geometry.bbox_x,geometry.bbox_y,geometry.bbox_w,geometry.bbox_h
        FROM dataset_items item JOIN {task_table} task ON task.item_id=item.item_id
        JOIN assets asset ON asset.asset_id=task.{image_column}
        LEFT JOIN item_geometry geometry ON geometry.item_id=item.item_id
        ORDER BY item.item_id""")
    output: list[dict[str, Any]] = []
    for row in rows:
        source_key = (
            row["source_key"]
            if isinstance(row["source_key"], str) and row["source_key"]
            else None
        )
        # Filenames/source keys are descriptive import metadata, never a
        # cross-dataset identity.  Only preserved observation UUIDs are stable.
        source_identity = identities.get(row["item_id"])
        output.append(
            {
                "item_id": row["item_id"],
                "source_identity": source_identity,
                "identity_kind": "pelagia_observation"
                if row["item_id"] in identities
                else None,
                "content_sha256": row["content_sha256"],
                "source_key": source_key,
                "metadata": json.loads(row["metadata_json"]),
                "label": current_labels.get(row["item_id"]),
                "reviews": reviews.get(row["item_id"], []),
                "descriptors": descriptors.get(
                    row["item_id"], {"target": [], "image": []}
                ),
                "geometry": {
                    key: row[key] for key in ("bbox_x", "bbox_y", "bbox_w", "bbox_h")
                },
                "mask": None,
                "evidence_count": evidence.get(row["item_id"], 0),
                "collection_ids": collections.get(row["item_id"], []),
            }
        )
    return output


def ensure_index(project_path: str, dataset_path: str) -> dict[str, Any]:
    """Refresh an index entry only when size, mtime, and semantic fingerprint agree."""
    path = _path(dataset_path, "dataset path")
    stat = path.stat()
    source = _dataset_connection(path)
    try:
        info = read_dataset_info(source)
        fingerprint = dataset_fingerprint(source)
        rows = _item_rows(source, info)
    finally:
        source.close()
    cache = _cache_connection(project_path)
    try:
        current = cache.execute(
            "SELECT fingerprint,file_size,modified_ns FROM registry_comparison_datasets WHERE dataset_path=?",
            (str(path),),
        ).fetchone()
        fresh = current is not None and tuple(current) == (
            fingerprint,
            stat.st_size,
            stat.st_mtime_ns,
        )
        if not fresh:
            cache.execute(
                "DELETE FROM registry_comparison_datasets WHERE dataset_path=?",
                (str(path),),
            )
            cache.execute(
                "INSERT INTO registry_comparison_datasets(dataset_path,dataset_id,fingerprint,file_size,modified_ns,indexed_at) VALUES(?,?,?,?,?,datetime('now'))",
                (
                    str(path),
                    info["dataset_id"],
                    fingerprint,
                    stat.st_size,
                    stat.st_mtime_ns,
                ),
            )
            cache.executemany(
                "INSERT INTO registry_comparison_items(dataset_path,item_id,source_identity,content_sha256,summary_json) VALUES(?,?,?,?,?)",
                [
                    (
                        str(path),
                        row["item_id"],
                        row["source_identity"],
                        row["content_sha256"],
                        json.dumps(row, sort_keys=True, separators=(",", ":")),
                    )
                    for row in rows
                ],
            )
            cache.commit()
        return {
            "dataset_path": str(path),
            "dataset_id": info["dataset_id"],
            "fingerprint": fingerprint,
            "item_count": len(rows),
            "cache_refreshed": not fresh,
        }
    finally:
        cache.close()


def _diff(a: dict[str, Any], b: dict[str, Any]) -> dict[str, dict[str, Any]]:
    fields = (
        "label",
        "reviews",
        "descriptors",
        "mask",
        "evidence_count",
        "metadata",
        "geometry",
    )
    return {
        field: {"a": a.get(field), "b": b.get(field)}
        for field in fields
        if a.get(field) != b.get(field)
    }


def _scoped(rows: list[sqlite3.Row], collection_id: Any) -> list[sqlite3.Row]:
    """Filter against authoritative collection membership without treating a name as identity."""
    if collection_id is None:
        return rows
    wanted = str(collection_id)
    return [
        row
        for row in rows
        if wanted in (json.loads(row["summary_json"]).get("collection_ids") or [])
    ]


def compare(params: dict[str, Any]) -> dict[str, Any]:
    """Return one bounded exact comparison page.

    RPC params are `project_path`, `path` for A, `source_path` for B, optional
    `filter` in `all|a_only|b_only|shared|conflicts`, and `limit`/`offset`.
    """
    project_path, a_path, b_path = (
        str(params[key]) for key in ("project_path", "path", "source_path")
    )
    if Path(a_path).resolve() == Path(b_path).resolve():
        raise ComparisonError("Choose two distinct datasets to compare")
    a_index, b_index = (
        ensure_index(project_path, a_path),
        ensure_index(project_path, b_path),
    )
    page_filter = str(params.get("filter", "all"))
    if page_filter not in {"all", "a_only", "b_only", "shared", "conflicts"}:
        raise ComparisonError(
            "filter must be all, a_only, b_only, shared, or conflicts"
        )
    limit = min(max(int(params.get("limit", 100)), 1), PAGE_LIMIT)
    offset = max(int(params.get("offset", 0)), 0)
    cache = _cache_connection(project_path)
    try:
        a_rows = cache.execute(
            "SELECT item_id,source_identity,content_sha256,summary_json FROM registry_comparison_items WHERE dataset_path=? ORDER BY item_id",
            (a_index["dataset_path"],),
        ).fetchall()
        b_rows = cache.execute(
            "SELECT item_id,source_identity,content_sha256,summary_json FROM registry_comparison_items WHERE dataset_path=? ORDER BY item_id",
            (b_index["dataset_path"],),
        ).fetchall()
    finally:
        cache.close()
    a_rows = _scoped(a_rows, params.get("a_collection_id"))
    b_rows = _scoped(b_rows, params.get("b_collection_id"))
    b_by_identity: dict[str, list[sqlite3.Row]] = {}
    b_by_digest: dict[str, list[sqlite3.Row]] = {}
    a_by_identity: dict[str, list[sqlite3.Row]] = {}
    a_by_digest: dict[str, list[sqlite3.Row]] = {}
    for row in b_rows:
        if row["source_identity"]:
            b_by_identity.setdefault(row["source_identity"], []).append(row)
        b_by_digest.setdefault(row["content_sha256"], []).append(row)
    for row in a_rows:
        if row["source_identity"]:
            a_by_identity.setdefault(row["source_identity"], []).append(row)
        a_by_digest.setdefault(row["content_sha256"], []).append(row)
    matched_b: set[str] = set()
    records: list[dict[str, Any]] = []
    for row in a_rows:
        matches = (
            list(b_by_identity.get(row["source_identity"], []))
            if row["source_identity"]
            else []
        )
        reason = "preserved_observation_id" if matches else "content_sha256"
        if not matches and a_index["dataset_id"] == b_index["dataset_id"]:
            candidate = [
                entry for entry in b_rows if entry["item_id"] == row["item_id"]
            ]
            if candidate:
                matches, reason = candidate, "dataset_lineage_item_id"
        if not matches:
            matches = b_by_digest.get(row["content_sha256"], [])
        a_summary = json.loads(row["summary_json"])
        if not matches:
            records.append(
                {
                    "status": "a_only",
                    "a_item_id": row["item_id"],
                    "match_reason": None,
                    "ambiguous": False,
                }
            )
            continue
        matched_b.update(candidate["item_id"] for candidate in matches)
        reciprocal = (
            a_by_identity.get(row["source_identity"], [])
            if reason == "preserved_observation_id"
            else a_by_digest.get(row["content_sha256"], [])
        )
        ambiguous = len(matches) != 1 or len(reciprocal) != 1
        differences = (
            _diff(a_summary, json.loads(matches[0]["summary_json"]))
            if len(matches) == 1
            else {}
        )
        if (
            reason == "preserved_observation_id"
            and len(matches) == 1
            and row["content_sha256"] != matches[0]["content_sha256"]
        ):
            differences["content_sha256"] = {
                "a": row["content_sha256"],
                "b": matches[0]["content_sha256"],
            }
        records.append(
            {
                "status": "conflicts" if differences or ambiguous else "shared",
                "a_item_id": row["item_id"],
                "b_item_ids": [candidate["item_id"] for candidate in matches],
                "match_reason": reason,
                "ambiguous": ambiguous,
                "differences": differences,
            }
        )
    records.extend(
        {
            "status": "b_only",
            "b_item_id": row["item_id"],
            "match_reason": None,
            "ambiguous": False,
        }
        for row in b_rows
        if row["item_id"] not in matched_b
    )
    if page_filter != "all":
        records = [record for record in records if record["status"] == page_filter]
    return {
        "schema": CACHE_SCHEMA,
        "a": a_index,
        "b": b_index,
        "filter": page_filter,
        "total": len(records),
        "offset": offset,
        "limit": limit,
        "items": records[offset : offset + limit],
    }


def comparison_detail(params: dict[str, Any]) -> dict[str, Any]:
    """Return type-safe full summaries for one A item and its selected B item."""
    result = compare({**params, "filter": "all", "limit": PAGE_LIMIT, "offset": 0})
    a_item_id, b_item_id = str(params["a_item_id"]), str(params["b_item_id"])
    cache = _cache_connection(str(params["project_path"]))
    try:
        a = cache.execute(
            "SELECT summary_json FROM registry_comparison_items WHERE dataset_path=? AND item_id=?",
            (result["a"]["dataset_path"], a_item_id),
        ).fetchone()
        b = cache.execute(
            "SELECT summary_json FROM registry_comparison_items WHERE dataset_path=? AND item_id=?",
            (result["b"]["dataset_path"], b_item_id),
        ).fetchone()
    finally:
        cache.close()
    if a is None or b is None:
        raise ComparisonError("The selected comparison item is unavailable")
    a_summary, b_summary = json.loads(a["summary_json"]), json.loads(b["summary_json"])
    return {"a": a_summary, "b": b_summary, "differences": _diff(a_summary, b_summary)}
