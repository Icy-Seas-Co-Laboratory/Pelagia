-- Extend the existing Oracle inference ledger to exact versioned Review observations.

-- Oracle V2 artifact identifiers are opaque public strings. The original
-- curation table predated that contract and incorrectly constrained them to
-- UUID syntax; the internal model_artifacts.id remains the UUID foreign key.
ALTER TABLE {schema}.model_artifacts
    ALTER COLUMN artifact_id TYPE text USING artifact_id::text;

ALTER TABLE {schema}.classification_inference_runs
    DROP CONSTRAINT IF EXISTS classification_inference_runs_evidence_kind_check;
ALTER TABLE {schema}.classification_inference_runs
    ADD CONSTRAINT classification_inference_runs_evidence_kind_check
    CHECK (evidence_kind IN ('classification', 'clustering', 'embedding', 'unattested_zero'));

ALTER TABLE {schema}.classification_inference_batches
    ADD COLUMN IF NOT EXISTS recipe_checkpoint_id uuid;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'classification_inference_batches_recipe_checkpoint_fkey'
          AND connamespace = '{schema}'::regnamespace
    ) THEN
        ALTER TABLE {schema}.classification_inference_batches
            ADD CONSTRAINT classification_inference_batches_recipe_checkpoint_fkey
            FOREIGN KEY (recipe_checkpoint_id, project_id)
            REFERENCES {schema}.processing_recipe_checkpoints(id, project_id)
            ON DELETE RESTRICT;
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_classification_inference_batches_checkpoint
    ON {schema}.classification_inference_batches
    (project_id, recipe_checkpoint_id, inference_run_id)
    WHERE recipe_checkpoint_id IS NOT NULL;

ALTER TABLE {schema}.classification_inference_batch_items
    ADD COLUMN IF NOT EXISTS versioned_observation_id uuid,
    ALTER COLUMN refined_detection_id DROP NOT NULL;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'classification_inference_batch_items_one_target_check'
          AND connamespace = '{schema}'::regnamespace
    ) THEN
        ALTER TABLE {schema}.classification_inference_batch_items
            ADD CONSTRAINT classification_inference_batch_items_one_target_check
            CHECK ((refined_detection_id IS NULL) <> (versioned_observation_id IS NULL));
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'classification_inference_batch_items_observation_fkey'
          AND connamespace = '{schema}'::regnamespace
    ) THEN
        ALTER TABLE {schema}.classification_inference_batch_items
            ADD CONSTRAINT classification_inference_batch_items_observation_fkey
            FOREIGN KEY (versioned_observation_id, project_id)
            REFERENCES {schema}.versioned_refined_rois(id, project_id)
            ON DELETE RESTRICT;
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_inference_batch_items_observation_target
    ON {schema}.classification_inference_batch_items
    (inference_run_id, versioned_observation_id, status)
    WHERE versioned_observation_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_inference_batch_items_observation_success
    ON {schema}.classification_inference_batch_items
    (inference_run_id, versioned_observation_id)
    WHERE versioned_observation_id IS NOT NULL AND status = 'succeeded';

ALTER TABLE {schema}.classification_evidence
    ADD COLUMN IF NOT EXISTS versioned_observation_id uuid,
    ALTER COLUMN refined_detection_id DROP NOT NULL;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'classification_evidence_one_target_check'
          AND connamespace = '{schema}'::regnamespace
    ) THEN
        ALTER TABLE {schema}.classification_evidence
            ADD CONSTRAINT classification_evidence_one_target_check
            CHECK ((refined_detection_id IS NULL) <> (versioned_observation_id IS NULL));
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'classification_evidence_observation_fkey'
          AND connamespace = '{schema}'::regnamespace
    ) THEN
        ALTER TABLE {schema}.classification_evidence
            ADD CONSTRAINT classification_evidence_observation_fkey
            FOREIGN KEY (versioned_observation_id, project_id)
            REFERENCES {schema}.versioned_refined_rois(id, project_id)
            ON DELETE RESTRICT;
    END IF;
END $$;

CREATE UNIQUE INDEX IF NOT EXISTS idx_classification_evidence_observation_target
    ON {schema}.classification_evidence
    (inference_run_id, versioned_observation_id)
    WHERE versioned_observation_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_classification_evidence_observation_created
    ON {schema}.classification_evidence
    (project_id, versioned_observation_id, created_at DESC)
    WHERE versioned_observation_id IS NOT NULL;
