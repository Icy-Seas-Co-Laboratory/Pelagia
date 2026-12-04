"""Compatibility serialization at the array/record boundary, never computation."""

from dataclasses import fields, replace
from typing import Any

from ..domain import DetectionRecord
from .detection_recording import choose_roi_encoding
from .frame_codec import decode_array_payload, encode_array_payload
from .timing import measure_phase


def encode_candidate_record(record: Any, policy: dict[str, Any], *, store_roi: bool) -> DetectionRecord:
    """Serialize a transient candidate using an already resolved storage policy."""
    roi, mask = record.transient_roi, record.transient_mask
    reference = roi if store_roi else roi[:record.bbox_h, :record.bbox_w]
    encoding = choose_roi_encoding(
        reference, policy["roi_encoding"],
        small_roi_encoding=policy["small_roi_encoding"],
        large_roi_encoding=policy["large_roi_encoding"],
        large_roi_min_pixels=policy["large_roi_min_pixels"],
    )
    values = {item.name: getattr(record, item.name) for item in fields(DetectionRecord)}
    for kind, array, requested, enabled in (
        ("roi", roi, encoding, store_roi),
        ("mask", mask, policy["mask_encoding"], store_roi and policy["always_store_mask"]),
    ):
        if enabled:
            with measure_phase(f"segmentation.{kind}_encode"):
                payload, actual, payload_format = encode_array_payload(
                    array, requested, quality=policy["roi_quality"] if kind == "roi" else None,
                )
            values.update({f"{kind}_payload": payload, f"{kind}_encoding": actual,
                           f"{kind}_format": payload_format, f"{kind}_dtype": str(array.dtype),
                           f"{kind}_shape": list(array.shape)})
        else:
            values.update({f"{kind}_payload": None, f"{kind}_encoding": None,
                           f"{kind}_format": None, f"{kind}_dtype": None, f"{kind}_shape": []})
    values["metadata"] = {
        **dict(record.metadata or {}), "payloads_encoded": True,
        "roi_payload_stored": bool(store_roi),
        "mask_payload_stored": bool(store_roi and policy["always_store_mask"]),
        "roi_storage_policy": {
            "selected_encoding": encoding, "pixel_count": int(reference.shape[0] * reference.shape[1]),
            "large_min_pixels": policy["large_roi_min_pixels"], "quality": policy["roi_quality"],
            "mask_encoding": policy["mask_encoding"],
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
    metadata = {"array_encoding": detection.roi_encoding, "dtype": detection.roi_dtype,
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
        metadata = {"array_encoding": detection.mask_encoding, "dtype": detection.mask_dtype,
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
    })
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
        mask_payload=mask_payload, roi_encoding=roi_encoding,
        roi_format=roi_format, roi_dtype=str(result.roi.dtype),
        roi_shape=list(result.roi.shape), mask_encoding=mask_encoding_actual,
        mask_format=mask_format, mask_dtype=str(result.refined_mask.dtype),
        mask_shape=list(result.refined_mask.shape), metadata=metadata,
    )
