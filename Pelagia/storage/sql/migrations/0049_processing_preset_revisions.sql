-- Project-scoped processing presets with immutable scientific revisions.
--
-- The named preset is an editable container.  Every scientific configuration is
-- an append-only revision, and the current pointer is advanced with compare and
-- swap by the storage service.  Processing runs must still snapshot their fully
-- resolved configuration; this pointer is never sufficient run provenance.

CREATE TABLE IF NOT EXISTS {schema}.processing_presets (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    name text NOT NULL CHECK (length(trim(name)) BETWEEN 1 AND 120),
    description text,
    current_revision_id uuid,
    archived_at timestamptz,
    created_by_user_id text,
    created_by_username text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT NOW(),
    updated_at timestamptz NOT NULL DEFAULT NOW(),
    UNIQUE (id, project_id)
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_processing_presets_active_name
    ON {schema}.processing_presets (project_id, lower(name))
    WHERE archived_at IS NULL;

CREATE TABLE IF NOT EXISTS {schema}.processing_preset_revisions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    preset_id uuid NOT NULL,
    project_id uuid NOT NULL,
    revision_number integer NOT NULL CHECK (revision_number >= 1),
    pipeline_version text NOT NULL CHECK (length(trim(pipeline_version)) > 0),
    settings_schema_version text NOT NULL CHECK (length(trim(settings_schema_version)) > 0),
    settings jsonb NOT NULL CHECK (jsonb_typeof(settings) = 'object'),
    compatibility jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(compatibility) = 'object'),
    config_hash text NOT NULL CHECK (config_hash ~ '^[0-9a-f]{64}$'),
    created_by_user_id text,
    created_by_username text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT NOW(),
    UNIQUE (preset_id, revision_number),
    UNIQUE (id, preset_id, project_id),
    FOREIGN KEY (preset_id, project_id)
        REFERENCES {schema}.processing_presets(id, project_id) ON DELETE RESTRICT
);

ALTER TABLE {schema}.processing_presets
    DROP CONSTRAINT IF EXISTS processing_presets_current_revision_fkey;
ALTER TABLE {schema}.processing_presets
    ADD CONSTRAINT processing_presets_current_revision_fkey
    FOREIGN KEY (current_revision_id, id, project_id)
    REFERENCES {schema}.processing_preset_revisions(id, preset_id, project_id)
    ON DELETE RESTRICT;

CREATE INDEX IF NOT EXISTS idx_processing_preset_revisions_history
    ON {schema}.processing_preset_revisions (project_id, preset_id, revision_number DESC);

CREATE OR REPLACE FUNCTION {schema}.reject_processing_preset_revision_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'processing preset revisions are immutable';
END;
$$;

DROP TRIGGER IF EXISTS processing_preset_revisions_immutable
    ON {schema}.processing_preset_revisions;
CREATE TRIGGER processing_preset_revisions_immutable
    BEFORE UPDATE OR DELETE ON {schema}.processing_preset_revisions
    FOR EACH ROW EXECUTE FUNCTION {schema}.reject_processing_preset_revision_mutation();
