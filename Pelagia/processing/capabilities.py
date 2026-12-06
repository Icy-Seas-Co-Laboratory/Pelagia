"""Build frontend-facing descriptions of available processing features."""

from __future__ import annotations

from dataclasses import asdict, is_dataclass
from typing import Any

from ..config import CoreConfig, IMAGE_DATA_STORAGE_ENCODINGS, ProcessingConfig
from ..domain import AssetKind, JobStatus, PipelineStage
from ..version import __version__, build_info
from .segmentation_options import (
    FRAME_PAYLOAD_KINDS,
    ROI_ENCODINGS,
    segmentation_capabilities,
)
from .codec_registry import image_codec_available


def system_capabilities(config: CoreConfig) -> dict[str, Any]:
    """Return a GUI-facing capability map for the Pelagia backend."""
    processing = config.processing
    allowed_encodings = list(config.image_data_storage.allowed_encodings)
    return {
        "name": "Pelagia",
        "version": __version__,
        "build": build_info(),
        "api": {
            "endpoints": {
                "system": "/system",
                "system_config": "/system/config",
                "system_capabilities": "/system/capabilities",
                "preprocessing_options": "/preprocessing/options",
                "segmentation_options": "/segmentation/options",
                "roi_refinement_options": "/roi-refinement/options",
                "roi_refinement": "/roi-refinement",
                "queue_roi_refinement": "/roi-refinement/jobs",
                "queue_roi_continuity": "/roi-refinement/continuity/jobs",
                "live_threshold": "/live/threshold",
                "live_detection_candidate": "/live/detection-candidate",
                "live_sandbox": "/live/sandbox",
                "delete_live_sandbox": "/live/sandbox/{sandbox_frame_id}",
                "frame_original": "/frame/original",
                "frame_preprocessed": "/frame/preprocessed",
                "frame_context": "/frames/{frame_id}/context",
                "generate_background": "/frame/background",
                "queue_background": "/frame/background/jobs",
                "queue_preprocessing": "/frame/preprocess/jobs",
                "queue_segmentation": "/segmentation/jobs",
                "jobs": "/jobs",
                "jobs_summary": "/jobs/summary",
                "processing_status_summary": "/processing/status/summary",
                "processing_status_facets": "/processing/status/facets",
                "processing_status_frames": "/processing/status/frames",
                "processing_status_frame_ids": "/processing/status/frames/ids",
                "processing_status_rebuild": "/processing/status/rebuild",
                "analyze_ingestion": "/ingestion/analyze",
                "queue_analyzed_assets": "/ingestion/assets",
                "queue_video_ingestion": "/ingestion/videos",
            },
        },
        "supported": {
            "asset_kinds": [kind.value for kind in AssetKind],
            "pipeline_stages": [stage.value for stage in PipelineStage],
            "job_statuses": [status.value for status in JobStatus],
            "image_encodings": allowed_encodings,
            "image_codec_availability": {
                encoding: image_codec_available(encoding)
                for encoding in allowed_encodings
            },
            "image_storage_policy": {
                "allowed_encodings": allowed_encodings,
                "unavailable_encodings": [
                    encoding for encoding in allowed_encodings if not image_codec_available(encoding)
                ],
            },
            "frame_payload_kinds": FRAME_PAYLOAD_KINDS,
            "roi_encoding_options": allowed_encodings,
        },
        "processing": {
            "groups": [
                "video_ingest",
                "preprocessing",
                "flatfield",
                "background",
                "frame_storage",
                "thumbhash",
                "thresholding",
                "mask_augmentation",
                "roi_assembly",
                "roi_filter",
                "roi_recording",
                "roi_refinement",
                "roi_continuity",
            ],
            "preprocessing": preprocessing_capabilities(processing),
            "segmentation": segmentation_capabilities(processing, allowed_encodings=allowed_encodings),
            "roi_refinement": roi_refinement_capabilities(config),
        },
        "jobs": {
            "stages": [
                {
                    "id": PipelineStage.EXTRACT_FRAMES.value,
                    "label": "Ingestion",
                    "unit": "frames",
                    "analysis_endpoint": "/ingestion/analyze",
                    "queue_endpoint": "/ingestion/assets",
                    "legacy_queue_endpoint": "/ingestion/videos",
                },
                {
                    "id": PipelineStage.PREPROCESS_FRAMES.value,
                    "label": "Preprocessing",
                    "unit": "frames",
                    "queue_endpoint": "/frame/preprocess/jobs",
                },
                {
                    "id": PipelineStage.SEGMENT.value,
                    "label": "Candidate ROIs",
                    "unit": "frames",
                    "secondary_unit": "detections",
                    "queue_endpoint": "/segmentation/jobs",
                },
                {
                    "id": PipelineStage.ROI_REFINEMENT.value,
                    "label": "ROI Refinement",
                    "unit": "rois",
                    "queue_endpoint": "/roi-refinement/jobs",
                },
                {
                    "id": PipelineStage.ROI_CONTINUITY.value,
                    "label": "Line-scan ROI Continuity",
                    "unit": "assets",
                    "queue_endpoint": "/roi-refinement/continuity/jobs",
                },
            ],
            "queueable_stages": [
                PipelineStage.EXTRACT_FRAMES.value,
                PipelineStage.BACKGROUND_FRAMES.value,
                PipelineStage.PREPROCESS_FRAMES.value,
                PipelineStage.SEGMENT.value,
                PipelineStage.ROI_REFINEMENT.value,
                PipelineStage.ROI_CONTINUITY.value,
            ],
            "worker_capabilities": [stage.value for stage in PipelineStage],
        },
        "storage": {
            "frame_storage": _dataclass_dict(processing.frame_storage),
            "image_data_storage": _dataclass_dict(config.image_data_storage),
            "kvstore": {
                "hash_algorithm_options": ["sha256", "blake3"],
                "configured_hash_algorithm": config.kvstore.hash_algorithm,
            },
        },
    }


