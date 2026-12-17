-- Project-scoped geometry ranges used by Review's bounded sliders.
-- Imported ROIs may lack source-frame detection dimensions.
CREATE INDEX IF NOT EXISTS idx_versioned_refined_rois_project_bbox_area
    ON {schema}.versioned_refined_rois
    (project_id, ((bbox_w::double precision * bbox_h::double precision)), id)
    WHERE bbox_w > 0 AND bbox_h > 0;

CREATE INDEX IF NOT EXISTS idx_versioned_refined_rois_project_aspect_ratio
    ON {schema}.versioned_refined_rois
    (project_id, ((bbox_w::double precision / NULLIF(bbox_h, 0)::double precision)), id)
    WHERE bbox_w > 0 AND bbox_h > 0;
