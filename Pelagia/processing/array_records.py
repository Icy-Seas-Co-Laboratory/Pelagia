"""Transient array-backed records shared by in-memory processing adapters."""

from copy import deepcopy
from dataclasses import fields
from typing import Any

import numpy as np

from ..domain import DetectionRecord


class ArrayBackedDetectionRecord(DetectionRecord):
    """Transient detection record whose ROI inputs remain in memory arrays."""

    __slots__ = ("transient_roi", "transient_mask")


def array_backed_candidates(
    records: list[DetectionRecord], candidates: list[Any], processed: np.ndarray,
    *, frame_x: int, frame_y: int,
) -> list[ArrayBackedDetectionRecord]:
    """Attach segmentation arrays to copied detection records without persistence."""
    if len(records) != len(candidates):
        raise RuntimeError("Candidate record and array counts diverged.")
    result: list[ArrayBackedDetectionRecord] = []
    names = [item.name for item in fields(DetectionRecord)]
    for record, candidate in zip(records, candidates):
        transient = ArrayBackedDetectionRecord(**{
            name: deepcopy(getattr(record, name)) for name in names
        })
        crop_x = int(record.crop_bbox_x if record.crop_bbox_x is not None else record.bbox_x) - frame_x
        crop_y = int(record.crop_bbox_y if record.crop_bbox_y is not None else record.bbox_y) - frame_y
        crop_w = int(record.crop_bbox_w if record.crop_bbox_w is not None else record.bbox_w)
        crop_h = int(record.crop_bbox_h if record.crop_bbox_h is not None else record.bbox_h)
        transient.transient_roi = np.array(
            processed[crop_y:crop_y + crop_h, crop_x:crop_x + crop_w], copy=True, order="C"
        )
        transient.transient_mask = np.zeros((crop_h, crop_w), dtype=np.uint8)
        object_x = int(record.bbox_x) - frame_x - crop_x
        object_y = int(record.bbox_y) - frame_y - crop_y
        local_mask = np.asarray(candidate.mask)
        transient.transient_mask[
            object_y:object_y + local_mask.shape[0], object_x:object_x + local_mask.shape[1]
        ] = local_mask
        result.append(transient)
    return result
