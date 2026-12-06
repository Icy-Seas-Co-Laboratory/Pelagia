-- One project-level recipe target used to assess production readiness.
--
-- The pointer is mutable, but it always pins an immutable preset revision.
-- Changing it never changes preferred refinement generations or schedules work.

CREATE TABLE IF NOT EXISTS {schema}.project_preset_targets (
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    target_key text NOT NULL CHECK (target_key = 'production'),
    preset_id uuid,
    preset_revision_id uuid,
    revision bigint NOT NULL CHECK (revision >= 1),
    updated_by_user_id text,
    updated_by_username text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT NOW(),
    updated_at timestamptz NOT NULL DEFAULT NOW(),
    PRIMARY KEY (project_id, target_key),
    CHECK ((preset_id IS NULL) = (preset_revision_id IS NULL)),
    FOREIGN KEY (preset_revision_id, preset_id, project_id)
        REFERENCES {schema}.processing_preset_revisions(id, preset_id, project_id)
        ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_project_preset_targets_revision
    ON {schema}.project_preset_targets (project_id, preset_revision_id)
    WHERE preset_revision_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS {schema}.project_preset_target_history (
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    target_key text NOT NULL CHECK (target_key = 'production'),
    revision bigint NOT NULL CHECK (revision >= 1),
    preset_id uuid,
    preset_revision_id uuid,
    updated_by_user_id text,
    updated_by_username text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT NOW(),
    PRIMARY KEY (project_id, target_key, revision),
    CHECK ((preset_id IS NULL) = (preset_revision_id IS NULL)),
    FOREIGN KEY (preset_revision_id, preset_id, project_id)
        REFERENCES {schema}.processing_preset_revisions(id, preset_id, project_id)
        ON DELETE RESTRICT
);

CREATE OR REPLACE FUNCTION {schema}.reject_project_preset_target_history_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'project preset target history is immutable';
END;
$$;

DROP TRIGGER IF EXISTS project_preset_target_history_immutable
    ON {schema}.project_preset_target_history;
CREATE TRIGGER project_preset_target_history_immutable
    BEFORE UPDATE OR DELETE ON {schema}.project_preset_target_history
    FOR EACH ROW EXECUTE FUNCTION {schema}.reject_project_preset_target_history_mutation();
