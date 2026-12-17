"""Plan and consume immutable processing-recipe stage reuse."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterator, Mapping
from typing import Any

from ..storage.blob_store import project_hot_store
from ..storage.recipe_stage_reuse import RecipeStageReuseRepository
from ..storage.skerrykv import SkerryKVStore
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

    def validate_available_products(
        self, *, project_id: str, consumer_job_id: str,
        checkpoint: Callable[[], None] | None = None,
    ) -> dict[str, int]:
        """Verify retained final ROI payloads before reusing an analysis."""
        store = project_hot_store(self.context.repository, project_id) or self.context.hot_storage
        if store is None:
            raise ValueError("Reusable scientific product storage is unavailable.")

        def products() -> Iterator[tuple[str, str, int | None, Mapping[str, Any]]]:
            for saved in self.checkpoints(project_id=project_id, consumer_job_id=consumer_job_id):
                for product in saved["products"]:
                    key = str(product["product_key"])
                    if not (key.startswith("refined/") and key.endswith(("/image", "/mask"))):
                        continue
                    descriptor = product.get("descriptor") or {}
                    reference = descriptor.get("payload_ref")
                    if not isinstance(reference, str) or not reference:
                        raise ValueError(f"Reusable product {key} has no payload reference.")
                    expected = descriptor.get("payload_byte_count")
                    if checkpoint is not None:
                        checkpoint()
                    yield key, reference, int(expected) if expected is not None else None, descriptor

        def legacy_sizes() -> Iterator[int]:
            for key, reference, expected, descriptor in products():
                try:
                    payload = bytes(store.get_store(reference))
                except Exception as exc:
                    raise ValueError(f"Reusable product {key} is unavailable: {exc}") from exc
                if expected is not None and len(payload) != expected:
                    raise ValueError(f"Reusable product {key} has an incomplete stored payload.")
                if hashlib.sha256(payload).hexdigest() != descriptor.get("sha256"):
                    raise ValueError(f"Reusable product {key} failed its stored payload hash.")
                yield len(payload)

        if isinstance(store, SkerryKVStore):
            # SkerryKV verifies BLAKE3 against each requested content address.
            sizes = store.verify_objects((reference, expected) for _, reference, expected, _ in products())
        else:
            sizes = legacy_sizes()
        checked = checked_bytes = 0
        for size in sizes:
            checked += 1
            checked_bytes += size
            if checkpoint is not None:
                checkpoint()
        return {"product_count": checked, "payload_byte_count": checked_bytes}
