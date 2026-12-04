-- Project-scoped durable Explorer experiment definitions and immutable revisions.

CREATE TABLE IF NOT EXISTS {schema}.explorer_experiments (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    name text NOT NULL CHECK (length(trim(name)) BETWEEN 1 AND 120),
    notes text,
    current_revision_id uuid,
    created_by_user_id text,
    created_by_username text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT NOW(),
    updated_at timestamptz NOT NULL DEFAULT NOW(),
    UNIQUE (id, project_id),
    UNIQUE (project_id, name)
);

CREATE TABLE IF NOT EXISTS {schema}.explorer_experiment_revisions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    experiment_id uuid NOT NULL,
    project_id uuid NOT NULL,
    revision_number integer NOT NULL CHECK (revision_number >= 1),
    definition jsonb NOT NULL CHECK (jsonb_typeof(definition) = 'object'),
    view_state jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(view_state) = 'object'),
    definition_hash text NOT NULL CHECK (definition_hash ~ '^[0-9a-f]{64}$'),
    request_id text CHECK (request_id IS NULL OR length(trim(request_id)) BETWEEN 1 AND 128),
    created_by_user_id text,
    created_by_username text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT NOW(),
    UNIQUE (experiment_id, revision_number),
    UNIQUE (experiment_id, request_id),
    UNIQUE (id, experiment_id, project_id),
    FOREIGN KEY (experiment_id, project_id)
        REFERENCES {schema}.explorer_experiments(id, project_id) ON DELETE RESTRICT
);

ALTER TABLE {schema}.explorer_experiments
    DROP CONSTRAINT IF EXISTS explorer_experiments_current_revision_fkey;
ALTER TABLE {schema}.explorer_experiments
    ADD CONSTRAINT explorer_experiments_current_revision_fkey
    FOREIGN KEY (current_revision_id, id, project_id)
    REFERENCES {schema}.explorer_experiment_revisions(id, experiment_id, project_id)
    ON DELETE RESTRICT;

CREATE INDEX IF NOT EXISTS idx_explorer_experiment_revisions_history
    ON {schema}.explorer_experiment_revisions (project_id, experiment_id, revision_number DESC);
CREATE UNIQUE INDEX IF NOT EXISTS uq_explorer_experiment_create_request
    ON {schema}.explorer_experiment_revisions (project_id, request_id)
    WHERE request_id IS NOT NULL AND revision_number = 1;

CREATE OR REPLACE FUNCTION {schema}.reject_explorer_experiment_revision_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'explorer experiment revisions are immutable';
END;
$$;

DROP TRIGGER IF EXISTS explorer_experiment_revisions_immutable
    ON {schema}.explorer_experiment_revisions;
CREATE TRIGGER explorer_experiment_revisions_immutable
    BEFORE UPDATE OR DELETE ON {schema}.explorer_experiment_revisions
    FOR EACH ROW EXECUTE FUNCTION {schema}.reject_explorer_experiment_revision_mutation();
