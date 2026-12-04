"""Morphological cleanup operations for binary segmentation masks."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from typing import Any

import cv2
import numpy as np


MASK_AUGMENTATION_LAYER_OPERATIONS = (
    "dilate", "erode", "open", "close", "fill_holes",
    "remove_small_components", "clear_border",
)
_LAYER_ID_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,120}$")
_MORPHOLOGY_OPERATIONS = frozenset({"dilate", "erode", "open", "close"})


def normalize_mask_augmentation_layers(value: Any) -> list[dict[str, Any]]:
    """Validate and canonicalize an ordered mask-augmentation recipe."""
    if not isinstance(value, (list, tuple)):
        raise ValueError("mask_augmentation_layers must be an array.")
    normalized: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    required = frozenset({"id", "operation", "enabled", "parameters"})
    for index, raw_layer in enumerate(value):
        path = f"mask_augmentation_layers[{index}]"
        if not isinstance(raw_layer, Mapping):
            raise ValueError(f"{path} must be an object.")
        unknown = sorted(set(raw_layer) - required)
        missing = sorted(required - set(raw_layer))
        if unknown:
            raise ValueError(f"{path} has unsupported field(s): {', '.join(unknown)}.")
        if missing:
            raise ValueError(f"{path} is missing field(s): {', '.join(missing)}.")

        layer_id = raw_layer["id"]
        if not isinstance(layer_id, str) or not _LAYER_ID_PATTERN.fullmatch(layer_id):
            raise ValueError(
                f"{path}.id must be 1-120 characters using letters, numbers, '.', '_', ':', or '-'."
            )
        if layer_id in seen_ids:
            raise ValueError(f"mask_augmentation_layers contains duplicate id {layer_id!r}.")
        seen_ids.add(layer_id)

        operation = raw_layer["operation"]
        if not isinstance(operation, str) or operation not in MASK_AUGMENTATION_LAYER_OPERATIONS:
            raise ValueError(
                f"{path}.operation must be one of: "
                f"{', '.join(MASK_AUGMENTATION_LAYER_OPERATIONS)}."
            )
        enabled = raw_layer["enabled"]
        if not isinstance(enabled, bool):
            raise ValueError(f"{path}.enabled must be a boolean.")
        parameters = raw_layer["parameters"]
        if not isinstance(parameters, Mapping):
            raise ValueError(f"{path}.parameters must be an object.")

        if operation in _MORPHOLOGY_OPERATIONS:
            canonical_parameters = _normalize_morphology_parameters(parameters, path=path)
        elif operation == "remove_small_components":
            canonical_parameters = _normalize_component_parameters(parameters, path=path)
        else:
            if parameters:
                raise ValueError(f"{path}.parameters must be empty for {operation}.")
            canonical_parameters = {}
        normalized.append({
            "id": layer_id,
            "operation": operation,
            "enabled": enabled,
            "parameters": canonical_parameters,
        })
    return normalized


def legacy_mask_augmentation_layers(values: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Translate resolved legacy mask controls without changing their pixels."""
    steps = [
        str(step).strip().replace("-", "_").lower()
        for step in values.get("mask_augmentation_steps", [])
        if str(step).strip()
    ]
    for flag, operation in (
        ("fill_holes", "fill_holes"),
        ("remove_small_components", "remove_small_components"),
        ("clear_border", "clear_border"),
    ):
        if bool(values.get(flag)) and operation not in steps:
            steps.append(operation)
    enabled = bool(values.get("mask_augmentation_enabled", True))
    layers: list[dict[str, Any]] = []
    for step in steps:
        if step in {"none", "identity"}:
            continue
        if step not in MASK_AUGMENTATION_LAYER_OPERATIONS:
            raise ValueError(f"Unsupported legacy mask augmentation step {step!r}.")
        if step in _MORPHOLOGY_OPERATIONS:
            parameters: dict[str, int | float] = {
                "kernel_w": int(values[f"{step}_kernel_w"]),
                "kernel_h": int(values[f"{step}_kernel_h"]),
                "iterations": int(values[f"{step}_iterations"]),
            }
        elif step == "remove_small_components":
            parameters = {"min_component_area": float(values["min_component_area"])}
        else:
            parameters = {}
        layers.append({
            "id": f"legacy-{len(layers) + 1:03d}-{step}",
            "operation": step,
            "enabled": enabled,
            "parameters": parameters,
        })
    return normalize_mask_augmentation_layers(layers)


