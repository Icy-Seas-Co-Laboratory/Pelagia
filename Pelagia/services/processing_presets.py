"""Validated processing-preset revisions and read-only execution resolution."""

from __future__ import annotations

import math
import re
from dataclasses import asdict
from typing import Any, Mapping, Sequence
from uuid import UUID

from ..processing.capabilities import preprocessing_capabilities, roi_refinement_capabilities
from ..processing.detection_refinement import RoiRefinementOptions
from ..processing.mask_augmentation import (
    legacy_mask_augmentation_layers,
    mask_augmentation_layer_capability,
    normalize_mask_augmentation_layers,
)
from ..processing.segmentation_options import (
    LEGACY_MASK_AUGMENTATION_FIELDS,
    segmentation_capabilities,
    resolve_segmentation_options,
)
from ..storage.processing_presets import ProcessingPresetRepository
from .context import AppContext
from .project_settings import resolve_project_storage_settings


PRESET_PIPELINE_VERSION = "pelagia_processing.v1"
PRESET_SETTINGS_SCHEMA_VERSION = "pelagia.processing-settings.v1"

# New v2 preset revisions use the full uint8 range for the upper Otsu search
# bound.  This is intentionally a preset-authoring policy rather than a change
# to deployment configuration or thresholding itself: an explicit value in an
# existing immutable revision always wins.
_NEW_PRESET_OTSU_MAXIMUM_THRESHOLD = 255.0
# New v2 drafts use the exact-output optimized implementation. Existing
# revisions always carry their explicit method and are never reinterpreted.
# The deployment/v1 refinement fallback remains unchanged.
_NEW_PRESET_REFINEMENT_METHOD = "heuristic_v2b"

