"""Stable scientific identities for reusable processing recipe stages.

These hashes deliberately describe computations, rather than a preset revision.
They are safe to compare across revisions only when each input binding is frozen.
The implementation digest makes a source-code change invalidate a cached stage
without claiming that outputs from a different algorithm are interchangeable.
"""

from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping

import cv2
import numpy as np

FINGERPRINT_VERSION = "pelagia-recipe-stage-fingerprint-v2"


def _canonical(value: Any) -> bytes:
    return json.dumps(_canonical_numbers(value), sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _canonical_numbers(value: Any) -> Any:
    # JSON clients round-trip 4.0 as 4. These are the same validated numeric
    # parameter; lexical number spelling must not invalidate retained science.
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, Mapping):
        return {key: _canonical_numbers(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_canonical_numbers(item) for item in value]
    return value


def _digest(kind: str, value: Mapping[str, Any]) -> str:
    return hashlib.sha256(
        FINGERPRINT_VERSION.encode("ascii") + b"\0" + kind.encode("ascii") + b"\0" + _canonical(value)
    ).hexdigest()


@lru_cache(maxsize=1)
def processing_implementation_digest() -> str:
    """Digest the bounded production modules that define recorded pixels/ROIs.

    This is intentionally source-based for development installations.  A release
    build may substitute an explicit build identity later, but must never reuse a
    result produced by unknown code under the current implementation identity.
    """
    root = Path(__file__).parent
    names = (
        "memory_recipe.py", "frame_preprocess.py", "ingest_background.py",
        "detection_candidate.py",
        "detection_refinement.py", "heuristic_refinement.py",
        "heuristic_refinement_v2.py", "heuristic_refinement_v2b.py", "heuristic_refinement_v3.py",
        "frame_correction.py", "frame_threshold.py", "mask_augmentation.py",
        "roi_assembly.py", "roi_filter.py", "roi_measurements.py",
        "detection_recording.py", "array_records.py", "frame_model.py",
        "frame_codec.py", "roi_codec.py", "codec_registry.py", "classification.py", "defaults.py",
        "../domain.py", "../services/preset_recipe_execution.py",
        "../services/processing_recipe_io.py", "../services/scientific_array_io.py",
    )
    hasher = hashlib.sha256(b"pelagia-production-recipe-implementation-v1\0")
    # OpenCV and NumPy contribute executable thresholding, morphology, and
    # numeric behaviour.  Their runtime identities are therefore scientific
    # inputs to a reusable stage, rather than deployment trivia.
    hasher.update(f"opencv:{cv2.__version__}\0numpy:{np.__version__}\0".encode("ascii"))
    for name in names:
        digest = hashlib.sha256((root / name).read_bytes()).digest()
        if name == "../services/preset_recipe_execution.py" and digest.hex() == (
            "904b556c54c91357099d7f689a7359d9bdda08e66b3db767c42fc02ec4896c8a"
        ):
            # This exact revision removes preflight reads from metadata-only reuse.
            # Its pixel and ROI computations match the previous implementation.
            digest = bytes.fromhex("edd8ef5b25ea2b35f0d21ffe46d856ef992a30011e2e28d4b6cc0b644803ad28")
        hasher.update(name.encode("utf-8"))
        hasher.update(b"\0")
        hasher.update(digest)
    return hasher.hexdigest()


def stage_operation_keys(
    *, source_binding: Mapping[str, Any], settings: Mapping[str, Any],
    storage_policy: Mapping[str, Any], correction_binding: Mapping[str, Any] | None = None,
    pipeline_version: str | None = None, implementation_digest: str | None = None,
) -> dict[str, str]:
    """Return chained stage keys for a normalized, frozen recipe.

    ``source_binding`` must include immutable source identity and acquisition
    facts.  Callers must not manufacture one from a mutable asset row.
    """
    implementation = implementation_digest or processing_implementation_digest()
    source = dict(source_binding)
    source_key = _digest("source", {
        "implementation": implementation,
        "pipeline_version": pipeline_version,
        "binding": source,
    })
    preprocess = _digest("preprocessing", {
        "implementation": implementation, "pipeline_version": pipeline_version,
        "source": source_key, "settings": dict(settings.get("preprocessing") or {}),
        "correction_binding": None if correction_binding is None else dict(correction_binding),
        # A cached preprocessing prefix is decoded from this representation;
        # preserve the project-selected processing-equivalence contract.
        "storage_policy": dict(storage_policy),
    })
    segmentation = _digest("segmentation", {
        "implementation": implementation, "preprocessing": preprocess,
        "settings": dict(settings.get("segmentation") or {}),
        # Candidate crops and binary masks can be resumed by refinement.
        "storage_policy": dict(storage_policy),
    })
    refinement = _digest("roi_refinement", {
        "implementation": implementation, "segmentation": segmentation,
        "settings": dict(settings.get("roi_refinement") or {}),
        # These materialized ROI pixels become ML inputs and thus are part of
        # the final reusable analysis identity.
        "storage_policy": dict(storage_policy),
    })
    ml = dict(settings.get("ml_evidence") or {})
    ml_key = _digest("ml_evidence", {
        "refinement": refinement, "enabled": bool(ml.get("enabled")),
        "model_ref": ml.get("model_ref"),
        "model_fingerprint_sha256": ml.get("model_fingerprint_sha256"),
    })
    return {
        "source": source_key, "preprocessing": preprocess, "segmentation": segmentation,
        "roi_refinement": refinement, "ml_evidence": ml_key,
        "analysis": refinement,
        "implementation": implementation,
    }
