"""Ephemeral Oracle Builder evidence for exact Explorer refinement previews.

This module deliberately owns no repository or blob-store dependency.  Explorer
evidence is derived from the lossless, server-produced ROI renditions returned by
the in-memory recipe worker and sent across the existing Oracle Builder V2 HTTP
boundary.  It never imports or executes an ML framework in Pelagia.
"""

from __future__ import annotations

import base64
import binascii
import math
import re
import uuid
from dataclasses import dataclass
from typing import Any, Iterable

import cv2
import numpy as np

from ..processing.classification import (
    CLASSIFICATION_CROP_POLICY,
    refined_bbox_classification_crop,
)
from ..processing.oracle_client import (
    OracleInferenceClient,
    OracleInferenceError,
    OracleInferenceItem,
)
from ..processing.oracle_evidence import (
    IMAGE_OUTPUT_SCHEMA,
    IMAGE_OUTPUT_VERSION,
    json_image_output,
    normalize_image_output,
)
from .oracle_feature_inputs import OracleFeatureInputError, resolve_model_features
from .context import AppContext


_FINGERPRINT = re.compile(r"^[0-9a-f]{64}$")
_SUPPORTED_TASKS = frozenset({"classification", "embedding", "clustering"})
_PNG_PREFIX = "data:image/png;base64,"
_MAX_ROI_PNG_BYTES = 2 * 1024 * 1024


class ExplorerOracleEvidenceError(RuntimeError):
    """Explorer evidence cannot be produced without weakening its contract."""


class ExplorerOracleUnavailable(ExplorerOracleEvidenceError):
    """Oracle Builder is disabled, unreachable, or has no eligible models."""


@dataclass(frozen=True, slots=True)
class _PreparedRoi:
    refinement_id: str
    candidate_id: str
    roi_index: int
    item: OracleInferenceItem
    input_sha256: str
    crop: dict[str, Any]


@dataclass(frozen=True, slots=True)
class _LabelCatalog:
    by_index: dict[int, str]
    by_id: dict[str, str]


_EMPTY_LABEL_CATALOG = _LabelCatalog(by_index={}, by_id={})


def _client_for(context: AppContext) -> tuple[Any, bool]:
    if context.oracle is not None and all(
        hasattr(context.oracle, name) for name in ("list_models", "get_model", "predict_batch")
    ):
        return context.oracle, False
    if not context.config.oracle.enabled:
        raise ExplorerOracleUnavailable("Oracle Builder inference is disabled for this Pelagia server.")
    return OracleInferenceClient(context.config.oracle), True


def _close_owned(client: Any, owned: bool) -> None:
    if owned and hasattr(client, "close"):
        client.close()


def _model_summary(row: dict[str, Any]) -> dict[str, Any] | None:
    artifact_id = row.get("artifact_id")
    fingerprint = str(row.get("fingerprint_sha256") or "").lower()
    task = str(row.get("task") or "").strip().lower()
    if not isinstance(artifact_id, str) or not artifact_id.strip():
        return None
    if task not in _SUPPORTED_TASKS or not _FINGERPRINT.fullmatch(fingerprint):
        return None
    name = row.get("name")
    return {
        "artifact_id": artifact_id,
        "fingerprint_sha256": fingerprint,
        "name": name if isinstance(name, str) and name.strip() else artifact_id,
        "task": task,
        "status": str(row.get("status") or "complete"),
    }


