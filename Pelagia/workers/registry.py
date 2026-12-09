"""Declarative worker-stage registration."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..domain import PipelineStage
from ..services.context import AppContext

JobHandler = Callable[[dict[str, Any], AppContext], dict[str, Any]]


class HandlerRegistry:
    """Maps pipeline stages to processing functions."""

    def __init__(self) -> None:
        self._handlers: dict[PipelineStage, JobHandler] = {}

    def register(self, stage: PipelineStage, handler: JobHandler) -> None:
        self._handlers[stage] = handler

    def handle(self, job: dict[str, Any], context: AppContext) -> dict[str, Any]:
        stage = PipelineStage(job["stage"])
        if stage not in self._handlers:
            raise KeyError(f"No worker handler registered for stage {stage.value!r}.")
        return self._handlers[stage](job, context)


def default_stage_handlers() -> tuple[tuple[PipelineStage, JobHandler], ...]:
    """Return the built-in stages in one inspectable registration table."""
    from .stages import analysis, background, classification, continuity, export, extract, interchange, preprocess, refinement, registry_transfer, segmentation, source_discovery, storage_reencode, telemetry, versioned_refinement

    return (
        (PipelineStage.INTERCHANGE_CREATE, interchange.handle),
        (PipelineStage.EXTRACT_FRAMES, extract.handle),
        (PipelineStage.SOURCE_DISCOVERY, source_discovery.handle),
        (PipelineStage.PREPROCESS_FRAMES, preprocess.handle),
        (PipelineStage.BACKGROUND_FRAMES, background.handle),
        (PipelineStage.SEGMENT, segmentation.handle),
        (PipelineStage.ROI_REFINEMENT, refinement.handle),
        (PipelineStage.VERSIONED_ROI_REFINEMENT, versioned_refinement.handle),
        (PipelineStage.ROI_CONTINUITY, continuity.handle),
        (PipelineStage.CLASSIFY, classification.handle),
        (PipelineStage.FEATURE_SPACE_ANALYSIS, analysis.handle),
        (PipelineStage.TELEMETRY_IMPORT, telemetry.handle),
        (PipelineStage.REGISTRY_LOAD, registry_transfer.handle_load),
        (PipelineStage.REGISTRY_EXPORT, registry_transfer.handle_export),
        (PipelineStage.REGISTRY_GENERATE, registry_transfer.handle_generate),
        (PipelineStage.REGISTRY_WORKSPACE_TRANSFER, registry_transfer.handle_workspace_transfer),
        (PipelineStage.EXPORT_BUNDLE, export.handle),
        (PipelineStage.STORAGE_REENCODE, storage_reencode.handle),
    )


def default_handler_registry() -> HandlerRegistry:
    registry = HandlerRegistry()
    for stage, handler in default_stage_handlers():
        registry.register(stage, handler)
    return registry
