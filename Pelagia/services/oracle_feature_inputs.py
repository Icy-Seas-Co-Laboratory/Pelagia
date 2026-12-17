"""Resolve artifact-declared scalar features at the source frame time."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any

from .telemetry import frame_context


class OracleFeatureInputError(ValueError):
    """A source measurement does not match the artifact contract."""


def resolve_model_features(
    repository: Any, project_id: str, model: Mapping[str, Any],
    get_frame: Callable[[], Mapping[str, Any] | None],
) -> dict[str, Any]:
    specs = model.get("auxiliary_inputs") or []
    if not specs:
        return {}
    prefix = "metadata.telemetry."
    telemetry_specs = [spec for spec in specs if spec["source"].startswith(prefix)]
    if not telemetry_specs:
        return {"feature_values": {}}
    parameters = sorted({spec["source"].removeprefix(prefix) for spec in telemetry_specs})
    frame = get_frame()
    observations = frame_context(
        repository, project_id=project_id, frame=frame,
        parameters=parameters, include_events=False,
    )["telemetry"] if frame is not None else {}
    values = {}
    provenance = {}
    for spec in telemetry_specs:
        parameter = spec["source"].removeprefix(prefix)
        measurement = observations.get(parameter) or {"missing_reason": "source_frame_unavailable"}
        value = measurement.get("value")
        unit = spec.get("unit")
        if isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value):
            if unit and measurement.get("unit") != unit:
                raise OracleFeatureInputError(
                    f"Telemetry {parameter} requires {unit}, received {measurement.get('unit') or 'no unit'}."
                )
            values[spec["name"]] = value
        provenance[spec["name"]] = {
            "parameter": parameter,
            **{key: item.isoformat() if isinstance(item, datetime) else item
               for key, item in measurement.items()
               if key in {"unit", "stream_id", "observed_at", "method", "missing_reason"}},
        }
        if measurement.get("source_observed_at"):
            provenance[spec["name"]]["source_observed_at"] = [
                timestamp.isoformat() if isinstance(timestamp, datetime) else timestamp
                for timestamp in measurement["source_observed_at"]
            ]
    return {"feature_values": values, "feature_provenance": provenance}
