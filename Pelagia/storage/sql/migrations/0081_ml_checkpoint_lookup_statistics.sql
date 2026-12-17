-- Give the planner standalone statistics for the checkpoint expression.
-- The lookup index is partial, so its statistics alone may not inform estimates.
CREATE STATISTICS IF NOT EXISTS {schema}.versioned_roi_checkpoint_lookup_stats
    ON (metadata ->> 'recipe_checkpoint_id') FROM {schema}.versioned_refined_rois;
