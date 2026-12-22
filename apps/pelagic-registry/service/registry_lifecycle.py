"""Safe, file-oriented dataset lifecycle operations for Pelagic Registry.

The Oracle Builder contract owns the detailed lifecycle mutations.  This
adapter adds the Registry guarantees that matter for a local desktop app:
preflight before any output is created, an immutable source, and publication
of a fully validated staging file only when the requested destination is new.
"""

from __future__ import annotations

import os
import json
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

from oracle_data_contracts.datasets import (
    dataset_fingerprint,
    read_dataset_info,
    restore_workspace_snapshot,
    save_checkpoint,
    validate_database,
)


class RegistryLifecycleError(ValueError):
    """A requested Registry lifecycle transition is not safe to perform."""


def _resolved(value: str | Path) -> Path:
    return Path(value).expanduser().resolve()


def _has_pelagia_extension(connection: sqlite3.Connection) -> bool:
    return (
        connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' "
            "AND name='pelagia_extension_manifest'"
        ).fetchone()
        is not None
    )


def _preflight(
    path: str | Path,
    destination: str | Path,
    *,
    expected_fingerprint: str | None,
    required_lifecycle: str,
) -> tuple[Path, Path, dict[str, Any], str, bool]:
    source, output = _resolved(path), _resolved(destination)
    if not source.is_file():
        raise FileNotFoundError(source)
    if source == output:
        raise RegistryLifecycleError("Destination must differ from its source")
    if output.exists():
        raise FileExistsError(output)
    with sqlite3.connect(source) as connection:
        report = validate_database(connection)
        if not report["valid"]:
            raise RegistryLifecycleError(
                "Dataset does not satisfy the Oracle Builder V1 contract: "
                + "; ".join(report["errors"])
            )
        info = read_dataset_info(connection)
        fingerprint = dataset_fingerprint(connection)
        if expected_fingerprint is not None and expected_fingerprint != fingerprint:
            raise RegistryLifecycleError(
                "Dataset changed since it was inspected; refresh before creating "
                "a branch or release"
            )
        if info["lifecycle"] != required_lifecycle:
            raise RegistryLifecycleError(
                f"This operation requires a {required_lifecycle!r} dataset; "
                f"found {info['lifecycle']!r}"
            )
        extension = _has_pelagia_extension(connection)
    return source, output, info, fingerprint, extension


def _atomic_stage(destination: Path, operation: Any) -> None:
    """Build into a sibling temporary directory, then atomically create output.

    ``os.link`` is deliberately used instead of ``replace``: a concurrently
    created destination must not be overwritten.  The staging directory is a
    sibling so the hard link never crosses filesystems.
    """
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging_dir = Path(
        tempfile.mkdtemp(prefix=f".{destination.name}.", dir=destination.parent)
    )
    staged = staging_dir / destination.name
    try:
        operation(staged)
        if not staged.is_file():
            raise RegistryLifecycleError(
                "Lifecycle operation did not create its staged database"
            )
        try:
            os.link(staged, destination)
        except FileExistsError:
            raise FileExistsError(destination) from None
    finally:
        staged.unlink(missing_ok=True)
        staging_dir.rmdir()


def _result(
    source: Path,
    destination: Path,
    *,
    source_fingerprint: str,
    source_info: dict[str, Any],
    source_had_extension: bool,
    reason: str | None,
) -> dict[str, Any]:
    with sqlite3.connect(destination) as connection:
        report = validate_database(connection)
        if not report["valid"]:
            # This can only occur after a contract/library regression.  The
            # output is safely removable because it was created by this call.
            raise RegistryLifecycleError(
                "Published lifecycle result is invalid: " + "; ".join(report["errors"])
            )
        info = read_dataset_info(connection)
        fingerprint = dataset_fingerprint(connection)
        extension = _has_pelagia_extension(connection)
    return {
        **info,
        "path": str(destination),
        "fingerprint": fingerprint,
        "source_path": str(source),
        "source_dataset_id": source_info["dataset_id"],
        "source_revision_id": source_info["revision_id"],
        "source_fingerprint": source_fingerprint,
        "reason": reason,
        # The extension tables are copied byte-for-byte by SQLite backup.
        "pelagia_extension_preserved": source_had_extension and extension,
    }


