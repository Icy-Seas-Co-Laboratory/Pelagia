-- Idempotent completion markers avoid rescanning immutable product sets on job
-- finalization and distinguish a valid zero-ROI checkpoint from missing work.

CREATE TABLE IF NOT EXISTS {schema}.recipe_observation_projection_checkpoints (
    checkpoint_id uuid NOT NULL,
    project_id uuid NOT NULL,
    generation_id uuid,
    eligible boolean NOT NULL,
    observation_count integer NOT NULL CHECK (observation_count >= 0),
    projected_at timestamptz NOT NULL DEFAULT NOW(),
    PRIMARY KEY (checkpoint_id, project_id),
    FOREIGN KEY (checkpoint_id, project_id)
        REFERENCES {schema}.processing_recipe_checkpoints(id, project_id) ON DELETE RESTRICT,
    FOREIGN KEY (generation_id, project_id)
        REFERENCES {schema}.refinement_generations(id, project_id) ON DELETE RESTRICT,
    CHECK ((eligible AND generation_id IS NOT NULL) OR (NOT eligible AND generation_id IS NULL))
);

CREATE INDEX IF NOT EXISTS idx_recipe_observation_projection_generation
    ON {schema}.recipe_observation_projection_checkpoints
    (project_id, generation_id, checkpoint_id);
