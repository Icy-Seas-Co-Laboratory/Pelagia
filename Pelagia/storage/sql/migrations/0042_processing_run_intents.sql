-- Persist frozen v2 processing-run intent and exact source-asset snapshots.
--
-- This migration only adds metadata tables.  It does not move legacy jobs or
-- products into a generation model.  The composite foreign keys retain the
-- project boundary in every identity reference.  They also intentionally
-- restrict deletion of a source asset or acquisition run while a frozen
-- processing run refers to it.

CREATE TABLE IF NOT EXISTS {schema}.processing_runs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    request_id uuid NOT NULL,
    pipeline_version text NOT NULL CHECK (length(trim(pipeline_version)) > 0),
    resolved_config json NOT NULL CHECK (json_typeof(resolved_config) = 'object'),
    config_hash text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT NOW(),
    UNIQUE (project_id, request_id),
    UNIQUE (id, project_id)
);

CREATE TABLE IF NOT EXISTS {schema}.processing_run_targets (
    processing_run_id uuid NOT NULL,
    project_id uuid NOT NULL,
    asset_id uuid NOT NULL,
    acquisition_run_id uuid NOT NULL,
    source_checksum text NOT NULL,
    source_size_bytes bigint NOT NULL CHECK (source_size_bytes >= 0),
    created_at timestamptz NOT NULL DEFAULT NOW(),
    PRIMARY KEY (processing_run_id, asset_id),
    FOREIGN KEY (processing_run_id, project_id)
        REFERENCES {schema}.processing_runs(id, project_id) ON DELETE CASCADE,
    CONSTRAINT processing_run_targets_asset_fkey
    FOREIGN KEY (asset_id, project_id, acquisition_run_id)
        REFERENCES {schema}.raw_assets(id, project_id, run_id) ON DELETE RESTRICT,
    FOREIGN KEY (acquisition_run_id, project_id)
        REFERENCES {schema}.runs(id, project_id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_prt_asset_fk
    ON {schema}.processing_run_targets (asset_id, project_id, acquisition_run_id);
CREATE INDEX IF NOT EXISTS idx_prt_acquisition_fk
    ON {schema}.processing_run_targets (acquisition_run_id, project_id);