def mask_augmentation_layer_capability() -> dict[str, Any]:
    """Describe the ordered layer setting for API-driven preset editors."""
    kernel_fields = [
        {"key": "kernel_w", "label": "Kernel width", "type": "integer", "default": 3, "min": 1, "step": 1},
        {"key": "kernel_h", "label": "Kernel height", "type": "integer", "default": 3, "min": 1, "step": 1},
        {"key": "iterations", "label": "Iterations", "type": "integer", "default": 1, "min": 1, "step": 1},
    ]
    labels = {
        "dilate": "Dilate", "erode": "Erode", "open": "Open", "close": "Close",
        "fill_holes": "Fill holes", "remove_small_components": "Remove small components",
        "clear_border": "Clear border components",
    }
    return {
        "key": "mask_augmentation_layers",
        "label": "Mask augmentation layers",
        "type": "ordered-layer-list",
        "default": [],
        "request_field_name": "mask_augmentation_layers",
        "operations": [
            {
                "operation": operation,
                "label": labels[operation],
                "parameters": (
                    [dict(field) for field in kernel_fields]
                    if operation in _MORPHOLOGY_OPERATIONS
                    else ([{
                        "key": "min_component_area",
                        "label": "Minimum component area",
                        "type": "number",
                        "default": 1,
                        "min": 0,
                        "step": 1,
                    }] if operation == "remove_small_components" else [])
                ),
            }
            for operation in MASK_AUGMENTATION_LAYER_OPERATIONS
        ],
    }


def _normalize_morphology_parameters(
    parameters: Mapping[str, Any], *, path: str,
) -> dict[str, int]:
    allowed = frozenset({"kernel_w", "kernel_h", "iterations"})
    unknown = sorted(set(parameters) - allowed)
    if unknown:
        raise ValueError(f"{path}.parameters has unsupported field(s): {', '.join(unknown)}.")
    result: dict[str, int] = {}
    for key in ("kernel_w", "kernel_h", "iterations"):
        value = parameters.get(key, 1 if key == "iterations" else 3)
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"{path}.parameters.{key} must be an integer >= 1.")
        result[key] = value
    return result


def _normalize_component_parameters(
    parameters: Mapping[str, Any], *, path: str,
) -> dict[str, float]:
    unknown = sorted(set(parameters) - {"min_component_area"})
    if unknown:
        raise ValueError(f"{path}.parameters has unsupported field(s): {', '.join(unknown)}.")
    value = parameters.get("min_component_area", 1)
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(float(value))
        or float(value) < 0
    ):
        raise ValueError(f"{path}.parameters.min_component_area must be a finite number >= 0.")
    return {"min_component_area": float(value)}


def as_binary_mask(mask: np.ndarray) -> np.ndarray:
    """Return a contiguous uint8 0/255 binary mask."""
    array = np.asarray(mask)
    if array.ndim != 2:
        raise ValueError("Mask augmentation expects a 2D mask.")
    return np.ascontiguousarray((array > 0).astype(np.uint8) * 255)


def dilate_binary_mask(
    mask: np.ndarray,
    *,
    kernel_size: tuple[int, int] = (3, 3),
    iterations: int = 1,
) -> np.ndarray:
    """Dilate foreground pixels in a binary mask."""
    binary = as_binary_mask(mask)
    kernel = np.ones(_kernel_size(kernel_size), np.uint8)
    return np.ascontiguousarray(cv2.dilate(binary, kernel, iterations=max(1, int(iterations))))


