"""Direct Oracle Builder ROI import and lossless Pelagia training archives."""

from __future__ import annotations

from ..storage.blob_store import project_hot_store
from ..storage.skerrykv import SkerryKVStore

import base64
import hashlib
import json
import math
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import uuid
import zipfile
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime
from itertools import batched
from pathlib import Path, PurePosixPath
from typing import Any

import numpy as np
from oracle_data_contracts.datasets import initialize_database, read_dataset_info, validate_database
from oracle_data_contracts.datasets.transfer import import_dataset_export

from ..processing.frame_codec import decode_array_payload, encode_array_payload
from ..processing.frame_preprocess import as_grayscale_array
from ..processing.frame_threshold import calculate_threshold_mask
from ..processing.roi_codec import roi_plane_index
from ..storage.preset_ml_result_spool import restore_raw_results
from ..storage.review_collections import ReviewCollectionRepository
from ..utils.serialization import json_ready


class RoiInterchangeError(ValueError):
    pass


_MAX_ARCHIVE_BYTES = 64 * 1024 * 1024 * 1024
_MAX_MEMBER_BYTES = 16 * 1024 * 1024 * 1024
_MAX_PAYLOAD_BYTES = 512 * 1024 * 1024
_BATCH_ROWS = 250
_BATCH_BYTES = 64 * 1024 * 1024
_SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")
_KNOWN_TABLES = frozenset({
    "ob_schema", "dataset", "assets", "dataset_items", "item_geometry",
    "metadata_documents", "import_events", "dataset_events", "classification_labels",
    "classification_items", "classification_annotations", "mask_refinement_items",
    "mask_annotations", "annotation_labels", "item_label_annotations", "annotation_reviews",
    "inference_runs", "evidence_arrays", "model_evidence", "taxonomy_concepts",
    "taxonomy_concept_mappings", "classification_label_concepts",
    "classification_annotation_reviews", "descriptor_definitions",
    "item_descriptor_annotations", "workspace_snapshots", "workspace_checkpoints",
    "pelagia_extension_manifest", "pelagia_extension_records", "pelagia_extension_payloads",
})


