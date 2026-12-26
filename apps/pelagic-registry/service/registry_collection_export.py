"""Fail-closed, lossless native-V1 collection subset export."""

from __future__ import annotations

import os
import json
import sqlite3
import tempfile
import uuid
from pathlib import Path
from typing import Any

from oracle_data_contracts.datasets import (
    dataset_fingerprint,
    read_dataset_info,
    validate_database,
)
from oracle_data_contracts.datasets.schema import utc_now
from registry_sqlite import connect_existing


class RegistryCollectionExportError(ValueError):
    pass


_KNOWN_TABLES = {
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
    "registry_collections",
    "registry_collection_members",
    "registry_collection_events",
    "registry_roi_flag_events",
    "registry_document_revisions",
    "registry_selection_snapshots",
    "registry_selection_snapshot_items",
}


def _tables(connection: sqlite3.Connection) -> set[str]:
    return {
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_schema WHERE type='table'"
        )
    }


def assert_projectable(
    connection: sqlite3.Connection, *, operation: str = "subset", known_history: frozenset[str] = frozenset()
) -> set[str]:
    tables = _tables(connection)
    if any(name.startswith("pelagia_extension_") for name in tables):
        raise RegistryCollectionExportError(
            "Pelagia-bound archives cannot yet be subset safely because extension ownership is not projectable"
        )
    for table in sorted(tables - _KNOWN_TABLES - known_history):
        if connection.execute(
            f'SELECT 1 FROM "{table.replace(chr(34), chr(34) * 2)}" LIMIT 1'
        ).fetchone():
            raise RegistryCollectionExportError(
                f"Cannot {operation} database with unknown populated table {table!r}; export preservation instead"
            )
    return tables


