"""Immutable, transaction-neutral truth-mask editing for Oracle V1.5 datasets."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import sqlite3
import uuid
from typing import Any

from PIL import Image

from oracle_data_contracts.datasets.schema import read_dataset_info, utc_now

MAX_MASK_PIXELS = 8_000_000
IMAGE_LOCAL_GRID = "image_pixels"


class MaskEditError(ValueError):
    pass


def _info(connection: sqlite3.Connection, *, editing: bool = False) -> dict[str, Any]:
    info = read_dataset_info(connection)
    if info["dataset_type"] != "mask_refinement":
        raise MaskEditError("Mask editing requires a mask_refinement dataset")
    if editing and info["lifecycle"] != "working":
        raise MaskEditError("Create a working dataset revision before editing masks")
    return info


def mask_state(connection: sqlite3.Connection, item_id: str) -> dict[str, Any]:
    """Return image, immutable candidate, and current truth mask descriptors."""
    _info(connection)
    row = connection.execute(
        """SELECT item.item_id,geometry.coordinate_space,geometry.bbox_x,geometry.bbox_y,
        geometry.bbox_w,geometry.bbox_h,geometry.crop_bbox_x,geometry.crop_bbox_y,geometry.crop_bbox_w,geometry.crop_bbox_h,
        image.asset_id image_asset_id,image.content_sha256 image_sha256,length(image.payload) image_byte_count,image.encoding image_encoding,
        image.media_type image_media_type,image.shape_json image_shape_json,image.dtype image_dtype,image.original_filename image_original_filename,image.metadata_json image_metadata_json,image.created_at image_created_at,
        candidate.asset_id candidate_asset_id,candidate.content_sha256 candidate_sha256,length(candidate.payload) candidate_byte_count,candidate.encoding candidate_encoding,candidate.media_type candidate_media_type,candidate.shape_json candidate_shape_json,candidate.dtype candidate_dtype,candidate.original_filename candidate_original_filename,candidate.metadata_json candidate_metadata_json,candidate.created_at candidate_created_at,
        truth.asset_id truth_asset_id,truth.content_sha256 truth_sha256,length(truth.payload) truth_byte_count,truth.encoding truth_encoding,truth.media_type truth_media_type,truth.shape_json truth_shape_json,truth.dtype truth_dtype,truth.original_filename truth_original_filename,truth.metadata_json truth_metadata_json,truth.created_at truth_created_at,
        annotation.annotation_id,annotation.parent_annotation_id,annotation.created_at annotation_created_at,annotation.annotator,annotation.method,annotation.parameters_json,annotation.validation_json,annotation.notes
        FROM mask_refinement_items item JOIN assets image ON image.asset_id=item.image_asset_id
        LEFT JOIN assets candidate ON candidate.asset_id=item.candidate_mask_asset_id
        LEFT JOIN mask_annotations annotation ON annotation.item_id=item.item_id AND annotation.is_current=1
        LEFT JOIN assets truth ON truth.asset_id=annotation.mask_asset_id
        LEFT JOIN item_geometry geometry ON geometry.item_id=item.item_id WHERE item.item_id=?""",
        (item_id,),
    ).fetchone()
    if row is None:
        raise MaskEditError("ROI is unavailable in this mask dataset")

    def prefixed(prefix: str) -> dict[str, Any] | None:
        if row[f"{prefix}_asset_id"] is None:
            return None
        return {
            "asset_id": row[f"{prefix}_asset_id"],
            "content_sha256": row[f"{prefix}_sha256"],
            "encoding": row[f"{prefix}_encoding"],
            "media_type": row[f"{prefix}_media_type"],
            "shape_json": row[f"{prefix}_shape_json"],
            "dtype": row[f"{prefix}_dtype"],
            "original_filename": row[f"{prefix}_original_filename"],
            "metadata_json": row[f"{prefix}_metadata_json"],
            "created_at": row[f"{prefix}_created_at"],
            "available": row[f"{prefix}_byte_count"] is not None,
            "byte_count": row[f"{prefix}_byte_count"],
        }

    return {
        "item_id": item_id,
        "coordinate_grid": IMAGE_LOCAL_GRID,
        "image": prefixed("image"),
        "candidate": prefixed("candidate"),
        "current_truth": prefixed("truth"),
        "current_annotation": None
        if row["annotation_id"] is None
        else {
            key: row[key]
            for key in (
                "annotation_id",
                "parent_annotation_id",
                "annotation_created_at",
                "annotator",
                "method",
                "parameters_json",
                "validation_json",
                "notes",
            )
        },
        "geometry": {
            key: row[key]
            for key in (
                "coordinate_space",
                "bbox_x",
                "bbox_y",
                "bbox_w",
                "bbox_h",
                "crop_bbox_x",
                "crop_bbox_y",
                "crop_bbox_w",
                "crop_bbox_h",
            )
        },
    }


def image_dimensions(shape_json: str | None) -> tuple[int, int]:
    try:
        height, width, *_ = json.loads(shape_json)
    except (ValueError, TypeError) as error:
        raise MaskEditError("ROI image dimensions are unavailable") from error
    if any(type(value) is not int or value <= 0 for value in (height, width)):
        raise MaskEditError("ROI image dimensions are invalid")
    if height * width > MAX_MASK_PIXELS:
        raise MaskEditError("ROI image exceeds the mask editor pixel limit")
    return width, height


def aligned_asset_preview(
    connection: sqlite3.Connection,
    asset_id: str | None,
    width: int,
    height: int,
    *,
    mask: bool = False,
) -> str | None:
    import numpy as np
    import zstandard

    from roi_preview import _ARRAY_ENCODINGS, decode_preview_array, preview_data_url

    if asset_id is None:
        return None
    row = connection.execute(
        """SELECT CASE WHEN length(payload)<=33554432 THEN payload END,encoding,shape_json,dtype
        FROM assets WHERE asset_id=?""",
        (asset_id,),
    ).fetchone()
    if row is None or row[0] is None:
        return None
    if not mask:
        return preview_data_url(
            *row, max_edge=max(height, width), exact_size=(width, height)
        )

    payload, encoding, shape, dtype = row
    try:
        if encoding.lower() in _ARRAY_ENCODINGS:
            raster = decode_preview_array(payload, encoding.lower(), shape, dtype)
        else:
            with Image.open(
                io.BytesIO(payload), formats=("PNG", "TIFF")
            ) as raster_image:
                if raster_image.size != (width, height):
                    return None
                raster = np.asarray(raster_image)
        if raster.ndim == 3 and raster.shape[2] == 1:
            raster = raster[:, :, 0]
        if raster.shape != (height, width) or not np.isin(raster, (0, 1, 255)).all():
            return None
        output = io.BytesIO()
        Image.fromarray((raster != 0).astype(np.uint8) * 255).save(output, format="PNG")
        return "data:image/png;base64," + base64.b64encode(output.getvalue()).decode(
            "ascii"
        )
    except (
        Image.DecompressionBombError,
        OSError,
        OverflowError,
        ValueError,
        TypeError,
        zstandard.ZstdError,
    ):
        return None


def _binary_png(encoded: str, expected_shape: list[int]) -> tuple[bytes, int, int]:
    if not isinstance(encoded, str) or not encoded:
        raise MaskEditError("truth_png_base64 is required")
    try:
        payload = base64.b64decode(encoded, validate=True)
    except ValueError as error:
        raise MaskEditError("truth_png_base64 is invalid") from error
    try:
        with Image.open(io.BytesIO(payload)) as source:
            if source.format != "PNG":
                raise MaskEditError("Truth masks must be encoded as PNG")
            width, height = source.size
            if width * height > MAX_MASK_PIXELS:
                raise MaskEditError("Truth mask exceeds the pixel safety limit")
            if source.mode not in {"1", "L", "RGB", "RGBA"}:
                raise MaskEditError("Truth mask PNG needs grayscale binary pixels")
            if source.mode == "RGBA" and source.getchannel("A").getextrema() != (
                255,
                255,
            ):
                raise MaskEditError("Truth mask PNG must be opaque")
            grayscale = source.convert("L")
            values = grayscale.tobytes()
            if source.mode in {"RGB", "RGBA"} and any(
                source.getchannel(channel).tobytes() != values for channel in "RGB"
            ):
                raise MaskEditError("Truth mask PNG needs grayscale binary pixels")
    except (OSError, ValueError) as error:
        if isinstance(error, MaskEditError):
            raise
        raise MaskEditError("Truth mask PNG cannot be decoded") from error
    if expected_shape[:2] != [height, width]:
        raise MaskEditError(
            "Truth mask dimensions must exactly match the ROI image-local pixel grid"
        )
    if any(value not in (0, 255) for value in values):
        raise MaskEditError("Truth mask PNG must contain only binary 0 and 255 values")
    output = io.BytesIO()
    grayscale.save(output, format="PNG")
    return output.getvalue(), height, width


def write_accepted_truth_mask(
    connection: sqlite3.Connection,
    item_id: str,
    truth_png_base64: str,
    *,
    coordinate_grid: str,
    actor: str,
    notes: str | None = None,
) -> dict[str, Any]:
    """Append an accepted immutable truth-mask revision within the caller's transaction."""
    info = _info(connection, editing=True)
    if coordinate_grid != IMAGE_LOCAL_GRID:
        raise MaskEditError(
            "Truth masks must use the explicit image_pixels coordinate grid"
        )
    if not isinstance(actor, str) or not actor.strip():
        raise MaskEditError("actor is required for a truth-mask revision")
    row = connection.execute(
        """SELECT item.image_asset_id,image.shape_json,annotation.annotation_id
        FROM mask_refinement_items item JOIN assets image ON image.asset_id=item.image_asset_id
        LEFT JOIN mask_annotations annotation ON annotation.item_id=item.item_id AND annotation.is_current=1 WHERE item.item_id=?""",
        (item_id,),
    ).fetchone()
    if row is None:
        raise MaskEditError("ROI is unavailable in this mask dataset")
    width, height = image_dimensions(row["shape_json"])
    if not aligned_asset_preview(connection, row["image_asset_id"], width, height):
        raise MaskEditError("The stored ROI raster cannot be aligned with the mask")
    payload, height, width = _binary_png(truth_png_base64, [height, width])
    digest, asset_id, annotation_id, created_at = (
        hashlib.sha256(payload).hexdigest(),
        str(uuid.uuid4()),
        str(uuid.uuid4()),
        utc_now(),
    )
    stored = connection.execute(
        "SELECT asset_id, shape_json, dtype, payload FROM assets WHERE dataset_id=? AND content_sha256=? AND encoding='png'",
        (info["dataset_id"], digest),
    ).fetchone()
    if stored is not None:
        if (
            stored["payload"] != payload
            or json.loads(stored["shape_json"]) != [height, width]
            or stored["dtype"] != "uint8"
        ):
            raise MaskEditError(
                "Existing identical PNG has incompatible raster metadata"
            )
        asset_id = stored["asset_id"]
    else:
        connection.execute(
            """INSERT INTO assets(asset_id,dataset_id,content_sha256,payload,encoding,media_type,shape_json,dtype,original_filename,metadata_json,created_at)
            VALUES(?,?,?,?,?,'image/png',?,'uint8',NULL,?,?)""",
            (
                asset_id,
                info["dataset_id"],
                digest,
                payload,
                "png",
                json.dumps([height, width]),
                json.dumps(
                    {
                        "pelagic_registry": {
                            "role": "accepted_truth_mask",
                            "coordinate_grid": coordinate_grid,
                        }
                    },
                    sort_keys=True,
                ),
                created_at,
            ),
        )
    connection.execute(
        "UPDATE mask_annotations SET is_current=0 WHERE item_id=? AND is_current=1",
        (item_id,),
    )
    connection.execute(
        """INSERT INTO mask_annotations(annotation_id,item_id,mask_asset_id,created_at,annotator,method,parameters_json,validation_json,status,is_current,parent_annotation_id,notes)
        VALUES(?,?,?,?,?,'manual_mask_edit',?,?, 'accepted',1,?,?)""",
        (
            annotation_id,
            item_id,
            asset_id,
            created_at,
            actor.strip(),
            json.dumps({"coordinate_grid": coordinate_grid}, sort_keys=True),
            json.dumps(
                {"binary": True, "height": height, "width": width}, sort_keys=True
            ),
            row["annotation_id"],
            notes,
        ),
    )
    return {
        "annotation_id": annotation_id,
        "asset_id": asset_id,
        "parent_annotation_id": row["annotation_id"],
        "content_sha256": digest,
        "shape": [height, width],
        "coordinate_grid": coordinate_grid,
    }