def erode_binary_mask(
    mask: np.ndarray,
    *,
    kernel_size: tuple[int, int] = (3, 3),
    iterations: int = 1,
) -> np.ndarray:
    """Erode foreground pixels in a binary mask."""
    binary = as_binary_mask(mask)
    kernel = np.ones(_kernel_size(kernel_size), np.uint8)
    return np.ascontiguousarray(cv2.erode(binary, kernel, iterations=max(1, int(iterations))))


def open_binary_mask(
    mask: np.ndarray,
    *,
    kernel_size: tuple[int, int] = (3, 3),
    iterations: int = 1,
) -> np.ndarray:
    """Remove small foreground specks with morphological opening."""
    binary = as_binary_mask(mask)
    kernel = np.ones(_kernel_size(kernel_size), np.uint8)
    return np.ascontiguousarray(
        cv2.morphologyEx(binary, cv2.MORPH_OPEN, kernel, iterations=max(1, int(iterations)))
    )


def close_binary_mask(
    mask: np.ndarray,
    *,
    kernel_size: tuple[int, int] = (3, 3),
    iterations: int = 1,
) -> np.ndarray:
    """Close small holes and gaps with morphological closing."""
    binary = as_binary_mask(mask)
    kernel = np.ones(_kernel_size(kernel_size), np.uint8)
    return np.ascontiguousarray(
        cv2.morphologyEx(binary, cv2.MORPH_CLOSE, kernel, iterations=max(1, int(iterations)))
    )


def fill_mask_holes(mask: np.ndarray) -> np.ndarray:
    """Fill background holes enclosed by foreground regions.

    The one-pixel background border makes the flood-fill seed independent of
    the source mask's corner values.  In particular, a foreground pixel at
    ``(0, 0)`` can no longer cause all exterior background to be mistaken for
    an enclosed hole.
    """
    binary = as_binary_mask(mask)
    if binary.size == 0:
        return binary
    holes = _enclosed_background(binary)
    output = binary.copy()
    output[holes] = 255
    return np.ascontiguousarray(output)


def fill_mask_holes_with_audit(
    mask: np.ndarray,
    *,
    protected_mask: np.ndarray | None = None,
) -> tuple[np.ndarray, dict[str, int | str]]:
    """Fill ordinary holes while retaining holes that contain protected seeds.

    ``protected_mask`` represents pixels owned by other ROI candidates.  When
    any protected pixel lies in an enclosed background component, that entire
    component remains background so hole filling cannot merge the candidates.
    """
    binary = as_binary_mask(mask)
    protected = (
        np.zeros(binary.shape, dtype=bool)
        if protected_mask is None
        else as_binary_mask(protected_mask) > 0
    )
    if protected.shape != binary.shape:
        raise ValueError("protected_mask and mask must have matching shapes.")
    if np.any((binary > 0) & protected):
        raise ValueError("protected_mask cannot overlap foreground mask pixels.")

    audit: dict[str, int | str] = {
        "hole_fill_method": "padded_border_flood_fill_v1",
        "hole_fill_version": 1,
        "background_connectivity": 4,
        "holes_detected": 0,
        "holes_filled": 0,
        "hole_pixels_filled": 0,
        "protected_holes": 0,
        "protected_hole_pixels": 0,
        "protected_seed_pixels": int(np.count_nonzero(protected)),
        "remaining_unprotected_hole_pixels": 0,
        "final_mask_validation": "passed",
    }
    if binary.size == 0:
        return binary, audit

    holes = _enclosed_background(binary)
    component_count, labels = cv2.connectedComponents(
        holes.astype(np.uint8), connectivity=4
    )
    protected_labels = set(int(value) for value in np.unique(labels[protected & holes]))
    protected_labels.discard(0)
    fill = holes.copy()
    for label in protected_labels:
        fill[labels == label] = False

    hole_count = max(0, int(component_count) - 1)
    protected_hole_pixels = int(np.count_nonzero(holes & ~fill))
    filled_pixels = int(np.count_nonzero(fill))
    output = binary.copy()
    output[fill] = 255

    remaining = _enclosed_background(output)
    remaining_unprotected = remaining & ~protected
    # Protected holes include background around the seed, so validate by
    # component ownership rather than requiring every remaining pixel itself
    # to be a protected pixel.
    if np.any(remaining_unprotected):
        remaining_count, remaining_labels = cv2.connectedComponents(
            remaining.astype(np.uint8), connectivity=4
        )
        for label in range(1, remaining_count):
            component = remaining_labels == label
            if not np.any(component & protected):
                raise RuntimeError("Heuristic hole filling left an unprotected enclosed hole.")
    if np.any((output > 0) & protected):
        raise RuntimeError("Heuristic hole filling absorbed a protected candidate seed.")

    audit.update(
        {
            "holes_detected": hole_count,
            "holes_filled": hole_count - len(protected_labels),
            "hole_pixels_filled": filled_pixels,
            "protected_holes": len(protected_labels),
            "protected_hole_pixels": protected_hole_pixels,
        }
    )
    return np.ascontiguousarray(output), audit


