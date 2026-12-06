"""Read immutable recipe products without changing preferred scientific profiles."""

from __future__ import annotations

from uuid import UUID
from fastapi import APIRouter, HTTPException, Query, Request, Response

from ...services.processing_recipe_io import read_recipe_product
from ...services.source_explorer_preview import SourceExplorerPreviewService
from ...storage.processing_recipe_products import ProcessingRecipeProductRepository
from ...storage.recipe_observation_projection import projected_ids
from ...storage.refinement_generations import RefinementGenerationRepository
from ..auth import require_project_read
from ._common import as_response, get_context, get_repository

router = APIRouter(prefix="/recipe-products", tags=["v2-recipe-products"])


@router.get("/jobs/{job_id}")
def list_job_frames(
    request: Request,
    job_id: UUID,
    after_frame: int = Query(default=-1, ge=-1),
    limit: int = Query(default=20, ge=1, le=100),
):
    auth = require_project_read(request)
    repository = get_repository(request)
    job = repository.get_job(str(job_id), project_id=auth.project_id)
    if job is None:
        raise HTTPException(
            status_code=404, detail="Recipe job unavailable in this project."
        )
    reuse = ((job.get("payload") or {}).get("registered_preset_recipe") or {}).get("reuse")
    reused_analysis = bool(reuse and reuse.get("mode") == "ml_only")
    rows = ProcessingRecipeProductRepository(repository).list_checkpoints(
        str(reuse["producer_job_id"]) if reused_analysis else str(job_id),
        project_id=auth.project_id,
        after_frame=after_frame,
        limit=limit + 1,
    )
    generation = RefinementGenerationRepository(repository).get(
        reuse["generation_id"] if reused_analysis else projected_ids(auth.project_id, job_id)["generation_id"],
        project_id=auth.project_id,
    )
    warnings = (job.get("result") or {}).get("warnings")
    return as_response(
        {
            "job_id": job_id,
            "status": job["status"],
            "error": job.get("error_message"),
            "reuse": reuse,
            "reused_stages": (job.get("result") or {}).get("reused_stages", []),
            "executed_stages": (job.get("result") or {}).get("executed_stages", []),
            "inference_run_id": (job.get("result") or {}).get("ml_evidence", {}).get("inference_run_id"),
            "review_generation_id": generation["id"] if generation else None,
            "review_complete": bool(generation and generation.get("completed_at")),
            "warnings": [value for value in warnings if isinstance(value, str)] if isinstance(warnings, list) else [],
            "frames": rows[:limit],
            "next_after_frame": rows[limit - 1]["frame_index"]
            if len(rows) > limit
            else None,
        }
    )


@router.get("/checkpoints/{checkpoint_id}")
def list_checkpoint_products(
    request: Request,
    checkpoint_id: UUID,
    role: str | None = None,
    after_key: str = Query(default="", max_length=512),
    limit: int = Query(default=48, ge=1, le=100),
):
    auth = require_project_read(request)
    repository = ProcessingRecipeProductRepository(get_repository(request))
    # Listing is project-filtered in SQL; an unavailable checkpoint is intentionally indistinguishable from an empty page.
    rows = repository.list_products(
        str(checkpoint_id),
        project_id=auth.project_id,
        after_key=after_key,
        limit=limit + 1,
        role=role,
    )
    return as_response(
        {
            "products": rows[:limit],
            "next_after_key": rows[limit - 1]["product_key"]
            if len(rows) > limit
            else None,
        }
    )


@router.get("/checkpoints/{checkpoint_id}/image")
def get_product_image(
    request: Request,
    checkpoint_id: UUID,
    key: str = Query(min_length=1, max_length=512),
):
    auth = require_project_read(request)
    try:
        array = read_recipe_product(
            get_context(request), auth.project_id, str(checkpoint_id), key
        )
    except KeyError as exc:
        raise HTTPException(
            status_code=404, detail="Recipe image unavailable in this project."
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        payload = SourceExplorerPreviewService._encode_display_png(array)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return Response(
        payload, media_type="image/png", headers={"Cache-Control": "private, no-store"}
    )
