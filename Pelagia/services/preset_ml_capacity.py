"""CPU-side high-water backpressure for optional preset ML evidence."""

from __future__ import annotations

from dataclasses import dataclass

from .context import AppContext
from ..storage.preset_ml_capacity import PresetMlCapacityRepository


@dataclass(slots=True)
class PresetMlCapacityWait(RuntimeError):
    """CPU work reached the configured optional-ML high-water mark."""

    project_id: str
    pending_observations: int
    high_watermark: int

    def __str__(self) -> str:
        return (
            "Optional ML evidence backlog reached its configured capacity "
            f"({self.pending_observations}/{self.high_watermark} observations)."
        )


class PresetMlCapacityService:
    """Use durable aggregate counters; never enumerate a project's ROIs."""

    def __init__(self, context: AppContext) -> None:
        if context.repository is None:
            raise RuntimeError("Preset ML capacity requires PostgreSQL.")
        self.repository = PresetMlCapacityRepository(context.repository)
        self.high_watermark = max(
            0, int(getattr(context.config.oracle, "max_pending_observations", 0)),
        )

    @property
    def enabled(self) -> bool:
        return self.high_watermark > 0

    @property
    def low_watermark(self) -> int:
        # Claim release is strictly below this threshold. Ceiling preserves a
        # usable release condition for small configured limits (for example,
        # a high-water mark of one releases once the backlog reaches zero).
        return (self.high_watermark * 80 + 99) // 100

    def check(self, *, project_id: str) -> int:
        if not self.enabled:
            return 0
        pending = self.repository.pending_observations(project_id=project_id)
        if pending >= self.high_watermark:
            raise PresetMlCapacityWait(project_id, pending, self.high_watermark)
        return pending