_STAGES = frozenset({"preprocessing", "segmentation", "roi_refinement", "ml_evidence"})
_PREPROCESSING_KEYS = frozenset({
    "apply_mask", "crop_enabled", "crop_x", "crop_y", "crop_w", "crop_h",
    "invert_intensity", "correction_mode", "correction_window_size",
    "min_field_value", "max_field_value",
})
_SEGMENTATION_GROUPS = (
    "thresholding", "mask_augmentation", "roi_assembly", "roi_filter",
)
_SEGMENTATION_KEYS = frozenset({
    "threshold_method", "manual_threshold", "thresholding_maximum_value",
    "bounded_otsu_min_contrast", "bounded_otsu_max_foreground_fraction",
    "canny_enabled", "canny_low_threshold", "canny_high_threshold", "canny_blur_kernel",
    "adaptive_block_size", "adaptive_c", "percentile_background_percentile",
    "percentile_min_contrast", "hysteresis_low_threshold", "hysteresis_high_threshold",
    "hysteresis_connectivity", "sobel_percentile", "sobel_threshold", "sobel_kernel_size",
    "mask_augmentation_layers", "mask_augmentation_enabled", "mask_augmentation_steps", "dilate_kernel_w",
    "dilate_kernel_h", "dilate_iterations", "erode_kernel_w", "erode_kernel_h",
    "erode_iterations", "open_kernel_w", "open_kernel_h", "open_iterations",
    "close_kernel_w", "close_kernel_h", "close_iterations", "fill_holes",
    "remove_small_components", "min_component_area", "clear_border",
    "roi_assembly_method", "roi_assembly_connectivity", "min_area", "max_area",
    "min_perimeter", "max_perimeter", "min_width", "max_width", "min_height",
    "max_height", "min_width_plus_height", "max_width_plus_height", "padding",
})
_LEGACY_MASK_AUGMENTATION_KEYS = LEGACY_MASK_AUGMENTATION_FIELDS
_REFINEMENT_KEYS = frozenset({
    "method", "model_ref", "allow_frame_expansion", "max_iterations", "expansion_pixels",
    "edge_touch_margin", "overlap_reconciliation_enabled", "overlap_iou_threshold",
    "overlap_containment_threshold", "residual_discovery_enabled", "residual_max_iterations",
    "residual_roi_assembly_method", "residual_roi_assembly_connectivity", "residual_min_area",
    "residual_min_width", "residual_min_height", "residual_min_width_plus_height",
    "residual_padding", "heuristic_gradient_percentile", "heuristic_axis_exclusion_degrees",
    "heuristic_max_growth_pixels", "v2_max_growth_pixels", "v2_threshold_step",
    "v2_minimum_foreground_intensity", "v2_minimum_boundary_coverage",
    "v2_stable_area_growth_ratio", "v3_max_growth_pixels", "v3_foreground_fraction",
    "v3_intensity_weight", "v3_boundary_weight", "v3_growth_penalty", "v3_gradient_sigma",
    "v3_max_graph_pixels",
})
_COMPATIBILITY_KEYS = frozenset({"scan_modes", "foreground_polarities"})
_ML_EVIDENCE_KEYS = frozenset({
    "enabled", "model_ref", "model_fingerprint_sha256",
})
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def _mapping(value: Any, *, name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be an object.")
    return dict(value)


def _reject_unknown(values: Mapping[str, Any], allowed: frozenset[str], *, name: str) -> None:
    unknown = sorted(set(values) - allowed)
    if unknown:
        raise ValueError(f"Unsupported {name} setting(s): {', '.join(unknown)}.")


def _field_map(capabilities: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    return {
        str(field["key"]): field
        for fields in (capabilities.get("fields") or {}).values()
        for field in fields
        if isinstance(field, Mapping) and field.get("key")
    }


def _validate_field_values(
    values: Mapping[str, Any], fields: Mapping[str, Mapping[str, Any]], *, name: str,
) -> None:
    for key, value in values.items():
        field = fields.get(key)
        if field is None:
            continue
        field_type = str(field.get("type") or "")
        if value is None:
            if field_type.startswith("nullable-") or field.get("nullable") is True:
                continue
            raise ValueError(f"{name}.{key} must not be null.")
        if field_type == "boolean" and not isinstance(value, bool):
            raise ValueError(f"{name}.{key} must be a boolean.")
        if "integer" in field_type and (isinstance(value, bool) or not isinstance(value, int)):
            raise ValueError(f"{name}.{key} must be an integer.")
        if "number" in field_type:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
                raise ValueError(f"{name}.{key} must be a finite number.")
        if field_type == "enum" and field.get("options") and value not in field["options"]:
            raise ValueError(f"{name}.{key} must be one of: {', '.join(map(str, field['options']))}.")
        minimum, maximum = field.get("min"), field.get("max")
        if minimum is not None and isinstance(value, (int, float)) and value < minimum:
            raise ValueError(f"{name}.{key} must be >= {minimum}.")
        if maximum is not None and isinstance(value, (int, float)) and value > maximum:
            raise ValueError(f"{name}.{key} must be <= {maximum}.")


def normalize_compatibility(value: Mapping[str, Any] | None) -> dict[str, list[str]]:
    compatibility = dict(value or {})
    _reject_unknown(compatibility, _COMPATIBILITY_KEYS, name="compatibility")

    def choices(key: str, allowed: frozenset[str]) -> list[str]:
        raw = compatibility.get(key) or []
        if not isinstance(raw, (list, tuple)):
            raise ValueError(f"compatibility.{key} must be an array.")
        result = sorted({str(item).strip() for item in raw if str(item).strip()})
        invalid = sorted(set(result) - allowed)
        if invalid:
            raise ValueError(f"Unsupported compatibility.{key}: {', '.join(invalid)}.")
        return result

    return {
        "scan_modes": choices("scan_modes", frozenset({"area_scan", "line_scan"})),
        "foreground_polarities": choices(
            "foreground_polarities", frozenset({"dark", "bright"}),
        ),
    }


def normalize_preset_settings(settings: Mapping[str, Any], context: AppContext) -> dict[str, Any]:
    """Resolve a revision into a complete immutable scientific parameter snapshot.

    Storage codecs, source facts, target selection and operational controls are
    deliberately absent.  The web UI must display these resolved values before
    saving; the server remains authoritative even for direct API clients.
    """
    requested = _mapping(settings, name="settings")
    _reject_unknown(requested, _STAGES, name="pipeline stage")
    if not requested:
        raise ValueError("A processing preset must configure at least one scientific stage.")

    result: dict[str, Any] = {}
    preprocessing_request = _mapping(
        requested.get("preprocessing", {}), name="settings.preprocessing",
    )
    if "preprocessing" in requested:
        _reject_unknown(preprocessing_request, _PREPROCESSING_KEYS, name="preprocessing")
        correction_mode = preprocessing_request.get("correction_mode")
        if correction_mode not in {"none", "mean_background", "flatfield_profile"}:
            raise ValueError(
                "settings.preprocessing.correction_mode must be explicitly set to none, "
                "mean_background, or flatfield_profile."
            )
        correction_window_size = preprocessing_request.get("correction_window_size", 1)
        if (
            isinstance(correction_window_size, bool)
            or not isinstance(correction_window_size, int)
            or correction_window_size < 1
        ):
            raise ValueError(
                "settings.preprocessing.correction_window_size must be a positive integer."
            )
        if preprocessing_request.get("apply_mask") is True:
            raise ValueError(
                "settings.preprocessing.apply_mask=true is unavailable until presets can bind an "
                "immutable mask artifact; a mutable server mask path will not be used implicitly."
            )
        if correction_mode == "none" and any(
            preprocessing_request.get(key) is not None
            for key in ("min_field_value", "max_field_value")
        ):
            raise ValueError(
                "Preprocessing field limits require mean_background or flatfield_profile correction."
            )
        if correction_mode != "none" and preprocessing_request.get("min_field_value") is None:
            raise ValueError(
                "Corrected preprocessing requires an explicit min_field_value."
            )
        capabilities = preprocessing_capabilities(context.config.processing)
        _validate_field_values(
            preprocessing_request, _field_map(capabilities), name="settings.preprocessing",
        )
        if "invert_intensity" in preprocessing_request and not isinstance(
            preprocessing_request["invert_intensity"], bool,
        ):
            raise ValueError("settings.preprocessing.invert_intensity must be a boolean.")
        if preprocessing_request.get("crop_enabled") is True:
            missing_crop = [
                key for key in ("crop_x", "crop_y", "crop_w", "crop_h")
                if preprocessing_request.get(key) is None
            ]
            if missing_crop:
                raise ValueError(
                    "Enabled preprocessing crop requires: " + ", ".join(missing_crop) + "."
                )
        if (
            preprocessing_request.get("min_field_value") is not None
            and preprocessing_request.get("max_field_value") is not None
            and preprocessing_request["min_field_value"] > preprocessing_request["max_field_value"]
        ):
            raise ValueError("settings.preprocessing.min_field_value must not exceed max_field_value.")
        defaults = dict(capabilities["defaults"]["preprocessing"])
        defaults["correction_window_size"] = 1
        # Presets cannot yet bind an immutable mask artifact.  A deployment-level
        # apply_mask default must therefore never leak into a revision snapshot.
        defaults["apply_mask"] = False
        result["preprocessing"] = {**defaults, **preprocessing_request}
        if "min_field_value" in preprocessing_request:
            result["preprocessing"]["min_field_value"] = preprocessing_request["min_field_value"]
        if "max_field_value" in preprocessing_request:
            result["preprocessing"]["max_field_value"] = preprocessing_request["max_field_value"]

    if "segmentation" in requested:
        if "preprocessing" not in requested:
            raise ValueError(
                "A segmentation preset must include preprocessing with an explicit correction_mode; "
                "use correction_mode='none' to segment uncorrected source frames."
            )
        segmentation_request = _mapping(
            requested["segmentation"], name="settings.segmentation",
        )
        _reject_unknown(segmentation_request, _SEGMENTATION_KEYS, name="segmentation")
        segmentation_request.setdefault(
            "thresholding_maximum_value", _NEW_PRESET_OTSU_MAXIMUM_THRESHOLD,
        )
        uses_layers = "mask_augmentation_layers" in segmentation_request
        requested_legacy_augmentation = sorted(
            set(segmentation_request) & _LEGACY_MASK_AUGMENTATION_KEYS
        )
        if uses_layers and requested_legacy_augmentation:
            raise ValueError(
                "settings.segmentation.mask_augmentation_layers cannot be combined with legacy "
                "mask augmentation settings: " + ", ".join(requested_legacy_augmentation) + "."
            )
        if uses_layers:
            # Validate before resolving other settings so malformed layer errors
            # always identify their precise list path.
            normalize_mask_augmentation_layers(
                segmentation_request["mask_augmentation_layers"]
            )
        _validate_field_values(
            segmentation_request, _field_map(segmentation_capabilities(context.config.processing)),
            name="settings.segmentation",
        )
        combined = {
            **{
                key: value
                for key, value in preprocessing_request.items()
                if key not in {"invert_intensity", "correction_window_size"}
            },
            **segmentation_request,
        }
        resolved = resolve_segmentation_options(combined, context.config.processing)
        for lower, upper in (
            ("min_area", "max_area"), ("min_perimeter", "max_perimeter"),
            ("min_width", "max_width"), ("min_height", "max_height"),
            ("min_width_plus_height", "max_width_plus_height"),
        ):
            if (
                segmentation_request.get(lower) is not None
                and segmentation_request.get(upper) is not None
                and segmentation_request[lower] > segmentation_request[upper]
            ):
                raise ValueError(f"settings.segmentation.{lower} must not exceed {upper}.")
        normalized: dict[str, Any] = {}
        for group in _SEGMENTATION_GROUPS:
            normalized.update({
                key: value for key, value in resolved[group].items()
                if key in _SEGMENTATION_KEYS
                and key != "mask_augmentation_layers"
                and key not in _LEGACY_MASK_AUGMENTATION_KEYS
            })
        if uses_layers:
            normalized["mask_augmentation_layers"] = normalize_mask_augmentation_layers(
                segmentation_request["mask_augmentation_layers"]
            )
        elif requested_legacy_augmentation:
            normalized["mask_augmentation_layers"] = legacy_mask_augmentation_layers(
                resolved["mask_augmentation"]
            )
        else:
            # A new preset never inherits deployment-level morphology defaults.
            # Starting with no layers makes every pixel mutation an explicit,
            # durable scientific choice.
            normalized["mask_augmentation_layers"] = []
        normalized["padding"] = resolved["roi_recording"]["padding"]
        result["segmentation"] = normalized

    if "roi_refinement" in requested:
        refinement_request = _mapping(
            requested["roi_refinement"], name="settings.roi_refinement",
        )
        _reject_unknown(refinement_request, _REFINEMENT_KEYS, name="roi_refinement")
        capabilities = roi_refinement_capabilities(context.config)
        _validate_field_values(
            refinement_request, _field_map(capabilities), name="settings.roi_refinement",
        )
        defaults = asdict(context.config.processing.roi_refinement)
        defaults.pop("default_method")
        defaults["method"] = _NEW_PRESET_REFINEMENT_METHOD
        defaults["model_ref"] = context.config.oracle.default_mask_model
        defaults["allow_frame_expansion"] = True
        defaults.pop("encoding", None)
        normalized = {**defaults, **refinement_request}
        method = str(normalized["method"])
        if method == "oracle" and not str(normalized.get("model_ref") or "").strip():
            raise ValueError("settings.roi_refinement.model_ref is required for Oracle refinement.")
        if method != "oracle":
            if "model_ref" in refinement_request and refinement_request["model_ref"] not in {None, ""}:
                raise ValueError(
                    "settings.roi_refinement.model_ref is only valid for Oracle refinement."
                )
            normalized["model_ref"] = None
        # Reuse the algorithm's invariant checks for common refinement options.
        RoiRefinementOptions(**{
            key: normalized[key]
            for key in (
                "max_iterations", "expansion_pixels", "edge_touch_margin",
                "overlap_reconciliation_enabled", "overlap_iou_threshold",
                "overlap_containment_threshold", "residual_discovery_enabled",
                "residual_max_iterations", "residual_roi_assembly_method",
                "residual_roi_assembly_connectivity", "residual_min_area",
                "residual_min_width", "residual_min_height",
                "residual_min_width_plus_height", "residual_padding",
            )
        })
        result["roi_refinement"] = normalized

    if "ml_evidence" in requested:
        evidence_request = _mapping(
            requested["ml_evidence"], name="settings.ml_evidence",
        )
        _reject_unknown(evidence_request, _ML_EVIDENCE_KEYS, name="ml_evidence")
        enabled = evidence_request.get("enabled")
        if not isinstance(enabled, bool):
            raise ValueError("settings.ml_evidence.enabled must be a boolean.")
        if not enabled:
            stale = sorted(set(evidence_request) - {"enabled"})
            if stale:
                raise ValueError(
                    "Disabled ML evidence must not retain model fields: " + ", ".join(stale) + "."
                )
            result["ml_evidence"] = {"enabled": False}
        else:
            if "roi_refinement" not in requested:
                raise ValueError("Enabled ML evidence requires the ROI refinement stage.")
            model_ref = evidence_request.get("model_ref")
            if not isinstance(model_ref, str) or not 1 <= len(model_ref.strip()) <= 512:
                raise ValueError(
                    "settings.ml_evidence.model_ref must contain between 1 and 512 characters."
                )
            fingerprint = evidence_request.get("model_fingerprint_sha256")
            if not isinstance(fingerprint, str) or not _SHA256.fullmatch(fingerprint):
                raise ValueError(
                    "settings.ml_evidence.model_fingerprint_sha256 must be a lowercase SHA-256 digest."
                )
            result["ml_evidence"] = {
                "enabled": True,
                "model_ref": model_ref.strip(),
                "model_fingerprint_sha256": fingerprint,
            }
    return result


def preset_option_capabilities(context: AppContext) -> dict[str, Any]:
    """Return only fields that can round-trip through immutable preset revisions.

    The broader legacy option endpoints also describe source selection, storage,
    response formatting, and operational controls.  Those are deliberately not
    scientific preset parameters.  This projection keeps the shared field
    metadata while making the preset validator the authoritative allow-list.
    """

    def filtered_fields(
        capabilities: Mapping[str, Any], allowed: frozenset[str],
    ) -> dict[str, list[dict[str, Any]]]:
        groups: dict[str, list[dict[str, Any]]] = {}
        for group, raw_fields in (capabilities.get("fields") or {}).items():
            fields = [
                dict(field) for field in raw_fields
                if isinstance(field, Mapping) and field.get("key") in allowed
            ]
            for field in fields:
                if field["key"] == "manual_threshold":
                    # This projection edits a resolved scientific value, not
                    # the deployment default described by the legacy endpoint.
                    field["label"] = "Manual threshold"
            if fields:
                groups[str(group)] = fields
        return groups

    preprocessing = preprocessing_capabilities(context.config.processing)
    # apply_mask cannot be user-configured until an immutable artifact reference
    # is part of the schema.  The validator accepts only the canonical false
    # value when round-tripping an existing revision, so it is not an editable
    # capability.
    preprocessing_fields = filtered_fields(
        preprocessing, _PREPROCESSING_KEYS - {"apply_mask"},
    )
    preprocessing_fields = {
        "correction": [{
            "key": "correction_mode",
            "label": "Correction mode",
            "type": "enum",
            "options": ["none", "mean_background", "flatfield_profile"],
            "request_field_name": "correction_mode",
        }, {
            "key": "correction_window_size",
            "label": "Correction window size",
            "type": "integer",
            "min": 1,
            "step": 1,
            "request_field_name": "correction_window_size",
        }],
        **preprocessing_fields,
        "inversion": [{
            "key": "invert_intensity",
            "label": "Invert intensity when source polarity is unknown",
            "type": "boolean",
            "request_field_name": "invert_intensity",
        }],
    }
    preprocessing_defaults = normalize_preset_settings(
        {"preprocessing": {"correction_mode": "none"}}, context,
    )["preprocessing"]
    # Correction is a required user decision, not an inherited default.
    preprocessing_defaults.pop("correction_mode", None)
    preprocessing_defaults.pop("apply_mask", None)

    segmentation = segmentation_capabilities(context.config.processing)
    segmentation_fields = filtered_fields(
        segmentation,
        _SEGMENTATION_KEYS - _LEGACY_MASK_AUGMENTATION_KEYS - {"mask_augmentation_layers"},
    )
    segmentation_fields = {
        group: (
            [mask_augmentation_layer_capability()]
            if group == "mask_augmentation" else segmentation_fields[group]
        )
        for group in segmentation["fields"]
        if group == "mask_augmentation" or group in segmentation_fields
    }
    segmentation_defaults = normalize_preset_settings({
        "preprocessing": {"correction_mode": "none"},
        "segmentation": {},
    }, context)["segmentation"]

    refinement = roi_refinement_capabilities(context.config)
    refinement_fields = filtered_fields(refinement, _REFINEMENT_KEYS)
    # The legacy capability endpoint exposes every refinement knob at once.
    # A preset editor must instead say which algorithm consumes a saved value;
    # it must never imply that an identity promotion is altered by heuristics or
    # frame-growth/residual-discovery controls.  Keep inactive values in the
    # revision document for exact round trips—the metadata is presentation-only.
    refinement_applicability = {
        "model_selection": {"model_ref": ["oracle"]},
        "heuristic_edge": {"*": ["heuristic_edge_v1"]},
        "heuristic_v2": {"*": ["heuristic_v2"]},
        "heuristic_v2b": {"*": ["heuristic_v2b"]},
        "heuristic_v3": {"*": ["heuristic_v3"]},
        "expansion": {"*": ["heuristic_edge_v1", "heuristic_v2", "heuristic_v2b", "heuristic_v3", "oracle"]},
        "residual_discovery": {"*": ["heuristic_edge_v1", "heuristic_v2", "heuristic_v2b", "heuristic_v3", "oracle"]},
        # Identity promotion still calls reconcile_overlapping_refinements, so
        # reconciliation stays applicable.  Do not hide a control that the
        # actual implementation still consumes.
        "reconciliation": {"*": ["heuristic_edge_v1", "heuristic_v2", "heuristic_v2b", "heuristic_v3", "oracle", "identity"]},
    }
    for group, fields in refinement_fields.items():
        applicability = refinement_applicability.get(group, {})
        for field in fields:
            methods = applicability.get(field["key"], applicability.get("*"))
            if methods is not None:
                field["refinement_methods"] = methods
    refinement_defaults = normalize_preset_settings(
        {"roi_refinement": {}}, context,
    )["roi_refinement"]

    ml_evidence_fields = {
        "model": [{
            "key": "enabled",
            "label": "ML evidence",
            "type": "boolean",
            "request_field_name": "enabled",
        }, {
            "key": "model_ref",
            "label": "Oracle model artifact",
            "type": "string",
            "max_length": 512,
            "required_when": {"enabled": True},
            "request_field_name": "model_ref",
        }, {
            "key": "model_fingerprint_sha256",
            "label": "Artifact fingerprint",
            "type": "sha256",
            "read_only": True,
            "required_when": {"enabled": True},
            "request_field_name": "model_fingerprint_sha256",
        }],
    }

    def document(
        stage: str, fields: Mapping[str, list[dict[str, Any]]], defaults: Mapping[str, Any],
    ) -> dict[str, Any]:
        return {
            "pipeline_stage_order": list(fields),
            "defaults": {stage: dict(defaults)},
            "fields": dict(fields),
        }

    return {
        "preprocessing": document(
            "preprocessing", preprocessing_fields, preprocessing_defaults,
        ),
        "segmentation": document(
            "segmentation", segmentation_fields, segmentation_defaults,
        ),
        "roi_refinement": document(
            "roi_refinement", refinement_fields, refinement_defaults,
        ),
        "ml_evidence": document(
            "ml_evidence", ml_evidence_fields, {"enabled": False},
        ),
    }


class ProcessingPresetService:
    """Application boundary for preset revision creation and resolution."""

    def __init__(self, context: AppContext) -> None:
        if context.repository is None:
            raise RuntimeError("Processing presets require a PostgreSQL repository.")
        self.context = context
        self.repository = ProcessingPresetRepository(context.repository)

    def create(
        self, *, project_id: str, name: str, description: str | None,
        pipeline_version: str, settings: Mapping[str, Any], compatibility: Mapping[str, Any] | None,
        actor_user_id: str | None, actor_username: str,
    ) -> dict[str, Any]:
        self._pipeline(pipeline_version)
        resolved = normalize_preset_settings(settings, self.context)
        constraints = normalize_compatibility(compatibility)
        return self.repository.create(
            project_id=project_id, name=name, description=description,
            pipeline_version=pipeline_version,
            settings_schema_version=PRESET_SETTINGS_SCHEMA_VERSION,
            settings=resolved, compatibility=constraints,
            actor_user_id=actor_user_id, actor_username=actor_username,
        )

    def add_revision(
        self, *, project_id: str, preset_id: str, expected_current_revision_id: str,
        pipeline_version: str, settings: Mapping[str, Any], compatibility: Mapping[str, Any] | None,
        actor_user_id: str | None, actor_username: str,
    ) -> dict[str, Any]:
        self._pipeline(pipeline_version)
        resolved = normalize_preset_settings(settings, self.context)
        constraints = normalize_compatibility(compatibility)
        return self.repository.add_revision(
            project_id=project_id, preset_id=preset_id,
            expected_current_revision_id=expected_current_revision_id,
            pipeline_version=pipeline_version,
            settings_schema_version=PRESET_SETTINGS_SCHEMA_VERSION,
            settings=resolved, compatibility=constraints,
            actor_user_id=actor_user_id, actor_username=actor_username,
        )

    def resolve(
        self, *, project_id: str, revision_id: str, asset_ids: Sequence[str] = (),
    ) -> dict[str, Any]:
        revision = self.repository.get_revision(revision_id, project_id=project_id)
        if revision is None:
            raise KeyError("Processing preset revision was not found in this project.")
        compatibility = self._compatibility(
            project_id=project_id, asset_ids=asset_ids,
            constraints=dict(revision.get("compatibility") or {}),
        )
        from ..processing.memory_recipe import memory_recipe_capabilities

        preview_correction_mode = (
            revision["settings"].get("preprocessing", {}).get("correction_mode")
        )
        preview_stages = memory_recipe_capabilities(
            revision["settings"],
            correction_artifacts_bound=(
                preview_correction_mode in {"mean_background", "flatfield_profile"}
            ),
        )
        preview_by_stage = {stage["stage"]: stage for stage in preview_stages}
        # Explorer is an experimental workspace. Declared acquisition
        # compatibility remains visible in ``compatibility`` but does not
        # claim the array operation itself is unavailable. Production callers
        # continue to use the incompatible result as a hard applicability gate.
        preview_supported = bool(preview_stages) and all(
            stage["supported"] for stage in preview_stages
        )
        from .preset_recipe_execution import execution_support
        stages = [{**stage, "explorer_preview_supported": preview_by_stage.get(stage["stage"], {}).get("supported", False)} for stage in execution_support(revision["settings"])]
        ml_evidence = revision["settings"].get("ml_evidence") or {"enabled": False}
        if ml_evidence.get("enabled"):
            stages.append({
                "stage": "ml_evidence",
                "supported": True,
                "reason": None,
                "explorer_preview_supported": True,
                "model_ref": ml_evidence["model_ref"],
                "model_fingerprint_sha256": ml_evidence["model_fingerprint_sha256"],
            })
        production_supported = bool(stages) and all(stage["supported"] for stage in stages)
        storage = resolve_project_storage_settings(self.context, project_id).as_dict()
        return {
            "preset_revision_id": revision["id"],
            "preset_id": revision["preset_id"],
            "revision_number": revision["revision_number"],
            "pipeline_version": revision["pipeline_version"],
            "settings_schema_version": revision["settings_schema_version"],
            "config_hash": revision["config_hash"],
            "resolved_settings": revision["settings"],
            "storage": storage,
            "compatibility": compatibility,
            "explorer_preview": {
                "supported": preview_supported,
                "stages": preview_stages,
                "reason": next(
                    (stage["reason"] for stage in preview_stages if not stage["supported"]),
                    None,
                ),
            },
            "execution": {
                "supported": production_supported and compatibility["compatible"],
                "stages": stages,
                "reason": next((stage["reason"] for stage in stages if not stage["supported"]), None) or (compatibility["issues"][0]["message"] if compatibility["issues"] else None),
                "contract": "pelagia-registered-preset-recipe-v1",
                "publication": "immutable_frame_recipe_checkpoints",
                "review_projection": "roi_refinement" in revision["settings"],
            },
            "modeling": {
                "configured_stages": list(revision["settings"]),
                "unmodeled_stages": [
                    {
                        "stage": stage,
                        "reason": reason,
                    }
                    for stage, reason in (
                        (
                            "extraction",
                            "Source decoding uses every registered full frame; frame thinning is not modeled.",
                        ),
                        (
                            "background_generation",
                            "Centered correction_window_size is generated per frame and recorded with each checkpoint.",
                        ),
                        (
                            "flatfield_generation",
                            "Centered correction_window_size and acquisition scan axis bind each generated profile.",
                        ),
                        *(() if "ml_evidence" in revision["settings"] else ((
                            "classification",
                            "This legacy preset revision has no saved ML evidence stage.",
                        ),)),
                    )
                ],
            },
        }

    def _compatibility(
        self, *, project_id: str, asset_ids: Sequence[str], constraints: Mapping[str, Any],
    ) -> dict[str, Any]:
        ids = list(dict.fromkeys(str(UUID(str(asset_id))) for asset_id in asset_ids))
        if not ids:
            return {"compatible": True, "checked_asset_count": 0, "issues": []}
        with self.context.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT id, metadata->>'source_scan_mode' AS scan_mode,
                           metadata->>'source_foreground_polarity' AS foreground_polarity
                FROM {self.context.repository.schema}.raw_assets
                WHERE project_id = %s AND id = ANY(%s::uuid[])""",
                (project_id, ids),
            )
            rows = {str(row["id"]): row for row in cursor.fetchall()}
        issues: list[dict[str, Any]] = []
        allowed_by_field = {
            "scan_mode": list(constraints.get("scan_modes") or []),
            "foreground_polarity": list(constraints.get("foreground_polarities") or []),
        }
        for asset_id in ids:
            row = rows.get(asset_id)
            if row is None:
                issues.append({
                    "asset_id": asset_id, "field": "asset", "actual": None, "allowed": [],
                    "message": "Asset is unavailable in this project.",
                })
                continue
            for field, allowed in allowed_by_field.items():
                if allowed and row.get(field) not in allowed:
                    issues.append({
                        "asset_id": asset_id, "field": field, "actual": row.get(field),
                        "allowed": allowed,
                        "message": f"Asset {field} is incompatible with this preset revision.",
                    })
        return {"compatible": not issues, "checked_asset_count": len(rows), "issues": issues}

    @staticmethod
    def _pipeline(value: str) -> None:
        if value != PRESET_PIPELINE_VERSION:
            raise ValueError(
                f"Unsupported pipeline_version {value!r}; expected {PRESET_PIPELINE_VERSION!r}."
            )
