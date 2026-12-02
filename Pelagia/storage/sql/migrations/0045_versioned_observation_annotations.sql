-- Append-only human assertions for immutable versioned refinement observations.
-- Legacy refined_detection_id assertions remain valid and queryable.

ALTER TABLE {schema}.roi_label_annotations
    ADD COLUMN IF NOT EXISTS versioned_observation_id uuid;

ALTER TABLE {schema}.roi_label_annotations
    ALTER COLUMN refined_detection_id DROP NOT NULL;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'roi_label_annotations_versioned_observation_fkey'
          AND connamespace = '{schema}'::regnamespace
    ) THEN
        ALTER TABLE {schema}.roi_label_annotations
            ADD CONSTRAINT roi_label_annotations_versioned_observation_fkey
            FOREIGN KEY (versioned_observation_id, project_id)
            REFERENCES {schema}.versioned_refined_rois(id, project_id)
            ON DELETE RESTRICT;
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'roi_label_annotations_one_target_check'
          AND connamespace = '{schema}'::regnamespace
    ) THEN
        ALTER TABLE {schema}.roi_label_annotations
            ADD CONSTRAINT roi_label_annotations_one_target_check
            CHECK (num_nonnulls(refined_detection_id, versioned_observation_id) = 1);
    END IF;
END $$;

CREATE UNIQUE INDEX IF NOT EXISTS idx_v2_annotation_current
    ON {schema}.roi_label_annotations(project_id, versioned_observation_id)
    WHERE is_current AND versioned_observation_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_v2_annotation_history
    ON {schema}.roi_label_annotations(project_id, versioned_observation_id, created_at DESC, id DESC)
    WHERE versioned_observation_id IS NOT NULL;
