-- ML evidence reads ROIs in checkpoint order.  The checkpoint identifier is
-- durable provenance stored in metadata, so retain the expression exactly as
-- the consumer predicate and omit legacy/imported ROIs without that marker.
CREATE INDEX IF NOT EXISTS idx_versioned_refined_rois_project_checkpoint_roi_order
    ON {schema}.versioned_refined_rois
    (project_id, (metadata->>'recipe_checkpoint_id'), roi_index, id)
    WHERE metadata->>'recipe_checkpoint_id' IS NOT NULL;
