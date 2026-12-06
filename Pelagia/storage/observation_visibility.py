"""Keep staged direct imports outside public curation and scientific queries."""
from __future__ import annotations


def visible_observation_sql(schema: str, alias: str = "rois") -> str:
    """Native visibility is unchanged; an imported population publishes atomically.

    Schema and alias are repository-owned SQL identifiers, never request values.
    Staging workers use their private ledgers directly until the generation's
    completed_at and memberships commit together.
    """
    return f"""({alias}.import_generation_id IS NULL OR EXISTS (
        SELECT 1 FROM {schema}.roi_interchange_generations visible_import
        WHERE visible_import.id = {alias}.import_generation_id
          AND visible_import.project_id = {alias}.project_id
          AND visible_import.completed_at IS NOT NULL
    ))"""


def require_visible_observation(repository, *, project_id: str, observation_id: str) -> None:
    with repository.connect() as connection:
        row = connection.execute(
            f"SELECT rois.id FROM {repository.schema}.versioned_refined_rois rois "
            f"WHERE rois.id = %s AND rois.project_id = %s AND {visible_observation_sql(repository.schema)}",
            (observation_id, project_id),
        ).fetchone()
    if row is None:
        raise KeyError(observation_id)
