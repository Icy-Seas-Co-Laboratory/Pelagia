-- Durable, project-scoped asset populations for scalable v2 preparation and
-- immutable versioned refinement. Membership is materialized once before any
-- child work is planned; later changes to a live asset query cannot change it.

ALTER TABLE {schema}.processing_submissions
    DROP CONSTRAINT IF EXISTS processing_submissions_kind_check;

ALTER TABLE {schema}.processing_submissions
    ADD CONSTRAINT processing_submissions_kind_check
        CHECK (kind IN ('queue', 'series', 'versioned_population'));

CREATE TABLE IF NOT EXISTS {schema}.processing_population_assets (
    submission_id uuid NOT NULL
        REFERENCES {schema}.processing_submissions(id) ON DELETE CASCADE,
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    position bigint NOT NULL CHECK (position > 0),
    asset_id uuid NOT NULL REFERENCES {schema}.raw_assets(id) ON DELETE RESTRICT,
    acquisition_run_id uuid NOT NULL,
    source_checksum text NOT NULL,
    source_size_bytes bigint NOT NULL CHECK (source_size_bytes >= 0),
    filename text NOT NULL,
    asset_kind text NOT NULL,
    state text NOT NULL DEFAULT 'pending'
        CHECK (state IN ('pending', 'planned', 'blocked')),
    child_run_id uuid,
    child_job_id uuid,
    outcome jsonb NOT NULL DEFAULT '{}'::jsonb,
    planned_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT NOW(),
    PRIMARY KEY (submission_id, asset_id),
    UNIQUE (submission_id, position),
    FOREIGN KEY (child_run_id, project_id)
        REFERENCES {schema}.processing_runs(id, project_id) ON DELETE RESTRICT,
    FOREIGN KEY (child_job_id, project_id)
        REFERENCES {schema}.processing_jobs(id, project_id) ON DELETE RESTRICT,
    FOREIGN KEY (asset_id, project_id, acquisition_run_id)
        REFERENCES {schema}.raw_assets(id, project_id, run_id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_{schema}_processing_population_pending
    ON {schema}.processing_population_assets (submission_id, position)
    WHERE state = 'pending';
CREATE INDEX IF NOT EXISTS idx_{schema}_processing_population_project_asset
    ON {schema}.processing_population_assets (project_id, asset_id, submission_id);
CREATE INDEX IF NOT EXISTS idx_{schema}_processing_population_child_job
    ON {schema}.processing_population_assets (child_job_id, submission_id)
    WHERE child_job_id IS NOT NULL;
