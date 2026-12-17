"""Compatibility serialization at the array/record boundary, never computation."""

from dataclasses import fields, replace
from typing import Any

from ..domain import DetectionRecord
from .frame_codec import decode_array_payload, encode_array_payload
from .roi_codec import ROI_IMAGE_FORMAT, ROI_MASK_FORMAT, encode_packed_roi, pack_roi, roi_plane_format
from .timing import measure_phase


def encode_candidate_record(record: Any, policy: dict[str, Any], *, store_roi: bool) -> DetectionRecord:
    """Serialize a transient candidate using an already resolved storage policy."""
    roi, mask = record.transient_roi, record.transient_mask
    reference = roi if store_roi else roi[:record.bbox_h, :record.bbox_w]
    values = {item.name: getattr(record, item.name) for item in fields(DetectionRecord)}
    # New candidate payloads always retain the ROI and its mask as one
    # physical object.  Do not introduce a mask-only payload for candidates
    # that were previously ineligible for ROI persistence.
    if store_roi:
        packed = pack_roi(roi, mask)
        with measure_phase("segmentation.roi_mask_encode"):
            payload = encode_packed_roi(packed)
        values.update({
            "roi_payload": payload,
            "roi_encoding": "zstd",
            "roi_format": roi_plane_format(ROI_IMAGE_FORMAT, packed.dtype, roi.dtype),
            "roi_dtype": str(roi.dtype),
            "roi_shape": list(roi.shape),
            "mask_payload": payload,
            "mask_encoding": "zstd",
            "mask_format": roi_plane_format(ROI_MASK_FORMAT, packed.dtype, mask.dtype),
            "mask_dtype": str(mask.dtype),
            "mask_shape": list(mask.shape),
        })
    else:
        values.update({"roi_payload": None, "roi_encoding": None, "roi_format": None,
                       "roi_dtype": None, "roi_shape": []})
        values.update({"mask_payload": None, "mask_encoding": None, "mask_format": None,
                       "mask_dtype": None, "mask_shape": []})
    values["metadata"] = {
        **dict(record.metadata or {}), "payloads_encoded": True,
        "roi_payload_stored": bool(store_roi),
        "mask_payload_stored": bool(store_roi),
        "roi_storage_policy": {
            "selected_encoding": "zstd" if store_roi else None,
            "pixel_count": int(reference.shape[0] * reference.shape[1]),
            "large_min_pixels": policy.get("large_roi_min_pixels"), "quality": None,
            "mask_encoding": "zstd" if store_roi else None,
            "layout": "roi_mask_packed_v1" if store_roi else None,
        },
    }
    return DetectionRecord(**values)


def decode_candidate_roi(detection: DetectionRecord) -> Any:
    """Decode a candidate ROI payload, retaining transient-array fast paths."""
    transient = getattr(detection, "transient_roi", None)
    if transient is not None:
        import numpy as np
        return np.array(transient, copy=True, order="C")
    if detection.roi_payload is None:
        raise ValueError("Detection does not include ROI payload data.")
    metadata = {"array_encoding": detection.roi_encoding, "array_format": detection.roi_format,
                "dtype": detection.roi_dtype,
                "shape": detection.roi_shape}
    import numpy as np
    return np.ascontiguousarray(decode_array_payload(detection.roi_payload, metadata))


def decode_candidate_mask(detection: DetectionRecord, roi: Any = None) -> Any:
    """Decode a candidate mask or derive one from non-zero ROI pixels."""
    from .frame_preprocess import as_binary_mask, as_grayscale_array
    import numpy as np
    transient = getattr(detection, "transient_mask", None)
    if transient is not None:
        return as_binary_mask(np.array(transient, copy=True, order="C"))
    if detection.mask_payload is not None:
        metadata = {"array_encoding": detection.mask_encoding, "array_format": detection.mask_format,
                    "dtype": detection.mask_dtype,
                    "shape": detection.mask_shape}
        return as_binary_mask(decode_array_payload(detection.mask_payload, metadata))
    source_roi = roi if roi is not None else decode_candidate_roi(detection)
    return as_binary_mask(as_grayscale_array(source_roi))


