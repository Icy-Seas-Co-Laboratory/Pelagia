-- Indexed, immutable Review ordering keys.  The shuffle lane is generated from
-- the permanent observation UUID so it remains stable across pagination and
-- does not require an update path in every writer.
ALTER TABLE {schema}.versioned_refined_rois
    ADD COLUMN IF NOT EXISTS review_shuffle_key bigint
    GENERATED ALWAYS AS (hashtextextended(id::text, 0)) STORED;

CREATE INDEX IF NOT EXISTS idx_versioned_refined_rois_review_recorded
    ON {schema}.versioned_refined_rois (project_id, created_at, id);
CREATE INDEX IF NOT EXISTS idx_versioned_refined_rois_review_area
    ON {schema}.versioned_refined_rois (project_id, area DESC NULLS LAST, id);
CREATE INDEX IF NOT EXISTS idx_versioned_refined_rois_review_shuffle
    ON {schema}.versioned_refined_rois (project_id, review_shuffle_key, id);