def export_collection_subset(
    source_path: str | Path,
    destination: str | Path,
    *,
    collection_id: str | None = None,
    selection_token: str | None = None,
    explicit_item_ids: list[str] | None = None,
    expected_fingerprint: str | None = None,
) -> dict[str, Any]:
    """Export exact collection membership while retaining all selected ROI history.

    The result is a SQLite backup projection: payload bytes, annotation/review,
    descriptor, taxonomy, inference, and metadata rows for retained ROIs are
    never reconstructed or re-encoded.  Unsupported bound/unknown ownership
    fails before an output is published.
    """
    source, output = (
        Path(source_path).expanduser().resolve(),
        Path(destination).expanduser().resolve(),
    )
    if not source.is_file():
        raise FileNotFoundError(source)
    if source == output:
        raise RegistryCollectionExportError("Destination must differ from source")
    if output.exists():
        raise FileExistsError(output)
    if sum(map(bool, (collection_id, selection_token, explicit_item_ids))) != 1:
        raise RegistryCollectionExportError(
            "Choose one collection or ROI selection to export"
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    with connect_existing(source) as origin:
        origin.row_factory = sqlite3.Row
        origin.execute("BEGIN")
        report = validate_database(origin)
        if not report["valid"]:
            raise RegistryCollectionExportError(
                "Cannot export invalid dataset: " + "; ".join(report["errors"])
            )
        assert_projectable(origin)
        info, fingerprint = read_dataset_info(origin), dataset_fingerprint(origin)
        if info["lifecycle"] != "working":
            raise RegistryCollectionExportError(
                "Fork the frozen dataset before exporting a subset"
            )
        if expected_fingerprint is not None and expected_fingerprint != fingerprint:
            raise RegistryCollectionExportError(
                "Dataset changed since collection selection; refresh and retry"
            )
        if selection_token:
            from registry_views import resolve_selection_snapshot

            item_ids = resolve_selection_snapshot(
                origin, selection_token, require_current=True
            )["item_ids"]
        elif explicit_item_ids:
            item_ids = list(dict.fromkeys(explicit_item_ids))
            for item_id in item_ids:
                if (
                    origin.execute(
                        "SELECT 1 FROM dataset_items WHERE item_id=?", (item_id,)
                    ).fetchone()
                    is None
                ):
                    raise RegistryCollectionExportError(
                        "One or more selected ROIs are unavailable"
                    )
        else:
            collection = origin.execute(
                "SELECT * FROM registry_collections WHERE collection_id=?",
                (collection_id,),
            ).fetchone()
            if collection is None or collection["dataset_id"] != info["dataset_id"]:
                raise RegistryCollectionExportError(
                    "Collection does not belong to this dataset"
                )
            item_ids = [
                str(row[0])
                for row in origin.execute(
                    "SELECT item_id FROM registry_collection_members WHERE collection_id=? ORDER BY position,item_id",
                    (collection_id,),
                )
            ]
        if not item_ids:
            raise RegistryCollectionExportError("Collection has no ROIs to export")
        directory = Path(tempfile.mkdtemp(prefix=f".{output.name}.", dir=output.parent))
        staged = directory / output.name
        try:
            with sqlite3.connect(staged) as target:
                origin.backup(target)
            with sqlite3.connect(staged) as target:
                target.execute("PRAGMA foreign_keys=ON")
                target.execute(
                    "CREATE TEMP TABLE registry_export_items(item_id TEXT PRIMARY KEY)"
                )
                target.executemany(
                    "INSERT INTO registry_export_items VALUES (?)",
                    [(item_id,) for item_id in item_ids],
                )
                target.execute("DROP TABLE IF EXISTS registry_selection_snapshot_items")
                target.execute("DROP TABLE IF EXISTS registry_selection_snapshots")
                # Registry additions do not declare cascading FKs so remove
                # associations first; their durable event history remains.
                if "registry_collection_members" in _tables(target):
                    target.execute(
                        "DELETE FROM registry_collection_members WHERE item_id NOT IN (SELECT item_id FROM registry_export_items)",
                    )
                if "registry_roi_flag_events" in _tables(target):
                    target.execute(
                        "DELETE FROM registry_roi_flag_events WHERE item_id NOT IN (SELECT item_id FROM registry_export_items)",
                    )
                target.execute(
                    "DELETE FROM dataset_items WHERE item_id NOT IN (SELECT item_id FROM registry_export_items)",
                )
                if info["dataset_type"] == "classification":
                    target.execute("""DELETE FROM assets WHERE asset_id NOT IN
                        (SELECT image_asset_id FROM classification_items)""")
                else:
                    target.execute("""DELETE FROM assets WHERE asset_id NOT IN
                        (SELECT image_asset_id FROM mask_refinement_items UNION
                         SELECT candidate_mask_asset_id FROM mask_refinement_items WHERE candidate_mask_asset_id IS NOT NULL UNION
                         SELECT mask_asset_id FROM mask_annotations)""")
                violations = target.execute("PRAGMA foreign_key_check").fetchall()
                if violations:
                    raise RegistryCollectionExportError(
                        f"Subset has {len(violations)} foreign-key violation(s)"
                    )
                revision_id = str(uuid.uuid4())
                now = utc_now()
                target.execute(
                    "UPDATE dataset SET revision_id=?,parent_revision_id=?,updated_at=? WHERE singleton=1",
                    (revision_id, info["revision_id"], now),
                )
                target.execute(
                    """INSERT INTO dataset_events(event_id,dataset_id,revision_id,event_type,created_at,details_json)
                    VALUES (?,?,?,'pelagic_registry.collection_exported',?,?)""",
                    (
                        str(uuid.uuid4()),
                        info["dataset_id"],
                        revision_id,
                        now,
                        json.dumps(
                            {
                                "collection_id": collection_id,
                                "selection_token": selection_token,
                                "item_count": len(item_ids),
                                "source_fingerprint": fingerprint,
                            },
                            sort_keys=True,
                        ),
                    ),
                )
                target.commit()
                result_report = validate_database(target)
                if not result_report["valid"]:
                    raise RegistryCollectionExportError(
                        "Subset validation failed: "
                        + "; ".join(result_report["errors"])
                    )
                result_fingerprint = dataset_fingerprint(target)
            try:
                os.link(staged, output)
            except FileExistsError:
                raise FileExistsError(output) from None
        finally:
            staged.unlink(missing_ok=True)
            directory.rmdir()
    return {
        "source": str(source),
        "path": str(output),
        "collection_id": collection_id,
        "item_count": len(item_ids),
        "source_fingerprint": fingerprint,
        "fingerprint": result_fingerprint,
        "dataset_type": info["dataset_type"],
        "history": "retained for exported ROIs; source-wide provenance remains in dataset events",
    }
