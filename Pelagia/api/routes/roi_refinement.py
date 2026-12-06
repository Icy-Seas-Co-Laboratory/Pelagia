from __future__ import annotations

from functools import lru_cache
from typing import Any, Literal

try:
    from fastapi import APIRouter, HTTPException, Request
    from pydantic import BaseModel, ConfigDict, Field
except ImportError:  # pragma: no cover
    APIRouter = None  # type: ignore


if APIRouter is not None:
    from ..auth import require_project_write, scoped_project_id
    from ..schemas import OptionsResponse
    from ...domain import DetectionRecord, PipelineStage
    from ...processing.detection_recording import choose_roi_encoding
    from ...processing.detection_refinement import RoiRefinementOptions, identity_refine_detections, refine_detections, refined_storage_candidate_detection_id
    from ...processing.frame_store import retrieve_frame
    from ...processing.heuristic_refinement import (
        HEURISTIC_EDGE_METHOD_NAME,
        HeuristicEdgeRefinementBackend,
        HeuristicEdgeRefinementParameters,
    )
    from ...processing.heuristic_refinement_v2 import (
        HEURISTIC_V2_METHOD_NAME, HeuristicV2RefinementBackend, HeuristicV2RefinementParameters,
    )
    from ...processing.heuristic_refinement_v2b import (
        HEURISTIC_V2B_METHOD_NAME, HeuristicV2bRefinementBackend,
    )
    from ...processing.heuristic_refinement_v3 import (
        HEURISTIC_V3_METHOD_NAME, HeuristicV3RefinementBackend, HeuristicV3RefinementParameters,
    )
    from ...processing.oracle_client import (
        OracleInferenceClient,
        OracleInferenceError,
        OracleRejectedError,
        OracleRoiRefinementBackend,
        OracleUnavailableError,
    )
    from ...processing.capabilities import roi_refinement_capabilities
    from ...services.job_commands import RoiContinuityCommand, RoiRefinementCommand
    from ...services.project_settings import resolve_project_storage_settings, validate_allowed_storage_encodings
    from ...services.roi_connection_assessment import assess_refined_roi_connections
    from ...services.pipeline import PipelineService
    from ._common import (
        as_response,
        detection_summary,
        get_context,
        get_repository,
        mark_frame_stage_status,
        refresh_frame_status_counts,
        touch_processing_status_snapshot,
    )

    RoiEncoding = Literal["png", "jpg", "jxl", "jxs", "raw", "zstd"]

    class RoiRefinementRequest(BaseModel):
        model_config = ConfigDict(protected_namespaces=(), extra="forbid")

        detection_ids: list[str] = Field(default_factory=list)
        method: Literal["oracle", "identity", "heuristic_edge_v1", "heuristic_v2", "heuristic_v2b", "heuristic_v3"] = "heuristic_edge_v1"
        model_ref: str | None = None
        max_iterations: int | None = None
        expansion_pixels: int | None = None
        edge_touch_margin: int | None = None
        encoding: RoiEncoding | None = None
        overlap_reconciliation_enabled: bool | None = None
        overlap_iou_threshold: float | None = None
        overlap_containment_threshold: float | None = None
        residual_discovery_enabled: bool | None = None
        residual_max_iterations: int | None = None
        residual_roi_assembly_method: str | None = None
        residual_roi_assembly_connectivity: int | None = None
        residual_min_area: float | None = None
        residual_min_width: float | None = None
        residual_min_height: float | None = None
        residual_min_width_plus_height: float | None = None
        residual_padding: int | None = None
        heuristic_gradient_percentile: float | None = None
        heuristic_axis_exclusion_degrees: float | None = None
        heuristic_max_growth_pixels: int | None = None
        v2_max_growth_pixels: int | None = None
        v2_threshold_step: float | None = None
        v2_minimum_foreground_intensity: float | None = None
        v2_minimum_boundary_coverage: float | None = None
        v2_stable_area_growth_ratio: float | None = None
        v3_max_growth_pixels: int | None = None
        v3_foreground_fraction: float | None = None
        v3_intensity_weight: float | None = None
        v3_boundary_weight: float | None = None
        v3_growth_penalty: float | None = None
        v3_gradient_sigma: float | None = None
        v3_max_graph_pixels: int | None = None
        allow_frame_expansion: bool = True
        store: bool = True
        dry_run: bool = False

    class QueueRoiRefinementRequest(RoiRefinementRequest):
        run_id: str | None = None
        asset_id: str | None = None
        priority: int | None = None
        depends_on: list[str] | None = None

    class QueueRoiContinuityRequest(BaseModel):
        model_config = ConfigDict(protected_namespaces=(), extra="forbid")
        asset_id: str
        scan_axis: Literal["x", "y"] | None = None
        boundary_band_pixels: int | None = Field(
            default=None,
            description="Legacy compatibility option; continuity requires exact foreground frame-edge contact.",
        )
        min_link_score: float | None = None
        priority: int | None = None
        depends_on: list[str] | None = None
        dry_run: bool = False

    router = APIRouter(prefix="/roi-refinement", tags=["roi-refinement"])

    def _model_dict(model: BaseModel) -> dict[str, Any]:
        if hasattr(model, "model_dump"):
            return model.model_dump()
        return model.dict()

    def _resolved_encoding(value: str | None, default: str | None) -> str | None:
        encoding = value if value is not None else default
        if encoding is None:
            return None
        normalized = str(encoding).strip().lower()
        return None if normalized in {"", "auto", "default", "none", "null"} else normalized

    def _resolve_options(request: Request, body: RoiRefinementRequest) -> RoiRefinementOptions:
        context = get_context(request)
        defaults = context.config.processing.roi_refinement
        values = _model_dict(body)
        try:
            options = RoiRefinementOptions(
                max_iterations=values.get("max_iterations") or defaults.max_iterations,
                expansion_pixels=(
                    defaults.expansion_pixels
                    if values.get("expansion_pixels") is None
                    else values["expansion_pixels"]
                ),
                edge_touch_margin=values.get("edge_touch_margin") or defaults.edge_touch_margin,
                encoding=_resolved_encoding(values.get("encoding"), defaults.encoding),
                overlap_reconciliation_enabled=(
                    defaults.overlap_reconciliation_enabled
                    if values.get("overlap_reconciliation_enabled") is None
                    else values["overlap_reconciliation_enabled"]
                ),
                overlap_iou_threshold=(
                    defaults.overlap_iou_threshold
                    if values.get("overlap_iou_threshold") is None
                    else values["overlap_iou_threshold"]
                ),
                overlap_containment_threshold=(
                    defaults.overlap_containment_threshold
                    if values.get("overlap_containment_threshold") is None
                    else values["overlap_containment_threshold"]
                ),
                residual_discovery_enabled=(
                    defaults.residual_discovery_enabled
                    if values.get("residual_discovery_enabled") is None
                    else values["residual_discovery_enabled"]
                ),
                residual_max_iterations=(
                    defaults.residual_max_iterations
                    if values.get("residual_max_iterations") is None
                    else values["residual_max_iterations"]
                ),
                residual_roi_assembly_method=(
                    defaults.residual_roi_assembly_method
                    if values.get("residual_roi_assembly_method") is None
                    else values["residual_roi_assembly_method"]
                ),
                residual_roi_assembly_connectivity=(
                    defaults.residual_roi_assembly_connectivity
                    if values.get("residual_roi_assembly_connectivity") is None
                    else values["residual_roi_assembly_connectivity"]
                ),
                residual_min_area=(
                    defaults.residual_min_area
                    if values.get("residual_min_area") is None
                    else values["residual_min_area"]
                ),
                residual_min_width=(
                    defaults.residual_min_width
                    if values.get("residual_min_width") is None
                    else values["residual_min_width"]
                ),
                residual_min_height=(
                    defaults.residual_min_height
                    if values.get("residual_min_height") is None
                    else values["residual_min_height"]
                ),
                residual_min_width_plus_height=(
                    defaults.residual_min_width_plus_height
                    if values.get("residual_min_width_plus_height") is None
                    else values["residual_min_width_plus_height"]
                ),
                residual_padding=(
                    defaults.residual_padding
                    if values.get("residual_padding") is None
                    else values["residual_padding"]
                ),
            )
            if options.encoding is not None:
                validate_allowed_storage_encodings(context, options.encoding)
            return options
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    def _requested_model_metadata(request: Request, body: RoiRefinementRequest) -> dict[str, Any]:
        context = get_context(request)
        if body.method == "identity":
            return {
                "inference_backend": "none",
                "model_ref": None,
                "method": "identity",
                "refinement_method": "identity",
            }
        if body.method in {HEURISTIC_EDGE_METHOD_NAME, HEURISTIC_V2_METHOD_NAME, HEURISTIC_V2B_METHOD_NAME, HEURISTIC_V3_METHOD_NAME}:
            return {
                "inference_backend": "pelagia_builtin",
                "model_ref": None,
                "method": body.method,
                "refinement_method": body.method,
            }
        return {
            "inference_backend": "oracle_builder",
            "model_ref": body.model_ref or context.config.oracle.default_mask_model,
            "oracle_base_url": context.config.oracle.base_url,
            "method": "oracle",
        }

    def _resolve_backend(request: Request, body: RoiRefinementRequest):
        context = get_context(request)
        if not context.config.oracle.enabled:
            raise HTTPException(status_code=503, detail="Oracle Builder inference is disabled.")
        if context.oracle is not None:
            return context.oracle
        model_ref = body.model_ref or context.config.oracle.default_mask_model
        if not model_ref:
            raise HTTPException(status_code=422, detail="Select a sealed Oracle mask-model artifact.")
        return OracleRoiRefinementBackend(
            OracleInferenceClient(context.config.oracle),
            model_ref,
        )

    def _resolve_heuristic_backend(request: Request, body: RoiRefinementRequest):
        defaults = get_context(request).config.processing.roi_refinement
        if body.method == HEURISTIC_V3_METHOD_NAME:
            return HeuristicV3RefinementBackend(HeuristicV3RefinementParameters(
                max_growth_pixels=defaults.v3_max_growth_pixels if body.v3_max_growth_pixels is None else body.v3_max_growth_pixels,
                foreground_fraction=defaults.v3_foreground_fraction if body.v3_foreground_fraction is None else body.v3_foreground_fraction,
                intensity_weight=defaults.v3_intensity_weight if body.v3_intensity_weight is None else body.v3_intensity_weight,
                boundary_weight=defaults.v3_boundary_weight if body.v3_boundary_weight is None else body.v3_boundary_weight,
                growth_penalty=defaults.v3_growth_penalty if body.v3_growth_penalty is None else body.v3_growth_penalty,
                gradient_sigma=defaults.v3_gradient_sigma if body.v3_gradient_sigma is None else body.v3_gradient_sigma,
                max_graph_pixels=defaults.v3_max_graph_pixels if body.v3_max_graph_pixels is None else body.v3_max_graph_pixels,
            ))
        if body.method in {HEURISTIC_V2_METHOD_NAME, HEURISTIC_V2B_METHOD_NAME}:
            parameters = HeuristicV2RefinementParameters(
                max_growth_pixels=defaults.v2_max_growth_pixels if body.v2_max_growth_pixels is None else body.v2_max_growth_pixels,
                threshold_step=defaults.v2_threshold_step if body.v2_threshold_step is None else body.v2_threshold_step,
                minimum_foreground_intensity=defaults.v2_minimum_foreground_intensity if body.v2_minimum_foreground_intensity is None else body.v2_minimum_foreground_intensity,
                minimum_boundary_coverage=defaults.v2_minimum_boundary_coverage if body.v2_minimum_boundary_coverage is None else body.v2_minimum_boundary_coverage,
                stable_area_growth_ratio=defaults.v2_stable_area_growth_ratio if body.v2_stable_area_growth_ratio is None else body.v2_stable_area_growth_ratio,
            )
            return (
                HeuristicV2RefinementBackend(parameters)
                if body.method == HEURISTIC_V2_METHOD_NAME
                else HeuristicV2bRefinementBackend(parameters)
            )
        return HeuristicEdgeRefinementBackend(
            HeuristicEdgeRefinementParameters(
                gradient_percentile=(
                    defaults.heuristic_gradient_percentile
                    if body.heuristic_gradient_percentile is None
                    else body.heuristic_gradient_percentile
                ),
                axis_exclusion_degrees=(
                    defaults.heuristic_axis_exclusion_degrees
                    if body.heuristic_axis_exclusion_degrees is None
                    else body.heuristic_axis_exclusion_degrees
                ),
                max_growth_pixels=(
                    defaults.heuristic_max_growth_pixels
                    if body.heuristic_max_growth_pixels is None
                    else body.heuristic_max_growth_pixels
                ),
            )
        )

    def _missing_roi_payload_ids(rows: list[dict[str, Any]]) -> list[str]:
        return [
            str(row.get("id"))
            for row in rows
            if row.get("id") is not None and row.get("roi_payload") is None
        ]

    @router.get("/options", response_model=OptionsResponse)
    def get_roi_refinement_options(request: Request) -> dict:
        context = get_context(request)
        owns_client = context.oracle is None
        client = context.oracle or OracleInferenceClient(context.config.oracle)
        try:
            models = client.list_models(task="segmentation")
            oracle_health = {"enabled": True, "status": "ready"}
        except OracleInferenceError:
            models = []
            oracle_health = {"enabled": context.config.oracle.enabled, "status": "unavailable"}
        finally:
            if owns_client:
                client.close()
        return as_response(
            roi_refinement_capabilities(
                context.config,
                oracle_models=models,
                oracle_health=oracle_health,
            )
        )

    @router.get("")
    def get_roi_refinement_endpoint() -> dict:
        return as_response(
            {
                "endpoint": "/roi-refinement",
                "description": "Refine candidate detections with stored ROI crops.",
                "methods": {
                    "POST": "Run ROI refinement immediately for the supplied detection_ids.",
                },
                "options_url": "/roi-refinement/options",
                "jobs_url": "/roi-refinement/jobs",
                "required_payload": {
                    "detection_ids": ["candidate detection UUID"],
                },
                "notes": [
                    "Set method=identity to promote candidates unchanged without Oracle inference.",
                    "Candidates without stored ROI crops are not eligible for refinement.",
                    "Use POST /roi-refinement/jobs to queue longer refinement work.",
                ],
            }
        )

    @router.post("")
    def refine_candidate_rois(request: Request, body: RoiRefinementRequest) -> dict:
        if not body.detection_ids:
            raise HTTPException(status_code=422, detail="Provide at least one detection_id.")
        repository = get_repository(request)
        project_id = scoped_project_id(request)
        context = get_context(request).for_project(project_id)
        options = _resolve_options(request, body)
        model_metadata = _requested_model_metadata(request, body)

        candidate_rows = []
        missing_ids = []
        for detection_id in body.detection_ids:
            row = repository.get_detection(detection_id, project_id=project_id)
            if row is None:
                missing_ids.append(detection_id)
            else:
                candidate_rows.append(row)
        if missing_ids:
            raise HTTPException(
                status_code=404,
                detail=f"Detection(s) not found: {', '.join(missing_ids)}",
            )

        missing_payload_ids = _missing_roi_payload_ids(candidate_rows)
        if missing_payload_ids:
            raise HTTPException(status_code=422, detail=(
                "Candidates without stored ROI crops are not eligible for refinement: "
                + ", ".join(missing_payload_ids)
            ))

        if body.dry_run:
            return as_response(
                {
                    "dry_run": True,
                    "store": body.store,
                    "detection_ids": body.detection_ids,
                    "candidate_count": len(candidate_rows),
                    "resolved_options": _options_dict(options),
                    **model_metadata,
                }
            )

        try:
            backend = (
                None if body.method == "identity"
                else _resolve_heuristic_backend(request, body)
                if body.method in {HEURISTIC_EDGE_METHOD_NAME, HEURISTIC_V2_METHOD_NAME, HEURISTIC_V2B_METHOD_NAME, HEURISTIC_V3_METHOD_NAME}
                else _resolve_backend(request, body)
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        method = "identity" if body.method == "identity" else backend.method_name
        detection_records = [DetectionRecord.from_row(row) for row in candidate_rows]
        all_candidate_seeds = None
        if body.method in {
            HEURISTIC_EDGE_METHOD_NAME,
            HEURISTIC_V2_METHOD_NAME,
            HEURISTIC_V2B_METHOD_NAME,
            HEURISTIC_V3_METHOD_NAME,
        }:
            frame_ids = sorted({record.frame_id for record in detection_records})
            all_candidate_seeds = [
                DetectionRecord.from_row(row)
                for row in repository.get_frame_candidate_seed_records(
                    frame_ids,
                    project_id=project_id,
                    run_ids=sorted({record.run_id for record in detection_records}),
                )
            ]

        frame_loader = None
        if body.allow_frame_expansion:
            @lru_cache(maxsize=2)
            def frame_loader(frame_id: str):
                return retrieve_frame(
                    str(frame_id), context=context, payload_kind="preprocessed",
                ).read()

        try:
            results = (
                identity_refine_detections(detection_records, frame_loader=frame_loader, options=options)
                if body.method == "identity"
                else refine_detections(
                    detection_records,
                    backend=backend,
                    frame_loader=frame_loader,
                    options=options,
                    method=method,
                    all_candidate_seeds=all_candidate_seeds,
                )
            )
            storage = resolve_project_storage_settings(context, project_id)
            refined_records = [
                result.as_detection_record(
                    encoding=choose_roi_encoding(
                        result.roi,
                        encoding=options.encoding,
                        small_roi_encoding=storage.small_roi_encoding,
                        large_roi_encoding=storage.large_roi_encoding,
                        large_roi_min_pixels=storage.large_roi_min_pixels,
                    ),
                    quality=storage.roi_quality,
                    mask_encoding=storage.mask_encoding,
                )
                for result in results
            ]
        except OracleRejectedError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except OracleUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except OracleInferenceError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

        stored_rows = []
        status_publication: dict[str, Any] | None = None
        if body.store:
            try:
                stored_rows = repository.upsert_refined_detections(
                    [
                        (refined_storage_candidate_detection_id(result), refined_record)
                        for result, refined_record in zip(results, refined_records)
                    ],
                    project_id=project_id,
                )
            except Exception as exc:
                raise HTTPException(status_code=500, detail=f"Failed to store refined detections: {exc}") from exc
            frame_ids = list(
                dict.fromkeys(str(row["frame_id"]) for row in stored_rows if row.get("frame_id"))
            )
            try:
                connection_assessment = assess_refined_roi_connections(
                    repository=repository,
                    project_id=project_id,
                    asset_ids={str(row["asset_id"]) for row in candidate_rows if row.get("asset_id")},
                    defaults=context.config.processing.roi_continuity,
                    run_id=(
                        detection_records[0].run_id
                        if len({record.run_id for record in detection_records}) == 1
                        else None
                    ),
                )
            except Exception as exc:
                # Refined rows are already durable at this boundary.  Report a
                # continuity-specific failure without falsely claiming that the
                # refinement itself failed or inviting an unsafe blind retry.
                connection_assessment = {
                    "status": "failed",
                    "error": str(exc),
                    "retryable": True,
                    "retry_operation": "roi_continuity",
                    "retry_endpoint": "/roi-refinement/continuity/jobs",
                    "asset_ids": sorted(
                        {str(row["asset_id"]) for row in candidate_rows if row.get("asset_id")}
                    ),
                }
            try:
                mark_frame_stage_status(
                    repository,
                    project_id=project_id,
                    frame_ids=frame_ids,
                    stage=PipelineStage.ROI_REFINEMENT.value,
                    status="succeeded",
                )
                refresh_frame_status_counts(
                    repository,
                    project_id=project_id,
                    frame_ids=frame_ids,
                )
                touch_processing_status_snapshot(repository, project_id=project_id)
                status_publication = {"status": "succeeded"}
            except Exception as exc:
                status_publication = {
                    "status": "failed",
                    "error": str(exc),
                    "retry_operation": "processing_status_refresh",
                }

        return as_response(
            {
                "dry_run": False,
                "stored": bool(body.store),
                "detection_ids": body.detection_ids,
                "candidate_count": len(candidate_rows),
                "refined_count": len(refined_records),
                "stored_count": len(stored_rows),
                "connection_assessment": connection_assessment if body.store else None,
                "status_publication": status_publication,
                "synthetic_refined_count": sum(
                    1 for result in results if result.candidate_detection.metadata.get("synthetic_candidate")
                ),
                "resolved_options": _options_dict(options),
                "allow_frame_expansion": body.allow_frame_expansion,
                **model_metadata,
                "refined_detections": [
                    detection_summary(row)
                    for row in (stored_rows if body.store else refined_records)
                ],
            }
        )

    @router.post("/jobs")
    def queue_roi_refinement_job(request: Request, body: QueueRoiRefinementRequest) -> dict:
        if not body.detection_ids:
            raise HTTPException(status_code=422, detail="Provide at least one detection_id.")
        repository = get_repository(request)
        context = get_context(request)
        auth = require_project_write(request)
        options = _resolve_options(request, body)
        model_metadata = _requested_model_metadata(request, body)
        model_fingerprint = None
        if body.method == "oracle":
            model_ref = body.model_ref or context.config.oracle.default_mask_model
            if not model_ref:
                raise HTTPException(status_code=422, detail="Select a sealed Oracle mask-model artifact.")
            client = context.oracle
            if client is None or callable(getattr(client, "get_model", None)):
                owns_client = client is None
                if owns_client:
                    client = OracleInferenceClient(context.config.oracle)
                try:
                    detail = client.get_model(model_ref)
                except OracleRejectedError as exc:
                    raise HTTPException(status_code=422, detail=str(exc)) from exc
                except OracleInferenceError as exc:
                    raise HTTPException(status_code=503, detail=str(exc)) from exc
                finally:
                    if owns_client:
                        client.close()
                capabilities = detail.get("capabilities") or {}
                if capabilities.get("request_task") != "mask_refinement":
                    raise HTTPException(status_code=422, detail="Selected Oracle artifact is not a mask-refinement model.")
                model_fingerprint = detail.get("fingerprint_sha256")
                if not isinstance(model_fingerprint, str) or len(model_fingerprint) != 64:
                    raise HTTPException(status_code=422, detail="Selected Oracle artifact has no valid fingerprint.")

        first_detection = repository.get_detection(body.detection_ids[0], project_id=auth.project_id)
        if first_detection is None:
            raise HTTPException(status_code=404, detail=f"Detection {body.detection_ids[0]!r} was not found.")
        remaining_rows = []
        for detection_id in body.detection_ids[1:]:
            row = repository.get_detection(detection_id, project_id=auth.project_id)
            if row is None:
                raise HTTPException(status_code=404, detail=f"Detection {detection_id!r} was not found.")
            remaining_rows.append(row)
        missing_payload_ids = _missing_roi_payload_ids([first_detection, *remaining_rows])
        if missing_payload_ids:
            raise HTTPException(status_code=422, detail=(
                "Candidates without stored ROI crops are not eligible for refinement: "
                + ", ".join(missing_payload_ids)
            ))
        payload = {
            "detection_ids": body.detection_ids,
            "method": body.method,
            "model_ref": (
                None if body.method in {"identity", HEURISTIC_EDGE_METHOD_NAME, HEURISTIC_V2_METHOD_NAME, HEURISTIC_V2B_METHOD_NAME, HEURISTIC_V3_METHOD_NAME}
                else body.model_ref or context.config.oracle.default_mask_model
            ),
            "model_fingerprint": model_fingerprint,
            "max_iterations": options.max_iterations,
            "expansion_pixels": options.expansion_pixels,
            "edge_touch_margin": options.edge_touch_margin,
            "encoding": options.encoding,
            "overlap_reconciliation_enabled": options.overlap_reconciliation_enabled,
            "overlap_iou_threshold": options.overlap_iou_threshold,
            "overlap_containment_threshold": options.overlap_containment_threshold,
            "residual_discovery_enabled": options.residual_discovery_enabled,
            "residual_max_iterations": options.residual_max_iterations,
            "residual_roi_assembly_method": options.residual_roi_assembly_method,
            "residual_roi_assembly_connectivity": options.residual_roi_assembly_connectivity,
            "residual_min_area": options.residual_min_area,
            "residual_min_width": options.residual_min_width,
            "residual_min_height": options.residual_min_height,
            "residual_min_width_plus_height": options.residual_min_width_plus_height,
            "residual_padding": options.residual_padding,
            "heuristic_gradient_percentile": body.heuristic_gradient_percentile,
            "heuristic_axis_exclusion_degrees": body.heuristic_axis_exclusion_degrees,
            "heuristic_max_growth_pixels": body.heuristic_max_growth_pixels,
            "v2_max_growth_pixels": body.v2_max_growth_pixels,
            "v2_threshold_step": body.v2_threshold_step,
            "v2_minimum_foreground_intensity": body.v2_minimum_foreground_intensity,
            "v2_minimum_boundary_coverage": body.v2_minimum_boundary_coverage,
            "v2_stable_area_growth_ratio": body.v2_stable_area_growth_ratio,
            "v3_max_growth_pixels": body.v3_max_growth_pixels,
            "v3_foreground_fraction": body.v3_foreground_fraction,
            "v3_intensity_weight": body.v3_intensity_weight,
            "v3_boundary_weight": body.v3_boundary_weight,
            "v3_growth_penalty": body.v3_growth_penalty,
            "v3_gradient_sigma": body.v3_gradient_sigma,
            "v3_max_graph_pixels": body.v3_max_graph_pixels,
            "allow_frame_expansion": body.allow_frame_expansion,
        }
        payload = {key: value for key, value in payload.items() if value is not None}
        payload = RoiRefinementCommand.from_payload(payload).to_payload()
        run_id = body.run_id or first_detection.get("run_id")
        asset_id = body.asset_id or first_detection.get("asset_id")
        if body.dry_run:
            return as_response(
                {
                    "dry_run": True,
                    "run_id": run_id,
                    "asset_id": asset_id,
                    "priority": body.priority,
                    "depends_on": body.depends_on or [],
                    "payload": payload,
                    "resolved_options": _options_dict(options),
                    **model_metadata,
                }
            )
        try:
            job = PipelineService(get_context(request)).queue(
                PipelineStage.ROI_REFINEMENT,
                project_id=auth.project_id,
                run_id=run_id,
                asset_id=asset_id,
                priority=body.priority,
                payload=payload,
                depends_on=body.depends_on or [],
                summary=f"roi refinement queued for {len(body.detection_ids)} detections",
                submitted_by_user_id=auth.user_id,
                submitted_by_username=auth.username,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"job": as_response(job)}

    @router.post("/continuity/jobs")
    def queue_roi_continuity_job(request: Request, body: QueueRoiContinuityRequest) -> dict:
        auth = require_project_write(request)
        repository = get_repository(request)
        asset = repository.get_asset(body.asset_id, project_id=auth.project_id)
        if asset is None:
            raise HTTPException(status_code=404, detail=f"Asset {body.asset_id!r} was not found.")
        payload = RoiContinuityCommand.from_payload({
            "asset_id": body.asset_id, "scan_axis": body.scan_axis,
            "boundary_band_pixels": body.boundary_band_pixels, "min_link_score": body.min_link_score,
        }).to_payload()
        if body.dry_run:
            return as_response({"dry_run": True, "payload": payload, "asset_id": body.asset_id})
        job = PipelineService(get_context(request)).queue(
            PipelineStage.ROI_CONTINUITY, project_id=auth.project_id, asset_id=body.asset_id,
            priority=body.priority, payload=payload, depends_on=body.depends_on or [],
            summary=f"ROI continuity queued for asset {body.asset_id}",
            submitted_by_user_id=auth.user_id, submitted_by_username=auth.username,
        )
        return {"job": as_response(job)}

    def _options_dict(options: RoiRefinementOptions) -> dict[str, Any]:
        return {
            "max_iterations": options.max_iterations,
            "expansion_pixels": options.expansion_pixels,
            "edge_touch_margin": options.edge_touch_margin,
            "encoding": options.encoding,
            "overlap_reconciliation_enabled": options.overlap_reconciliation_enabled,
            "overlap_iou_threshold": options.overlap_iou_threshold,
            "overlap_containment_threshold": options.overlap_containment_threshold,
            "residual_discovery_enabled": options.residual_discovery_enabled,
            "residual_max_iterations": options.residual_max_iterations,
            "residual_roi_assembly_method": options.residual_roi_assembly_method,
            "residual_roi_assembly_connectivity": options.residual_roi_assembly_connectivity,
            "residual_min_area": options.residual_min_area,
            "residual_min_width": options.residual_min_width,
            "residual_min_height": options.residual_min_height,
            "residual_min_width_plus_height": options.residual_min_width_plus_height,
            "residual_padding": options.residual_padding,
        }
else:
    router = None