def _record_release_reason(path: Path, reason: str | None) -> None:
    """Keep the optional Registry release note in Oracle's durable event log."""
    if not reason:
        return
    with sqlite3.connect(path) as connection:
        row = connection.execute(
            "SELECT rowid, details_json FROM dataset_events "
            "WHERE event_type='lifecycle.frozen' ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
        if row is None:
            raise RegistryLifecycleError(
                "Training release did not record a lifecycle event"
            )
        details = json.loads(row[1] or "{}")
        details["registry_release_reason"] = reason
        connection.execute(
            "UPDATE dataset_events SET details_json=? WHERE rowid=?",
            (json.dumps(details, sort_keys=True), row[0]),
        )
        connection.commit()


def _training_readiness(
    connection: sqlite3.Connection, dataset_type: str
) -> dict[str, Any]:
    """Return the canonical, task-specific readiness report for one snapshot."""
    item_count = connection.execute("SELECT count(*) FROM dataset_items").fetchone()[0]
    if not item_count:
        return {"task": dataset_type, "ready": False, "item_count": 0}
    if dataset_type == "classification":
        missing = connection.execute(
            """SELECT ci.item_id FROM classification_items ci
            LEFT JOIN classification_annotations ca ON ca.item_id=ci.item_id
              AND ca.is_current=1 AND ca.status='accepted'
            WHERE ca.annotation_id IS NULL ORDER BY ci.item_id"""
        ).fetchall()
        return {
            "task": dataset_type,
            "ready": not missing,
            "missing_current_accepted_labels": [row[0] for row in missing],
        }
    if dataset_type == "mask_refinement":
        missing_candidate = connection.execute(
            "SELECT item_id FROM mask_refinement_items WHERE candidate_mask_asset_id IS NULL ORDER BY item_id"
        ).fetchall()
        missing_truth = connection.execute(
            """SELECT mi.item_id FROM mask_refinement_items mi
            LEFT JOIN mask_annotations ma ON ma.item_id=mi.item_id
              AND ma.is_current=1 AND ma.status='accepted'
            WHERE ma.annotation_id IS NULL ORDER BY mi.item_id"""
        ).fetchall()
        from registry_mask_edit import (
            MaskEditError,
            aligned_asset_preview,
            image_dimensions,
        )

        invalid_rasters = []
        for item_id, image_id, shape, candidate_id, truth_id in connection.execute(
            """SELECT mi.item_id,mi.image_asset_id,img.shape_json,mi.candidate_mask_asset_id,ma.mask_asset_id
            FROM mask_refinement_items mi JOIN assets img ON img.asset_id=mi.image_asset_id
            JOIN mask_annotations ma ON ma.item_id=mi.item_id AND ma.is_current=1 AND ma.status='accepted'
            WHERE mi.candidate_mask_asset_id IS NOT NULL"""
        ):
            try:
                width, height = image_dimensions(shape)
                valid = (
                    aligned_asset_preview(connection, image_id, width, height)
                    and aligned_asset_preview(
                        connection, candidate_id, width, height, mask=True
                    )
                    and aligned_asset_preview(
                        connection, truth_id, width, height, mask=True
                    )
                )
            except MaskEditError:
                valid = False
            if not valid:
                invalid_rasters.append(item_id)
        return {
            "task": dataset_type,
            "ready": not missing_candidate
            and not missing_truth
            and not invalid_rasters,
            "missing_candidate_masks": [row[0] for row in missing_candidate],
            "missing_current_accepted_truth_masks": [row[0] for row in missing_truth],
            "invalid_or_misaligned_rasters": invalid_rasters,
        }
    raise RegistryLifecycleError(f"Unsupported training task {dataset_type!r}")


def fork_working_copy(
    path: str | Path,
    destination: str | Path,
    *,
    actor: str | None = None,
    reason: str | None = None,
    expected_fingerprint: str | None = None,
) -> dict[str, Any]:
    """Fork a frozen dataset into a new editable working copy.

    This intentionally does not thaw in place: the selected release remains
    frozen and a new revision is allocated by Oracle Builder's lifecycle API.
    """
    source, output, info, fingerprint, extension = _preflight(
        path,
        destination,
        expected_fingerprint=expected_fingerprint,
        required_lifecycle="frozen",
    )
    _atomic_stage(
        output,
        lambda staged: restore_workspace_snapshot(
            source, staged, actor=actor, reason=reason or "fork working copy"
        ),
    )
    return _result(
        source,
        output,
        source_fingerprint=fingerprint,
        source_info=info,
        source_had_extension=extension,
        reason=reason,
    )


def create_training_release(
    path: str | Path,
    destination: str | Path,
    *,
    actor: str | None = None,
    reason: str | None = None,
    expected_fingerprint: str | None = None,
    name: str | None = None,
) -> dict[str, Any]:
    """Create an immutable training checkpoint from an editable workspace.

    The checkpoint retains the complete Oracle and Pelagia archive graph,
    including descriptor definitions and model evidence.  This is essential
    because Pelagia archive item bindings include the Oracle IDs and evidence.
    """
    source, output, info, fingerprint, extension = _preflight(
        path,
        destination,
        expected_fingerprint=expected_fingerprint,
        required_lifecycle="working",
    )
    readiness: dict[str, Any] = {}

    def stage_release(staged: Path) -> None:
        nonlocal readiness
        checkpoint = save_checkpoint(source, staged, actor=actor)
        # Compare the checkpoint's source fingerprint to the preflight
        # snapshot: a concurrent edit must never silently become this release.
        if checkpoint["fingerprint"] != fingerprint:
            raise RegistryLifecycleError(
                "Dataset changed during release preparation; refresh and retry"
            )
        with sqlite3.connect(staged) as connection:
            connection.row_factory = sqlite3.Row
            readiness = _training_readiness(connection, info["dataset_type"])
            if (
                readiness["ready"]
                and extension
                and info["dataset_type"] == "classification"
            ):
                from Pelagia.roi_archive_curation import prepare_pelagia_bound_item

                for (item_id,) in connection.execute(
                    "SELECT item_id FROM classification_items"
                ):
                    prepare_pelagia_bound_item(connection, item_id)
        if not readiness["ready"]:
            raise RegistryLifecycleError(
                "Training release is not ready: "
                + json.dumps(readiness, sort_keys=True)
            )
        _record_release_reason(staged, reason)

    _atomic_stage(output, stage_release)
    result = _result(
        source,
        output,
        source_fingerprint=fingerprint,
        source_info=info,
        source_had_extension=extension,
        reason=reason,
    )
    result["training_readiness"] = readiness
    return result