def finalize_heuristic_mask(
    mask: np.ndarray,
    *,
    seed_mask: np.ndarray,
    protected_mask: np.ndarray | None = None,
) -> tuple[np.ndarray, dict[str, int | str]]:
    """Apply mandatory hole filling and validate heuristic mask invariants."""
    binary = as_binary_mask(mask)
    seed = as_binary_mask(seed_mask) > 0
    protected = (
        np.zeros(binary.shape, dtype=bool)
        if protected_mask is None
        else as_binary_mask(protected_mask) > 0
    )
    if seed.shape != binary.shape or protected.shape != binary.shape:
        raise ValueError("Heuristic mask, seed_mask, and protected_mask must have matching shapes.")
    if np.any(seed & protected):
        raise ValueError("seed_mask and protected_mask cannot overlap.")

    normalized = binary > 0
    normalized |= seed
    normalized &= ~protected
    normalized |= seed
    filled, audit = fill_mask_holes_with_audit(
        normalized.astype(np.uint8) * 255,
        protected_mask=protected.astype(np.uint8) * 255,
    )
    if not np.all(filled[seed] == 255):
        raise RuntimeError("Heuristic final mask validation lost immutable seed pixels.")
    if np.any(filled[protected] > 0):
        raise RuntimeError("Heuristic final mask validation absorbed a competing seed.")
    audit["final_foreground_pixels"] = int(np.count_nonzero(filled))
    return filled, audit


def _enclosed_background(mask: np.ndarray) -> np.ndarray:
    """Return four-connected background components that cannot reach outside."""
    binary = as_binary_mask(mask)
    height, width = binary.shape
    padded = np.pad(binary, 1, mode="constant", constant_values=0)
    flood = padded.copy()
    flood_mask = np.zeros((height + 4, width + 4), dtype=np.uint8)
    cv2.floodFill(flood, flood_mask, (0, 0), 255, flags=4)
    return flood[1:-1, 1:-1] == 0


def remove_small_mask_components(mask: np.ndarray, *, min_area: int | float = 1) -> np.ndarray:
    """Drop connected foreground components smaller than min_area pixels."""
    binary = as_binary_mask(mask)
    resolved_min_area = float(min_area)
    if resolved_min_area <= 1:
        return binary
    num, labels, stats, _ = cv2.connectedComponentsWithStats((binary > 0).astype(np.uint8), 8)
    kept = np.zeros_like(binary, dtype=np.uint8)
    for label in range(1, num):
        if float(stats[label, cv2.CC_STAT_AREA]) >= resolved_min_area:
            kept[labels == label] = 255
    return np.ascontiguousarray(kept)


def clear_border_components(mask: np.ndarray) -> np.ndarray:
    """Remove foreground components touching any image border."""
    binary = as_binary_mask(mask)
    if binary.size == 0:
        return binary
    num, labels, _, _ = cv2.connectedComponentsWithStats((binary > 0).astype(np.uint8), 8)
    border_labels = set(np.unique(labels[0, :]))
    border_labels.update(np.unique(labels[-1, :]))
    border_labels.update(np.unique(labels[:, 0]))
    border_labels.update(np.unique(labels[:, -1]))
    border_labels.discard(0)
    if not border_labels:
        return binary
    kept = binary.copy()
    for label in border_labels:
        kept[labels == label] = 0
    return np.ascontiguousarray(kept)