def _sha256_path(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _source_size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    total = 0
    for child in sorted(path.rglob("*")):
        if child.is_symlink():
            raise RoiInterchangeError("Portable dataset folders may not contain symbolic links.")
        if not child.is_file():
            continue
        size = child.stat().st_size
        if size > _MAX_PAYLOAD_BYTES:
            raise RoiInterchangeError("Portable dataset folder member exceeds the per-file admission limit.")
        total += size
        if total > _MAX_ARCHIVE_BYTES:
            raise RoiInterchangeError("Portable dataset folder exceeds the admission limit.")
    return total


def _sha256_source(path: Path) -> str:
    if path.is_file():
        return _sha256_path(path)
    if not path.is_dir():
        raise RoiInterchangeError("ROI dataset source was not found.")
    root = path.resolve()
    _source_size(root)
    digest = hashlib.sha256(b"pelagia-directory-source:v1\0")
    for child in sorted(root.rglob("*")):
        if not child.is_file():
            continue
        relative = child.relative_to(root).as_posix().encode()
        digest.update(len(relative).to_bytes(8, "big"))
        digest.update(relative)
        digest.update(bytes.fromhex(_sha256_path(child)))
    return digest.hexdigest()


def _json(value: Any, default: Any = None) -> Any:
    if value is None:
        return {} if default is None else default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return {} if default is None else default


def _sqlite_value(value: Any) -> Any:
    if isinstance(value, bytes):
        if len(value) > _MAX_PAYLOAD_BYTES:
            raise RoiInterchangeError("Opaque SQLite extension value exceeds the per-value admission limit.")
        return {"$binary_base64": base64.b64encode(value).decode("ascii")}
    return value


def _row_json(row: sqlite3.Row) -> dict[str, Any]:
    return {key: _sqlite_value(row[key]) for key in row.keys()}


def _known_row_json(row: sqlite3.Row) -> dict[str, Any]:
    return {key: ({"$payload_sha256":hashlib.sha256(value).hexdigest(),"byte_count":len(value)} if isinstance(value,bytes) else value) for key,value in ((key,row[key]) for key in row.keys())}


def _oracle_item_binding(connection: sqlite3.Connection, item_id: str, dataset_type: str) -> dict[str, Any]:
    task_table="classification_items" if dataset_type=="classification" else "mask_refinement_items"
    task=connection.execute(f"SELECT * FROM {task_table} WHERE item_id=?",(item_id,)).fetchone()
    item=connection.execute("SELECT * FROM dataset_items WHERE item_id=?",(item_id,)).fetchone()
    geometry=connection.execute("SELECT * FROM item_geometry WHERE item_id=?",(item_id,)).fetchone()
    if task is None or item is None: raise RoiInterchangeError(f"Oracle item {item_id} is incomplete.")
    asset_ids=[task["image_asset_id"]]
    if dataset_type=="classification":
        annotation=connection.execute("""SELECT annotation.*,label.name AS bound_label_name,
            label.parent_label_id AS bound_parent_label_id,label.metadata_json AS bound_label_metadata
            FROM classification_annotations annotation JOIN classification_labels label ON label.label_id=annotation.label_id
            WHERE annotation.item_id=? AND annotation.is_current=1""",(item_id,)).fetchone()
    else:
        if task["candidate_mask_asset_id"]: asset_ids.append(task["candidate_mask_asset_id"])
        annotation=connection.execute("SELECT * FROM mask_annotations WHERE item_id=? AND is_current=1",(item_id,)).fetchone()
        if annotation is not None: asset_ids.append(annotation["mask_asset_id"])
    assets=[]
    for asset_id in asset_ids:
        asset=connection.execute("""SELECT asset_id,content_sha256,encoding,media_type,shape_json,dtype,
            original_filename,metadata_json FROM assets WHERE asset_id=?""",(asset_id,)).fetchone()
        if asset is None: raise RoiInterchangeError(f"Oracle item {item_id} references a missing asset.")
        assets.append(_row_json(asset))
    tables={str(row[0]) for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    histories: dict[str,Any]={}
    if dataset_type=="classification":
        histories["annotations"]=[_row_json(row) for row in connection.execute(
            "SELECT * FROM classification_annotations WHERE item_id=? ORDER BY created_at,annotation_id",(item_id,))]
        if "classification_annotation_reviews" in tables:
            histories["annotation_reviews"]=[_row_json(row) for row in connection.execute("""SELECT review.*
                FROM classification_annotation_reviews review JOIN classification_annotations annotation
                  ON annotation.annotation_id=review.annotation_id WHERE annotation.item_id=?
                ORDER BY review.created_at,review.review_id""",(item_id,))]
    if "model_evidence" in tables:
        evidence_rows=connection.execute("SELECT * FROM model_evidence WHERE item_id=? ORDER BY created_at,evidence_id",(item_id,)).fetchall()
        histories["model_evidence"]=[_row_json(row) for row in evidence_rows]
        run_ids={str(row["inference_run_id"]) for row in evidence_rows}
        histories["inference_runs"]=[_row_json(connection.execute("SELECT * FROM inference_runs WHERE inference_run_id=?",(run_id,)).fetchone()) for run_id in sorted(run_ids)]
        array_ids=sorted({str(row[column]) for row in evidence_rows for column in ("logits_array_id","embedding_array_id","output_array_id") if row[column]})
        histories["evidence_arrays"]=[_row_json(connection.execute("""SELECT array_id,content_sha256,encoding,media_type,
            shape_json,dtype,created_at,metadata_json FROM evidence_arrays WHERE array_id=?""",(array_id,)).fetchone()) for array_id in array_ids]
    graph={"schema":"pelagia.oracle-item-binding.v1","dataset_type":dataset_type,
           "item":_row_json(item),"geometry":None if geometry is None else _row_json(geometry),
           "task":_row_json(task),"assets":assets,
           "current_annotation":None if annotation is None else _row_json(annotation),"histories":histories}
    canonical=json.dumps(graph,sort_keys=True,separators=(",",":"),allow_nan=False)
    return {"schema":"pelagia.oracle-item-binding.v1","sha256":hashlib.sha256(canonical.encode()).hexdigest()}


def _checkpointed(path: Path) -> None:
    for suffix in ("-wal", "-journal"):
        sidecar = path.with_name(path.name + suffix)
        if sidecar.is_file() and sidecar.stat().st_size:
            raise RoiInterchangeError("SQLite source has uncheckpointed journal state; close and checkpoint it before import.")


def _archive_sqlite(source: Path, destination: Path) -> dict[str, Any]:
    total = 0
    chosen: zipfile.ZipInfo | None = None
    with zipfile.ZipFile(source, "r") as archive:
        for entry in archive.infolist():
            name = PurePosixPath(entry.filename)
            if name.is_absolute() or ".." in name.parts or "\\" in entry.filename:
                raise RoiInterchangeError("Portable archive contains an unsafe member path.")
            if entry.is_dir():
                continue
            if (entry.external_attr >> 16) & 0o170000 == 0o120000:
                raise RoiInterchangeError("Portable archive symbolic links are not allowed.")
            if entry.file_size > _MAX_MEMBER_BYTES:
                raise RoiInterchangeError("Portable archive member exceeds the admission limit.")
            total += entry.file_size
            if total > _MAX_ARCHIVE_BYTES:
                raise RoiInterchangeError("Portable archive exceeds the admission limit.")
            if name.name.lower().endswith((".sqlite", ".sqlite3", ".db")):
                if chosen is not None:
                    raise RoiInterchangeError("Portable archive must contain exactly one SQLite dataset.")
                chosen = entry
        if chosen is None:
            raise RoiInterchangeError("Portable archive contains no SQLite dataset.")
        with archive.open(chosen, "r") as input_stream, destination.open("wb") as output:
            shutil.copyfileobj(input_stream, output, length=1024 * 1024)
    return {"archive_member": chosen.filename, "archive_uncompressed_bytes": total}


def _snapshot_admitted_source(source: Path, destination: Path) -> tuple[Path, str, int]:
    """Hash the exact private bytes consumed by validation, never reopen a name.

    Directory traversal is relative to held directory descriptors and rejects
    symlinks at every component. A source replacement cannot substitute bytes
    between admission hashing and Oracle's importer opening its inputs.
    """
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    total = 0
    def copy_file(descriptor: int, target: Path) -> tuple[str, int]:
        nonlocal total
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode):
            raise RoiInterchangeError("ROI dataset members must be regular files.")
        limit = _MAX_PAYLOAD_BYTES if destination.is_dir() else _MAX_ARCHIVE_BYTES
        if before.st_size > limit:
            raise RoiInterchangeError("ROI dataset member exceeds the admission limit.")
        digest = hashlib.sha256(); size = 0
        with os.fdopen(os.dup(descriptor), "rb") as stream, target.open("xb") as output:
            while chunk := stream.read(1024 * 1024):
                size += len(chunk); total += len(chunk)
                if size > limit or total > _MAX_ARCHIVE_BYTES:
                    raise RoiInterchangeError("ROI dataset exceeds the admission limit.")
                digest.update(chunk); output.write(chunk)
        after = os.fstat(descriptor)
        if (before.st_size,before.st_mtime_ns,before.st_ctime_ns) != (after.st_size,after.st_mtime_ns,after.st_ctime_ns) or size != after.st_size:
            raise RoiInterchangeError("ROI dataset changed while its admitted snapshot was being copied.")
        return digest.hexdigest(), size
    root_fd = os.open(source, flags)
    try:
        if stat.S_ISDIR(os.fstat(root_fd).st_mode):
            destination.mkdir()
            digest = hashlib.sha256(b"pelagia-directory-source:v1\0")
            def walk(directory_fd: int, relative: Path) -> None:
                for name in sorted(os.listdir(directory_fd)):
                    child_fd = os.open(name, flags, dir_fd=directory_fd)
                    try:
                        child_relative = relative / name
                        child_target = destination / child_relative
                        if stat.S_ISDIR(os.fstat(child_fd).st_mode):
                            child_target.mkdir(); walk(child_fd, child_relative)
                        else:
                            file_digest, _ = copy_file(child_fd, child_target)
                            encoded = child_relative.as_posix().encode()
                            digest.update(len(encoded).to_bytes(8,"big")); digest.update(encoded)
                            digest.update(bytes.fromhex(file_digest))
                    finally:
                        os.close(child_fd)
            walk(root_fd, Path())
            return destination, digest.hexdigest(), total
        file_digest, size = copy_file(root_fd, destination)
        return destination, file_digest, size
    finally:
        os.close(root_fd)


def _validated_copy(source: Path) -> tuple[Path, sqlite3.Connection, dict[str, Any]]:
    descriptor, temporary_name = tempfile.mkstemp(prefix="pelagia-roi-import-", suffix=".sqlite")
    os.close(descriptor)
    temporary = Path(temporary_name)
    metadata: dict[str, Any] = {}
    connection: sqlite3.Connection | None = None
    try:
        _checkpointed(source)
        with tempfile.TemporaryDirectory(prefix="pelagia-roi-admitted-") as spool:
            admitted, digest, size = _snapshot_admitted_source(source, Path(spool) / "source")
            _checkpointed(source)
            if admitted.is_dir():
                temporary.unlink()
                metadata = {"portable_export": import_dataset_export(admitted, temporary)}
            elif zipfile.is_zipfile(admitted):
                metadata = _archive_sqlite(admitted, temporary)
            else:
                uri = f"file:{admitted.as_posix()}?mode=ro&immutable=1"
                with sqlite3.connect(uri, uri=True) as input_connection, sqlite3.connect(temporary) as output:
                    input_connection.backup(output)
            metadata.update({"admitted_source_sha256":digest,"admitted_source_size_bytes":size})
        connection = sqlite3.connect(temporary)
        connection.row_factory = sqlite3.Row
        connection.enable_load_extension(False)
        connection.execute("PRAGMA trusted_schema=OFF")
        connection.execute("PRAGMA foreign_keys=ON")
        # Migrate only the disposable copy; the supplied database remains byte-for-byte unchanged.
        identity = connection.execute("SELECT dataset_type FROM dataset WHERE singleton=1").fetchone()
        if identity is None:
            raise RoiInterchangeError("Oracle dataset identity row is missing.")
        initialize_database(connection, str(identity[0]))
        connection.commit()
        report = validate_database(connection)
        if not report["valid"]:
            raise RoiInterchangeError("Oracle dataset validation failed: " + "; ".join(report["errors"]))
        connection.execute("PRAGMA query_only=ON")
        return temporary, connection, metadata
    except Exception:
        if connection is not None:
            connection.close()
        temporary.unlink(missing_ok=True)
        raise


def preview_roi_source(source_path: str | Path) -> dict[str, Any]:
    source = Path(source_path).resolve()
    temporary, connection, archive = _validated_copy(source)
    try:
        info = read_dataset_info(connection)
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        item_count = int(connection.execute("SELECT count(*) FROM dataset_items").fetchone()[0])
        if info["dataset_type"] == "mask_refinement":
            mask_count = int(connection.execute(
                "SELECT count(DISTINCT item_id) FROM mask_annotations WHERE is_current=1 AND status='accepted'"
            ).fetchone()[0])
        else:
            mask_count = 0
            if "pelagia_extension_records" in tables:
                # Classification datasets may carry optional Pelagia masks in the
                # lossless extension even though Oracle's classification tables do not.
                mask_count = int(connection.execute("""SELECT count(*) FROM pelagia_extension_records
                    WHERE record_type='observation' AND (
                      json_extract(record_json,'$.observation.mask_shape') IS NOT NULL OR
                      json_extract(record_json,'$.observation.source_mask_asset_id') IS NOT NULL
                    )""").fetchone()[0])
        inline = int(connection.execute("SELECT count(*) FROM assets WHERE payload IS NOT NULL").fetchone()[0])
        external = int(connection.execute("SELECT count(*) FROM assets WHERE payload IS NULL").fetchone()[0])
        blockers = []
        if external:
            blockers.append(
                "Dataset contains external-only assets. This importer does not dereference URIs or ZIP sidecars; make every training payload inline."
            )
        return {
            "source_sha256": archive["admitted_source_sha256"], "source_size_bytes": archive["admitted_source_size_bytes"],
            "source_kind": "oracle_portable" if source.is_dir() else "pelagia_archive" if "archive_member" in archive else "oracle_sqlite",
            "dataset": info, "item_count": item_count, "current_mask_count": mask_count,
            "missing_mask_count": item_count - mask_count,
            "inline_asset_count": inline, "external_asset_count": external,
            "portable_ready": not blockers, "readiness_blockers": blockers,
            "unknown_tables": sorted(tables - _KNOWN_TABLES), **archive,
        }
    finally:
        connection.close()
        temporary.unlink(missing_ok=True)


def _asset_rows(connection: sqlite3.Connection, dataset_type: str) -> Iterator[sqlite3.Row]:
    task = "classification_items" if dataset_type == "classification" else "mask_refinement_items"
    candidate = "NULL AS candidate_mask_asset_id" if dataset_type == "classification" else "task.candidate_mask_asset_id"
    yield from connection.execute(f"""SELECT di.*, geometry.coordinate_space, geometry.bbox_x, geometry.bbox_y,
        geometry.bbox_w, geometry.bbox_h, geometry.crop_bbox_x, geometry.crop_bbox_y,
        geometry.crop_bbox_w, geometry.crop_bbox_h, geometry.metadata_json AS geometry_metadata_json,
        task.image_asset_id, {candidate}, image.payload AS image_payload,
        image.content_sha256 AS image_sha256, image.encoding AS image_encoding,
        image.media_type AS image_media_type, image.shape_json AS image_shape_json,
        image.dtype AS image_dtype, image.original_filename AS image_original_filename,
        image.metadata_json AS image_metadata_json
        FROM dataset_items di JOIN {task} task ON task.item_id=di.item_id
        JOIN assets image ON image.asset_id=task.image_asset_id
        LEFT JOIN item_geometry geometry ON geometry.item_id=di.item_id
        ORDER BY di.item_id""")


def _current_mask(connection: sqlite3.Connection, item_id: str) -> sqlite3.Row | None:
    return connection.execute("""SELECT annotation.*, asset.asset_id, asset.payload, asset.content_sha256,
        asset.encoding, asset.media_type, asset.shape_json, asset.dtype, asset.original_filename,
        asset.metadata_json AS asset_metadata_json
        FROM mask_annotations annotation JOIN assets asset ON asset.asset_id=annotation.mask_asset_id
        WHERE annotation.item_id=? AND annotation.is_current=1 AND annotation.status='accepted'""", (item_id,)).fetchone()


def _related_mask_assets(connection: sqlite3.Connection, item_id: str) -> list[sqlite3.Row]:
    return connection.execute("""SELECT DISTINCT asset.* FROM assets asset WHERE asset.asset_id IN (
        SELECT candidate_mask_asset_id FROM mask_refinement_items WHERE item_id=? AND candidate_mask_asset_id IS NOT NULL
        UNION SELECT mask_asset_id FROM mask_annotations WHERE item_id=?) ORDER BY asset.asset_id""",(item_id,item_id)).fetchall()


def _decode(
    payload: bytes,
    encoding: str,
    shape: Any,
    dtype: str | None,
    format_name: str | None = None,
) -> np.ndarray:
    if len(payload) > _MAX_PAYLOAD_BYTES:
        raise RoiInterchangeError("ROI payload exceeds the per-item admission limit.")
    return decode_array_payload(payload, {
        "kvstore_encoding": encoding, "kvstore_format": format_name or encoding,
        "shape": _json(shape, []), "dtype": dtype,
    })


def _portable_payload(
    payload: bytes,
    encoding: str,
    shape: Any,
    dtype: str | None,
    format_name: str | None,
) -> tuple[bytes, str, str, np.ndarray]:
    """Split a packed plane before placing it in a portable interchange archive."""
    array = _decode(payload, encoding, shape, dtype, format_name)
    if roi_plane_index(format_name) is None:
        return payload, encoding, format_name or encoding, array
    portable, portable_encoding, portable_format = encode_array_payload(array, "zstd")
    return portable, portable_encoding, portable_format, array


def _valid_mask(mask: np.ndarray, image: np.ndarray) -> np.ndarray:
    value = np.asarray(mask)
    if value.ndim == 3 and value.shape[2] == 1:
        value = value[:, :, 0]
    if value.ndim != 2 or tuple(value.shape) != tuple(image.shape[:2]):
        raise RoiInterchangeError("Mask must be a two-dimensional array on the ROI pixel grid.")
    if value.dtype.hasobject or value.dtype.kind not in "biuf":
        raise RoiInterchangeError("Mask must have a numeric dtype.")
    finite = value[np.isfinite(value)] if value.dtype.kind == "f" else value
    unique = set(np.unique(finite).tolist())
    if not unique.issubset({0, 1, 255, False, True}) or (value.dtype.kind == "f" and not np.isfinite(value).all()):
        raise RoiInterchangeError("Mask must be finite and binary (0/1 or 0/255).")
    return np.ascontiguousarray(value)


def _threshold_settings(settings: Mapping[str, Any]) -> dict[str, Any]:
    segmentation = dict(settings.get("segmentation") or settings)
    allowed = {
        "threshold", "method", "manual_threshold", "thresholding_maximum_value",
        "bounded_otsu_min_contrast", "bounded_otsu_max_foreground_fraction",
        "canny_enabled", "canny_low_threshold", "canny_high_threshold", "canny_blur_kernel",
        "adaptive_block_size", "adaptive_c", "percentile_background_percentile",
        "percentile_min_contrast", "hysteresis_low_threshold", "hysteresis_high_threshold",
        "hysteresis_connectivity", "sobel_percentile", "sobel_threshold", "sobel_kernel_size",
    }
    result = {key: value for key, value in segmentation.items() if key in allowed}
    if "threshold_method" in segmentation:
        result["method"] = segmentation["threshold_method"]
    return result


def _put_verified(store: Any, payload: bytes) -> str:
    reference = str(store.put_store(payload))
    if bytes(store.get_store(reference)) != payload:
        raise RuntimeError("Imported ROI payload failed object-store verification.")
    return reference


def _frozen_payload_sha(reference: Any, descriptor: Mapping[str,Any] | None, *, role: str) -> str:
    described=None if not descriptor else descriptor.get("sha256")
    if isinstance(described,str) and _SHA256_HEX.fullmatch(described): return described
    if isinstance(reference,str) and _SHA256_HEX.fullmatch(reference): return reference
    raise RoiInterchangeError(f"Frozen {role} payload has no immutable SHA-256 identity; freeze cannot support lossless export.")


def _descriptor(
    *, payload_ref: str, payload: bytes, encoding: str | None,
    dtype: str | None, shape: list[Any],
) -> dict[str, Any] | None:
    if not encoding or not dtype or not shape:
        return None
    try:
        resolved_shape = tuple(int(value) for value in shape)
        resolved_dtype = np.dtype(dtype)
        decoded_bytes = int(resolved_dtype.itemsize * np.prod(resolved_shape, dtype=np.int64))
    except (TypeError, ValueError, OverflowError):
        return None
    formats = {"raw": "raw_ndarray_c_order", "zstd": "zstd_ndarray_c_order"}
    return {
        "payload_ref": payload_ref, "encoding": encoding,
        "format": formats.get(encoding, encoding), "dtype": resolved_dtype.str,
        "shape": list(resolved_shape), "byte_count": decoded_bytes,
        "sha256": hashlib.sha256(payload).hexdigest(),
        "quality": None, "payload_byte_count": len(payload),
    }


def _extension_observation(connection: sqlite3.Connection, item_id: str) -> dict[str, Any] | None:
    tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "pelagia_extension_records" not in tables:
        return None
    row=connection.execute("SELECT record_json FROM pelagia_extension_records WHERE record_type='observation' AND json_extract(record_json,'$.oracle_item_id')=? LIMIT 1",(str(item_id),)).fetchone()
    return None if row is None else _json(row[0])


_OBSERVATION_FLOAT_MEASUREMENTS = (
    "area", "perimeter", "major_axis_length", "minor_axis_length",
    "centroid_x", "centroid_y", "major_axis_center_x", "major_axis_center_y",
    "major_axis_orientation_degrees", "major_axis_direction_degrees",
    "mean_gray_value",
)
_NONNEGATIVE_MEASUREMENTS = {
    "area", "perimeter", "major_axis_length", "minor_axis_length",
}
_PG_INTEGER_MIN = -(2**31)
_PG_INTEGER_MAX = 2**31 - 1


def _extension_observation_values(record: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate canonical scalar values retained by a Pelagia archive.

    These values have no equivalent in ordinary Oracle training tables.  They
    are restored only from the Pelagia observation extension and never inferred
    from the crop dimensions or pixels.
    """
    result: dict[str, Any] = {key: None for key in _OBSERVATION_FLOAT_MEASUREMENTS}
    result.update({"min_gray_value": None, "roi_index": 0, "refinement_method": None})
    if record is None:
        return result
    observation = record.get("observation")
    if not isinstance(observation, Mapping):
        raise RoiInterchangeError("Pelagia observation extension has no valid observation record.")
    for key in _OBSERVATION_FLOAT_MEASUREMENTS:
        value = observation.get(key)
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise RoiInterchangeError(f"Pelagia observation extension {key} must be numeric or null.")
        resolved = float(value)
        if not math.isfinite(resolved):
            raise RoiInterchangeError(f"Pelagia observation extension {key} must be finite.")
        if key in _NONNEGATIVE_MEASUREMENTS and resolved < 0:
            raise RoiInterchangeError(f"Pelagia observation extension {key} cannot be negative.")
        result[key] = resolved
    minimum = observation.get("min_gray_value")
    if minimum is not None:
        if (isinstance(minimum, bool) or not isinstance(minimum, int)
                or not _PG_INTEGER_MIN <= minimum <= _PG_INTEGER_MAX):
            raise RoiInterchangeError("Pelagia observation extension min_gray_value must be an integer or null.")
        result["min_gray_value"] = minimum
    roi_index = observation.get("roi_index")
    if roi_index is not None:
        if (isinstance(roi_index, bool) or not isinstance(roi_index, int)
                or not 0 <= roi_index <= _PG_INTEGER_MAX):
            raise RoiInterchangeError("Pelagia observation extension roi_index must be a non-negative integer.")
        result["roi_index"] = roi_index
    refinement_method = observation.get("refinement_method")
    if refinement_method is not None:
        if not isinstance(refinement_method, str) or not refinement_method.strip() or len(refinement_method) > 1024:
            raise RoiInterchangeError("Pelagia observation extension refinement_method is invalid.")
        result["refinement_method"] = refinement_method
    return result


def _extension_recorded_geometry(record: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if record is None:
        return None
    observation = record.get("observation")
    if not isinstance(observation, Mapping):
        raise RoiInterchangeError("Pelagia observation extension has no valid observation record.")
    keys = ("bbox_x", "bbox_y", "bbox_w", "bbox_h", "crop_bbox_x", "crop_bbox_y", "crop_bbox_w", "crop_bbox_h")
    geometry: dict[str, Any] = {}
    for key in keys:
        value = observation.get(key)
        if (value is not None and (isinstance(value, bool) or not isinstance(value, int)
                or not _PG_INTEGER_MIN <= value <= _PG_INTEGER_MAX)):
            raise RoiInterchangeError(f"Pelagia observation extension {key} must be an integer or null.")
        if key in {"bbox_w", "bbox_h", "crop_bbox_w", "crop_bbox_h"} and value is not None and value <= 0:
            raise RoiInterchangeError(f"Pelagia observation extension {key} must be positive when present.")
        geometry[key] = value
    bbox = tuple(geometry[key] for key in ("bbox_x", "bbox_y", "bbox_w", "bbox_h"))
    if any(value is None for value in bbox) and any(value is not None for value in bbox):
        raise RoiInterchangeError("Pelagia observation extension has a partial bounding box.")
    recorded = record.get("recorded_geometry")
    if recorded is not None and not isinstance(recorded, Mapping):
        raise RoiInterchangeError("Pelagia observation extension recorded_geometry is invalid.")
    geometry["coordinate_space"] = None if recorded is None else recorded.get("coordinate_space")
    if geometry["coordinate_space"] is not None and not isinstance(geometry["coordinate_space"], str):
        raise RoiInterchangeError("Pelagia observation extension geometry coordinate_space is invalid.")
    return geometry


def _import_label_history(
    cursor: Any, source: sqlite3.Connection, *, schema: str, project_id: str,
    observation_id: str, item_id: str, dataset_type: str, actor_username: str,
) -> None:
    if dataset_type == "classification":
        rows = source.execute("""SELECT annotation.*,label.name,label.parent_label_id,label.metadata_json AS label_metadata
            FROM classification_annotations annotation JOIN classification_labels label ON label.label_id=annotation.label_id
            WHERE annotation.item_id=? ORDER BY annotation.created_at,annotation.annotation_id""", (item_id,)).fetchall()
    else:
        rows = source.execute("""SELECT annotation.*,label.name,label.display_name,label.parent_label_id,
            label.rank,label.description,label.metadata_json AS label_metadata
            FROM item_label_annotations annotation JOIN annotation_labels label ON label.label_id=annotation.label_id
            WHERE annotation.item_id=? ORDER BY annotation.created_at,annotation.annotation_id""", (item_id,)).fetchall()
    parent_map: dict[str, str] = {}
    label_map: dict[str, str] = {}
    for source_row in rows:
        label_name = str(source_row["name"])
        source_label_id = str(source_row["label_id"])
        parent_label_id = label_map.get(str(source_row["parent_label_id"])) if source_row["parent_label_id"] else None
        cursor.execute(f"""INSERT INTO {schema}.classification_labels
            (project_id,name,display_name,parent_label_id,rank,description,stable_concept_id,metadata)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb) ON CONFLICT (project_id,name) DO NOTHING""",
            (project_id,label_name,source_row["display_name"] if "display_name" in source_row.keys() else None,
             parent_label_id,
             source_row["rank"] if "rank" in source_row.keys() else None,
             source_row["description"] if "description" in source_row.keys() else None,
             str(source_row["label_id"]),json.dumps({"source_label_id":source_row["label_id"],"source_metadata":_json(source_row["label_metadata"])})))
        cursor.execute(f"SELECT id FROM {schema}.classification_labels WHERE project_id=%s AND name=%s",(project_id,label_name)); label_id=cursor.fetchone()["id"]
        label_map[source_label_id]=str(label_id)
        annotation_id=str(uuid.uuid4()); parent=parent_map.get(str(source_row["parent_annotation_id"]))
        source_status=str(source_row["status"])
        status=source_status if source_status in {"accepted","ambiguous","deprecated"} else "ambiguous"
        cursor.execute(f"""INSERT INTO {schema}.roi_label_annotations
            (id,project_id,versioned_observation_id,label_id,actor_username,method,status,is_current,
             parent_annotation_id,notes,metadata,created_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s)""",
            (annotation_id,project_id,observation_id,label_id,source_row["annotator"] or actor_username,
             (source_row["source"] if "source" in source_row.keys() else source_row["method"]) or "import",
             status,bool(source_row["is_current"]),parent,source_row["notes"],
             json.dumps({"source_annotation_id":source_row["annotation_id"],"source_record":_row_json(source_row)}),source_row["created_at"]))
        parent_map[str(source_row["annotation_id"])]=annotation_id
    if dataset_type == "classification":
        reviews = source.execute("""SELECT review.*,annotation.is_current AS annotation_is_current
            FROM classification_annotation_reviews review
            JOIN classification_annotations annotation ON annotation.annotation_id=review.annotation_id
            WHERE annotation.item_id=?
            ORDER BY julianday(review.created_at),review.created_at,review.review_id""", (item_id,)).fetchall()
        current_review_id = next(
            (review["review_id"] for review in reversed(reviews) if review["annotation_is_current"]),
            None,
        )
        previous: str | None = None
        for review in reviews:
            decision = str(review["decision"])
            status = decision if decision in {"verified", "rejected", "needs_review"} else "needs_review"
            local_id = str(uuid.uuid4())
            cursor.execute(f"""INSERT INTO {schema}.observation_review_assertions
                (id,project_id,versioned_observation_id,actor_username,status,parent_review_id,is_current,created_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                (local_id,project_id,observation_id,review["reviewer"] or actor_username,status,previous,
                 review["review_id"] == current_review_id, review["created_at"]))
            previous = local_id


def _oracle_descriptor_history(source: sqlite3.Connection, item_id: str) -> dict[str, Any] | None:
    """Project native Oracle descriptor revisions into Pelagia's tag import model."""
    rows = source.execute("""
        SELECT assignment.*, definition.scope, definition.name, definition.concept_id,
               concept.display_name, parent.descriptor_id AS parent_descriptor_id,
               parent.name AS parent_name, parent.concept_id AS parent_concept_id,
               parent.scope AS parent_scope
        FROM item_descriptor_annotations assignment
        JOIN descriptor_definitions definition ON definition.descriptor_id=assignment.descriptor_id
        LEFT JOIN taxonomy_concepts concept ON concept.concept_id=definition.concept_id
        LEFT JOIN descriptor_definitions parent ON parent.descriptor_id=definition.parent_descriptor_id
        WHERE assignment.item_id=?
        ORDER BY julianday(assignment.created_at),assignment.created_at,assignment.annotation_id
    """, (item_id,)).fetchall()
    if not rows:
        return None
    tags = []
    for row in rows:
        tag = {
            "id": row["annotation_id"],
            "actor_username": row["annotator"],
            "created_at": row["created_at"],
            "parent_assertion_id": row["parent_annotation_id"],
            "is_current": bool(row["is_current"] and row["status"] == "accepted"),
            "concept": {
                "stable_concept_id": row["concept_id"] or row["descriptor_id"],
                "kind": f"{row['scope']}_tag",
                "name": row["name"],
                "display_name": row["display_name"],
            },
        }
        if row["parent_descriptor_id"]:
            tag["parent_concept"] = {
                "stable_concept_id": row["parent_concept_id"] or row["parent_descriptor_id"],
                "kind": f"{row['parent_scope']}_tag",
                "name": row["parent_name"],
            }
        tags.append(tag)
    return {"tag_history": tags}


def _restore_extension_assertions(
    cursor: Any, *, schema: str, project_id: str, import_id: str,
    observation_id: str, record: Mapping[str, Any] | None, actor_user_id: str | None,
    actor_username: str,
) -> list[str]:
    if not record:
        return []
    reviews = record.get("review_history")
    if not isinstance(reviews,list) or not reviews:
        frozen_review=record.get("frozen_review")
        reviews=[frozen_review] if isinstance(frozen_review,Mapping) else []
    review_parents: dict[str,str]={}
    for review in reviews:
        if not isinstance(review,Mapping) or review.get("status") not in {"verified","rejected","needs_review"}: continue
        local_id=str(uuid.uuid4()); source_id=str(review.get("id") or local_id)
        cursor.execute(f"""INSERT INTO {schema}.observation_review_assertions
            (id,project_id,versioned_observation_id,actor_user_id,actor_username,status,parent_review_id,is_current,created_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,coalesce(%s::timestamptz,now()))""",
            (local_id,project_id,observation_id,actor_user_id,review.get("actor_username") or actor_username,
             review["status"],review_parents.get(str(review.get("parent_review_id"))),bool(review.get("is_current",source_id==str((record.get("frozen_review") or {}).get("id")))),review.get("created_at")))
        review_parents[source_id]=local_id
    tags = record.get("tag_history")
    if not isinstance(tags,list) or not tags:
        tags=record.get("frozen_tags")
    if isinstance(tags, list) and tags:
        cursor.execute(f"SELECT id FROM {schema}.project_vocabulary_revisions WHERE project_id=%s AND source_key=%s",(project_id,f"roi-import:{import_id}")); vocabulary=cursor.fetchone()
        if vocabulary is None:
            cursor.execute(f"SELECT coalesce(max(revision),0)+1 AS revision FROM {schema}.project_vocabulary_revisions WHERE project_id=%s",(project_id,)); revision=cursor.fetchone()["revision"]
            cursor.execute(f"""INSERT INTO {schema}.project_vocabulary_revisions
                (project_id,source_key,name,state,revision,manifest,created_by_user_id,created_by_username)
                VALUES (%s,%s,%s,'draft',%s,%s::jsonb,%s,%s) RETURNING id""",
                (project_id,f"roi-import:{import_id}",f"Imported ROI vocabulary {import_id}",revision,json.dumps({"source_import_id":import_id}),actor_user_id,actor_username)); vocabulary=cursor.fetchone()
        tag_parent_map: dict[str,str]={}
        for tag in tags:
            if not isinstance(tag,Mapping): continue
            concept_snapshot=tag.get("concept") if isinstance(tag.get("concept"),Mapping) else tag
            stable=str(concept_snapshot.get("stable_concept_id") or tag.get("concept_id") or uuid.uuid4())
            parent_concept_id=None
            parent_snapshot=tag.get("parent_concept") if isinstance(tag.get("parent_concept"),Mapping) else None
            if parent_snapshot:
                parent_stable=str(parent_snapshot.get("stable_concept_id") or parent_snapshot.get("id") or uuid.uuid4())
                cursor.execute(f"""INSERT INTO {schema}.vocabulary_concepts
                    (project_id,vocabulary_revision_id,stable_concept_id,kind,name,display_name,metadata)
                    VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb) ON CONFLICT (vocabulary_revision_id,stable_concept_id) DO NOTHING""",
                    (project_id,vocabulary["id"],parent_stable,parent_snapshot.get("kind") if parent_snapshot.get("kind") in {"taxonomy","target_tag","image_tag"} else "target_tag",parent_snapshot.get("name") or parent_stable,parent_snapshot.get("display_name"),json.dumps({"source_parent_tag":parent_snapshot})))
                cursor.execute(f"SELECT id FROM {schema}.vocabulary_concepts WHERE vocabulary_revision_id=%s AND stable_concept_id=%s",(vocabulary["id"],parent_stable)); parent_concept_id=cursor.fetchone()["id"]
            cursor.execute(f"""INSERT INTO {schema}.vocabulary_concepts
                (project_id,vocabulary_revision_id,stable_concept_id,kind,name,display_name,parent_concept_id,metadata)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb) ON CONFLICT (vocabulary_revision_id,stable_concept_id) DO NOTHING""",
                (project_id,vocabulary["id"],stable,concept_snapshot.get("kind") if concept_snapshot.get("kind") in {"taxonomy","target_tag","image_tag"} else "target_tag",concept_snapshot.get("name") or stable,concept_snapshot.get("display_name"),parent_concept_id,json.dumps({"source_tag":tag})))
            cursor.execute(f"SELECT id FROM {schema}.vocabulary_concepts WHERE vocabulary_revision_id=%s AND stable_concept_id=%s",(vocabulary["id"],stable)); concept=cursor.fetchone()
            local_tag_id=str(uuid.uuid4()); source_tag_id=str(tag.get("id") or local_tag_id)
            cursor.execute(f"""INSERT INTO {schema}.observation_tag_assertions
                (id,project_id,versioned_observation_id,concept_id,actor_user_id,actor_username,parent_assertion_id,is_current,created_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,coalesce(%s::timestamptz,now())) ON CONFLICT DO NOTHING""",
                (local_tag_id,project_id,observation_id,concept["id"],actor_user_id,tag.get("actor_username") or actor_username,tag_parent_map.get(str(tag.get("parent_assertion_id"))),bool(tag.get("is_current",True)),tag.get("created_at")))
            tag_parent_map[source_tag_id]=local_tag_id
    memberships=record.get("collection_memberships")
    return [str(item.get("name")).strip() for item in memberships if isinstance(item,Mapping) and str(item.get("name") or "").strip()] if isinstance(memberships,list) else []


def _restore_extension_annotation_history(
    cursor: Any, *, schema: str, project_id: str, observation_id: str,
    record: Mapping[str,Any], actor_username: str,
) -> bool:
    history=record.get("annotation_history")
    if not isinstance(history,list) or not history:
        return False
    parent_map: dict[str,str]={}
    label_map: dict[str,str]={}
    frozen_id=str((record.get("frozen_annotation") or {}).get("id") or "")
    for source in history:
        if not isinstance(source,Mapping): continue
        snapshot=source.get("label_snapshot") or {}
        name=str(snapshot.get("name") or snapshot.get("display_name") or source.get("label_id") or "unknown")
        source_label_id=str(snapshot.get("id") or snapshot.get("label_id") or source.get("label_id"))
        parent_label_id=label_map.get(str(snapshot.get("parent_label_id"))) if snapshot.get("parent_label_id") else None
        cursor.execute(f"""INSERT INTO {schema}.classification_labels
            (project_id,name,display_name,parent_label_id,rank,description,stable_concept_id,metadata)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb) ON CONFLICT (project_id,name) DO NOTHING""",
            (project_id,name,snapshot.get("display_name"),parent_label_id,snapshot.get("rank"),snapshot.get("description"),snapshot.get("stable_concept_id") or str(source.get("label_id")),json.dumps({"source_label_snapshot":snapshot})))
        cursor.execute(f"SELECT id FROM {schema}.classification_labels WHERE project_id=%s AND name=%s",(project_id,name)); label_id=cursor.fetchone()["id"]
        label_map[source_label_id]=str(label_id)
        local_id=str(uuid.uuid4()); source_id=str(source.get("id") or local_id)
        source_status=str(source.get("status") or "ambiguous")
        status=source_status if source_status in {"accepted","ambiguous","deprecated"} else "ambiguous"
        cursor.execute(f"""INSERT INTO {schema}.roi_label_annotations
            (id,project_id,versioned_observation_id,label_id,actor_username,method,status,is_current,parent_annotation_id,notes,metadata,created_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,coalesce(%s::timestamptz,now()))""",
            (local_id,project_id,observation_id,label_id,source.get("actor_username") or actor_username,source.get("method") or "import",status,bool(source.get("is_current",source_id==frozen_id)),parent_map.get(str(source.get("parent_annotation_id"))),source.get("notes"),json.dumps({"source_annotation":source}),source.get("created_at")))
        parent_map[source_id]=local_id
    return True


def _import_oracle_evidence(
    cursor: Any, source: sqlite3.Connection, repository: Any, *, project_id: str,
    import_id: str, observation_id: str, item_id: str, hot_store: Any,
) -> None:
    tables = {row[0] for row in source.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {"model_evidence", "inference_runs", "evidence_arrays"}.issubset(tables):
        return
    evidence_rows = source.execute("""SELECT evidence.*,run.*,
            label.name AS predicted_label_name,label.metadata_json AS predicted_label_metadata
        FROM model_evidence evidence
        JOIN inference_runs run ON run.inference_run_id=evidence.inference_run_id
        LEFT JOIN annotation_labels label ON label.label_id=evidence.predicted_label_id
        WHERE evidence.item_id=? ORDER BY evidence.created_at,evidence.evidence_id""", (item_id,)).fetchall()
    for evidence in evidence_rows:
        run_id = str(uuid.uuid5(uuid.UUID(str(import_id)), f"oracle-inference:{evidence['inference_run_id']}"))
        cursor.execute(f"""INSERT INTO {repository.schema}.classification_inference_runs
            (id,project_id,model_selector,status,parameters,metadata,created_at,completed_at,
             oracle_artifact_id,oracle_artifact_fingerprint_sha256,oracle_output_schema_version)
            VALUES (%s,%s,%s,'complete',%s::jsonb,%s::jsonb,%s,%s,%s,%s,%s)
            ON CONFLICT (id) DO NOTHING""", (
            run_id,project_id,evidence["name"] or evidence["model_artifact_id"] or "imported-oracle-model",
            evidence["parameters_json"] or "{}",json.dumps({"source_inference_run":_row_json(evidence)}),
            evidence["created_at"],evidence["completed_at"],evidence["model_artifact_id"],
            evidence["model_artifact_fingerprint_sha256"],evidence["input_contract_json"],
        ))
        label_id = None
        if evidence["predicted_label_id"]:
            label_name = str(evidence["predicted_label_name"] or evidence["predicted_label_id"])
            cursor.execute(f"""INSERT INTO {repository.schema}.classification_labels
                (project_id,name,stable_concept_id,metadata) VALUES (%s,%s,%s,%s::jsonb)
                ON CONFLICT (project_id,name) DO NOTHING""",
                (project_id,label_name,str(evidence["predicted_label_id"]),json.dumps({"source_metadata":_json(evidence["predicted_label_metadata"])})))
            cursor.execute(f"SELECT id FROM {repository.schema}.classification_labels WHERE project_id=%s AND name=%s",(project_id,label_name))
            label_id=cursor.fetchone()["id"]
        payload_refs: dict[str, tuple[str,str,sqlite3.Row]] = {}
        for role, column in (("logits","logits_array_id"),("embedding","embedding_array_id"),("output","output_array_id")):
            array_id=evidence[column]
            if not array_id:
                continue
            array=source.execute("SELECT * FROM evidence_arrays WHERE array_id=?",(array_id,)).fetchone()
            if array is None or array["payload"] is None:
                raise RoiInterchangeError(f"Evidence array {array_id} is missing its inline payload.")
            payload=bytes(array["payload"]); digest=hashlib.sha256(payload).hexdigest()
            if digest != array["content_sha256"]:
                raise RoiInterchangeError(f"Evidence array {array_id} checksum mismatch.")
            reference=_put_verified(hot_store,payload)
            cursor.execute(f"""INSERT INTO {repository.schema}.roi_interchange_payloads
                (import_id,project_id,source_asset_id,payload_ref,payload_sha256,payload_bytes,
                 encoding,media_type,shape,dtype,metadata,source_item_id,graph_scope)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s::jsonb,%s,'item') ON CONFLICT DO NOTHING""",
                (import_id,project_id,f"evidence:{array_id}",reference,digest,len(payload),array["encoding"],
                 array["media_type"],array["shape_json"],array["dtype"],array["metadata_json"] or "{}",item_id))
            payload_refs[role]=(reference,digest,array)
        embedding=payload_refs.get("embedding")
        evidence_id=str(uuid.uuid5(uuid.UUID(str(import_id)),f"oracle-evidence:{evidence['evidence_id']}"))
        packet=dict(_json(evidence["packet_json"]))
        packet["source_model_evidence"]=_row_json(evidence)
        packet["payload_roles"]={role:{"payload_ref":value[0],"sha256":value[1],"source_array_id":value[2]["array_id"]} for role,value in payload_refs.items()}
        cursor.execute(f"""INSERT INTO {repository.schema}.classification_evidence
            (id,project_id,refined_detection_id,versioned_observation_id,inference_run_id,
             predicted_label_id,predicted_label_name,confidence,prototype_similarity,knn_agreement,
             knn_weighted_support,knn_margin,embedding_payload_ref,embedding_dtype,embedding_shape,
             embedding_sha256,evidence_packet,oracle_result,created_at)
            VALUES (%s,%s,NULL,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s::jsonb,%s::jsonb,%s)
            ON CONFLICT DO NOTHING""",(
            evidence_id,project_id,observation_id,run_id,label_id,evidence["predicted_label_name"],
            evidence["prediction_confidence"],evidence["nearest_neighbor_similarity"],
            evidence["top_k_label_agreement"],evidence["weighted_label_support"],evidence["label_margin"],
            None if embedding is None else embedding[0],None if embedding is None else embedding[2]["dtype"],
            json.dumps([] if embedding is None else _json(embedding[2]["shape_json"],[])),
            None if embedding is None else embedding[1],json.dumps(packet),evidence["metadata_json"] or "{}",evidence["created_at"],
        ))


def _restore_extension_evidence(
    cursor: Any, *, schema: str, project_id: str, import_id: str,
    observation_id: str, record: Mapping[str, Any] | None,
) -> None:
    history = None if record is None else record.get("evidence_history")
    if not isinstance(history, list):
        return
    for source in history:
        if not isinstance(source, Mapping):
            continue
        run = source.get("inference_run") if isinstance(source.get("inference_run"), Mapping) else {}
        source_run_id=str(run.get("id") or source.get("inference_run_id") or source.get("id"))
        run_id=str(uuid.uuid5(uuid.UUID(str(import_id)),f"pelagia-inference:{source_run_id}"))
        cursor.execute(f"""INSERT INTO {schema}.classification_inference_runs
            (id,project_id,model_selector,status,parameters,metadata,created_at,completed_at,
             oracle_artifact_id,oracle_artifact_fingerprint_sha256,oracle_output_schema_version)
            VALUES (%s,%s,%s,'complete',%s::jsonb,%s::jsonb,coalesce(%s::timestamptz,now()),
                    coalesce(%s::timestamptz,now()),%s,%s,%s) ON CONFLICT (id) DO NOTHING""",(
            run_id,project_id,run.get("model_selector") or "imported-pelagia-model",
            json.dumps(run.get("parameters") or {}),json.dumps({"source_inference_run":run}),
            run.get("created_at"),run.get("completed_at"),run.get("oracle_artifact_id"),
            run.get("oracle_artifact_fingerprint_sha256"),run.get("oracle_output_schema_version"),
        ))
        embedding_ref=None
        payload_id=f"extension:evidence:{source.get('id')}:embedding"
        cursor.execute(f"SELECT payload_ref,payload_sha256 FROM {schema}.roi_interchange_payloads WHERE import_id=%s AND project_id=%s AND source_asset_id=%s",(import_id,project_id,payload_id))
        payload=cursor.fetchone()
        if payload is not None:
            embedding_ref=payload["payload_ref"]
            if source.get("embedding_sha256") and source.get("embedding_sha256") != payload["payload_sha256"]:
                raise RoiInterchangeError(f"Evidence payload checksum mismatch for {source.get('id')}.")
        evidence_id=str(uuid.uuid5(uuid.UUID(str(import_id)),f"pelagia-evidence:{source.get('id')}"))
        cursor.execute(f"""INSERT INTO {schema}.classification_evidence
            (id,project_id,refined_detection_id,versioned_observation_id,inference_run_id,
             predicted_class_index,predicted_label_name,confidence,entropy,probability_margin,
             prototype_class_index,prototype_similarity,prototype_margin,knn_class_index,
             knn_agreement,knn_weighted_support,knn_margin,embedding_payload_ref,embedding_dtype,
             embedding_shape,embedding_sha256,probabilities,evidence_packet,oracle_result,created_at)
            VALUES (%s,%s,NULL,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,
                    %s::jsonb,%s::jsonb,%s::jsonb,coalesce(%s::timestamptz,now())) ON CONFLICT DO NOTHING""",(
            evidence_id,project_id,observation_id,run_id,source.get("predicted_class_index"),
            source.get("predicted_label_name"),source.get("confidence"),source.get("entropy"),
            source.get("probability_margin"),source.get("prototype_class_index"),source.get("prototype_similarity"),
            source.get("prototype_margin"),source.get("knn_class_index"),source.get("knn_agreement"),
            source.get("knn_weighted_support"),source.get("knn_margin"),embedding_ref,source.get("embedding_dtype"),
            json.dumps(source.get("embedding_shape")),source.get("embedding_sha256"),json.dumps(source.get("probabilities") or []),
            json.dumps(source.get("evidence_packet") or {}),json.dumps(source.get("oracle_result") or {}),source.get("created_at"),
        ))


def _source_row_owners(connection: sqlite3.Connection) -> tuple[dict[str,str],dict[str,str],dict[str,str]]:
    asset: dict[str,str]={}; arrays: dict[str,str]={}; reviews: dict[str,str]={}
    tables={str(row[0]) for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "classification_items" in tables:
        for row in connection.execute("SELECT item_id,image_asset_id FROM classification_items"):
            asset.setdefault(str(row[1]),str(row[0]))
    if "mask_refinement_items" in tables:
        for row in connection.execute("SELECT item_id,image_asset_id,candidate_mask_asset_id FROM mask_refinement_items"):
            asset.setdefault(str(row[1]),str(row[0]))
            if row[2]: asset.setdefault(str(row[2]),str(row[0]))
    if "mask_annotations" in tables:
        for row in connection.execute("SELECT item_id,mask_asset_id FROM mask_annotations"):
            asset.setdefault(str(row[1]),str(row[0]))
    if "model_evidence" in tables:
        for row in connection.execute("SELECT item_id,logits_array_id,embedding_array_id,output_array_id FROM model_evidence"):
            for value in row[1:]:
                if value: arrays.setdefault(str(value),str(row[0]))
    if {"classification_annotation_reviews","classification_annotations"}.issubset(tables):
        for row in connection.execute("""SELECT review.review_id,annotation.item_id
            FROM classification_annotation_reviews review JOIN classification_annotations annotation
              ON annotation.annotation_id=review.annotation_id"""):
            reviews[str(row[0])]=str(row[1])
    return asset,arrays,reviews


def _unknown_extension_rows(connection: sqlite3.Connection) -> Iterator[tuple[str, str | None, dict[str, Any], str | None, str]]:
    asset_owners,array_owners,review_owners=_source_row_owners(connection)
    tables = [row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    for table in tables:
        if table.startswith("sqlite_") or table in {"pelagia_extension_manifest","pelagia_extension_records","pelagia_extension_payloads"}:
            continue
        quoted = table.replace('"', '""')
        schema = connection.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()[0]
        known=table in _KNOWN_TABLES
        yield "source_table_schema", table, {"table": table, "sql": schema,
            "known_to_importer": known}, None, "dataset" if known else "opaque_unscoped"
        for position, row in enumerate(connection.execute(f'SELECT * FROM "{quoted}"')):
            keys=set(row.keys()); owner=None
            if "item_id" in keys and row["item_id"] is not None: owner=str(row["item_id"])
            elif "asset_id" in keys and row["asset_id"] is not None: owner=asset_owners.get(str(row["asset_id"]))
            elif "array_id" in keys and row["array_id"] is not None: owner=array_owners.get(str(row["array_id"]))
            elif "review_id" in keys and row["review_id"] is not None: owner=review_owners.get(str(row["review_id"]))
            scope="item" if owner is not None else "dataset" if known else "opaque_unscoped"
            yield "source_table_row", f"{table}:{position}", {"table": table, "row": _known_row_json(row) if known else _row_json(row)}, owner, scope


def _future_known_blob_cells(connection: sqlite3.Connection) -> Iterator[tuple[str,str,bytes,str | None]]:
    asset_owners,array_owners,review_owners=_source_row_owners(connection)
    captured={"assets":{"payload"},"evidence_arrays":{"payload"}}
    tables=[str(row[0]) for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    for table in tables:
        if table not in _KNOWN_TABLES: continue
        blob_columns=[str(row[1]) for row in connection.execute(f'PRAGMA table_info("{table.replace(chr(34),chr(34)*2)}")') if str(row[1]) not in captured.get(table,set())]
        if not blob_columns: continue
        quoted=table.replace('"','""')
        for position,row in enumerate(connection.execute(f'SELECT * FROM "{quoted}"')):
            keys=set(row.keys()); owner=None
            if "item_id" in keys and row["item_id"] is not None: owner=str(row["item_id"])
            elif "asset_id" in keys and row["asset_id"] is not None: owner=asset_owners.get(str(row["asset_id"]))
            elif "array_id" in keys and row["array_id"] is not None: owner=array_owners.get(str(row["array_id"]))
            elif "review_id" in keys and row["review_id"] is not None: owner=review_owners.get(str(row["review_id"]))
            for column in blob_columns:
                if isinstance(row[column],bytes): yield table,f"{position}:{column}",bytes(row[column]),owner


def _pelagia_extension_rows(connection: sqlite3.Connection) -> Iterator[tuple[str, str | None, dict[str, Any], str | None, str]]:
    tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "pelagia_extension_records" not in tables:
        return
    for row in connection.execute("SELECT record_type,source_id,record_json FROM pelagia_extension_records ORDER BY position"):
        record=_json(row[2]); envelope=record.pop("_pelagia_interchange_scope",{}) if isinstance(record,dict) else {}
        owner=envelope.get("source_item_id") or (record.get("oracle_item_id") if isinstance(record,Mapping) else None)
        scope=envelope.get("graph_scope") or ("item" if owner is not None else "opaque_unscoped")
        yield str(row[0]), None if row[1] is None else str(row[1]), record, None if owner is None else str(owner), str(scope)


def import_roi_dataset(
    repository: Any, source_path: str | Path, *, project_id: str, import_id: str,
    collection_name: str, actor_user_id: str | None, actor_username: str,
    duplicate_policy: str, mask_policy: str, mask_preset_revision_id: str | None,
    expected_source_sha256: str | None = None,
    worker_id: str | None = None, lease_token: str | None = None,
    checkpoint: Callable[[], None] | None = None,
    progress_callback: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    source = Path(source_path).resolve()
    temporary, source_db, archive_metadata = _validated_copy(source)
    try:
        source_hash = str(archive_metadata["admitted_source_sha256"])
        source_size = int(archive_metadata["admitted_source_size_bytes"])
        if expected_source_sha256 is not None and source_hash != expected_source_sha256:
            raise RoiInterchangeError("ROI dataset bytes changed after preview; preview the source again before importing.")
        info = read_dataset_info(source_db)
        total = int(source_db.execute("SELECT count(*) FROM dataset_items").fetchone()[0])
        with repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(f"SELECT * FROM {repository.schema}.roi_interchange_imports WHERE id=%s AND project_id=%s FOR UPDATE",(import_id,project_id)); current_operation=cursor.fetchone()
            if current_operation is None: raise KeyError(import_id)
            if current_operation["status"] == "completed":
                connection.commit(); return dict(current_operation.get("report") or {})
            if worker_id is not None and current_operation["job_id"] is not None:
                cursor.execute(f"SELECT id FROM {repository.schema}.processing_jobs WHERE id=%s AND project_id=%s AND worker_id=%s AND lease_token=%s AND status IN ('leased','working') FOR UPDATE",(current_operation["job_id"],project_id,worker_id,lease_token))
                if cursor.fetchone() is None:
                    raise RoiInterchangeError("ROI import worker no longer owns the durable operation lease.")
            cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",(f"roi-import:{project_id}:{source_hash}",))
            cursor.execute(f"""UPDATE {repository.schema}.roi_interchange_imports SET status='running',
                started_at=coalesce(started_at,now()),source_sha256=%s,source_size_bytes=%s,
                source_kind=%s,oracle_dataset_id=%s,oracle_revision_id=%s,oracle_dataset_type=%s,
                oracle_schema_version=%s,error=NULL WHERE id=%s AND project_id=%s""",
                (source_hash,source_size,"oracle_portable" if source.is_dir() else "pelagia_archive" if "archive_member" in archive_metadata else "oracle_sqlite",info["dataset_id"],info["revision_id"],info["dataset_type"],info["schema_version"],import_id,project_id))
            cursor.execute(f"""SELECT id,report,mask_policy,mask_preset_revision_id FROM {repository.schema}.roi_interchange_imports
                WHERE project_id=%s AND source_sha256=%s AND status IN ('running','completed') AND id<>%s
                ORDER BY (status='completed') DESC,completed_at LIMIT 1""",(project_id,source_hash,import_id)); prior=cursor.fetchone()
            if prior is not None:
                cursor.execute(f"SELECT status FROM {repository.schema}.roi_interchange_imports WHERE id=%s",(prior["id"],)); prior_status=cursor.fetchone()["status"]
                if prior_status == "running":
                    raise RoiInterchangeError("These exact ROI dataset bytes are already being imported into this project.")
                if duplicate_policy == "reject":
                    raise RoiInterchangeError("These exact ROI dataset bytes were already imported into this project.")
                if prior["mask_policy"] != mask_policy or (None if prior["mask_preset_revision_id"] is None else str(prior["mask_preset_revision_id"])) != (None if mask_preset_revision_id is None else str(mask_preset_revision_id)):
                    raise RoiInterchangeError("These bytes were previously imported with a different mask derivation policy; reuse would change scientific provenance.")
                cursor.execute(f"SELECT observation_id FROM {repository.schema}.roi_interchange_items WHERE project_id=%s AND import_id=%s ORDER BY source_item_id",(project_id,prior["id"])); reused=[str(row["observation_id"]) for row in cursor.fetchall()]
                collection=ReviewCollectionRepository(repository).create_imported_in_cursor(cursor,project_id=project_id,name=collection_name,actor_user_id=actor_user_id,actor_username=actor_username)
                attached=ReviewCollectionRepository(repository).attach_members_in_cursor(cursor,project_id=project_id,collection_id=str(collection["id"]),observation_ids=reused,actor_user_id=actor_user_id,actor_username=actor_username)
                report={"schema":"pelagia.roi-import-report.v1","import_id":str(import_id),"source_sha256":source_hash,"dataset":info,"imported_count":0,"reused_count":len(reused),"reused_from_import_id":str(prior["id"]),"collection_id":str(collection["id"]),"collection_membership":attached,"mask_policy":"preserved_from_existing_import"}
                cursor.execute(f"""UPDATE {repository.schema}.roi_interchange_imports SET status='completed',source_sha256=%s,
                    source_size_bytes=%s,source_kind=%s,oracle_dataset_id=%s,oracle_revision_id=%s,
                    oracle_dataset_type=%s,oracle_schema_version=%s,collection_id=%s,reused_count=%s,
                    report=%s::jsonb,completed_at=now() WHERE id=%s AND project_id=%s""",
                    (source_hash,source_size,"oracle_portable" if source.is_dir() else "pelagia_archive" if "archive_member" in archive_metadata else "oracle_sqlite",info["dataset_id"],info["revision_id"],info["dataset_type"],info["schema_version"],collection["id"],len(reused),json.dumps(report),import_id,project_id)); connection.commit(); return report
        preset: dict[str, Any] | None = None
        if mask_policy == "derive_missing":
            with repository.connect() as connection, connection.cursor() as cursor:
                cursor.execute(f"""SELECT id,config_hash,pipeline_version,settings_schema_version,settings
                    FROM {repository.schema}.processing_preset_revisions WHERE id=%s AND project_id=%s""",
                    (mask_preset_revision_id, project_id))
                preset = cursor.fetchone()
            if preset is None:
                raise RoiInterchangeError("Selected mask preset revision is unavailable in this project.")
        hot_store = project_hot_store(repository, project_id)
        if hot_store is None:
            raise RuntimeError("Hot object storage is required for ROI import.")
        generation_id = str(uuid.uuid4())
        generation_manifest = {
            "schema": "pelagia.roi-import-generation.v1", "source_sha256": source_hash,
            "source_dataset_id": info["dataset_id"], "source_revision_id": info["revision_id"],
            "mask_policy": mask_policy,
            "mask_derivation": None if preset is None else {
                "algorithm": "pelagia.imported-roi-threshold-only.v1",
                "scope": "threshold the decoded imported ROI crop without source-frame preprocessing, calibration, polarity correction, or morphology",
                "preset_revision_id": str(preset["id"]), "config_hash": preset["config_hash"],
                "pipeline_version": preset["pipeline_version"],
                "settings_schema_version": preset["settings_schema_version"],
                "resolved_threshold_settings": _threshold_settings(preset["settings"]),
            },
        }
        fingerprint = hashlib.sha256(json.dumps(generation_manifest, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        with repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(f"SELECT * FROM {repository.schema}.roi_interchange_imports WHERE id=%s AND project_id=%s FOR UPDATE", (import_id, project_id))
            operation = cursor.fetchone()
            if operation is None:
                raise KeyError(import_id)
            cursor.execute(f"UPDATE {repository.schema}.roi_interchange_imports SET mask_derivation_manifest=%s::jsonb WHERE id=%s",
                (None if generation_manifest["mask_derivation"] is None else json.dumps(generation_manifest["mask_derivation"]),import_id))
            cursor.execute(f"""INSERT INTO {repository.schema}.roi_interchange_generations
                (id,project_id,import_id,source_sha256,source_dataset_id,source_revision_id,
                 source_dataset_type,source_schema_name,source_schema_version,job_id,fingerprint,manifest)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)
                ON CONFLICT (project_id,import_id) DO NOTHING""",
                (generation_id,project_id,import_id,source_hash,info["dataset_id"],info["revision_id"],info["dataset_type"],info["schema_name"],info["schema_version"],operation["job_id"],fingerprint,json.dumps(generation_manifest)))
            cursor.execute(f"SELECT id FROM {repository.schema}.roi_interchange_generations WHERE project_id=%s AND import_id=%s",(project_id,import_id)); generation_id=str(cursor.fetchone()["id"])
            collection = ReviewCollectionRepository(repository).create_imported_in_cursor(cursor,project_id=project_id,name=collection_name,actor_user_id=actor_user_id,actor_username=actor_username)
            cursor.execute(f"UPDATE {repository.schema}.roi_interchange_imports SET collection_id=%s WHERE id=%s",(collection["id"],import_id))
            connection.commit()

        source_tables = {row[0] for row in source_db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        extension_tables={"pelagia_extension_manifest","pelagia_extension_records","pelagia_extension_payloads"}
        if source_tables & extension_tables:
            if not extension_tables.issubset(source_tables):
                raise RoiInterchangeError("Pelagia archive extension tables are incomplete.")
            manifests=source_db.execute("SELECT * FROM pelagia_extension_manifest").fetchall()
            if len(manifests)!=1 or manifests[0]["singleton"]!=1 or manifests[0]["schema_name"]!="pelagia_roi_archive" or manifests[0]["schema_version"]!="1.0":
                raise RoiInterchangeError("Pelagia archive extension manifest is missing, duplicated, or unsupported.")
        extension_payload_owners: dict[str,str]={}
        if "pelagia_extension_records" in source_tables:
            for extension_record in source_db.execute("SELECT record_json FROM pelagia_extension_records WHERE record_type='observation'"):
                owner_record=_json(extension_record[0]); owner=owner_record.get("oracle_item_id")
                if not owner: continue
                for key in ("retained_truth_mask_payload_id","retained_candidate_mask_payload_id","retained_mask_payload_id"):
                    if owner_record.get(key): extension_payload_owners[str(owner_record[key])]=str(owner)
                for evidence_record in owner_record.get("evidence_history") or []:
                    if isinstance(evidence_record,Mapping) and evidence_record.get("id"):
                        extension_payload_owners[f"evidence:{evidence_record['id']}:embedding"]=str(owner)
        if "pelagia_extension_payloads" in source_tables:
            for extension_payload in source_db.execute("SELECT * FROM pelagia_extension_payloads ORDER BY payload_id"):
                payload = bytes(extension_payload["payload"])
                digest = hashlib.sha256(payload).hexdigest()
                if digest != extension_payload["content_sha256"]:
                    raise RoiInterchangeError("Pelagia extension payload checksum mismatch.")
                payload_ref = _put_verified(hot_store, payload)
                extension_metadata = _json(extension_payload["metadata_json"])
                extension_owner=extension_metadata.get("source_item_id") or extension_payload_owners.get(str(extension_payload["payload_id"]))
                extension_scope=extension_metadata.get("graph_scope") or ("item" if extension_owner is not None else "opaque_unscoped")
                with repository.connect() as connection, connection.cursor() as cursor:
                    cursor.execute(f"""INSERT INTO {repository.schema}.roi_interchange_payloads
                        (import_id,project_id,source_asset_id,payload_ref,payload_sha256,payload_bytes,
                         encoding,media_type,shape,dtype,metadata,source_item_id,graph_scope)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s::jsonb,%s,%s)
                        ON CONFLICT DO NOTHING""",
                        (import_id,project_id,f"extension:{extension_payload['payload_id']}",payload_ref,digest,len(payload),
                         extension_metadata.get("encoding") or "opaque",extension_metadata.get("media_type"),
                         json.dumps(extension_metadata.get("shape")) if extension_metadata.get("shape") is not None else None,
                         extension_metadata.get("dtype"),json.dumps(extension_metadata),extension_owner,
                         extension_scope))
                    connection.commit()

        opaque_blob_batch=[]; opaque_blob_bytes=0
        for table,cell_id,payload,owner in _future_known_blob_cells(source_db):
            digest=hashlib.sha256(payload).hexdigest(); reference=_put_verified(hot_store,payload)
            opaque_blob_batch.append((import_id,project_id,f"opaque-cell:{table}:{cell_id}",reference,digest,len(payload),json.dumps({"table":table,"cell":cell_id}),owner,"item" if owner else "opaque_unscoped")); opaque_blob_bytes+=len(payload)
            if len(opaque_blob_batch)>=_BATCH_ROWS or opaque_blob_bytes>=_BATCH_BYTES:
                with repository.connect() as connection, connection.cursor() as cursor:
                    cursor.executemany(f"""INSERT INTO {repository.schema}.roi_interchange_payloads
                      (import_id,project_id,source_asset_id,payload_ref,payload_sha256,payload_bytes,encoding,metadata,source_item_id,graph_scope)
                      VALUES (%s,%s,%s,%s,%s,%s,'opaque',%s::jsonb,%s,%s) ON CONFLICT DO NOTHING""",opaque_blob_batch); connection.commit()
                opaque_blob_batch=[]; opaque_blob_bytes=0
        if opaque_blob_batch:
            with repository.connect() as connection, connection.cursor() as cursor:
                cursor.executemany(f"""INSERT INTO {repository.schema}.roi_interchange_payloads
                  (import_id,project_id,source_asset_id,payload_ref,payload_sha256,payload_bytes,encoding,metadata,source_item_id,graph_scope)
                  VALUES (%s,%s,%s,%s,%s,%s,'opaque',%s::jsonb,%s,%s) ON CONFLICT DO NOTHING""",opaque_blob_batch); connection.commit()

        extension_position=0; extension_hasher=hashlib.sha256(b"pelagia-extension-stage:v1\0"); extension_batch=[]; extension_batch_bytes=0
        staged_iterators=(_pelagia_extension_rows(source_db),_unknown_extension_rows(source_db))
        for staged_iterator in staged_iterators:
            for record_type,source_id,record,source_item_id,graph_scope in staged_iterator:
                serialized=json.dumps(record,sort_keys=True,separators=(",",":"),default=str)
                extension_hasher.update(json.dumps([extension_position,record_type,source_id,serialized,source_item_id,graph_scope],separators=(",",":"),default=str).encode())
                extension_batch.append((import_id,project_id,extension_position,record_type,source_id,serialized,source_item_id,graph_scope)); extension_position+=1; extension_batch_bytes+=len(serialized)
                if len(extension_batch)>=_BATCH_ROWS or extension_batch_bytes>=_BATCH_BYTES:
                    with repository.connect() as connection, connection.cursor() as cursor:
                        cursor.executemany(f"INSERT INTO {repository.schema}.roi_interchange_extension_records (import_id,project_id,position,record_type,source_id,record,source_item_id,graph_scope) VALUES (%s,%s,%s,%s,%s,%s::jsonb,%s,%s) ON CONFLICT DO NOTHING",extension_batch); connection.commit()
                    extension_batch=[]; extension_batch_bytes=0
        if extension_batch:
            with repository.connect() as connection, connection.cursor() as cursor:
                cursor.executemany(f"INSERT INTO {repository.schema}.roi_interchange_extension_records (import_id,project_id,position,record_type,source_id,record,source_item_id,graph_scope) VALUES (%s,%s,%s,%s,%s,%s::jsonb,%s,%s) ON CONFLICT DO NOTHING",extension_batch); connection.commit()
        with repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(f"SELECT count(*) AS count FROM {repository.schema}.roi_interchange_extension_records WHERE import_id=%s AND project_id=%s",(import_id,project_id))
            if int(cursor.fetchone()["count"])!=extension_position: raise RoiInterchangeError("ROI extension staging checkpoint is incomplete.")

        completed = 0
        for row in _asset_rows(source_db, info["dataset_type"]):
            if checkpoint: checkpoint()
            with repository.connect() as connection, connection.cursor() as cursor:
                cursor.execute(f"SELECT observation_id FROM {repository.schema}.roi_interchange_items WHERE import_id=%s AND project_id=%s AND source_item_id=%s",(import_id,project_id,row["item_id"])); existing_item=cursor.fetchone()
            if existing_item is not None:
                completed += 1
                if progress_callback and (completed % _BATCH_ROWS == 0 or completed == total): progress_callback(completed,total,"Resuming ROI observation import")
                continue
            if row["image_payload"] is None:
                raise RoiInterchangeError(f"Item {row['item_id']} uses an external-only image asset; portable import cannot dereference it.")
            image_payload = bytes(row["image_payload"])
            if hashlib.sha256(image_payload).hexdigest() != row["image_sha256"]:
                raise RoiInterchangeError(f"Item {row['item_id']} image checksum differs from its asset record.")
            roi_ref = _put_verified(hot_store, image_payload)
            shape = _json(row["image_shape_json"], [])
            image = _decode(image_payload,str(row["image_encoding"]),shape,row["image_dtype"])
            if image.dtype.hasobject or image.dtype.kind not in "biuf" or image.ndim not in {2,3}:
                raise RoiInterchangeError(f"Item {row['item_id']} is not a supported numeric scientific image.")
            extension_observation = _extension_observation(source_db,str(row["item_id"]))
            if extension_observation is not None:
                expected_binding=extension_observation.get("oracle_item_binding")
                current_binding=_oracle_item_binding(source_db,str(row["item_id"]),info["dataset_type"])
                if not isinstance(expected_binding,Mapping) or expected_binding.get("sha256") != current_binding["sha256"]:
                    raise RoiInterchangeError(f"Item {row['item_id']} Oracle training rows diverge from the Pelagia extension.")
                if extension_observation.get("roi_payload_sha256") != row["image_sha256"]:
                    raise RoiInterchangeError(f"Item {row['item_id']} ROI pixels diverge from the Pelagia extension.")
            retained_values = _extension_observation_values(extension_observation)
            retained_geometry = _extension_recorded_geometry(extension_observation)
            mask_row = _current_mask(source_db, str(row["item_id"])) if info["dataset_type"] == "mask_refinement" else None
            mask_payload: bytes | None = None
            mask_encoding = mask_format = mask_dtype = None
            mask_shape: list[Any] = []
            mask_source_id: str | None = None
            derivation: dict[str, Any] | None = None
            if mask_row is not None:
                if mask_row["payload"] is None:
                    raise RoiInterchangeError(f"Item {row['item_id']} current mask is external-only.")
                mask_payload = bytes(mask_row["payload"]); mask_encoding=str(mask_row["encoding"])
                mask_format=mask_encoding; mask_dtype=mask_row["dtype"]; mask_shape=_json(mask_row["shape_json"],[])
                mask_source_id=str(mask_row["asset_id"])
                _valid_mask(_decode(mask_payload,mask_encoding,mask_shape,mask_dtype),image)
            elif extension_observation and (extension_observation.get("retained_truth_mask_payload_id") or extension_observation.get("retained_mask_payload_id")):
                retained_mask_payload_id=extension_observation.get("retained_truth_mask_payload_id") or extension_observation.get("retained_mask_payload_id")
                extension_mask = source_db.execute(
                    "SELECT * FROM pelagia_extension_payloads WHERE payload_id=?",
                    (str(retained_mask_payload_id),),
                ).fetchone()
                if extension_mask is None:
                    raise RoiInterchangeError(f"Item {row['item_id']} retained mask payload is missing.")
                mask_payload = bytes(extension_mask["payload"])
                if hashlib.sha256(mask_payload).hexdigest() != extension_mask["content_sha256"]:
                    raise RoiInterchangeError(f"Item {row['item_id']} retained mask checksum differs from its extension record.")
                mask_metadata = _json(extension_mask["metadata_json"])
                mask_encoding = str(mask_metadata.get("encoding") or "raw")
                mask_format = str(mask_metadata.get("format") or mask_encoding)
                mask_dtype = mask_metadata.get("dtype")
                mask_shape = list(mask_metadata.get("shape") or [])
                mask_source_id = f"extension:{extension_mask['payload_id']}"
                _valid_mask(_decode(mask_payload,mask_encoding,mask_shape,mask_dtype),image)
            elif preset is not None:
                gray = as_grayscale_array(image)
                mask = calculate_threshold_mask(gray, **_threshold_settings(preset["settings"]))
                mask_payload, mask_encoding, mask_format = encode_array_payload(mask, "png")
                mask_dtype=mask.dtype.str; mask_shape=list(mask.shape)
                derivation={"schema":"pelagia.missing-mask-derivation.v1","algorithm":"pelagia.imported-roi-threshold-only.v1","scope":"decoded ROI crop only; no source-frame preprocessing, calibration, polarity correction, or morphology","preset_revision_id":str(preset["id"]),"config_hash":preset["config_hash"],"resolved_threshold_settings":_threshold_settings(preset["settings"]),"source_image_sha256":row["image_sha256"],"output_mask_sha256":hashlib.sha256(mask_payload).hexdigest()}
            mask_ref = None if mask_payload is None else _put_verified(hot_store, mask_payload)
            related_payloads: list[tuple[sqlite3.Row,str,bytes]]=[]
            if info["dataset_type"] == "mask_refinement":
                for related in _related_mask_assets(source_db,str(row["item_id"])):
                    if related["payload"] is None: raise RoiInterchangeError(f"Item {row['item_id']} has an external-only retained mask payload.")
                    retained_payload=bytes(related["payload"])
                    retained_digest=hashlib.sha256(retained_payload).hexdigest()
                    if retained_digest != related["content_sha256"]: raise RoiInterchangeError(f"Item {row['item_id']} retained mask checksum differs from its asset record.")
                    related_payloads.append((related,_put_verified(hot_store,retained_payload),retained_payload))
            observation_id = str(uuid.uuid5(uuid.UUID(str(import_id)),f"observation:{row['item_id']}"))
            source_candidate_mask_id=row["candidate_mask_asset_id"]
            if source_candidate_mask_id is None and extension_observation is not None:
                candidate_extension_id=extension_observation.get("retained_candidate_mask_payload_id")
                if candidate_extension_id: source_candidate_mask_id=f"extension:{candidate_extension_id}"
            oracle_geometry = None if row["coordinate_space"] is None else {key: row[key] for key in ("coordinate_space","bbox_x","bbox_y","bbox_w","bbox_h","crop_bbox_x","crop_bbox_y","crop_bbox_w","crop_bbox_h")}
            canonical_geometry = retained_geometry or oracle_geometry or {}
            metadata = {
                "origin_kind":"imported_roi", "source_import_id":str(import_id),
                "external_item_id":str(row["item_id"]), "source_filename":row["image_original_filename"],
                "source_dataset_id":info["dataset_id"], "source_revision_id":info["revision_id"],
                "source_item":_known_row_json(row), "source_geometry":oracle_geometry,
                "oracle_image_geometry":oracle_geometry,
                "recorded_pelagia_geometry":retained_geometry,
                "coordinate_space":"imported_image_pixels",
                "source_lineage":{"original_asset":"unknown","original_frame":"unknown","acquisition_run":"unknown"},
                "calibration":"unknown", "physical_units":"unknown",
                "mask_origin":"source" if mask_row is not None else "derived" if derivation else "unknown",
                "mask_derivation":derivation,
            }
            if retained_values["refinement_method"] is not None:
                metadata["source_refinement_method"] = retained_values["refinement_method"]
            if extension_observation is not None:
                metadata["source_roi_index"] = retained_values["roi_index"]
            descriptors = {
                "roi": _descriptor(payload_ref=roi_ref,payload=image_payload,encoding=str(row["image_encoding"]),dtype=row["image_dtype"],shape=shape),
                "mask": None if mask_payload is None else _descriptor(payload_ref=str(mask_ref),payload=mask_payload,encoding=mask_encoding,dtype=mask_dtype,shape=mask_shape),
            }
            metadata["recipe_product_descriptors"] = {key:value for key,value in descriptors.items() if value is not None}
            if extension_observation is not None:
                metadata["source_pelagia_extension"] = extension_observation
            with repository.connect() as connection, connection.cursor() as cursor:
                cursor.execute(f"""INSERT INTO {repository.schema}.versioned_refined_rois
                    (id,project_id,generation_id,import_generation_id,roi_index,
                     bbox_x,bbox_y,bbox_w,bbox_h,crop_bbox_x,crop_bbox_y,crop_bbox_w,crop_bbox_h,
                     area,perimeter,major_axis_length,minor_axis_length,
                     centroid_x,centroid_y,major_axis_center_x,major_axis_center_y,
                     major_axis_orientation_degrees,major_axis_direction_degrees,min_gray_value,mean_gray_value,
                     roi_payload_ref,mask_payload_ref,roi_payload_bytes,mask_payload_bytes,
                     roi_encoding,roi_format,roi_dtype,roi_shape,mask_encoding,mask_format,mask_dtype,mask_shape,
                     refinement_method,metadata)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                            %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                            %s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s::jsonb,'imported',%s::jsonb)""",
                    (observation_id,project_id,generation_id,generation_id,retained_values["roi_index"],
                     canonical_geometry.get("bbox_x"),canonical_geometry.get("bbox_y"),canonical_geometry.get("bbox_w"),canonical_geometry.get("bbox_h"),
                     canonical_geometry.get("crop_bbox_x"),canonical_geometry.get("crop_bbox_y"),canonical_geometry.get("crop_bbox_w"),canonical_geometry.get("crop_bbox_h"),
                     retained_values["area"],retained_values["perimeter"],retained_values["major_axis_length"],retained_values["minor_axis_length"],
                     retained_values["centroid_x"],retained_values["centroid_y"],retained_values["major_axis_center_x"],retained_values["major_axis_center_y"],
                     retained_values["major_axis_orientation_degrees"],retained_values["major_axis_direction_degrees"],retained_values["min_gray_value"],retained_values["mean_gray_value"],
                     roi_ref,mask_ref,len(image_payload),None if mask_payload is None else len(mask_payload),
                     row["image_encoding"],row["image_encoding"],row["image_dtype"],json.dumps(shape),mask_encoding,mask_format,mask_dtype,json.dumps(mask_shape),json.dumps(metadata)))
                cursor.execute(f"""INSERT INTO {repository.schema}.roi_interchange_items
                    (import_id,project_id,source_item_id,source_observation_id,source_image_asset_id,
                     source_candidate_mask_asset_id,source_mask_asset_id,observation_id,identity_map,source_extensions)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb)""",
                    (import_id,project_id,row["item_id"],None if extension_observation is None else extension_observation.get("source_observation_id"),row["image_asset_id"],source_candidate_mask_id,mask_source_id,observation_id,json.dumps({"source_item_id":row["item_id"],"source_observation_id":None if extension_observation is None else extension_observation.get("source_observation_id"),"local_observation_id":observation_id}),json.dumps({"dataset_item":_known_row_json(row)})))
                cursor.execute(f"""INSERT INTO {repository.schema}.roi_interchange_payloads
                    (import_id,project_id,source_asset_id,payload_ref,payload_sha256,payload_bytes,encoding,media_type,shape,dtype,original_filename,metadata,source_item_id,graph_scope)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s,%s::jsonb,%s,'item') ON CONFLICT DO NOTHING""",
                    (import_id,project_id,row["image_asset_id"],roi_ref,row["image_sha256"],len(image_payload),row["image_encoding"],row["image_media_type"],json.dumps(shape),row["image_dtype"],row["image_original_filename"],json.dumps(_json(row["image_metadata_json"])),row["item_id"]))
                for related,related_ref,retained_payload in related_payloads:
                    cursor.execute(f"""INSERT INTO {repository.schema}.roi_interchange_payloads
                        (import_id,project_id,source_asset_id,payload_ref,payload_sha256,payload_bytes,encoding,media_type,shape,dtype,original_filename,metadata,source_item_id,graph_scope)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s,%s::jsonb,%s,'item') ON CONFLICT DO NOTHING""",
                        (import_id,project_id,related["asset_id"],related_ref,related["content_sha256"],len(retained_payload),related["encoding"],related["media_type"],related["shape_json"],related["dtype"],related["original_filename"],related["metadata_json"],row["item_id"]))
                if not (extension_observation and _restore_extension_annotation_history(cursor,schema=repository.schema,project_id=project_id,observation_id=observation_id,record=extension_observation,actor_username=actor_username)):
                    _import_label_history(cursor,source_db,schema=repository.schema,project_id=project_id,observation_id=observation_id,item_id=str(row["item_id"]),dataset_type=info["dataset_type"],actor_username=actor_username)
                _import_oracle_evidence(cursor,source_db,repository,project_id=project_id,import_id=str(import_id),observation_id=observation_id,item_id=str(row["item_id"]),hot_store=hot_store)
                _restore_extension_evidence(cursor,schema=repository.schema,project_id=project_id,import_id=str(import_id),observation_id=observation_id,record=extension_observation)
                assertion_record = extension_observation
                if assertion_record is None:
                    assertion_record = _oracle_descriptor_history(source_db, str(row["item_id"]))
                restored_collections=_restore_extension_assertions(cursor,schema=repository.schema,project_id=project_id,import_id=str(import_id),observation_id=observation_id,record=assertion_record,actor_user_id=actor_user_id,actor_username=actor_username)
                cursor.execute(f"UPDATE {repository.schema}.roi_interchange_items SET source_extensions=source_extensions || %s::jsonb WHERE import_id=%s AND source_item_id=%s",(json.dumps({"restored_collection_names":restored_collections}),import_id,row["item_id"]))
                connection.commit()
            completed += 1
            if progress_callback and (completed % _BATCH_ROWS == 0 or completed == total): progress_callback(completed,total,"Importing ROI observations")

        with repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(f"SELECT count(*) AS count FROM {repository.schema}.roi_interchange_extension_records WHERE import_id=%s AND project_id=%s",(import_id,project_id))
            if int(cursor.fetchone()["count"])!=extension_position: raise RoiInterchangeError("ROI extension staging checkpoint changed before publication.")
            cursor.execute(f"UPDATE {repository.schema}.roi_interchange_generations SET extension_stage_count=%s,extension_stage_digest=%s,extension_staged_at=now() WHERE id=%s AND project_id=%s",(extension_position,extension_hasher.hexdigest(),generation_id,project_id)); connection.commit()
        if checkpoint: checkpoint()
        with repository.connect() as connection, connection.cursor() as cursor:
            if worker_id is not None and operation["job_id"] is not None:
                cursor.execute(f"SELECT id FROM {repository.schema}.processing_jobs WHERE id=%s AND project_id=%s AND worker_id=%s AND lease_token=%s AND status IN ('leased','working') FOR UPDATE",(operation["job_id"],project_id,worker_id,lease_token))
                if cursor.fetchone() is None: raise RoiInterchangeError("ROI import worker no longer owns the publication lease.")
            cursor.execute(f"SELECT extension_stage_count,extension_stage_digest,extension_staged_at FROM {repository.schema}.roi_interchange_generations WHERE id=%s AND project_id=%s FOR UPDATE",(generation_id,project_id)); staged_marker=cursor.fetchone()
            if staged_marker is None or staged_marker["extension_staged_at"] is None or int(staged_marker["extension_stage_count"])!=extension_position or staged_marker["extension_stage_digest"]!=extension_hasher.hexdigest(): raise RoiInterchangeError("ROI extension staging marker is incomplete or inconsistent.")
            cursor.execute(f"SELECT count(*) AS count FROM {repository.schema}.roi_interchange_items WHERE import_id=%s AND project_id=%s",(import_id,project_id)); completed=int(cursor.fetchone()["count"])
            if completed != total: raise RoiInterchangeError("ROI import cannot publish until every source item is durably staged.")
            # Visibility-aware collection guards require the generation marker;
            # both changes remain externally atomic in this fenced transaction.
            cursor.execute(f"UPDATE {repository.schema}.roi_interchange_generations SET completed_at=now() WHERE id=%s AND project_id=%s",(generation_id,project_id))
            cursor.execute(f"SELECT id FROM {repository.schema}.review_collections WHERE id=%s AND project_id=%s FOR UPDATE",(collection["id"],project_id))
            cursor.execute(f"""WITH seed AS (SELECT coalesce(max(position),-1) AS position FROM {repository.schema}.review_collection_members WHERE collection_id=%s AND project_id=%s), staged AS (SELECT observation_id,row_number() over (ORDER BY source_item_id) AS ordinal FROM {repository.schema}.roi_interchange_items WHERE import_id=%s AND project_id=%s) INSERT INTO {repository.schema}.review_collection_members (collection_id,project_id,versioned_observation_id,position,added_by_user_id,added_by_username) SELECT %s,%s,staged.observation_id,seed.position+staged.ordinal,%s,%s FROM staged CROSS JOIN seed ON CONFLICT (collection_id,versioned_observation_id) DO NOTHING""",(collection["id"],project_id,import_id,project_id,collection["id"],project_id,actor_user_id,actor_username))
            cursor.execute(f"""SELECT DISTINCT jsonb_array_elements_text(source_extensions->'restored_collection_names') AS name FROM {repository.schema}.roi_interchange_items WHERE import_id=%s AND jsonb_typeof(source_extensions->'restored_collection_names')='array'""",(import_id,)); restored_names=[row["name"] for row in cursor.fetchall()]
            for restored_name in restored_names:
                restored=ReviewCollectionRepository(repository).create_imported_in_cursor(cursor,project_id=project_id,name=restored_name,actor_user_id=actor_user_id,actor_username=actor_username)
                cursor.execute(f"""WITH seed AS (SELECT coalesce(max(position),-1) AS position FROM {repository.schema}.review_collection_members WHERE collection_id=%s AND project_id=%s), staged AS (SELECT observation_id,row_number() over (ORDER BY source_item_id) AS ordinal FROM {repository.schema}.roi_interchange_items WHERE import_id=%s AND project_id=%s AND source_extensions->'restored_collection_names' ? %s) INSERT INTO {repository.schema}.review_collection_members (collection_id,project_id,versioned_observation_id,position,added_by_user_id,added_by_username) SELECT %s,%s,staged.observation_id,seed.position+staged.ordinal,%s,%s FROM staged CROSS JOIN seed ON CONFLICT (collection_id,versioned_observation_id) DO NOTHING""",(restored["id"],project_id,import_id,project_id,restored_name,restored["id"],project_id,actor_user_id,actor_username))
            report={"schema":"pelagia.roi-import-report.v1","import_id":str(import_id),"generation_id":generation_id,"source_sha256":source_hash,"dataset":info,"imported_count":completed,"reused_count":0,"collection_id":str(collection["id"]),"mask_policy":mask_policy,"opaque_extension_record_count":extension_position,**archive_metadata}
            cursor.execute(f"UPDATE {repository.schema}.roi_interchange_imports SET status='completed',imported_count=%s,report=%s::jsonb,completed_at=now() WHERE id=%s AND project_id=%s AND status='running' AND job_id IS NOT DISTINCT FROM %s RETURNING id",(completed,json.dumps(report),import_id,project_id,operation["job_id"]))
            if cursor.fetchone() is None: raise RoiInterchangeError("ROI import publication lost ownership of its durable operation.")
            connection.commit()
        return report
    finally:
        source_db.close(); temporary.unlink(missing_ok=True)


def _create_extension_schema(output: sqlite3.Connection) -> None:
    output.executescript("""CREATE TABLE pelagia_extension_manifest(singleton INTEGER PRIMARY KEY CHECK(singleton=1),schema_name TEXT NOT NULL,schema_version TEXT NOT NULL,archive_id TEXT NOT NULL,manifest_json TEXT NOT NULL);
    CREATE TABLE pelagia_extension_records(position INTEGER PRIMARY KEY,record_type TEXT NOT NULL,source_id TEXT,record_json TEXT NOT NULL);
    CREATE TABLE pelagia_extension_payloads(payload_id TEXT PRIMARY KEY,content_sha256 TEXT NOT NULL,payload BLOB NOT NULL,metadata_json TEXT NOT NULL);
    CREATE INDEX idx_pelagia_extension_observation_item ON pelagia_extension_records(record_type,json_extract(record_json,'$.oracle_item_id'));""")


def preview_training_export(
    repository: Any, *, project_id: str, owner_user_id: str | None,
    selection_id: str, task: str, require_verified: bool = True,
) -> dict[str, Any]:
    """Evaluate only frozen membership state; never substitute mutable live labels/reviews."""
    if task not in {"classification", "mask_refinement"}:
        raise ValueError("task must be classification or mask_refinement.")
    with repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute(f"""SELECT member_count FROM {repository.schema}.scientific_selections
            WHERE id=%s AND project_id=%s
              AND (%s::uuid IS NULL OR owner_user_id IS NOT DISTINCT FROM %s::uuid)""",
            (selection_id, project_id, owner_user_id, owner_user_id))
        selection = cursor.fetchone()
        if selection is None:
            raise KeyError(selection_id)
        cursor.execute(f"""SELECT
            count(*) FILTER (WHERE membership.annotation_snapshot IS NULL
                OR coalesce(membership.annotation_snapshot->>'status','') <> 'accepted') AS missing_label_count,
            count(*) FILTER (WHERE membership.review_snapshot IS NULL
                OR coalesce(membership.review_snapshot->>'status','') <> 'verified') AS unverified_count,
            count(*) FILTER (WHERE rois.mask_payload_ref IS NULL) AS missing_mask_count,
            count(*) FILTER (WHERE CASE WHEN %s AND import_item.source_candidate_mask_asset_id IS NULL THEN
                {repository.schema}.refinement_candidate_mask_descriptor(
                    rois.project_id, rois.generation_id, rois.input_candidate_id, rois.metadata
                )->>'payload_ref' IS NULL
                ELSE false END) AS missing_candidate_count,
            count(*) FILTER (WHERE membership.collection_membership_snapshot IS NULL) AS unknown_collection_snapshot_count
          FROM {repository.schema}.scientific_selection_observations membership
          JOIN {repository.schema}.versioned_refined_rois rois
            ON rois.id=membership.observation_id AND rois.project_id=membership.project_id
          LEFT JOIN {repository.schema}.roi_interchange_items import_item
            ON import_item.observation_id=rois.id AND import_item.project_id=rois.project_id
         WHERE membership.selection_id=%s AND membership.project_id=%s""",
            (task == "mask_refinement", selection_id, project_id))
        counts = cursor.fetchone()
        cursor.execute(f"""SELECT count(*) AS count FROM (
          SELECT source.import_id
          FROM {repository.schema}.scientific_selection_observations member
          JOIN {repository.schema}.roi_interchange_items source
            ON source.observation_id=member.observation_id AND source.project_id=member.project_id
          WHERE member.selection_id=%s AND member.project_id=%s
          GROUP BY source.import_id,source.project_id
          HAVING count(DISTINCT source.source_item_id) < (
            SELECT count(*) FROM {repository.schema}.roi_interchange_items cohort
            WHERE cohort.import_id=source.import_id AND cohort.project_id=source.project_id)
          AND EXISTS (
            SELECT 1 FROM {repository.schema}.roi_interchange_extension_records opaque
            WHERE opaque.import_id=source.import_id AND opaque.project_id=source.project_id
              AND opaque.graph_scope='opaque_unscoped'
            UNION ALL
            SELECT 1 FROM {repository.schema}.roi_interchange_payloads opaque_payload
            WHERE opaque_payload.import_id=source.import_id AND opaque_payload.project_id=source.project_id
              AND opaque_payload.graph_scope='opaque_unscoped')
        ) partial""",(selection_id,project_id))
        opaque_partial_sources=int(cursor.fetchone()["count"])
    member_count = int(selection["member_count"])
    missing_label = int(counts["missing_label_count"] or 0)
    unverified = int(counts["unverified_count"] or 0)
    missing_mask = int(counts["missing_mask_count"] or 0) if task == "mask_refinement" else 0
    missing_candidate = int(counts["missing_candidate_count"] or 0) if task == "mask_refinement" else 0
    unknown_collections = int(counts["unknown_collection_snapshot_count"] or 0)
    blockers: list[str] = []
    if member_count == 0:
        blockers.append("Frozen selection contains no observations.")
    if missing_label:
        blockers.append(f"{missing_label} observations lack an accepted frozen label.")
    if require_verified and unverified:
        blockers.append(f"{unverified} observations lack a frozen verified review.")
    if missing_mask:
        blockers.append(f"{missing_mask} observations lack a valid truth mask.")
    if missing_candidate:
        blockers.append(f"{missing_candidate} observations lack a candidate mask.")
    if unknown_collections:
        blockers.append(f"{unknown_collections} observations predate frozen collection snapshots; freeze a fresh selection.")
    if opaque_partial_sources:
        blockers.append(
            f"{opaque_partial_sources} source datasets contain opaque records that cannot be safely assigned to the selected subset; select their complete imported cohort."
        )
    return {
        "ready": not blockers, "member_count": member_count,
        "missing_label_count": missing_label, "unverified_count": unverified,
        "missing_mask_count": missing_mask, "missing_candidate_count": missing_candidate,
        "unknown_collection_snapshot_count": unknown_collections,
        "opaque_partial_source_count": opaque_partial_sources,
        "require_verified": bool(require_verified), "task": task, "blockers": blockers,
    }


def _export_rows_with_payloads(
    rows: Iterator[dict[str, Any]], store: Any,
    references: Callable[[dict[str, Any]], Iterator[tuple[str, int | None]]],
    checkpoint: Callable[[], None] | None,
) -> Iterator[tuple[dict[str, Any], dict[str, bytes | None]]]:
    """Prefetch sized export blobs while preserving the frozen row order."""
    if not isinstance(store, SkerryKVStore):
        for row in rows:
            yield row, {}
        return

    pending: list[dict[str, Any]] = []
    requested: dict[str, int] = {}
    total_bytes = 0

    def fetch():
        if checkpoint:
            checkpoint()
        payloads = dict(zip(requested, store.get_many(requested.items()), strict=True))
        for row in pending:
            yield row, payloads

    for row in rows:
        sizes = {
            ref: size for ref, size in references(row)
            if size is not None and 0 <= size <= store.batch_max_bytes
        }
        extra_bytes = sum(size for ref, size in sizes.items() if ref not in requested)
        if pending and (
            len(pending) >= _BATCH_ROWS or total_bytes + extra_bytes > store.batch_max_bytes
            or len(requested.keys() | sizes.keys()) > store.batch_max_items
        ):
            yield from fetch()
            pending, requested, total_bytes = [], {}, 0
            extra_bytes = sum(sizes.values())
        if extra_bytes > store.batch_max_bytes or len(sizes) > store.batch_max_items:
            yield row, {}
            continue
        for ref, size in sizes.items():
            requested.setdefault(ref, size)
        total_bytes += extra_bytes
        pending.append(row)
    if pending:
        yield from fetch()


def _validated_roi_export_rows(rows: Iterator[dict[str, Any]]) -> Iterator[dict[str, Any]]:
    for row in rows:
        if row["collection_memberships"] is None:
            raise RoiInterchangeError(
                "Frozen selection predates collection snapshots; freeze a fresh selection before training export."
            )
        if row["history_snapshot_version"] != "pelagia.frozen-roi-history.v1":
            raise RoiInterchangeError(
                "Frozen selection predates complete history snapshots; freeze a fresh selection before lossless export."
            )
        frozen_payloads = row["payload_snapshot"] or {}
        if frozen_payloads.get("schema") != "pelagia.frozen-roi-payloads.v1":
            raise RoiInterchangeError("Frozen selection lacks immutable payload identities; freeze a fresh selection.")
        if frozen_payloads.get("roi_payload_ref") != row["roi_payload_ref"] or frozen_payloads.get("mask_payload_ref") != row["mask_payload_ref"] or frozen_payloads.get("candidate_mask_payload_ref") != row["candidate_mask_payload_ref"]:
            raise RoiInterchangeError(f"Observation {row['id']} payload references changed after selection freeze.")
        yield row


def _restore_roi_export_evidence(rows, cursor, schema: str, project_id: str):
    for group in batched(rows, 64):
        restore_raw_results(
            cursor, schema, project_id,
            [evidence for row in group for evidence in row["evidence_history"]],
        )
        yield from group


def _validated_source_export_rows(rows: Iterator[dict[str, Any]]) -> Iterator[dict[str, Any]]:
    for row in rows:
        if row["payload_sha256"] != row["frozen_sha256"]:
            raise RoiInterchangeError("Frozen imported payload metadata changed after selection freeze.")
        yield row


def _roi_export_references(row: dict[str, Any]) -> Iterator[tuple[str, int | None]]:
    for ref_field, size_field in (
        ("roi_payload_ref", "roi_payload_bytes"),
        ("mask_payload_ref", "mask_payload_bytes"),
        ("candidate_mask_payload_ref", "candidate_mask_export_bytes"),
    ):
        if row[ref_field]:
            yield str(row[ref_field]), row[size_field]


def _source_export_references(row: dict[str, Any]) -> Iterator[tuple[str, int | None]]:
    yield str(row["payload_ref"]), row["payload_bytes"]


def _export_payload(store: Any, prefetched: dict[str, bytes | None], reference: Any) -> bytes:
    key = str(reference)
    if key not in prefetched:
        return bytes(store.get_store(key))
    payload = prefetched[key]
    if payload is None:
        raise KeyError(key)
    return payload


def export_training_dataset(
    repository: Any, destination: Path, *, project_id: str, export_id: str,
    selection_id: str, task: str, name: str, require_verified: bool = True,
    checkpoint: Callable[[], None] | None = None,
    progress_callback: Callable[[int, int, str], None] | None = None,
    worker_id: str | None = None, lease_token: str | None = None,
) -> dict[str, Any]:
    readiness = preview_training_export(
        repository, project_id=project_id, owner_user_id=None,
        selection_id=selection_id, task=task, require_verified=require_verified,
    )
    if not readiness["ready"]:
        raise RoiInterchangeError("Training export is not ready: " + " ".join(readiness["blockers"]))
    hot_store = project_hot_store(repository, project_id)
    if hot_store is None:
        raise RuntimeError("Hot object storage is required for ROI export.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_name(f".{destination.name}.{export_id}.partial")
    partial.unlink(missing_ok=True)
    dataset_id, revision_id = str(uuid.uuid4()), str(uuid.uuid4())
    with repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute(f"SELECT * FROM {repository.schema}.roi_interchange_exports WHERE id=%s AND project_id=%s FOR UPDATE",(export_id,project_id)); operation=cursor.fetchone()
        if operation is None: raise KeyError(export_id)
        if operation["status"] == "completed":
            path=Path(str(operation.get("artifact_path") or ""))
            if path.is_file() and _sha256_path(path)==operation.get("artifact_sha256"):
                connection.commit(); return dict(operation.get("report") or {})
            raise RoiInterchangeError("Completed ROI export artifact is unavailable or corrupt.")
        cursor.execute(f"UPDATE {repository.schema}.roi_interchange_exports SET status='running',started_at=coalesce(started_at,now()),error=NULL WHERE id=%s",(export_id,)); connection.commit()
    try:
        with sqlite3.connect(partial) as output:
            output.row_factory=sqlite3.Row
            initialize_database(output,task,dataset_id=dataset_id,revision_id=revision_id,name=name,metadata={"pelagia_extension":"pelagia_roi_archive","source_selection_id":selection_id})
            _create_extension_schema(output)
            with repository.connect() as connection, connection.cursor() as cursor:
                cursor.execute(f"SELECT member_count,created_at,scope_digest,scope,provenance_snapshot FROM {repository.schema}.scientific_selections WHERE id=%s AND project_id=%s",(selection_id,project_id)); selection=cursor.fetchone()
                if selection is None: raise KeyError(selection_id)
                total=int(selection["member_count"])
            manifest={"schema":"pelagia.roi-training-archive.v1","archive_id":str(export_id),"source_project_id":str(project_id),"source_selection_id":str(selection_id),"selection_scope_digest":selection["scope_digest"],"selection_created_at":selection["created_at"].isoformat(),"task":task,"source_id_policy":"source IDs retained in extension; Oracle item IDs are archive-local; project-local UUIDs are remapped on import"}
            output.execute("INSERT INTO pelagia_extension_manifest VALUES (1,'pelagia_roi_archive','1.0',?,?)",(str(export_id),json.dumps(manifest,sort_keys=True)))
            label_indexes: dict[str,int]={}; completed=0
            extension_payload_ids: set[str] = set()
            source_import_ids: set[str] = set()
            source_item_remap: dict[tuple[str,str],str] = {}
            query=f"""SELECT membership.*,rois.*,import_item.import_id AS source_import_id,import_item.source_item_id,
                coalesce(import_item.source_observation_id,rois.id::text) AS source_observation_id,
                membership.collection_membership_snapshot AS collection_memberships,
                coalesce(history.annotation_history,'[]'::jsonb) AS annotation_history,
                coalesce(history.review_history,'[]'::jsonb) AS review_history,
                coalesce(history.tag_history,'[]'::jsonb) AS tag_history,
                coalesce(history.evidence_history,'[]'::jsonb) AS evidence_history,
                coalesce(lineage.lineage,'{{}}'::jsonb) AS generation_lineage,
                coalesce(import_candidate.payload_ref,local_candidate.descriptor->>'payload_ref') AS candidate_mask_payload_ref,
                coalesce(import_candidate.payload_bytes,
                         (local_candidate.descriptor->>'payload_byte_count')::bigint) AS candidate_mask_export_bytes,
                coalesce(import_candidate.encoding,local_candidate.descriptor->>'encoding') AS candidate_mask_encoding,
                coalesce(import_candidate.encoding,local_candidate.descriptor->>'format') AS candidate_mask_format,
                coalesce(import_candidate.shape,local_candidate.descriptor->'shape',rois.mask_shape) AS candidate_mask_shape,
                coalesce(import_candidate.dtype,local_candidate.descriptor->>'dtype',rois.mask_dtype) AS candidate_mask_dtype,
                coalesce(import_candidate.payload_sha256,local_candidate.descriptor->>'sha256') AS candidate_mask_sha256
                FROM {repository.schema}.scientific_selection_observations membership
                JOIN {repository.schema}.versioned_refined_rois rois ON rois.id=membership.observation_id AND rois.project_id=membership.project_id
                JOIN {repository.schema}.scientific_selections selection_boundary ON selection_boundary.id=membership.selection_id AND selection_boundary.project_id=membership.project_id
                LEFT JOIN {repository.schema}.roi_interchange_items import_item ON import_item.observation_id=rois.id AND import_item.project_id=rois.project_id
                LEFT JOIN {repository.schema}.roi_interchange_payloads import_candidate
                  ON import_candidate.import_id=import_item.import_id
                 AND import_candidate.project_id=import_item.project_id
                 AND import_candidate.source_asset_id=import_item.source_candidate_mask_asset_id
                LEFT JOIN LATERAL (
                  SELECT {repository.schema}.refinement_candidate_mask_descriptor(
                    rois.project_id, rois.generation_id, rois.input_candidate_id, rois.metadata
                  ) AS descriptor OFFSET 0
                ) local_candidate ON true
                LEFT JOIN LATERAL (SELECT
                  jsonb_agg(frozen.record_snapshot ORDER BY frozen.position) FILTER (WHERE frozen.kind='annotation') AS annotation_history,
                  jsonb_agg(frozen.record_snapshot ORDER BY frozen.position) FILTER (WHERE frozen.kind='review') AS review_history,
                  jsonb_agg(frozen.record_snapshot ORDER BY frozen.position) FILTER (WHERE frozen.kind='tag') AS tag_history,
                  jsonb_agg(frozen.record_snapshot ORDER BY frozen.position) FILTER (WHERE frozen.kind='evidence') AS evidence_history
                  FROM {repository.schema}.scientific_selection_observation_history frozen
                  WHERE frozen.selection_id=membership.selection_id
                    AND frozen.project_id=membership.project_id
                    AND frozen.observation_id=membership.observation_id) history ON true
                LEFT JOIN LATERAL ((SELECT to_jsonb(g) AS lineage FROM {repository.schema}.roi_interchange_generations g WHERE g.id=rois.import_generation_id AND g.project_id=rois.project_id) UNION ALL (SELECT jsonb_build_object('refinement_generation',to_jsonb(local),'processing_run',to_jsonb(run)) AS lineage FROM {repository.schema}.refinement_generations local LEFT JOIN {repository.schema}.processing_runs run ON run.id=local.processing_run_id AND run.project_id=local.project_id WHERE local.id=rois.generation_id AND local.project_id=rois.project_id) LIMIT 1) lineage ON true
                WHERE membership.selection_id=%s AND membership.project_id=%s ORDER BY membership.position"""
            with (repository.connect() as connection,
                  connection.cursor(name="roi_interchange_export_rows") as cursor,
                  connection.cursor() as archive_cursor):
                cursor.execute(query,(selection_id,project_id))
                rows = _restore_roi_export_evidence(
                    _validated_roi_export_rows(cursor), archive_cursor, repository.schema, str(project_id),
                )
                for row, prefetched in _export_rows_with_payloads(
                    rows, hot_store, _roi_export_references, checkpoint,
                ):
                    if checkpoint: checkpoint()
                    if row["source_import_id"] is not None:
                        source_import_ids.add(str(row["source_import_id"]))
                    frozen_payloads = row["payload_snapshot"]
                    retained_roi_payload = _export_payload(hot_store,prefetched,row["roi_payload_ref"])
                    descriptors=frozen_payloads.get("recipe_product_descriptors") or {}
                    expected_roi=_frozen_payload_sha(row["roi_payload_ref"],descriptors.get("roi"),role="ROI")
                    if expected_roi != hashlib.sha256(retained_roi_payload).hexdigest():
                        raise RoiInterchangeError(f"Observation {row['id']} ROI payload no longer matches its immutable descriptor.")
                    roi_payload, roi_encoding, roi_format, roi_array = _portable_payload(
                        retained_roi_payload,
                        str(row["roi_encoding"] or row["roi_format"]),
                        row["roi_shape"] or [],
                        row["roi_dtype"],
                        row["roi_format"],
                    )
                    if roi_array.dtype.hasobject or roi_array.dtype.kind not in "biuf" or roi_array.ndim not in {2,3}:
                        raise RoiInterchangeError(f"Observation {row['id']} is not a valid numeric training image.")
                    roi_sha=hashlib.sha256(roi_payload).hexdigest(); image_asset_id=str(uuid.uuid5(uuid.UUID(dataset_id),"image:"+str(row["id"])))
                    output.execute("INSERT INTO assets(asset_id,dataset_id,content_sha256,payload,encoding,media_type,shape_json,dtype,original_filename,metadata_json,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",(image_asset_id,dataset_id,roi_sha,roi_payload,roi_encoding,None,json.dumps(list(roi_array.shape)),roi_array.dtype.str,(row["metadata"] or {}).get("source_filename"),json.dumps({"pelagia_observation_id":str(row["id"])}),datetime.now(UTC).isoformat()))
                    item_id=str(uuid.uuid5(uuid.UUID(dataset_id),"item:"+str(row["id"])))
                    if row["source_import_id"] is not None and row["source_item_id"] is not None:
                        source_item_remap[(str(row["source_import_id"]),str(row["source_item_id"]))]=item_id
                    output.execute("INSERT INTO dataset_items(item_id,dataset_id,source_key,metadata_json,created_at,updated_at) VALUES (?,?,?,?,?,?)",(item_id,dataset_id,str(row["source_observation_id"]),json.dumps({"pelagia_observation_id":str(row["id"]),"external_item_id":row["source_item_id"]}),datetime.now(UTC).isoformat(),datetime.now(UTC).isoformat()))
                    # Oracle's compatible geometry describes the exported
                    # training image itself.  Historical Pelagia/source-frame
                    # geometry is retained separately in the extension below.
                    image_height,image_width=int(roi_array.shape[0]),int(roi_array.shape[1])
                    output.execute("INSERT INTO item_geometry VALUES (?,?,?,?,?,?,?,?,?,?,?)",(item_id,"image_pixels",0,0,image_width,image_height,0,0,image_width,image_height,json.dumps({"role":"training_image_extent"})))
                    if task=="classification":
                        annotation=row["annotation_snapshot"]
                        if not annotation: raise RoiInterchangeError(f"Classification export requires a frozen label for observation {row['id']}.")
                        if annotation.get("status") != "accepted":
                            raise RoiInterchangeError(f"Classification export requires an accepted frozen label for observation {row['id']}.")
                        snapshot=annotation.get("label_snapshot") or {}; label_key=str(snapshot.get("label_id") or annotation.get("label_id")); label_name=str(snapshot.get("name") or annotation.get("label_name") or label_key)
                        if label_key not in label_indexes:
                            label_indexes[label_key]=len(label_indexes); output.execute("INSERT INTO classification_labels VALUES (?,?,?,?,?,?)",(label_key,dataset_id,label_indexes[label_key],label_name,None,json.dumps(snapshot)))
                        output.execute("INSERT INTO classification_items VALUES (?,?)",(item_id,image_asset_id)); output.execute("INSERT INTO classification_annotations VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",(str(annotation["id"]),item_id,label_key,str(annotation.get("created_at") or datetime.now(UTC).isoformat()),annotation.get("actor_username"),annotation.get("method"),None,"accepted",1,None,annotation.get("notes"),json.dumps(annotation)))
                    else:
                        if not row["mask_payload_ref"]: raise RoiInterchangeError(f"Mask-refinement export requires a valid mask for observation {row['id']}.")
                        if not row["candidate_mask_payload_ref"]: raise RoiInterchangeError(f"Mask-refinement export requires a candidate mask for observation {row['id']}.")
                        retained_candidate_payload=_export_payload(hot_store,prefetched,row["candidate_mask_payload_ref"])
                        candidate_array=_decode(
                            retained_candidate_payload,
                            str(row["candidate_mask_encoding"] or "raw"),
                            row["candidate_mask_shape"] or row["mask_shape"] or [],
                            row["candidate_mask_dtype"] or row["mask_dtype"],
                            row["candidate_mask_format"],
                        )
                        _valid_mask(candidate_array,roi_array)
                        candidate_sha=hashlib.sha256(retained_candidate_payload).hexdigest()
                        if row["candidate_mask_sha256"] and candidate_sha != row["candidate_mask_sha256"]:
                            raise RoiInterchangeError(f"Candidate mask checksum mismatch for observation {row['id']}.")
                        candidate_payload, candidate_encoding, _candidate_format, candidate_array = _portable_payload(
                            retained_candidate_payload,
                            str(row["candidate_mask_encoding"] or "raw"),
                            row["candidate_mask_shape"] or row["mask_shape"] or [],
                            row["candidate_mask_dtype"] or row["mask_dtype"],
                            row["candidate_mask_format"],
                        )
                        candidate_sha=hashlib.sha256(candidate_payload).hexdigest()
                        candidate_asset_id=str(uuid.uuid5(uuid.UUID(dataset_id),"candidate-mask:"+str(row["id"])))
                        output.execute("INSERT INTO assets(asset_id,dataset_id,content_sha256,payload,encoding,media_type,shape_json,dtype,original_filename,metadata_json,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",(candidate_asset_id,dataset_id,candidate_sha,candidate_payload,candidate_encoding,None,json.dumps(list(candidate_array.shape)),candidate_array.dtype.str,None,json.dumps({"role":"candidate_mask"}),datetime.now(UTC).isoformat()))
                        retained_mask_payload=_export_payload(hot_store,prefetched,row["mask_payload_ref"])
                        expected_mask=_frozen_payload_sha(row["mask_payload_ref"],descriptors.get("mask"),role="truth mask")
                        if expected_mask != hashlib.sha256(retained_mask_payload).hexdigest():
                            raise RoiInterchangeError(f"Observation {row['id']} mask payload no longer matches its immutable descriptor.")
                        mask_payload, mask_encoding, _mask_format, mask_array = _portable_payload(
                            retained_mask_payload,
                            str(row["mask_encoding"] or row["mask_format"]),
                            row["mask_shape"] or [],
                            row["mask_dtype"],
                            row["mask_format"],
                        )
                        _valid_mask(mask_array,roi_array)
                        mask_asset_id=str(uuid.uuid5(uuid.UUID(dataset_id),"mask:"+str(row["id"])))
                        output.execute("INSERT INTO assets(asset_id,dataset_id,content_sha256,payload,encoding,media_type,shape_json,dtype,original_filename,metadata_json,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",(mask_asset_id,dataset_id,hashlib.sha256(mask_payload).hexdigest(),mask_payload,mask_encoding,None,json.dumps(list(mask_array.shape)),mask_array.dtype.str,None,json.dumps({}),datetime.now(UTC).isoformat()))
                        output.execute("INSERT INTO mask_refinement_items VALUES (?,?,?)",(item_id,image_asset_id,candidate_asset_id)); output.execute("INSERT INTO mask_annotations VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",(str(uuid.uuid5(uuid.UUID(dataset_id),"mask-annotation:"+str(row["id"]))),item_id,mask_asset_id,datetime.now(UTC).isoformat(),"pelagia","frozen_selection",json.dumps({}),json.dumps({"source":"pelagia"}),"accepted",1,None,None))
                    row_metadata=row["metadata"] or {}
                    prior_recorded_geometry=row_metadata.get("recorded_pelagia_geometry")
                    if not isinstance(prior_recorded_geometry,Mapping):
                        prior_recorded_geometry={}
                    oracle_source_geometry=row_metadata.get("oracle_image_geometry")
                    if not isinstance(oracle_source_geometry,Mapping):
                        oracle_source_geometry={}
                    recorded_coordinate_space=(
                        prior_recorded_geometry.get("coordinate_space")
                        or row_metadata.get("bbox_coordinate_space")
                        or ("source_frame_pixels" if row["frame_id"] is not None else oracle_source_geometry.get("coordinate_space"))
                        or "recorded_pixels_unknown_frame"
                    )
                    record={"schema":"pelagia.roi-record.v1","source_observation_id":str(row["source_observation_id"]),"source_project_id":str(project_id),"oracle_item_id":item_id,"oracle_item_binding":_oracle_item_binding(output,item_id,task),"observation":json_ready({key:row[key] for key in row.keys() if key not in {"roi_payload_ref","mask_payload_ref","candidate_mask_export_bytes"}}),"recorded_geometry":{"coordinate_space":recorded_coordinate_space},"roi_payload_sha256":roi_sha,"frozen_annotation":row["annotation_snapshot"],"frozen_review":row["review_snapshot"],"frozen_tags":row["tag_assertion_snapshots"],"annotation_history":row["annotation_history"],"review_history":row["review_history"],"tag_history":row["tag_history"],"evidence_history":row["evidence_history"],"generation_lineage":row["generation_lineage"],"collection_memberships":row["collection_memberships"]}
                    mask_roles=(("truth",row["mask_payload_ref"],row["mask_encoding"] or row["mask_format"],row["mask_format"],row["mask_shape"],row["mask_dtype"]),
                                ("candidate",row["candidate_mask_payload_ref"],row["candidate_mask_encoding"],row["candidate_mask_format"],row["candidate_mask_shape"],row["candidate_mask_dtype"]))
                    for role,retained_mask_ref,retained_encoding,retained_format,retained_shape,retained_dtype in mask_roles:
                        if not retained_mask_ref: continue
                        retained_mask_payload=_export_payload(hot_store,prefetched,retained_mask_ref)
                        retained_mask_id=f"{role}-mask:{row['source_observation_id']}"
                        retained_mask_sha=hashlib.sha256(retained_mask_payload).hexdigest()
                        role_descriptor=descriptors.get("mask") if role=="truth" else ({"sha256":row["candidate_mask_sha256"]} if row["candidate_mask_sha256"] else None)
                        if retained_mask_sha != _frozen_payload_sha(retained_mask_ref,role_descriptor,role=f"{role} mask"):
                            raise RoiInterchangeError(f"Observation {row['id']} {role} mask changed after selection freeze.")
                        retained_mask_payload, retained_encoding, retained_format, retained_mask_array = _portable_payload(
                            retained_mask_payload,
                            str(retained_encoding or retained_format or "raw"),
                            retained_shape or [],
                            retained_dtype,
                            retained_format,
                        )
                        retained_mask_sha=hashlib.sha256(retained_mask_payload).hexdigest()
                        output.execute("INSERT OR IGNORE INTO pelagia_extension_payloads VALUES (?,?,?,?)",(retained_mask_id,retained_mask_sha,retained_mask_payload,json.dumps({"role":f"retained_{role}_mask","encoding":retained_encoding,"format":retained_format,"dtype":retained_mask_array.dtype.str,"shape":list(retained_mask_array.shape)})))
                        extension_payload_ids.add(retained_mask_id)
                        record[f"retained_{role}_mask_payload_id"]=retained_mask_id
                        record[f"retained_{role}_mask_sha256"]=retained_mask_sha
                    for evidence_row in row["evidence_history"] or []:
                        if not isinstance(evidence_row,Mapping) or not evidence_row.get("embedding_payload_ref"):
                            continue
                        payload_id=f"evidence:{evidence_row.get('id')}:embedding"
                        if payload_id in extension_payload_ids:
                            continue
                        evidence_payload=bytes(hot_store.get_store(str(evidence_row["embedding_payload_ref"])))
                        evidence_digest=hashlib.sha256(evidence_payload).hexdigest()
                        expected=evidence_row.get("embedding_sha256")
                        if expected and expected != evidence_digest:
                            raise RoiInterchangeError(f"Evidence payload checksum mismatch for {evidence_row.get('id')}.")
                        output.execute("INSERT INTO pelagia_extension_payloads VALUES (?,?,?,?)",(payload_id,evidence_digest,evidence_payload,json.dumps({"role":"embedding","source_evidence_id":str(evidence_row.get("id")),"encoding":"opaque","dtype":evidence_row.get("embedding_dtype"),"shape":evidence_row.get("embedding_shape")})))
                        extension_payload_ids.add(payload_id)
                    output.execute("INSERT INTO pelagia_extension_records(position,record_type,source_id,record_json) VALUES (?,?,?,?)",(completed,"observation",str(row["source_observation_id"]),json.dumps(record,sort_keys=True,default=str)))
                    completed+=1
                    if progress_callback and (completed%_BATCH_ROWS==0 or completed==total): progress_callback(completed,total,"Writing Oracle training dataset")
            if completed!=total: raise RoiInterchangeError("Frozen selection membership was incomplete during export.")
            extension_position=completed
            with repository.connect() as connection, connection.cursor(name="roi_interchange_source_extensions") as source_cursor:
                for source_import_id in sorted(source_import_ids):
                    source_cursor.execute(f"""SELECT record.record_type,record.source_id,record.record,
                               record.source_item_id,record.graph_scope,
                               frozen.record_sha256,
                               encode(digest(record.record::text,'sha256'),'hex') AS current_sha256
                        FROM {repository.schema}.scientific_selection_source_extension_records frozen
                        JOIN {repository.schema}.roi_interchange_extension_records record
                          ON record.import_id=frozen.import_id AND record.project_id=frozen.project_id
                         AND record.position=frozen.position
                        WHERE frozen.selection_id=%s AND frozen.project_id=%s AND frozen.import_id=%s
                        ORDER BY frozen.position""",(selection_id,project_id,source_import_id))
                    for source_record in source_cursor:
                        if source_record["record_sha256"] != source_record["current_sha256"]:
                            raise RoiInterchangeError("Frozen imported extension metadata changed after selection freeze.")
                        remapped_owner=source_item_remap.get((source_import_id,str(source_record["source_item_id"])),source_record["source_item_id"])
                        scoped_record=dict(source_record["record"]); scoped_record["_pelagia_interchange_scope"]={"source_item_id":remapped_owner,"graph_scope":source_record["graph_scope"]}
                        output.execute("INSERT INTO pelagia_extension_records(position,record_type,source_id,record_json) VALUES (?,?,?,?)",(extension_position,"source:"+str(source_record["record_type"]),source_record["source_id"],json.dumps(scoped_record,sort_keys=True,default=str)))
                        extension_position+=1
            with repository.connect() as connection, connection.cursor(name="roi_interchange_source_payloads") as payload_cursor:
                for source_import_id in sorted(source_import_ids):
                    payload_cursor.execute(f"""SELECT payload.*,frozen.payload_sha256 AS frozen_sha256
                        FROM {repository.schema}.scientific_selection_source_payloads frozen
                        JOIN {repository.schema}.roi_interchange_payloads payload
                          ON payload.import_id=frozen.import_id AND payload.project_id=frozen.project_id
                         AND payload.source_asset_id=frozen.source_asset_id
                        WHERE frozen.selection_id=%s AND frozen.project_id=%s AND frozen.import_id=%s
                        ORDER BY frozen.source_asset_id""",(selection_id,project_id,source_import_id))
                    for source_payload, prefetched in _export_rows_with_payloads(
                        _validated_source_export_rows(payload_cursor), hot_store, _source_export_references, checkpoint,
                    ):
                        payload_id=f"source:{source_import_id}:{source_payload['source_asset_id']}"
                        if payload_id in extension_payload_ids: continue
                        payload=_export_payload(hot_store,prefetched,source_payload["payload_ref"])
                        if hashlib.sha256(payload).hexdigest()!=source_payload["payload_sha256"]:
                            raise RoiInterchangeError(f"Retained source payload checksum mismatch for {source_payload['source_asset_id']}.")
                        remapped_payload_owner=source_item_remap.get((source_import_id,str(source_payload["source_item_id"])),source_payload["source_item_id"])
                        output.execute("INSERT INTO pelagia_extension_payloads VALUES (?,?,?,?)",(payload_id,source_payload["payload_sha256"],payload,json.dumps({"role":"retained_source_payload","source_asset_id":source_payload["source_asset_id"],"encoding":source_payload["encoding"],"media_type":source_payload["media_type"],"shape":source_payload["shape"],"dtype":source_payload["dtype"],"metadata":source_payload["metadata"],"source_item_id":remapped_payload_owner,"graph_scope":source_payload["graph_scope"]},default=str)))
                        extension_payload_ids.add(payload_id)
            output.commit(); report=validate_database(output)
            if not report["valid"]: raise RoiInterchangeError("Exported Oracle dataset failed validation: "+"; ".join(report["errors"]))
        if checkpoint: checkpoint()
        with repository.connect() as connection, connection.cursor() as cursor:
            if worker_id is not None and operation["job_id"] is not None:
                cursor.execute(f"SELECT id FROM {repository.schema}.processing_jobs WHERE id=%s AND project_id=%s AND worker_id=%s AND lease_token=%s AND status IN ('leased','working') FOR UPDATE",(operation["job_id"],project_id,worker_id,lease_token))
                if cursor.fetchone() is None: raise RoiInterchangeError("ROI export worker no longer owns the publication lease.")
            os.replace(partial,destination); digest=_sha256_path(destination)
            with sqlite3.connect(destination) as verified_output: oracle_schema_version=read_dataset_info(verified_output)["schema_version"]
            result={"schema":"pelagia.roi-export-report.v1","export_id":str(export_id),"selection_id":str(selection_id),"task":task,"item_count":completed,"sha256":digest,"size_bytes":destination.stat().st_size,"oracle_schema_version":oracle_schema_version}
            cursor.execute(f"UPDATE {repository.schema}.roi_interchange_exports SET status='completed',artifact_path=%s,artifact_sha256=%s,artifact_size_bytes=%s,report=%s::jsonb,completed_at=now() WHERE id=%s AND project_id=%s AND status='running' AND job_id IS NOT DISTINCT FROM %s RETURNING id",(str(destination),digest,destination.stat().st_size,json.dumps(result),export_id,project_id,operation["job_id"]));
            if cursor.fetchone() is None: raise RoiInterchangeError("ROI export publication lost ownership of its durable operation.")
            connection.commit()
        return result
    except Exception:
        partial.unlink(missing_ok=True)
        raise
