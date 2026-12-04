-- Immutable, lease-fenced products produced by one generalized recipe work unit.

CREATE TABLE IF NOT EXISTS {schema}.processing_recipe_checkpoints (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    job_id uuid NOT NULL,
    frame_id uuid NOT NULL REFERENCES {schema}.frames(id) ON DELETE RESTRICT,
    asset_id uuid NOT NULL REFERENCES {schema}.raw_assets(id) ON DELETE RESTRICT,
    run_id uuid NOT NULL REFERENCES {schema}.runs(id) ON DELETE RESTRICT,
    unit_key text NOT NULL CHECK (length(trim(unit_key)) BETWEEN 1 AND 512),
    recipe_hash text NOT NULL CHECK (length(trim(recipe_hash)) BETWEEN 1 AND 256),
    publication_fingerprint text NOT NULL CHECK (publication_fingerprint ~ '^[0-9a-f]{64}$'),
    input_binding jsonb NOT NULL CHECK (jsonb_typeof(input_binding) = 'object'),
    storage_policy jsonb NOT NULL CHECK (jsonb_typeof(storage_policy) = 'object'),
    result_metadata jsonb NOT NULL DEFAULT '{}'::jsonb
        CHECK (jsonb_typeof(result_metadata) = 'object'),
    product_count integer NOT NULL CHECK (product_count >= 0),
    completed_at timestamptz NOT NULL DEFAULT NOW(),
    created_at timestamptz NOT NULL DEFAULT NOW(),
    UNIQUE (id, project_id),
    UNIQUE (project_id, job_id, unit_key),
    FOREIGN KEY (job_id, project_id)
        REFERENCES {schema}.processing_jobs(id, project_id) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS {schema}.processing_recipe_products (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    checkpoint_id uuid NOT NULL,
    product_key text NOT NULL CHECK (length(trim(product_key)) BETWEEN 1 AND 512),
    role text NOT NULL CHECK (length(trim(role)) BETWEEN 1 AND 128),
    descriptor jsonb NOT NULL CHECK (jsonb_typeof(descriptor) = 'object'),
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(metadata) = 'object'),
    created_at timestamptz NOT NULL DEFAULT NOW(),
    UNIQUE (checkpoint_id, product_key),
    FOREIGN KEY (checkpoint_id, project_id)
        REFERENCES {schema}.processing_recipe_checkpoints(id, project_id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_processing_recipe_checkpoints_project_job
    ON {schema}.processing_recipe_checkpoints (project_id, job_id, unit_key);
CREATE INDEX IF NOT EXISTS idx_processing_recipe_checkpoints_project_frame
    ON {schema}.processing_recipe_checkpoints (project_id, frame_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_processing_recipe_products_project_checkpoint
    ON {schema}.processing_recipe_products (project_id, checkpoint_id, product_key);

CREATE OR REPLACE FUNCTION {schema}.reject_processing_recipe_product_mutation()
RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'processing recipe checkpoints and products are immutable';
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS processing_recipe_checkpoints_immutable
    ON {schema}.processing_recipe_checkpoints;
CREATE TRIGGER processing_recipe_checkpoints_immutable
    BEFORE UPDATE OR DELETE ON {schema}.processing_recipe_checkpoints
    FOR EACH ROW EXECUTE FUNCTION {schema}.reject_processing_recipe_product_mutation();

DROP TRIGGER IF EXISTS processing_recipe_products_immutable
    ON {schema}.processing_recipe_products;
CREATE TRIGGER processing_recipe_products_immutable
    BEFORE UPDATE OR DELETE ON {schema}.processing_recipe_products
    FOR EACH ROW EXECUTE FUNCTION {schema}.reject_processing_recipe_product_mutation();