def roi_refinement_capabilities(
    config: CoreConfig,
    *,
    oracle_models: list[dict[str, Any]] | None = None,
    oracle_health: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return GUI-facing ROI refinement defaults, valid options, and model refs."""
    defaults = config.processing.roi_refinement
    allowed_encodings = list(config.image_data_storage.allowed_encodings)
    models = list(oracle_models or [])
    model_refs = [str(model["artifact_id"]) for model in models if model.get("artifact_id")]
    if config.oracle.default_mask_model and config.oracle.default_mask_model not in model_refs:
        model_refs.insert(0, config.oracle.default_mask_model)
    return {
        "pipeline_stage_order": [
            "source",
            "refinement_selection",
            "refinement",
            "expansion",
            "residual_discovery",
            "reconciliation",
            "recording",
        ],
        "supported": {
            "inference_backends": ["pelagia_builtin", "oracle_builder", "none"],
            "inference_backend": "pelagia_builtin",
            "methods": ["heuristic_edge_v1", "heuristic_v2", "heuristic_v2b", "heuristic_v3", "oracle", "identity"],
            "model_refs": model_refs,
            "models": models,
            "oracle": oracle_health or {"enabled": config.oracle.enabled, "status": "unknown"},
            "roi_encoding_options": allowed_encodings,
        },
        "defaults": {
            "roi_refinement": {
                **_dataclass_dict(defaults),
                "method": defaults.default_method,
                "model_ref": config.oracle.default_mask_model,
            },
        },
        "fields": {
            "source": [
                _field("detection_ids", "Detection IDs", "string-list", request_field_name="detection_ids"),
            ],
            "model_selection": [
                _field("method", "Refinement Method", "enum", options=["heuristic_edge_v1", "heuristic_v2", "heuristic_v2b", "heuristic_v3", "oracle", "identity"], default=defaults.default_method),
                _field("model_ref", "Oracle Model", "enum", options=model_refs, config_section="oracle", nullable=True),
            ],
            "heuristic_edge": [
                _field("heuristic_gradient_percentile", "Strong Gradient Percentile", "number", minimum=0, maximum=100, step=1, config_section="processing.roi_refinement"),
                _field("heuristic_axis_exclusion_degrees", "Axis Exclusion Degrees", "number", minimum=0, maximum=44, step=1, config_section="processing.roi_refinement"),
                _field("heuristic_max_growth_pixels", "Maximum Seed Growth", "integer", minimum=0, step=1, config_section="processing.roi_refinement"),
            ],
            "heuristic_v2": [
                _field("v2_max_growth_pixels", "Maximum Seed Growth", "integer", minimum=0, step=1, config_section="processing.roi_refinement"),
                _field("v2_threshold_step", "Intensity Threshold Step", "number", minimum=0.01, step=0.1, config_section="processing.roi_refinement"),
                _field("v2_minimum_foreground_intensity", "Minimum Foreground Intensity", "nullable-number", minimum=0, step=1, config_section="processing.roi_refinement"),
                _field("v2_minimum_boundary_coverage", "Minimum Boundary Coverage", "number", minimum=0, maximum=1, step=0.01, config_section="processing.roi_refinement"),
                _field("v2_stable_area_growth_ratio", "Stable Area Growth Ratio", "number", minimum=0, step=0.01, config_section="processing.roi_refinement"),
            ],
            # v2b deliberately shares v2's frozen scientific knobs. The
            # distinct method name remains the provenance/fingerprint boundary.
            "heuristic_v2b": [
                _field("v2_max_growth_pixels", "Maximum Seed Growth", "integer", minimum=0, step=1, config_section="processing.roi_refinement"),
                _field("v2_threshold_step", "Intensity Threshold Step", "number", minimum=0.01, step=0.1, config_section="processing.roi_refinement"),
                _field("v2_minimum_foreground_intensity", "Minimum Foreground Intensity", "nullable-number", minimum=0, step=1, config_section="processing.roi_refinement"),
                _field("v2_minimum_boundary_coverage", "Minimum Boundary Coverage", "number", minimum=0, maximum=1, step=0.01, config_section="processing.roi_refinement"),
                _field("v2_stable_area_growth_ratio", "Stable Area Growth Ratio", "number", minimum=0, step=0.01, config_section="processing.roi_refinement"),
            ],
            "heuristic_v3": [
                _field("v3_max_growth_pixels", "Maximum Seed Growth", "integer", minimum=0, step=1, config_section="processing.roi_refinement"),
                _field("v3_foreground_fraction", "Foreground Reference Fraction", "number", minimum=0.01, maximum=0.99, step=0.01, config_section="processing.roi_refinement"),
                _field("v3_intensity_weight", "Intensity Weight", "number", minimum=0, step=0.1, config_section="processing.roi_refinement"),
                _field("v3_boundary_weight", "Boundary Weight", "number", minimum=0, step=0.1, config_section="processing.roi_refinement"),
                _field("v3_growth_penalty", "Growth Penalty", "number", minimum=0, step=0.05, config_section="processing.roi_refinement"),
                _field("v3_gradient_sigma", "Gradient Scale", "nullable-number", minimum=0.01, step=0.5, config_section="processing.roi_refinement"),
                _field("v3_max_graph_pixels", "Maximum Graph Pixels", "integer", minimum=1, step=1, config_section="processing.roi_refinement"),
            ],
            "expansion": [
                _field("allow_frame_expansion", "Allow Frame Expansion", "boolean", default=True),
                _field("max_iterations", "Max Iterations", "integer", minimum=1, step=1, config_section="processing.roi_refinement"),
                _field("expansion_pixels", "Expansion Pixels", "nullable-integer", minimum=1, step=1, config_section="processing.roi_refinement"),
                _field("edge_touch_margin", "Edge Touch Margin", "integer", minimum=1, step=1, config_section="processing.roi_refinement"),
            ],
            "reconciliation": [
                _field("overlap_reconciliation_enabled", "Overlap Reconciliation", "boolean", config_section="processing.roi_refinement"),
                _field("overlap_iou_threshold", "Overlap IoU Threshold", "number", minimum=0, maximum=1, step=0.01, config_section="processing.roi_refinement"),
                _field("overlap_containment_threshold", "Overlap Containment Threshold", "number", minimum=0, maximum=1, step=0.01, config_section="processing.roi_refinement"),
            ],
            "residual_discovery": [
                _field("residual_discovery_enabled", "Residual Discovery", "boolean", config_section="processing.roi_refinement"),
                _field("residual_max_iterations", "Residual Max Iterations", "integer", minimum=1, step=1, config_section="processing.roi_refinement"),
                _field("residual_roi_assembly_method", "Residual Assembly Method", "enum", options=["connected_components", "contours"], config_section="processing.roi_refinement", nullable=True),
                _field("residual_roi_assembly_connectivity", "Residual Assembly Connectivity", "enum", options=[4, 8], config_section="processing.roi_refinement"),
                _field("residual_min_area", "Residual Min Area", "nullable-number", minimum=0, step=1, config_section="processing.roi_refinement"),
                _field("residual_min_width", "Residual Min Width", "nullable-number", minimum=0, step=1, config_section="processing.roi_refinement"),
                _field("residual_min_height", "Residual Min Height", "nullable-number", minimum=0, step=1, config_section="processing.roi_refinement"),
                _field("residual_min_width_plus_height", "Residual Min Width + Height", "nullable-number", minimum=0, step=1, config_section="processing.roi_refinement"),
                _field("residual_padding", "Residual Padding", "nullable-integer", minimum=0, step=1, config_section="processing.roi_refinement"),
            ],
            "recording": [
                _field("store", "Store Refined Detections", "boolean", default=True),
                _field("encoding", "ROI Codec Override", "enum", options=allowed_encodings, config_section="processing.roi_refinement"),
                _field("dry_run", "Dry Run", "boolean", default=False),
            ],
        },
    }


def preprocessing_capabilities(config: ProcessingConfig) -> dict[str, Any]:
    """Return GUI-facing preprocessing defaults, valid options, and field metadata."""
    return {
        "pipeline_stage_order": [
            "source",
            "crop",
            "mask",
            "stored_field_correction",
            "inversion",
            "recording",
        ],
        "supported": {
            "image_encodings": sorted(IMAGE_DATA_STORAGE_ENCODINGS),
            "frame_payload_kinds": FRAME_PAYLOAD_KINDS,
            "response_formats": ["metadata", "matrix"],
        },
        "defaults": {
            "preprocessing": {
                "apply_mask": config.preprocessing.apply_mask,
                "crop_enabled": config.preprocessing.crop_enabled,
                "crop_x": config.preprocessing.crop_x,
                "crop_y": config.preprocessing.crop_y,
                "crop_w": config.preprocessing.crop_w,
                "crop_h": config.preprocessing.crop_h,
                "invert_intensity": config.preprocessing.invert_intensity,
            },
            "stored_field_correction": {
                "background": {
                    "min_field_value": config.preprocessing.background_min_field_value,
                    "max_field_value": config.preprocessing.background_max_field_value,
                },
                "flatfield_profile": {
                    "min_field_value": config.flatfield.flatfield_min_field_value,
                    "max_field_value": config.flatfield.flatfield_max_field_value,
                },
            },
            "frame_storage": _dataclass_dict(config.frame_storage),
            "thumbhash": _dataclass_dict(config.thumbhash),
        },
        "fields": {
            "source": [
                _field("frame_id", "Frame ID", "string", request_field_name="frame_id"),
                _field("frame_ids", "Frame IDs", "string-list", request_field_name="frame_ids"),
                _field("asset_id", "Asset ID", "string", request_field_name="asset_id"),
                _field("frame_num", "Frame Number", "nullable-integer", minimum=0),
                _field("start_frame", "Start Frame", "nullable-integer", minimum=0),
                _field("end_frame", "End Frame", "nullable-integer", minimum=0),
                _field("limit", "Limit", "nullable-integer", minimum=1),
            ],
            "crop": [
                _field("crop_enabled", "Crop", "boolean", config_section="processing.preprocessing"),
                _field("crop_x", "Crop X", "nullable-integer", minimum=0, step=1, config_section="processing.preprocessing"),
                _field("crop_y", "Crop Y", "nullable-integer", minimum=0, step=1, config_section="processing.preprocessing"),
                _field("crop_w", "Crop Width", "nullable-integer", minimum=1, step=1, config_section="processing.preprocessing"),
                _field("crop_h", "Crop Height", "nullable-integer", minimum=1, step=1, config_section="processing.preprocessing"),
            ],
            "mask": [
                _field("apply_mask", "Apply Mask", "boolean", config_section="processing.preprocessing"),
                _field("mask_path", "Mask Path", "nullable-string", config_section="processing.preprocessing"),
            ],
            "stored_field_correction": [
                _field("min_field_value", "Minimum Field Value", "nullable-number", minimum=0, step=1),
                _field("max_field_value", "Maximum Field Value", "nullable-number", minimum=0, step=1),
            ],
            "recording": [
                _field("store", "Store Preprocessed Frame", "boolean", default=True),
                _field("encoding", "Storage Encoding", "enum", options=sorted(IMAGE_DATA_STORAGE_ENCODINGS), config_section="processing.frame_storage"),
                _field("response_format", "Response Format", "enum", options=["metadata", "matrix"]),
            ],
        },
    }


def _field(
    key: str,
    label: str,
    field_type: str,
    *,
    options: list[Any] | None = None,
    minimum: int | float | None = None,
    maximum: int | float | None = None,
    step: int | float | None = None,
    default: Any = None,
    config_section: str | None = None,
    request_field_name: str | None = None,
    nullable: bool = False,
) -> dict[str, Any]:
    field: dict[str, Any] = {
        "key": key,
        "label": label,
        "type": field_type,
        "request_field_name": request_field_name or key,
    }
    if config_section is not None:
        field["config_section"] = config_section
    if nullable:
        field["nullable"] = True
    if options is not None:
        field["options"] = options
    if minimum is not None:
        field["min"] = minimum
    if maximum is not None:
        field["max"] = maximum
    if step is not None:
        field["step"] = step
    if default is not None:
        field["default"] = default
    return field


def _dataclass_dict(value: Any) -> dict[str, Any]:
    if is_dataclass(value):
        return asdict(value)
    return dict(value)
