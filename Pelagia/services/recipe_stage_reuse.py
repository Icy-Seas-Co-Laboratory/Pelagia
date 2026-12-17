"""Plan and consume immutable processing-recipe stage reuse."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any

from ..storage.recipe_stage_reuse import RecipeStageReuseRepository
from .context import AppContext


class RecipeStageReuseService:
    """Thin orchestration boundary around the durable reuse index.

    Planning is read-only.  Execution must first call :meth:`bind_consumer`,
    which lease-fences and freezes the selected producer for the consumer job.
    """

    def __init__(self, context: AppContext) -> None:
        if context.repository is None:
            raise RuntimeError("Recipe stage reuse requires a PostgreSQL repository.")
        self.context = context
        self.repository = RecipeStageReuseRepository(context.repository)

    def plan(
        self, *, project_id: str, asset: Mapping[str, Any], snapshot: Mapping[str, Any],
    ) -> dict[str, Any] | None:
        keys = dict(snapshot.get("stage_fingerprints") or {})
        required = {"source", "preprocessing", "segmentation", "roi_refinement"}
        if not required.issubset(keys):
            # Unversioned work is intentionally ineligible.  It must be run once
            # under the current implementation before it can become reusable.
            return None
        indexed = self.repository.find_longest_prefix(
            project_id=project_id, asset_id=str(asset["id"]),
            source_key=str(keys["source"]), requested_keys=keys,
        )
        if indexed is None:
            return None
        through_stage = str(indexed["through_stage"])
        evidence_run_id = None
        if through_stage == "roi_refinement":
            evidence_run_id = self.repository.reusable_evidence(
                project_id=project_id, producer_job_id=str(indexed["producer_job_id"]),
                generation_id=str(indexed["generation_id"]),
                ml_evidence_key=str(keys["ml_evidence"]),
            )
        return self.repository.payload(
            indexed, through_stage=through_stage, requested_keys=keys,
            evidence_run_id=evidence_run_id,
        )

    def bind_consumer(
        self, *, job: Mapping[str, Any], reuse: Mapping[str, Any],
    ) -> dict[str, Any]:
        return self.repository.bind_consumer(
            project_id=str(job["project_id"]), consumer_job_id=str(job["id"]), reuse=reuse,
            worker_id=str(job["_worker_id"]), lease_token=str(job["_lease_token"]),
        )

    def checkpoints(
        self, *, project_id: str, consumer_job_id: str, page_size: int = 100,
    ) -> Iterator[dict[str, Any]]:
        after: str | None = None
        while True:
            page = self.repository.checkpoints(
                project_id=project_id, consumer_job_id=consumer_job_id,
                after_unit_key=after, limit=page_size,
            )
            if not page:
                return
            yield from page
            after = str(page[-1]["unit_key"])
            if len(page) < page_size:
                return