def encode_refinement_record(
    result: Any,
    *,
    encoding: str | None = None,
    quality: int | None = None,
    mask_encoding: str | None = None,
    packed_roi: bool = True,
) -> DetectionRecord:
    """Serialize a storage-neutral refinement result as a durable record."""
    # Local import keeps the numerical refinement kernel independent of this IO
    # adapter while reusing its exact measurement implementation.
    from .detection_refinement import refinement_measurements

    measurements = refinement_measurements(result)
    metadata = dict(result.candidate_detection.metadata or {})
    metadata.update(result.metadata)
    metadata.update({
        "detection_stage": "refined",
        "mask_kind": "refined",
        "candidate_detection_id": result.candidate_detection.id,
        "refinement_method": result.method,
        "roi_storage_layout": "roi_mask_packed_v1" if packed_roi else "separate_payloads_v1",
    })
    if packed_roi:
        packed = pack_roi(result.roi, result.refined_mask)
        with measure_phase("refinement.roi_mask_encode"):
            payload = encode_packed_roi(packed)
        roi_payload = mask_payload = payload
        roi_encoding = mask_encoding_actual = "zstd"
        roi_format = roi_plane_format(ROI_IMAGE_FORMAT, packed.dtype, result.roi.dtype)
        mask_format = roi_plane_format(ROI_MASK_FORMAT, packed.dtype, result.refined_mask.dtype)
    else:
        requested_encoding = encoding or result.candidate_detection.roi_encoding or "png"
        with measure_phase("refinement.roi_encode"):
            roi_payload, roi_encoding, roi_format = encode_array_payload(
                result.roi, requested_encoding, quality=quality,
            )
        with measure_phase("refinement.mask_encode"):
            mask_payload, mask_encoding_actual, mask_format = encode_array_payload(
                result.refined_mask, mask_encoding or requested_encoding,
            )
    metadata.update({
        "major_axis_orientation_method": "pca_mask_extent_centroid_direction_v1",
        "major_axis_orientation_coordinate_system": "image_px_x_right_y_down",
        "roi_measurements": {
            "version": 1,
            "area_method": "opencv_external_contours",
            "perimeter_method": "opencv_external_contours",
        },
    })
    bbox = measurements["bbox"]
    crop_bbox = measurements["crop_bbox"]
    return replace(
        result.candidate_detection,
        bbox_x=int(bbox[0]), bbox_y=int(bbox[1]),
        bbox_w=int(bbox[2]), bbox_h=int(bbox[3]),
        crop_bbox_x=int(crop_bbox[0]), crop_bbox_y=int(crop_bbox[1]),
        crop_bbox_w=int(crop_bbox[2]), crop_bbox_h=int(crop_bbox[3]),
        area=measurements["area"], perimeter=measurements["perimeter"],
        major_axis_length=measurements["major_axis_length"],
        minor_axis_length=measurements["minor_axis_length"],
        min_gray_value=measurements["min_gray_value"],
        mean_gray_value=measurements["mean_gray_value"],
        roi_payload=roi_payload, centroid_x=measurements["centroid_x"],
        centroid_y=measurements["centroid_y"],
        major_axis_center_x=measurements["major_axis_center_x"],
        major_axis_center_y=measurements["major_axis_center_y"],
        major_axis_orientation_degrees=measurements["major_axis_orientation_degrees"],
        major_axis_direction_degrees=measurements["major_axis_direction_degrees"],
        mask_payload=mask_payload, roi_payload_ref=None, mask_payload_ref=None,
        roi_encoding=roi_encoding,
        roi_format=roi_format, roi_dtype=str(result.roi.dtype),
        roi_shape=list(result.roi.shape), mask_encoding=mask_encoding_actual,
        mask_format=mask_format, mask_dtype=str(result.refined_mask.dtype),
        mask_shape=list(result.refined_mask.shape), metadata=metadata,
    )
