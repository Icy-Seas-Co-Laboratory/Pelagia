-- One append-only preference history per asset in the default Production profile.
CREATE TABLE IF NOT EXISTS {schema}.preferred_refinement_revisions (
    project_id uuid NOT NULL,
    asset_id uuid NOT NULL,
    revision bigint NOT NULL CHECK (revision > 0),
    generation_id uuid NOT NULL,
    promoted_by text,
    promoted_at timestamptz NOT NULL DEFAULT NOW(),
    PRIMARY KEY (project_id, asset_id, revision),
    FOREIGN KEY (generation_id, project_id, asset_id)
        REFERENCES {schema}.refinement_generations(id, project_id, asset_id)
        ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_preferred_refinement_generation
    ON {schema}.preferred_refinement_revisions (generation_id, project_id, asset_id);

CREATE INDEX IF NOT EXISTS idx_raw_assets_project_keyset ON {schema}.raw_assets (project_id, id);
