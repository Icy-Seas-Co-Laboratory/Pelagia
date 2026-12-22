"""Reproducible geometry products for frozen observation selections."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import tempfile
import zipfile
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any, Callable
from uuid import UUID, uuid5

from ..storage.scientific_selections import ScientificSelectionRepository

_BREAKS = (10, 100, 1_000)
_VERSION = "frozen-selection-geometry.v1"


def _selection(repository: Any, project_id: UUID, owner_user_id: UUID | None, selection_id: UUID) -> dict[str, Any]:
    row = ScientificSelectionRepository(repository).get(selection_id, project_id=project_id, owner_user_id=owner_user_id)
    if row is None:
        raise KeyError(selection_id)
    return row


def _summary(repository: Any, project_id: UUID, selection_id: UUID, *, expected_count: int) -> dict[str, Any]:
    schema = repository.schema
    with repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute(f"""SELECT count(*) AS observation_count, count(DISTINCT membership.generation_id) AS generation_count,
            count(*) FILTER (WHERE rois.area IS NULL) AS missing_area_count,
            count(*) FILTER (WHERE rois.area IS NOT NULL AND (rois.area < 0 OR rois.area::text IN ('NaN','Infinity','-Infinity'))) AS invalid_area_count,
            count(*) FILTER (WHERE rois.area >= 0 AND rois.area < 10) AS b0,
            count(*) FILTER (WHERE rois.area >= 10 AND rois.area < 100) AS b10,
            count(*) FILTER (WHERE rois.area >= 100 AND rois.area < 1000) AS b100,
            count(*) FILTER (WHERE rois.area >= 1000) AS b1000
            FROM {schema}.scientific_selection_observations membership
            JOIN {schema}.versioned_refined_rois rois ON rois.id = membership.observation_id AND rois.project_id = membership.project_id
            WHERE membership.selection_id = %s AND membership.project_id = %s""", (selection_id, project_id))
        row = cursor.fetchone()
    if row["invalid_area_count"]:
        raise ValueError("A frozen observation has an invalid area measurement.")
    if row["observation_count"] != expected_count:
        raise ValueError("Frozen selection membership is incomplete; the product cannot be prepared.")
    return {"selection_id": str(selection_id), "area_units": "px2", "observation_count": row["observation_count"],
            "generation_count": row["generation_count"], "missing_area_count": row["missing_area_count"], "area_bins": [
                {"lower_inclusive": lo, "upper_exclusive": hi, "count": n}
                for lo, hi, n in zip((0, *_BREAKS), (*_BREAKS, None), (row["b0"], row["b10"], row["b100"], row["b1000"]), strict=True)]}


def selection_geometry_summary(repository: Any, *, project_id: UUID, owner_user_id: UUID | None, selection_id: UUID) -> dict[str, Any]:
    selection = _selection(repository, project_id, owner_user_id, selection_id)
    return _summary(repository, project_id, selection_id, expected_count=selection["member_count"])


def _rows(repository: Any, project_id: UUID, selection_id: UUID) -> Iterator[dict[str, Any]]:
    """Read exact selection rows in bounded batches, never from a client UUID list."""
    schema = repository.schema
    with repository.connect() as connection, connection.cursor(name="frozen_selection_rows") as cursor:
        cursor.execute(f"""SELECT membership.position,
            membership.annotation_id, membership.annotation_snapshot,
            membership.review_id, membership.review_snapshot,
            membership.tag_assertion_ids, membership.tag_assertion_snapshots,
            rois.id, rois.generation_id, rois.asset_id, {schema}.refinement_candidate_identity(rois.input_candidate_id, rois.metadata) AS candidate_detection_id, rois.frame_id,
            rois.bbox_x, rois.bbox_y, rois.bbox_w, rois.bbox_h, rois.area, assets.filename AS asset_filename
            FROM {schema}.scientific_selection_observations membership
            JOIN {schema}.versioned_refined_rois rois ON rois.id=membership.observation_id AND rois.project_id=membership.project_id
            LEFT JOIN {schema}.raw_assets assets ON assets.id=rois.asset_id AND assets.project_id=rois.project_id
            WHERE membership.selection_id=%s AND membership.project_id=%s ORDER BY membership.position""", (selection_id, project_id))
        while batch := cursor.fetchmany(1_000):
            yield from batch


def _provenance_rows(repository: Any, project_id: UUID, selection_id: UUID) -> Iterator[dict[str, Any]]:
    schema = repository.schema
    with repository.connect() as connection, connection.cursor(name="frozen_selection_provenance") as cursor:
        cursor.execute(f"""WITH selected_generations AS (
            SELECT DISTINCT generation_id FROM {schema}.scientific_selection_observations
            WHERE selection_id=%s AND project_id=%s
        ) SELECT generations.id AS generation_id, generations.asset_id, assets.filename AS asset_filename,
            generations.processing_run_id, generations.fingerprint AS generation_fingerprint, runs.pipeline_version, runs.resolved_config::jsonb
            FROM selected_generations selected
            JOIN {schema}.refinement_generations generations ON generations.id=selected.generation_id AND generations.project_id=%s
            JOIN {schema}.processing_runs runs ON runs.id=generations.processing_run_id AND runs.project_id=generations.project_id
            JOIN {schema}.raw_assets assets ON assets.id=generations.asset_id AND assets.project_id=generations.project_id
            UNION ALL
            SELECT generations.id AS generation_id, NULL::uuid AS asset_id, NULL::text AS asset_filename,
                NULL::uuid AS processing_run_id, generations.fingerprint AS generation_fingerprint,
                NULL::text AS pipeline_version, generations.manifest AS resolved_config
            FROM selected_generations selected
            JOIN {schema}.roi_interchange_generations generations
              ON generations.id=selected.generation_id AND generations.project_id=%s
            ORDER BY generation_id""", (selection_id, project_id, project_id, project_id))
        while batch := cursor.fetchmany(1_000):
            yield from batch


def _digest(file: tempfile.SpooledTemporaryFile[bytes]) -> str:
    digest = hashlib.sha256()
    file.seek(0)
    while chunk := file.read(1024 * 1024):
        digest.update(chunk)
    file.seek(0)
    return digest.hexdigest()


def selection_geometry_bundle(
    repository: Any, *, project_id: UUID, owner_user_id: UUID | None,
    selection_id: UUID, progress_callback: Callable[[int, int], None] | None = None,
) -> tuple[UUID, tempfile.SpooledTemporaryFile[bytes], str]:
    selection = _selection(repository, project_id, owner_user_id, selection_id)
    summary = _summary(repository, project_id, selection_id, expected_count=selection["member_count"])
    observations = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024, mode="w+b")
    provenance_file = tempfile.SpooledTemporaryFile(max_size=4 * 1024 * 1024, mode="w+b")
    try:
        writer_file = io.TextIOWrapper(observations, encoding="utf-8", newline="", write_through=True)
        writer = csv.writer(writer_file, lineterminator="\n")
        writer.writerow((
            "position", "observation_id", "generation_id", "asset_id",
            "asset_filename", "candidate_id", "frame_id", "x_px", "y_px",
            "width_px", "height_px", "area_px2", "annotation_id",
            "annotation_snapshot", "review_id", "review_snapshot",
            "tag_assertion_ids", "tag_assertion_snapshots",
        ))
        exported_count = 0
        for row in _rows(repository, project_id, selection_id):
            exported_count += 1
            writer.writerow((
                row["position"], row["id"], row["generation_id"], row["asset_id"],
                row["asset_filename"], row["candidate_detection_id"], row["frame_id"],
                row["bbox_x"], row["bbox_y"], row["bbox_w"], row["bbox_h"],
                row["area"], row["annotation_id"],
                json.dumps(row["annotation_snapshot"], sort_keys=True, separators=(",", ":")),
                row["review_id"],
                json.dumps(row["review_snapshot"], sort_keys=True, separators=(",", ":")),
                json.dumps(row["tag_assertion_ids"], sort_keys=True, separators=(",", ":")),
                json.dumps(row["tag_assertion_snapshots"], sort_keys=True, separators=(",", ":")),
            ))
            if progress_callback is not None and exported_count % 1_000 == 0:
                progress_callback(exported_count, summary["observation_count"])
        if exported_count != summary["observation_count"]:
            raise RuntimeError("Frozen selection membership changed while the export was prepared.")
        if progress_callback is not None:
            progress_callback(exported_count, summary["observation_count"])
        for row in _provenance_rows(repository, project_id, selection_id):
            provenance_file.write((json.dumps({
                "generation_id": str(row["generation_id"]),
                "asset_id": None if row["asset_id"] is None else str(row["asset_id"]),
                "asset_filename": row["asset_filename"],
                "processing_run_id": None if row["processing_run_id"] is None else str(row["processing_run_id"]),
                "pipeline_version": row["pipeline_version"],
                "resolved_config": row["resolved_config"],
                "generation_fingerprint": row["generation_fingerprint"],
            }, sort_keys=True, separators=(",", ":")) + "\n").encode())
        writer_file.detach()
        observations.seek(0)
        digest = _digest(observations)
        export_id = uuid5(selection_id, _VERSION)
        manifest = {
            "schema_version": _VERSION,
            "id": str(export_id),
            "project_id": str(project_id),
            "selection_id": str(selection_id),
            "selection_scope": selection["scope"],
            "selection_provenance_snapshot": selection.get("provenance_snapshot") or {},
            "selection_mode": selection["selection_mode"],
            "selection_created_at": selection["created_at"].isoformat(),
            "selection_intent_digest": selection["scope_digest"],
            "requested_excluded_observation_ids": selection["requested_excluded_observation_ids"],
            "requested_exclusion_count": selection["requested_exclusion_count"],
            "summary": summary,
            "files": {"observations.csv": digest, "generation_provenance.jsonl": _digest(provenance_file)},
        }
        output = tempfile.SpooledTemporaryFile(max_size=16 * 1024 * 1024, mode="w+b")
        try:
            with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                entry = zipfile.ZipInfo("observations.csv")
                entry.compress_type = zipfile.ZIP_DEFLATED
                entry.create_system = 3
                entry.date_time = (1980, 1, 1, 0, 0, 0)
                with archive.open(entry, "w", force_zip64=True) as destination:
                    while data := observations.read(1024 * 1024):
                        destination.write(data)
                entry = zipfile.ZipInfo("manifest.json")
                entry.compress_type = zipfile.ZIP_DEFLATED
                entry.create_system = 3
                entry.date_time = (1980, 1, 1, 0, 0, 0)
                archive.writestr(entry, (json.dumps(manifest, indent=2, sort_keys=True, allow_nan=False) + "\n").encode())
                entry = zipfile.ZipInfo("generation_provenance.jsonl")
                entry.compress_type = zipfile.ZIP_DEFLATED
                entry.create_system = 3
                entry.date_time = (1980, 1, 1, 0, 0, 0)
                with archive.open(entry, "w", force_zip64=True) as destination:
                    while data := provenance_file.read(1024 * 1024):
                        destination.write(data)
            output.seek(0)
            return export_id, output, _digest(output)
        except BaseException:
            output.close()
            raise
    finally:
        observations.close()
        provenance_file.close()


def publish_selection_geometry_export(*, job: dict[str, Any], context: Any, artifact: dict[str, Any], reporter: Any) -> dict[str, Any]:
    """Stream a frozen selection bundle in the export worker and publish atomically."""
    request = dict(artifact.get("request") or {})
    project_id = str(job["project_id"])
    selection_id = str(request["selection_id"])
    selection_uuid = UUID(selection_id)
    owner_value = request.get("selection_owner_user_id")

    def progress(completed: int, total: int) -> None:
        reporter.checkpoint()
        reporter.update(
            completed,
            current={"phase": "writing_selection_geometry", "selection_id": selection_id},
            secondary={"observation_completed": completed, "observation_total": total},
            message=f"Writing frozen selection geometry {completed:,}/{total:,}",
        )

    _bundle_id, content, digest = selection_geometry_bundle(
        context.repository, project_id=project_id,
        owner_user_id=None if owner_value is None else str(owner_value),
        selection_id=selection_uuid, progress_callback=progress,
    )
    from .exports.products import export_artifact_path
    destination = export_artifact_path(
        context, project_id=project_id, export_id=str(artifact["id"]),
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_name(f".{destination.name}.{job['id']}.partial")
    try:
        content.seek(0)
        with zipfile.ZipFile(content, "r") as archive:
            manifest = json.loads(archive.read("manifest.json"))
        content.seek(0)
        with partial.open("wb") as output:
            while chunk := content.read(1024 * 1024):
                reporter.checkpoint()
                output.write(chunk)
            output.flush()
        partial.replace(destination)
        return {
            "path": str(destination), "sha256": digest,
            "size_bytes": destination.stat().st_size,
            "manifest": manifest,
            "snapshot_at": datetime.now(UTC),
        }
    finally:
        content.close()
        if partial.exists():
            partial.unlink()
