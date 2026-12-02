-- Immutable, project-scoped refinement generations and frozen candidate inputs.

ALTER TYPE {schema}.stage_name ADD VALUE IF NOT EXISTS 'versioned_roi_refinement';

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'processing_run_targets_run_project_asset_key'
          AND connamespace = '{schema}'::regnamespace
    ) THEN
        ALTER TABLE {schema}.processing_run_targets
            ADD CONSTRAINT processing_run_targets_run_project_asset_key
            UNIQUE (processing_run_id, project_id, asset_id);
    END IF;
END $$;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'processing_jobs_id_project_id_key'
          AND connamespace = '{schema}'::regnamespace
    ) THEN
        ALTER TABLE {schema}.processing_jobs
            ADD CONSTRAINT processing_jobs_id_project_id_key UNIQUE (id, project_id);
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS {schema}.refinement_generations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    asset_id uuid NOT NULL,
    processing_run_id uuid NOT NULL,
    job_id uuid,
    fingerprint text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT NOW(),
    completed_at timestamptz,
    UNIQUE (id, project_id),
    UNIQUE (id, project_id, asset_id),
    FOREIGN KEY (processing_run_id, project_id, asset_id)
        REFERENCES {schema}.processing_run_targets(processing_run_id, project_id, asset_id) ON DELETE RESTRICT,
    CONSTRAINT refinement_generations_job_fkey FOREIGN KEY (job_id, project_id)
        REFERENCES {schema}.processing_jobs(id, project_id) ON DELETE RESTRICT
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_refinement_generations_run_asset
    ON {schema}.refinement_generations (processing_run_id, asset_id);
CREATE INDEX IF NOT EXISTS idx_refinement_generations_project_asset
    ON {schema}.refinement_generations (project_id, asset_id, created_at DESC, id);

CREATE TABLE IF NOT EXISTS {schema}.refinement_run_results (
    processing_run_id uuid NOT NULL,
    project_id uuid NOT NULL,
    asset_id uuid NOT NULL,
    generation_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT NOW(),
    PRIMARY KEY (processing_run_id, asset_id),
    FOREIGN KEY (processing_run_id, project_id, asset_id)
        REFERENCES {schema}.processing_run_targets(processing_run_id, project_id, asset_id) ON DELETE RESTRICT,
    FOREIGN KEY (generation_id, project_id, asset_id)
        REFERENCES {schema}.refinement_generations(id, project_id, asset_id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_refinement_run_results_project_generation
    ON {schema}.refinement_run_results (project_id, generation_id);

CREATE TABLE IF NOT EXISTS {schema}.refinement_generation_inputs (
    generation_id uuid NOT NULL,
    project_id uuid NOT NULL,
    candidate_id uuid NOT NULL,
    frame_id uuid NOT NULL,
    record jsonb NOT NULL,
    roi_payload_ref text NOT NULL,
    mask_payload_ref text,
    created_at timestamptz NOT NULL DEFAULT NOW(),
    PRIMARY KEY (generation_id, candidate_id),
    UNIQUE (generation_id, project_id, candidate_id),
    FOREIGN KEY (generation_id, project_id)
        REFERENCES {schema}.refinement_generations(id, project_id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_refinement_generation_inputs_project_frame
    ON {schema}.refinement_generation_inputs (project_id, frame_id, generation_id);

CREATE TABLE IF NOT EXISTS {schema}.versioned_refined_rois (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL,
    generation_id uuid NOT NULL,
    asset_id uuid NOT NULL,
    input_candidate_id uuid NOT NULL,
    acquisition_run_id uuid NOT NULL,
    frame_id uuid NOT NULL,
    roi_index integer NOT NULL,
    bbox_x integer NOT NULL,
    bbox_y integer NOT NULL,
    bbox_w integer NOT NULL,
    bbox_h integer NOT NULL,
    crop_bbox_x integer,
    crop_bbox_y integer,
    crop_bbox_w integer,
    crop_bbox_h integer,
    area double precision,
    perimeter double precision,
    major_axis_length double precision,
    minor_axis_length double precision,
    centroid_x double precision,
    centroid_y double precision,
    major_axis_center_x double precision,
    major_axis_center_y double precision,
    major_axis_orientation_degrees double precision,
    major_axis_direction_degrees double precision,
    min_gray_value integer,
    mean_gray_value double precision,
    roi_payload_ref text,
    mask_payload_ref text,
    roi_payload_bytes bigint,
    mask_payload_bytes bigint,
    roi_encoding text,
    roi_format text,
    roi_dtype text,
    roi_shape jsonb NOT NULL DEFAULT '[]'::jsonb,
    mask_encoding text,
    mask_format text,
    mask_dtype text,
    mask_shape jsonb NOT NULL DEFAULT '[]'::jsonb,
    refinement_method text NOT NULL,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT NOW(),
    UNIQUE (id, project_id),
    UNIQUE (generation_id, input_candidate_id, roi_index),
    FOREIGN KEY (generation_id, project_id, asset_id)
        REFERENCES {schema}.refinement_generations(id, project_id, asset_id) ON DELETE RESTRICT,
    FOREIGN KEY (generation_id, project_id, input_candidate_id)
        REFERENCES {schema}.refinement_generation_inputs(generation_id, project_id, candidate_id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_versioned_refined_rois_generation_id
    ON {schema}.versioned_refined_rois (generation_id, id);
CREATE INDEX IF NOT EXISTS idx_versioned_refined_rois_project_frame
    ON {schema}.versioned_refined_rois (project_id, frame_id, id);
