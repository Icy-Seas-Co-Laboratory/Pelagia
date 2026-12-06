-- Reversible dashboard visibility for terminal job history. Scientific products,
-- events, and job records remain intact; archival is never a deletion state.
ALTER TABLE {schema}.processing_jobs
    ADD COLUMN IF NOT EXISTS archived_at timestamptz,
    ADD COLUMN IF NOT EXISTS archived_by_user_id text,
    ADD COLUMN IF NOT EXISTS archived_by_username text,
    ADD COLUMN IF NOT EXISTS archive_reason text;

CREATE INDEX IF NOT EXISTS processing_jobs_dashboard_active_idx
    ON {schema}.processing_jobs (project_id, updated_at DESC, id DESC)
    WHERE archived_at IS NULL;

CREATE INDEX IF NOT EXISTS processing_jobs_dashboard_archived_idx
    ON {schema}.processing_jobs (project_id, archived_at DESC, id DESC)
    WHERE archived_at IS NOT NULL;

CREATE INDEX IF NOT EXISTS processing_jobs_asset_stage_history_idx
    ON {schema}.processing_jobs (project_id, asset_id, stage, created_at DESC, id DESC)
    WHERE asset_id IS NOT NULL;
