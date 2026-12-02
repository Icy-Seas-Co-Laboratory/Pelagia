"""Measurements and deterministic exports for an immutable refinement generation."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import zipfile
from bisect import bisect_right
from typing import Any
from uuid import UUID, uuid5

from ..storage.processing_runs import ProcessingRunRepository
from ..storage.refinement_generations import RefinementGenerationRepository


_AREA_BREAKS = (10, 100, 1_000)
GEOMETRY_OBSERVATION_LIMIT = 1_000
_EXPORT_SCHEMA_VERSION = "refinement-geometry.v1"


def _published_generation(storage: RefinementGenerationRepository, project_id: UUID, generation_id: UUID) -> dict:
    generation = storage.get(generation_id, project_id=project_id)
    if generation is None:
        raise KeyError(generation_id)
    if generation["completed_at"] is None:
        raise ValueError("The generation is still awaiting publication.")
    return generation


def generation_geometry_count(repository, *, project_id: UUID, generation_id: UUID) -> int:
    storage = RefinementGenerationRepository(repository)
    _published_generation(storage, project_id, generation_id)
    return storage.count_outputs(generation_id, project_id=project_id)


def load_generation_geometry(
    repository, *, project_id: UUID, generation_id: UUID, observation_ids: list[UUID] | None = None,
) -> tuple[dict, list[dict]]:
    storage = RefinementGenerationRepository(repository)
    generation = _published_generation(storage, project_id, generation_id)
    if observation_ids is not None and (
        not 1 <= len(observation_ids) <= GEOMETRY_OBSERVATION_LIMIT or len(set(observation_ids)) != len(observation_ids)
    ):
        raise ValueError("Select between 1 and 1,000 distinct observations.")
    rows = storage.list_output_geometry(
        generation_id, project_id=project_id, limit=GEOMETRY_OBSERVATION_LIMIT + 1, observation_ids=observation_ids,
    )
    if observation_ids is not None and len(rows) != len(observation_ids):
        raise ValueError("The selection contains observations outside this generation.")
    if len(rows) > GEOMETRY_OBSERVATION_LIMIT:
        raise ValueError("Geometry products support at most 1,000 observations.")
    return generation, rows


def summarize_geometry(generation_id: UUID, rows: list[dict]) -> dict[str, Any]:
    bins = [0] * (len(_AREA_BREAKS) + 1)
    missing = 0
    for row in rows:
        area = row["area"]
        if area is None:
            missing += 1
            continue
        if not math.isfinite(area) or area < 0:
            raise ValueError("A retained observation has an invalid area measurement.")
        bins[bisect_right(_AREA_BREAKS, area)] += 1
    lower_bounds = (0, *_AREA_BREAKS)
    upper_bounds = (*_AREA_BREAKS, None)
    return {
        "generation_id": str(generation_id),
        "area_units": "px2",
        "observation_count": len(rows),
        "missing_area_count": missing,
        "area_bins": [
            {"lower_inclusive": lower, "upper_exclusive": upper, "count": count}
            for lower, upper, count in zip(lower_bounds, upper_bounds, bins, strict=True)
        ],
    }


def _csv_bytes(headers, rows) -> bytes:
    file = io.StringIO(newline="")
    writer = csv.writer(file, lineterminator="\n")
    writer.writerow(headers)
    writer.writerows(rows)
    return file.getvalue().encode("utf-8")


def generation_geometry_bundle(
    repository, *, project_id: UUID, generation_id: UUID, observation_ids: list[UUID] | None = None,
) -> tuple[UUID, bytes]:
    generation, rows = load_generation_geometry(
        repository, project_id=project_id, generation_id=generation_id, observation_ids=observation_ids,
    )
    summary = summarize_geometry(generation_id, rows)
    run = ProcessingRunRepository(repository).get(generation["processing_run_id"], project_id=project_id)
    if run is None:
        raise RuntimeError("The producing run is unavailable.")
    scope = None if observation_ids is None else [str(row["id"]) for row in rows]
    export_key = _EXPORT_SCHEMA_VERSION if scope is None else f"{_EXPORT_SCHEMA_VERSION}:selection:{','.join(scope)}"
    export_id = uuid5(generation_id, export_key)
    fields = ("id", "candidate_detection_id", "frame_id", "bbox_x", "bbox_y", "bbox_w", "bbox_h", "area")
    observations = _csv_bytes(
        ("observation_id", "candidate_id", "frame_id", "x_px", "y_px", "width_px", "height_px", "area_px2"),
        (tuple(row[field] for field in fields) for row in rows),
    )
    bins = _csv_bytes(
        ("lower_inclusive_px2", "upper_exclusive_px2", "count"),
        ((item["lower_inclusive"], item["upper_exclusive"], item["count"]) for item in summary["area_bins"]),
    )
    files = {"observations.csv": observations, "area_bins.csv": bins}
    manifest = {
        "schema_version": _EXPORT_SCHEMA_VERSION,
        "id": str(export_id),
        "project_id": str(project_id),
        "asset_id": str(generation["asset_id"]),
        "processing_run_id": str(run["id"]),
        "pipeline_version": run["pipeline_version"],
        "resolved_config": run["resolved_config"],
        "generation_fingerprint": generation["fingerprint"],
        "summary": summary,
        "files": {name: hashlib.sha256(content).hexdigest() for name, content in files.items()},
    }
    if scope is not None:
        manifest["selected_observation_ids"] = scope
    files["manifest.json"] = (json.dumps(manifest, indent=2, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, mode="w") as archive:
        for name, content in files.items():
            # Fixed ZIP metadata makes identical published inputs byte reproducible.
            entry = zipfile.ZipInfo(name)
            entry.create_system = 3
            archive.writestr(entry, content)
    return export_id, buffer.getvalue()
