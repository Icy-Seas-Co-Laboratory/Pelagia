"""Inspect explicit raster inputs with stable relative source names."""

import hashlib
import io
import json
from collections import Counter, defaultdict
from pathlib import Path


ORACLE_RASTERS = {
    "JPEG": ("jpeg", "image/jpeg"),
    "PNG": ("png", "image/png"),
    "TIFF": ("tif", "image/tiff"),
}


def read_image_input(path: Path, root: Path | None = None) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError("Expected a regular image file")
    if root is not None and not path.resolve(strict=True).is_relative_to(root):
        raise ValueError("Image file left the chosen folder")
    return path.read_bytes()


def probe_image(path: Path, relative: str, *, root: Path | None = None) -> dict:
    import numpy as np
    from PIL import Image

    payload = read_image_input(path, root)
    try:
        with Image.open(io.BytesIO(payload)) as image:
            if image.format not in ORACLE_RASTERS:
                raise ValueError("Oracle training images must be PNG, JPEG, or TIFF")
            encoding, media_type = ORACLE_RASTERS[image.format]
            raster = np.asarray(image)
    except Image.DecompressionBombError as exc:
        raise ValueError(str(exc)) from exc
    shape = list(raster.shape)
    if len(shape) not in {2, 3} or (len(shape) == 3 and shape[2] not in {1, 3, 4}):
        raise ValueError("Unsupported raster dimensions or channel count")
    return {
        "path": path,
        "relative": relative,
        "encoding": encoding,
        "media_type": media_type,
        "shape": shape,
        "dtype": raster.dtype.str,
        "class": None,
        "sha256": hashlib.sha256(payload).hexdigest(),
    }


def _selected_relative_paths(paths: list[Path]) -> list[str]:
    """Use the shortest unique suffix without storing native absolute paths."""
    counters = defaultdict(Counter)
    for path in paths:
        for length in range(1, len(path.parts)):
            counters[length][path.parts[-length:]] += 1
    return [
        next(
            Path(*path.parts[-length:]).as_posix()
            for length in range(1, len(path.parts))
            if counters[length][path.parts[-length:]] == 1
        )
        for path in paths
    ]


def selected_inputs(raw_paths: object) -> dict:
    if (
        not isinstance(raw_paths, list)
        or not raw_paths
        or any(
            not isinstance(path, str) or not Path(path).is_absolute()
            for path in raw_paths
        )
    ):
        raise ValueError("Select one or more image files")
    paths = list(dict.fromkeys(Path(path) for path in raw_paths))
    images, errors = [], []
    duplicates = defaultdict(list)
    for path, relative in zip(paths, _selected_relative_paths(paths), strict=True):
        try:
            image = probe_image(path, relative)
        except (OSError, ValueError) as exc:
            errors.append(f"{relative}: {exc}")
            continue
        images.append(image)
        duplicates[image["sha256"]].append(relative)
    payload = [(image["relative"], image["sha256"]) for image in images]
    token = hashlib.sha256(
        json.dumps(payload, separators=(",", ":")).encode()
    ).hexdigest()
    return {
        "root": None,
        "mode": "individual_files",
        "images": images,
        "classes": [],
        "documents": [],
        "errors": errors,
        "duplicates": [group for group in duplicates.values() if len(group) > 1],
        "preview_token": token,
    }
