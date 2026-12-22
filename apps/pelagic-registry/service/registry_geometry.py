"""Append a derived ROI when correcting image-local object geometry."""

import hashlib
import io
import json
import sqlite3
import uuid

from oracle_data_contracts.datasets.schema import read_dataset_info, utc_now


def _inside_box(
    value: object, width: int, height: int, name: str
) -> tuple[int, int, int, int]:
    if (
        not isinstance(value, list)
        or len(value) != 4
        or any(type(component) is not int for component in value)
    ):
        raise ValueError(
            f"Provide integer x, y, width, and height values for the {name}"
        )
    x, y, w, h = value
    if min(x, y) < 0 or min(w, h) <= 0 or x + w > width or y + h > height:
        raise ValueError(f"The {name} must lie inside the stored ROI image")
    return x, y, w, h


def _crop_asset(
    connection: sqlite3.Connection,
    item: sqlite3.Row,
    crop: tuple[int, int, int, int],
    width: int,
    height: int,
    now: str,
) -> str:
    import numpy as np
    import zstandard
    from PIL import Image

    from roi_preview import (
        MAX_PREVIEW_PAYLOAD,
        MAX_PREVIEW_PIXELS,
        _ARRAY_ENCODINGS,
        decode_preview_array,
    )

    row = connection.execute(
        "SELECT CASE WHEN length(payload)<=? THEN payload END,encoding,dtype FROM assets WHERE asset_id=?",
        (MAX_PREVIEW_PAYLOAD, item["image_asset_id"]),
    ).fetchone()
    if row is None or row[0] is None or width * height > MAX_PREVIEW_PIXELS:
        raise ValueError("The stored ROI exceeds the available crop limits")
    payload, encoding, dtype = row
    x, y, w, h = crop
    try:
        if encoding.lower() in _ARRAY_ENCODINGS:
            if dtype is None:
                raise ValueError("Invalid raster dtype")
            raster = decode_preview_array(
                payload, encoding.lower(), item["shape_json"], dtype
            )
            cropped = raster[y : y + h, x : x + w]
            body, shape, dtype = (
                cropped.tobytes(),
                list(cropped.shape),
                cropped.dtype.str,
            )
            target_encoding, media_type = "raw_ndarray_c_order", None
        else:
            with Image.open(
                io.BytesIO(payload), formats=("PNG", "JPEG", "TIFF")
            ) as image:
                if image.size != (width, height) or getattr(image, "n_frames", 1) != 1:
                    raise ValueError("Unsupported raster dimensions or frame count")
                if image.mode not in {"L", "RGB", "RGBA"}:
                    raise ValueError("Unsupported encoded raster mode")
                cropped = image.crop((x, y, x + w, y + h))
                buffer = io.BytesIO()
                cropped.save(buffer, format="PNG")
                body, shape, dtype = (
                    buffer.getvalue(),
                    list(np.asarray(cropped).shape),
                    "|u1",
                )
                target_encoding, media_type = "png", "image/png"
    except (
        Image.DecompressionBombError,
        OSError,
        ValueError,
        TypeError,
        zstandard.ZstdError,
    ) as error:
        raise ValueError(
            "This ROI raster cannot be cropped without changing its pixel values"
        ) from error
    dataset_id, digest = item["dataset_id"], hashlib.sha256(body).hexdigest()
    stored = connection.execute(
        """SELECT asset_id,shape_json,dtype,payload FROM assets
        WHERE dataset_id=? AND content_sha256=? AND encoding=?""",
        (dataset_id, digest, target_encoding),
    ).fetchone()
    if stored:
        if (
            stored["payload"] != body
            or json.loads(stored["shape_json"]) != shape
            or np.dtype(stored["dtype"]) != np.dtype(dtype)
        ):
            raise ValueError("An identical crop has incompatible raster metadata")
        return stored["asset_id"]
    asset_id = str(uuid.uuid4())
    connection.execute(
        """INSERT INTO assets(asset_id,dataset_id,content_sha256,payload,encoding,media_type,
        shape_json,dtype,metadata_json,created_at) VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (
            asset_id,
            dataset_id,
            digest,
            body,
            target_encoding,
            media_type,
            json.dumps(shape),
            dtype,
            json.dumps(
                {
                    "source_image_asset_id": item["image_asset_id"],
                    "crop_in_source_image": crop,
                }
            ),
            now,
        ),
    )
    return asset_id


def revise_object_bounds(
    connection: sqlite3.Connection,
    item_id: str,
    bbox: object,
    *,
    coordinate_grid: str,
    actor: str,
    reason: str,
    crop: object = None,
) -> dict:
    if coordinate_grid != "image_pixels":
        raise ValueError("Bounding-box edits need the image_pixels coordinate grid")
    if not actor.strip() or not reason.strip():
        raise ValueError("Record an actor and a reason for the geometry correction")
    info = read_dataset_info(connection)
    if info["lifecycle"] != "working":
        raise ValueError("Create a working dataset revision before editing geometry")
    mask = info["dataset_type"] == "mask_refinement"
    table = "mask_refinement_items" if mask else "classification_items"
    item = connection.execute(
        f"""SELECT dataset_items.*, task.image_asset_id, assets.shape_json
        FROM dataset_items JOIN {table} task USING(item_id) JOIN assets ON assets.asset_id=task.image_asset_id
        WHERE dataset_items.item_id=? AND assets.payload IS NOT NULL""",
        (item_id,),
    ).fetchone()
    if item is None:
        raise ValueError("The source ROI image is unavailable")
    try:
        height, width, *_ = json.loads(item["shape_json"])
    except (ValueError, TypeError) as exc:
        raise ValueError("The stored image dimensions are unavailable") from exc
    if any(type(value) is not int or value <= 0 for value in (height, width)):
        raise ValueError("The stored image dimensions are invalid")
    x, y, w, h = _inside_box(bbox, width, height, "bounding box")
    crop_box = (
        _inside_box(crop, width, height, "crop")
        if crop is not None
        else (0, 0, width, height)
    )
    crop_x, crop_y, crop_w, crop_h = crop_box
    if x < crop_x or y < crop_y or x + w > crop_x + crop_w or y + h > crop_y + crop_h:
        raise ValueError("The corrected bounding box must fit inside the crop")
    cropping = crop_box != (0, 0, width, height)
    prior = connection.execute(
        "SELECT * FROM item_geometry WHERE item_id=?", (item_id,)
    ).fetchone()
    if (
        not cropping
        and prior is not None
        and prior["coordinate_space"] == coordinate_grid
    ):
        if tuple(
            prior[key] for key in ("bbox_x", "bbox_y", "bbox_w", "bbox_h")
        ) == tuple(bbox):
            return {"item_id": item_id, "unchanged": True}

    derived_id, revision_id, now = str(uuid.uuid4()), str(uuid.uuid4()), utc_now()
    image_asset_id = (
        _crop_asset(connection, item, crop_box, width, height, now)
        if cropping
        else item["image_asset_id"]
    )
    lineage = {
        "revision_id": revision_id,
        "source_item_id": item_id,
        "source_image_asset_id": item["image_asset_id"],
        "source_geometry": dict(prior) if prior is not None else None,
        "crop_in_source_image": crop_box if cropping else None,
        "requires_review": True,
        "measurements_and_evidence": "recalculation_required",
    }
    connection.execute(
        """INSERT INTO dataset_items(item_id,dataset_id,sample_weight,source_key,metadata_json,created_at,updated_at)
        VALUES (?,?,?,?,?,?,?)""",
        (
            derived_id,
            info["dataset_id"],
            item["sample_weight"],
            f"registry-geometry/{item_id}/{derived_id}",
            json.dumps({"registry_geometry_revision": lineage}, sort_keys=True),
            now,
            now,
        ),
    )
    if mask:
        connection.execute(
            "INSERT INTO mask_refinement_items(item_id,image_asset_id,candidate_mask_asset_id) VALUES (?,?,NULL)",
            (derived_id, image_asset_id),
        )
    else:
        connection.execute(
            "INSERT INTO classification_items(item_id,image_asset_id) VALUES (?,?)",
            (derived_id, image_asset_id),
        )
    connection.execute(
        """INSERT INTO item_geometry(item_id,coordinate_space,bbox_x,bbox_y,bbox_w,bbox_h,
        crop_bbox_x,crop_bbox_y,crop_bbox_w,crop_bbox_h,metadata_json) VALUES (?,?,?,?,?,?,0,0,?,?,?)""",
        (
            derived_id,
            coordinate_grid,
            x - crop_x,
            y - crop_y,
            w,
            h,
            crop_w,
            crop_h,
            json.dumps({"registry_revision_id": revision_id}),
        ),
    )
    connection.execute("""CREATE TABLE IF NOT EXISTS registry_geometry_revisions (
        revision_id TEXT PRIMARY KEY, source_item_id TEXT NOT NULL REFERENCES dataset_items(item_id),
        derived_item_id TEXT NOT NULL UNIQUE REFERENCES dataset_items(item_id), actor TEXT NOT NULL,
        reason TEXT NOT NULL, created_at TEXT NOT NULL, geometry_json TEXT NOT NULL)""")
    connection.execute(
        "INSERT INTO registry_geometry_revisions VALUES (?,?,?,?,?,?,?)",
        (
            revision_id,
            item_id,
            derived_id,
            actor.strip(),
            reason.strip(),
            now,
            json.dumps(
                {
                    "before": lineage["source_geometry"],
                    "after": {
                        "coordinate_space": coordinate_grid,
                        "bbox": [x - crop_x, y - crop_y, w, h],
                        "crop_in_source_image": crop_box,
                    },
                },
                sort_keys=True,
            ),
        ),
    )
    return {"item_id": derived_id, **lineage}
