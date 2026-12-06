-- Durable, independently scheduled ML evidence for versioned recipe observations.

CREATE TABLE IF NOT EXISTS {schema}.preset_ml_handoffs (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    producer_job_id uuid NOT NULL,
    request_job_id uuid NOT NULL,
    consumer_job_id uuid,
    target_key text NOT NULL CHECK (target_key ~ '^[0-9a-f]{64}$'),
    pinned_target jsonb NOT NULL CHECK (jsonb_typeof(pinned_target) = 'object'),
    status text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed', 'complete', 'cancelled')),
    checkpoint_count bigint NOT NULL DEFAULT 0 CHECK (checkpoint_count >= 0),
    observation_count bigint NOT NULL DEFAULT 0 CHECK (observation_count >= 0),
    completed_checkpoint_count bigint NOT NULL DEFAULT 0 CHECK (completed_checkpoint_count >= 0),
    completed_observation_count bigint NOT NULL DEFAULT 0 CHECK (completed_observation_count >= 0),
    expected_checkpoint_count bigint CHECK (expected_checkpoint_count >= 0),
    expected_observation_count bigint CHECK (expected_observation_count >= 0),
    inference_run_id uuid,
    producer_closed_at timestamptz,
    completed_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT NOW(),
    updated_at timestamptz NOT NULL DEFAULT NOW(),
    UNIQUE (id, project_id),
    UNIQUE (project_id, producer_job_id, target_key),
    FOREIGN KEY (producer_job_id, project_id) REFERENCES {schema}.processing_jobs(id, project_id) ON DELETE RESTRICT,
    FOREIGN KEY (request_job_id, project_id) REFERENCES {schema}.processing_jobs(id, project_id) ON DELETE RESTRICT,
    FOREIGN KEY (consumer_job_id, project_id) REFERENCES {schema}.processing_jobs(id, project_id) ON DELETE RESTRICT,
    FOREIGN KEY (inference_run_id, project_id) REFERENCES {schema}.classification_inference_runs(id, project_id) ON DELETE RESTRICT,
    CHECK ((status = 'open') = (producer_closed_at IS NULL)),
    CHECK ((status = 'complete') = (completed_at IS NOT NULL)),
    CHECK (completed_checkpoint_count <= checkpoint_count),
    CHECK (completed_observation_count <= observation_count)
);

CREATE TABLE IF NOT EXISTS {schema}.preset_ml_handoff_requests (
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    handoff_id uuid NOT NULL,
    request_job_id uuid NOT NULL,
    request_provenance jsonb NOT NULL DEFAULT '{}'::jsonb
        CHECK (jsonb_typeof(request_provenance) = 'object'),
    cancelled_at timestamptz,
    cancel_reason text,
    created_at timestamptz NOT NULL DEFAULT NOW(),
    PRIMARY KEY (project_id, request_job_id),
    FOREIGN KEY (handoff_id, project_id)
        REFERENCES {schema}.preset_ml_handoffs(id, project_id) ON DELETE RESTRICT,
    FOREIGN KEY (request_job_id, project_id)
        REFERENCES {schema}.processing_jobs(id, project_id) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS {schema}.preset_ml_handoff_units (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    handoff_id uuid NOT NULL,
    checkpoint_id uuid NOT NULL,
    generation_id uuid NOT NULL,
    observation_count bigint NOT NULL CHECK (observation_count >= 0),
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'working', 'complete')),
    consumer_job_id uuid,
    lease_token uuid,
    attempt_count integer NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    inference_run_id uuid,
    error_detail text,
    leased_at timestamptz,
    completed_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT NOW(),
    updated_at timestamptz NOT NULL DEFAULT NOW(),
    UNIQUE (project_id, handoff_id, checkpoint_id),
    FOREIGN KEY (handoff_id, project_id) REFERENCES {schema}.preset_ml_handoffs(id, project_id) ON DELETE RESTRICT,
    FOREIGN KEY (checkpoint_id, project_id) REFERENCES {schema}.processing_recipe_checkpoints(id, project_id) ON DELETE RESTRICT,
    FOREIGN KEY (generation_id, project_id) REFERENCES {schema}.refinement_generations(id, project_id) ON DELETE RESTRICT,
    FOREIGN KEY (consumer_job_id, project_id) REFERENCES {schema}.processing_jobs(id, project_id) ON DELETE RESTRICT,
    FOREIGN KEY (inference_run_id, project_id) REFERENCES {schema}.classification_inference_runs(id, project_id) ON DELETE RESTRICT,
    CHECK ((status = 'working') = (lease_token IS NOT NULL)),
    CHECK ((status = 'complete') = (completed_at IS NOT NULL))
);

CREATE INDEX IF NOT EXISTS idx_preset_ml_handoffs_project_producer
    ON {schema}.preset_ml_handoffs (project_id, producer_job_id, status);
CREATE INDEX IF NOT EXISTS idx_preset_ml_handoffs_project_consumer
    ON {schema}.preset_ml_handoffs (project_id, consumer_job_id);
CREATE INDEX IF NOT EXISTS idx_preset_ml_handoff_requests_handoff
    ON {schema}.preset_ml_handoff_requests (project_id, handoff_id, request_job_id);
CREATE INDEX IF NOT EXISTS idx_preset_ml_handoff_units_ready
    ON {schema}.preset_ml_handoff_units (project_id, handoff_id, status, created_at, id);

-- A single Oracle request may combine several small checkpoint units.  Keep
-- checkpoint provenance on each item; the older batch-level column remains for
-- backward compatibility and single-checkpoint batches.
ALTER TABLE {schema}.classification_inference_batch_items
    ADD COLUMN IF NOT EXISTS recipe_checkpoint_id uuid;

UPDATE {schema}.classification_inference_batch_items item
SET recipe_checkpoint_id = batch.recipe_checkpoint_id
FROM {schema}.classification_inference_batches batch
WHERE batch.id = item.batch_id
  AND item.recipe_checkpoint_id IS NULL
  AND batch.recipe_checkpoint_id IS NOT NULL;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'classification_inference_batch_items_checkpoint_fkey'
          AND connamespace = '{schema}'::regnamespace
    ) THEN
        ALTER TABLE {schema}.classification_inference_batch_items
            ADD CONSTRAINT classification_inference_batch_items_checkpoint_fkey
            FOREIGN KEY (recipe_checkpoint_id, project_id)
            REFERENCES {schema}.processing_recipe_checkpoints(id, project_id)
            ON DELETE RESTRICT;
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_inference_batch_items_recipe_checkpoint
    ON {schema}.classification_inference_batch_items
    (project_id, recipe_checkpoint_id, inference_run_id, status)
    WHERE recipe_checkpoint_id IS NOT NULL;
