"""Application-facing facade for recipe observation publication.

Persistence and transaction boundaries live in :mod:`Pelagia.storage`; callers
keep this import path so worker and maintenance orchestration do not depend on a
storage implementation module.
"""

from ..storage.recipe_observation_projection import (
    PRODUCTION_INITIALIZATION_REASON,
    PROJECTION_VERSION,
    RecipeObservationProjectionError,
    RecipeObservationProjectionRepository,
    projected_ids,
)


class RecipeObservationProjectionService(RecipeObservationProjectionRepository):
    """Orchestration facade retaining the established application import path."""

__all__ = [
    "PRODUCTION_INITIALIZATION_REASON",
    "PROJECTION_VERSION",
    "RecipeObservationProjectionError",
    "RecipeObservationProjectionRepository",
    "RecipeObservationProjectionService",
    "projected_ids",
]
