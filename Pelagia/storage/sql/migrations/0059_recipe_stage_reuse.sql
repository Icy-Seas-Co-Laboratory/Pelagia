-- Durable, project-scoped bindings for reusing complete recipe analysis.

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'raw_assets_id_project_id_key'
          AND connamespace = '{schema}'::regnamespace
    ) THEN
        ALTER TABLE {schema}.raw_assets
            ADD CONSTRAINT raw_assets_id_project_id_key UNIQUE (id, project_id);
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS {schema}.recipe_analysis_reuse_index (
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    producer_job_id uuid NOT NULL,
    asset_id uuid NOT NULL,
    generation_id uuid NOT NULL,
    source_key text NOT NULL CHECK (source_key ~ '^[0-9a-f]{64}$'),
    refinement_key text NOT NULL CHECK (refinement_key ~ '^[0-9a-f]{64}$'),
    stage_keys jsonb NOT NULL CHECK (jsonb_typeof(stage_keys) = 'object'),
    source_binding jsonb NOT NULL CHECK (jsonb_typeof(source_binding) = 'object'),
    storage_policy jsonb NOT NULL CHECK (jsonb_typeof(storage_policy) = 'object'),
    frame_count integer NOT NULL CHECK (frame_count > 0),
    observation_count bigint NOT NULL CHECK (observation_count >= 0),
    product_count bigint NOT NULL CHECK (product_count >= 0),
    completed_at timestamptz NOT NULL,
    indexed_at timestamptz NOT NULL DEFAULT NOW(),
    PRIMARY KEY (project_id, producer_job_id),
    FOREIGN KEY (producer_job_id, project_id)
        REFERENCES {schema}.processing_jobs(id, project_id) ON DELETE RESTRICT,
    FOREIGN KEY (asset_id, project_id)
        REFERENCES {schema}.raw_assets(id, project_id) ON DELETE RESTRICT,
    FOREIGN KEY (generation_id, project_id)
        REFERENCES {schema}.refinement_generations(id, project_id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_recipe_analysis_reuse_lookup
    ON {schema}.recipe_analysis_reuse_index
    (project_id, asset_id, source_key, completed_at DESC, producer_job_id DESC);

CREATE TABLE IF NOT EXISTS {schema}.recipe_analysis_reuse_consumers (
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    consumer_job_id uuid NOT NULL,
    producer_job_id uuid NOT NULL,
    generation_id uuid NOT NULL,
    evidence_run_id uuid,
    source_key text NOT NULL CHECK (source_key ~ '^[0-9a-f]{64}$'),
    refinement_key text NOT NULL CHECK (refinement_key ~ '^[0-9a-f]{64}$'),
    stage_keys jsonb NOT NULL CHECK (jsonb_typeof(stage_keys) = 'object'),
    frame_count integer NOT NULL CHECK (frame_count > 0),
    observation_count bigint NOT NULL CHECK (observation_count >= 0),
    product_count bigint NOT NULL CHECK (product_count >= 0),
    bound_at timestamptz NOT NULL DEFAULT NOW(),
    PRIMARY KEY (project_id, consumer_job_id),
    FOREIGN KEY (consumer_job_id, project_id)
        REFERENCES {schema}.processing_jobs(id, project_id) ON DELETE RESTRICT,
    FOREIGN KEY (producer_job_id, project_id)
        REFERENCES {schema}.processing_jobs(id, project_id) ON DELETE RESTRICT,
    FOREIGN KEY (generation_id, project_id)
        REFERENCES {schema}.refinement_generations(id, project_id) ON DELETE RESTRICT,
    CHECK (consumer_job_id <> producer_job_id)
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_classification_inference_runs_id_project
    ON {schema}.classification_inference_runs (id, project_id);

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'recipe_analysis_reuse_consumers_evidence_run_fkey'
          AND connamespace = '{schema}'::regnamespace
    ) THEN
        ALTER TABLE {schema}.recipe_analysis_reuse_consumers
            ADD CONSTRAINT recipe_analysis_reuse_consumers_evidence_run_fkey
            FOREIGN KEY (evidence_run_id, project_id)
            REFERENCES {schema}.classification_inference_runs(id, project_id) ON DELETE RESTRICT;
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_recipe_analysis_reuse_consumers_producer
    ON {schema}.recipe_analysis_reuse_consumers
    (project_id, producer_job_id, consumer_job_id);

DROP TRIGGER IF EXISTS recipe_analysis_reuse_index_immutable
    ON {schema}.recipe_analysis_reuse_index;
CREATE TRIGGER recipe_analysis_reuse_index_immutable
    BEFORE UPDATE OR DELETE ON {schema}.recipe_analysis_reuse_index
    FOR EACH ROW EXECUTE FUNCTION {schema}.reject_processing_recipe_product_mutation();

DROP TRIGGER IF EXISTS recipe_analysis_reuse_consumers_immutable
    ON {schema}.recipe_analysis_reuse_consumers;
CREATE TRIGGER recipe_analysis_reuse_consumers_immutable
    BEFORE UPDATE OR DELETE ON {schema}.recipe_analysis_reuse_consumers
    FOR EACH ROW EXECUTE FUNCTION {schema}.reject_processing_recipe_product_mutation();