def augment_mask(
    mask: np.ndarray,
    *,
    layers: Sequence[Mapping[str, Any]] | None = None,
    enabled: bool = True,
    steps: Sequence[str] | None = None,
    dilate_kernel_size: tuple[int, int] = (3, 3),
    dilate_iterations: int = 1,
    erode_kernel_size: tuple[int, int] = (3, 3),
    erode_iterations: int = 1,
    open_kernel_size: tuple[int, int] = (3, 3),
    open_iterations: int = 1,
    close_kernel_size: tuple[int, int] = (3, 3),
    close_iterations: int = 1,
    fill_holes: bool = False,
    remove_small_components: bool = False,
    min_component_area: int | float = 1,
    clear_border: bool = False,
) -> np.ndarray:
    """Apply a configured sequence of mask cleanup and morphology steps."""
    result = as_binary_mask(mask)
    if layers is not None:
        for layer in normalize_mask_augmentation_layers(layers):
            if not layer["enabled"]:
                continue
            operation = layer["operation"]
            parameters = layer["parameters"]
            if operation == "dilate":
                result = dilate_binary_mask(
                    result,
                    kernel_size=(parameters["kernel_w"], parameters["kernel_h"]),
                    iterations=parameters["iterations"],
                )
            elif operation == "erode":
                result = erode_binary_mask(
                    result,
                    kernel_size=(parameters["kernel_w"], parameters["kernel_h"]),
                    iterations=parameters["iterations"],
                )
            elif operation == "open":
                result = open_binary_mask(
                    result,
                    kernel_size=(parameters["kernel_w"], parameters["kernel_h"]),
                    iterations=parameters["iterations"],
                )
            elif operation == "close":
                result = close_binary_mask(
                    result,
                    kernel_size=(parameters["kernel_w"], parameters["kernel_h"]),
                    iterations=parameters["iterations"],
                )
            elif operation == "fill_holes":
                result = fill_mask_holes(result)
            elif operation == "remove_small_components":
                result = remove_small_mask_components(
                    result, min_area=parameters["min_component_area"],
                )
            elif operation == "clear_border":
                result = clear_border_components(result)
        return as_binary_mask(result)
    if not enabled:
        return result

    normalized_steps = [str(step).strip().lower() for step in (steps or []) if str(step).strip()]
    if fill_holes and "fill_holes" not in normalized_steps:
        normalized_steps.append("fill_holes")
    if remove_small_components and "remove_small_components" not in normalized_steps:
        normalized_steps.append("remove_small_components")
    if clear_border and "clear_border" not in normalized_steps:
        normalized_steps.append("clear_border")

    for step in normalized_steps:
        if step == "dilate":
            result = dilate_binary_mask(
                result,
                kernel_size=dilate_kernel_size,
                iterations=dilate_iterations,
            )
        elif step == "erode":
            result = erode_binary_mask(
                result,
                kernel_size=erode_kernel_size,
                iterations=erode_iterations,
            )
        elif step == "open":
            result = open_binary_mask(
                result,
                kernel_size=open_kernel_size,
                iterations=open_iterations,
            )
        elif step == "close":
            result = close_binary_mask(
                result,
                kernel_size=close_kernel_size,
                iterations=close_iterations,
            )
        elif step == "fill_holes":
            result = fill_mask_holes(result)
        elif step == "remove_small_components":
            result = remove_small_mask_components(result, min_area=min_component_area)
        elif step == "clear_border":
            result = clear_border_components(result)
        elif step in {"none", "identity"}:
            continue
        else:
            raise ValueError(f"Unsupported mask augmentation step {step!r}.")

    return as_binary_mask(result)


def _kernel_size(size: tuple[int, int]) -> tuple[int, int]:
    width, height = int(size[0]), int(size[1])
    return max(1, width), max(1, height)