def _decode_roi_png(data_url: Any, *, refinement_id: str) -> np.ndarray:
    if not isinstance(data_url, str) or not data_url.startswith(_PNG_PREFIX):
        raise ExplorerOracleEvidenceError(
            f"Refined ROI {refinement_id} has no lossless in-memory image rendition."
        )
    encoded = data_url[len(_PNG_PREFIX):]
    if len(encoded) > ((_MAX_ROI_PNG_BYTES + 2) // 3) * 4 + 4:
        raise ExplorerOracleEvidenceError(
            f"Refined ROI {refinement_id} exceeds the interactive evidence input limit."
        )
    try:
        payload = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ExplorerOracleEvidenceError(
            f"Refined ROI {refinement_id} has an invalid in-memory image rendition."
        ) from exc
    if not payload or len(payload) > _MAX_ROI_PNG_BYTES:
        raise ExplorerOracleEvidenceError(
            f"Refined ROI {refinement_id} exceeds the interactive evidence input limit."
        )
    image = cv2.imdecode(np.frombuffer(payload, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    if image is None or image.ndim not in {2, 3}:
        raise ExplorerOracleEvidenceError(
            f"Refined ROI {refinement_id} could not be decoded as a scientific image."
        )
    return image


def _geometry(refinement: dict[str, Any], name: str) -> dict[str, int]:
    value = refinement.get(name)
    if not isinstance(value, dict):
        raise ExplorerOracleEvidenceError(f"Refined ROI geometry is missing {name}.")
    try:
        result = {key: int(value[key]) for key in ("x", "y", "w", "h")}
    except (KeyError, TypeError, ValueError) as exc:
        raise ExplorerOracleEvidenceError(f"Refined ROI geometry has an invalid {name}.") from exc
    if result["w"] <= 0 or result["h"] <= 0:
        raise ExplorerOracleEvidenceError(f"Refined ROI geometry has a non-positive {name}.")
    return result


def _embedding_summary(value: np.ndarray | None, normalized: bool | None) -> dict[str, Any] | None:
    if value is None:
        return None
    vector = np.asarray(value)
    return {
        "dimension": int(vector.size),
        "dtype": str(vector.dtype),
        "normalized": normalized,
        "l2_norm": float(np.linalg.norm(vector)),
    }


def _public_error(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {"type": "OracleItemError", "message": "Oracle Builder rejected this ROI."}
    error_type = value.get("type")
    message = value.get("message") or value.get("detail")
    return {
        "type": str(error_type or "OracleItemError")[:128],
        "message": str(message or "Oracle Builder rejected this ROI.")[:1000],
    }


def _nonempty_text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = value.strip()
    return normalized or None


def _sealed_label_catalog(capabilities: dict[str, Any]) -> _LabelCatalog:
    """Read an optional label vocabulary from fingerprint-pinned model detail.

    Oracle V2 normally returns ``label_name`` with every prediction. Some
    resident runtimes also expose their sealed label vocabulary in model
    capabilities. That vocabulary is useful only as an exact fallback; it must
    never be treated as a positional taxonomy guess.
    """
    rows = capabilities.get("labels")
    if rows is None:
        return _EMPTY_LABEL_CATALOG
    if not isinstance(rows, list):
        raise ExplorerOracleEvidenceError("The selected model has an invalid sealed label catalog.")
    by_index: dict[int, str] = {}
    by_id: dict[str, str] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ExplorerOracleEvidenceError("The selected model has an invalid sealed label catalog.")
        name = _nonempty_text(row.get("name")) or _nonempty_text(row.get("label_name"))
        if name is None:
            # An identifier without a name cannot resolve a readable label.
            continue
        index = row.get("class_index")
        if isinstance(index, bool) or not isinstance(index, int):
            raise ExplorerOracleEvidenceError("The selected model has an invalid sealed label catalog.")
        label_id = _nonempty_text(row.get("label_id"))
        existing = by_index.get(index)
        if existing is not None and existing != name:
            raise ExplorerOracleEvidenceError("The selected model has conflicting sealed class labels.")
        by_index[index] = name
        if label_id is not None:
            existing = by_id.get(label_id)
            if existing is not None and existing != name:
                raise ExplorerOracleEvidenceError("The selected model has conflicting sealed label identifiers.")
            by_id[label_id] = name
    return _LabelCatalog(by_index=by_index, by_id=by_id)


def _readable_class_row(value: Any, catalog: _LabelCatalog) -> Any:
    """Add a stable display label without replacing Oracle's raw identifiers."""
    if not isinstance(value, dict):
        return value
    row = dict(value)
    index_value = row.get("class_index")
    class_index = (
        index_value
        if isinstance(index_value, int) and not isinstance(index_value, bool)
        else None
    )
    label_id = _nonempty_text(row.get("label_id"))
    v2_output_name = _nonempty_text(row.get("label_name"))
    legacy_output_name = next(
        (
            name
            for name in (
                _nonempty_text(row.get("class_name")),
                _nonempty_text(row.get("display_name")),
                _nonempty_text(row.get("label")),
            )
            if name is not None
        ),
        None,
    )
    output_name = v2_output_name or legacy_output_name
    mapped_names = {
        name
        for name in (
            catalog.by_index.get(class_index) if class_index is not None else None,
            catalog.by_id.get(label_id) if label_id is not None else None,
        )
        if name is not None
    }
    if len(mapped_names) > 1:
        raise ExplorerOracleEvidenceError(
            "Oracle Builder returned class identifiers that disagree with sealed model labels."
        )
    mapped_name = next(iter(mapped_names), None)
    if output_name is not None:
        if mapped_name is not None and mapped_name != output_name:
            raise ExplorerOracleEvidenceError(
                "Oracle Builder returned a class label that disagrees with sealed model metadata."
            )
        label = output_name
        source = "oracle_output" if v2_output_name is not None else "legacy_oracle_output"
    elif mapped_name is not None:
        label, source = mapped_name, "sealed_model_metadata"
    elif class_index is not None:
        label, source = f"Unresolved class {class_index}", "unresolved"
    elif label_id is not None:
        label, source = f"Unresolved label {label_id}", "unresolved"
    else:
        label, source = "Unresolved class", "unresolved"
    row["label"] = label
    row["label_source"] = source
    return row


class ExplorerOracleEvidenceService:
    """List and run remote evidence models against one exact RAM-only preview."""

    def list_models(self, context: AppContext) -> dict[str, Any]:
        client, owned = _client_for(context)
        try:
            models = [
                summary for row in client.list_models()
                if isinstance(row, dict) and (summary := _model_summary(row)) is not None
            ]
        except (OracleInferenceError, OSError, ValueError) as exc:
            raise ExplorerOracleUnavailable(f"Oracle Builder model catalog is unavailable: {exc}") from exc
        finally:
            _close_owned(client, owned)
        models.sort(key=lambda row: (row["task"], row["name"].casefold(), row["artifact_id"]))
        return {
            "status": "ready" if models else "empty",
            "models": models,
            "supported_tasks": sorted(_SUPPORTED_TASKS),
        }

    def run(
        self,
        context: AppContext,
        *,
        model_ref: str,
        preview: dict[str, Any],
        preview_provenance: dict[str, Any],
        project_id: str | None = None,
    ) -> dict[str, Any]:
        refinements = list((preview.get("preview") or {}).get("refinements") or [])
        client, owned = _client_for(context)
        try:
            detail = client.get_model(model_ref)
            model = self._validated_model(detail, model_ref)
            label_catalog = _sealed_label_catalog(detail["capabilities"])
            if not refinements:
                return self._empty_response(model, preview, preview_provenance)
            source = preview.get("source") or {}
            features = {}
            if project_id is not None:
                features = resolve_model_features(
                    context.repository, project_id, model,
                    lambda: context.repository.get_frame_by_asset_index(
                        source["registered_asset_id"], source["frame_index"], project_id=project_id,
                    ) if source.get("registered_asset_id") and source.get("frame_index") is not None else None,
                )
            prepared = self._prepare_rois(client, refinements, model, preview_provenance, features)
            responses = client.predict_batch(
                model_ref,
                [roi.item for roi in prepared],
                fingerprint=model["fingerprint_sha256"],
                task="classification",
                outputs=model["default_outputs"],
            )
            if len(responses) != len(prepared):
                raise ExplorerOracleEvidenceError("Oracle Builder returned an incomplete ROI evidence set.")
            items = [
                self._result_item(roi, response.result, model, label_catalog)
                for roi, response in zip(prepared, responses, strict=True)
            ]
        except ExplorerOracleEvidenceError:
            raise
        except OracleFeatureInputError as exc:
            raise ExplorerOracleEvidenceError(str(exc)) from exc
        except (OracleInferenceError, OSError, ValueError) as exc:
            raise ExplorerOracleUnavailable(f"Oracle Builder evidence is unavailable: {exc}") from exc
        finally:
            _close_owned(client, owned)
        return {
            "status": "complete" if all(row["status"] == "ok" for row in items) else "partial",
            "model": model,
            "items": items,
            "counts": {
                "requested": len(items),
                "succeeded": sum(row["status"] == "ok" for row in items),
                "failed": sum(row["status"] != "ok" for row in items),
            },
            "provenance": self._provenance(preview, preview_provenance, model, len(items)),
        }

    @staticmethod
    def _validated_model(detail: Any, model_ref: str) -> dict[str, Any]:
        if not isinstance(detail, dict) or detail.get("artifact_id") != model_ref:
            raise ExplorerOracleEvidenceError("Oracle Builder returned metadata for a different model artifact.")
        fingerprint = str(detail.get("fingerprint_sha256") or "").lower()
        capabilities = detail.get("capabilities")
        if not _FINGERPRINT.fullmatch(fingerprint) or not isinstance(capabilities, dict):
            raise ExplorerOracleEvidenceError("The selected model has no valid sealed fingerprint or capabilities.")
        task = str(capabilities.get("model_task") or detail.get("task") or "").lower()
        if task not in _SUPPORTED_TASKS or capabilities.get("request_task") != "classification":
            raise ExplorerOracleEvidenceError(
                "Explorer evidence requires a classification, embedding, or clustering image model."
            )
        if capabilities.get("output_schema_name") != IMAGE_OUTPUT_SCHEMA or capabilities.get("output_schema_version") != IMAGE_OUTPUT_VERSION:
            raise ExplorerOracleEvidenceError("The selected model uses an unsupported evidence output schema.")
        required = capabilities.get("required_inputs")
        if (
            not isinstance(required, list) or any(role not in ("image", "refined_mask") for role in required)
            or "image" not in required or len(set(required)) != len(required)
        ):
            raise ExplorerOracleEvidenceError("The selected evidence model requires unsupported inputs.")
        optional = capabilities.get("optional_inputs", [])
        auxiliary = capabilities.get("auxiliary_inputs", [])
        if (
            not isinstance(optional, list) or any(not isinstance(role, str) for role in optional)
            or not isinstance(auxiliary, list) or any(
                not isinstance(spec, dict) or not isinstance(spec.get("name"), str)
                or not isinstance(spec.get("source"), str) for spec in auxiliary
            )
        ):
            raise ExplorerOracleEvidenceError("The selected evidence model has an invalid input contract.")
        outputs = capabilities.get("default_outputs")
        if not isinstance(outputs, list) or not outputs or not all(isinstance(value, str) for value in outputs):
            raise ExplorerOracleEvidenceError("The selected model has no declared default evidence outputs.")
        return {
            "artifact_id": model_ref,
            "fingerprint_sha256": fingerprint,
            "name": str(detail.get("name") or model_ref),
            "task": task,
            "default_outputs": outputs,
            "required_inputs": required,
            "optional_inputs": optional,
            "auxiliary_inputs": auxiliary,
            "output_schema_name": IMAGE_OUTPUT_SCHEMA,
            "output_schema_version": IMAGE_OUTPUT_VERSION,
        }

    @staticmethod
    def _prepare_rois(
        client: Any,
        refinements: list[Any],
        model: dict[str, Any],
        preview_provenance: dict[str, Any],
        features: dict[str, Any] | None = None,
    ) -> list[_PreparedRoi]:
        if not all(isinstance(row, dict) for row in refinements):
            raise ExplorerOracleEvidenceError("The in-memory refinement population is invalid.")
        seed = (
            f"pelagia:explorer-oracle:{model['fingerprint_sha256']}:"
            f"{preview_provenance.get('source_array_hash')}:{preview_provenance.get('settings_hash')}"
        )
        items: list[OracleInferenceItem] = []
        metadata: list[tuple[str, str, int, dict[str, Any]]] = []
        identities: set[str] = set()
        for position, refinement in enumerate(refinements):
            refinement_id = str(refinement.get("refinement_id") or "").strip()
            candidate_id = str(refinement.get("candidate_id") or "").strip()
            roi_index = int(refinement.get("roi_index", position))
            if not refinement_id or refinement_id in identities or not candidate_id:
                raise ExplorerOracleEvidenceError("Refined ROI identities are missing or duplicated.")
            identities.add(refinement_id)
            bbox, crop_bbox = _geometry(refinement, "bbox"), _geometry(refinement, "crop_bbox")
            image = _decode_roi_png(refinement.get("roi_data_url"), refinement_id=refinement_id)
            detection = {
                "id": refinement_id,
                **{f"bbox_{key}": value for key, value in bbox.items()},
                **{f"crop_bbox_{key}": value for key, value in crop_bbox.items()},
            }
            try:
                mask = None
                if "refined_mask" in model["required_inputs"] + model["optional_inputs"]:
                    if refinement.get("mask_data_url"):
                        mask = _decode_roi_png(refinement["mask_data_url"], refinement_id=refinement_id)
                    elif "refined_mask" in model["required_inputs"]:
                        raise ValueError("The selected artifact requires a refined mask.")
                crop = refined_bbox_classification_crop(image, detection, refined_mask=mask)
            except ValueError as exc:
                raise ExplorerOracleEvidenceError(str(exc)) from exc
            item_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{seed}:{refinement_id}"))
            crop_metadata = {
                **crop.metadata,
                **(features or {}),
                "refinement_id": refinement_id,
                "candidate_id": candidate_id,
                "roi_index": roi_index,
                "explorer_preview": True,
            }
            items.append(OracleInferenceItem(
                "explorer_refined_roi", refinement_id, crop.inputs, crop_metadata,
                item_id=item_id,
            ))
            metadata.append((refinement_id, candidate_id, roi_index, crop.metadata | (features or {})))
        hash_request_id = str(uuid.uuid5(uuid.NAMESPACE_URL, seed))
        try:
            hashed = client.prepare_items(items, request_id=hash_request_id)
        except AttributeError as exc:
            raise ExplorerOracleEvidenceError("Oracle client cannot attest ROI input hashes.") from exc
        if len(hashed) != len(items):
            raise ExplorerOracleEvidenceError("Oracle client did not attest every ROI input hash.")
        return [
            _PreparedRoi(refinement_id, candidate_id, roi_index, item, str(attested.input_sha256), crop)
            for (refinement_id, candidate_id, roi_index, crop), item, attested
            in zip(metadata, items, hashed, strict=True)
        ]

    @staticmethod
    def _result_item(
        roi: _PreparedRoi,
        row: Any,
        model: dict[str, Any],
        label_catalog: _LabelCatalog,
    ) -> dict[str, Any]:
        if not isinstance(row, dict) or row.get("item_id") != roi.item.item_id:
            raise ExplorerOracleEvidenceError("Oracle Builder returned evidence for a different ROI.")
        if row.get("input_sha256") != roi.input_sha256:
            raise ExplorerOracleEvidenceError("Oracle Builder returned evidence for different ROI pixels.")
        returned_model = row.get("model") or {}
        if (
            returned_model.get("artifact_id") != model["artifact_id"]
            or returned_model.get("artifact_fingerprint") != model["fingerprint_sha256"]
        ):
            raise ExplorerOracleEvidenceError("Oracle Builder returned evidence from a different model artifact.")
        common = {
            "refinement_id": roi.refinement_id,
            "candidate_id": roi.candidate_id,
            "roi_index": roi.roi_index,
            "item_id": roi.item.item_id,
            "input_sha256": roi.input_sha256,
            "crop": roi.crop,
        }
        if row.get("status") != "ok":
            return {**common, "status": "failed", "error": _public_error(row.get("error"))}
        output = row.get("output")
        if not isinstance(output, dict):
            raise ExplorerOracleEvidenceError("Oracle Builder returned an empty evidence output.")
        try:
            normalized = normalize_image_output(output, expected_task=model["task"])
        except ValueError as exc:
            raise ExplorerOracleEvidenceError(str(exc)) from exc
        execution = row.get("execution") if isinstance(row.get("execution"), dict) else {}
        duration = row.get("duration_ms", execution.get("duration_ms"))
        duration_ms = float(duration) if isinstance(duration, (int, float)) and math.isfinite(duration) else None
        probabilities = sorted(
            (
                _readable_class_row(json_image_output(value), label_catalog)
                for value in normalized["probabilities"]
            ),
            key=lambda value: float(value.get("probability", value.get("score", 0.0)))
            if isinstance(value, dict) else 0.0,
            reverse=True,
        )
        decision = json_image_output(normalized["decision"])
        if model["task"] == "classification":
            decision = _readable_class_row(decision, label_catalog)
        return {
            **common,
            "status": "ok",
            "duration_ms": duration_ms,
            "decision": decision,
            "probabilities": probabilities,
            "embedding": _embedding_summary(
                normalized["embedding"], normalized["embedding_normalized"]
            ),
            "evidence": json_image_output(normalized["evidence"]),
            "clustering_evidence": json_image_output(normalized["clustering_evidence"]),
            "secondary_heads": json_image_output(output.get("secondary_heads")),
        }

    @staticmethod
    def _provenance(
        preview: dict[str, Any],
        source: dict[str, Any],
        model: dict[str, Any],
        count: int,
    ) -> dict[str, Any]:
        source_row = preview.get("source") or {}
        return {
            "registered_asset_id": source_row.get("registered_asset_id"),
            "frame_index": source_row.get("frame_index"),
            "source_checksum": source_row.get("checksum"),
            "source_array_hash": source.get("source_array_hash"),
            "source_revision": source.get("source_revision"),
            "preset_revision_id": source.get("preset_revision_id"),
            "settings_hash": source.get("settings_hash"),
            "draft": bool(source.get("draft")),
            "model_artifact_id": model["artifact_id"],
            "model_fingerprint_sha256": model["fingerprint_sha256"],
            "model_task": model["task"],
            "roi_count": count,
            "input_crop_policy": CLASSIFICATION_CROP_POLICY,
            "durable_writes": False,
        }

    @staticmethod
    def _empty_response(
        model: dict[str, Any], preview: dict[str, Any], source: dict[str, Any]
    ) -> dict[str, Any]:
        source_row = preview.get("source") or {}
        return {
            "status": "completed_zero",
            "model": model,
            "items": [],
            "counts": {"requested": 0, "succeeded": 0, "failed": 0},
            "provenance": {
                "registered_asset_id": source_row.get("registered_asset_id"),
                "frame_index": source_row.get("frame_index"),
                "source_array_hash": source.get("source_array_hash"),
                "settings_hash": source.get("settings_hash"),
                "preset_revision_id": source.get("preset_revision_id"),
                "model_artifact_id": model["artifact_id"],
                "model_fingerprint_sha256": model["fingerprint_sha256"],
                "model_task": model["task"],
                "roi_count": 0,
                "input_crop_policy": CLASSIFICATION_CROP_POLICY,
                "durable_writes": False,
            },
        }
