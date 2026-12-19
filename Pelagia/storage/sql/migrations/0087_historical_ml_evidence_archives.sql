-- Historical classification evidence predates the leased claim protocol.  Do
-- not manufacture a claim ID merely to reuse its compact-result table: that
-- would falsely change the provenance proof.  These archives are explicitly
-- evidence-member scoped instead.

CREATE TABLE IF NOT EXISTS {schema}.preset_ml_historical_result_archives (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE CASCADE,
    raw_bytes integer NOT NULL CHECK (raw_bytes > 0),
    payload_zstd bytea NOT NULL,
    format text NOT NULL CHECK (format = 'historical-json-v1'),
    created_at timestamptz NOT NULL DEFAULT NOW()
);

ALTER TABLE {schema}.preset_ml_historical_result_archives
    ALTER COLUMN payload_zstd SET STORAGE EXTERNAL;

CREATE TABLE IF NOT EXISTS {schema}.preset_ml_historical_result_archive_members (
    archive_id uuid NOT NULL REFERENCES {schema}.preset_ml_historical_result_archives(id) ON DELETE CASCADE,
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE CASCADE,
    evidence_id uuid NOT NULL,
    row_index integer NOT NULL CHECK (row_index >= 0),
    PRIMARY KEY (archive_id, evidence_id),
    UNIQUE (project_id, evidence_id),
    UNIQUE (archive_id, row_index),
    FOREIGN KEY (evidence_id, project_id)
        REFERENCES {schema}.classification_evidence(id, project_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS preset_ml_historical_result_archives_project_idx
    ON {schema}.preset_ml_historical_result_archives (project_id, created_at);

-- This migration runs after the removal fence migration, so its new direct
-- project tables need the same freeze explicitly.  The archive itself is
-- append-only; compaction never needs to mutate a published archive.
CREATE OR REPLACE FUNCTION {schema}.reject_historical_ml_result_archive_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' AND {schema}.project_removal_authorized(OLD.project_id) THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION 'historical ML result archives are immutable';
END;
$$;

DROP TRIGGER IF EXISTS preset_ml_historical_result_archives_immutable
    ON {schema}.preset_ml_historical_result_archives;
CREATE TRIGGER preset_ml_historical_result_archives_immutable
    BEFORE UPDATE OR DELETE ON {schema}.preset_ml_historical_result_archives
    FOR EACH ROW EXECUTE FUNCTION {schema}.reject_historical_ml_result_archive_mutation();

DROP TRIGGER IF EXISTS project_removal_data
    ON {schema}.preset_ml_historical_result_archives;
CREATE TRIGGER project_removal_data
    BEFORE INSERT OR UPDATE OR DELETE ON {schema}.preset_ml_historical_result_archives
    FOR EACH ROW EXECUTE FUNCTION {schema}.guard_project_removal_data();

DROP TRIGGER IF EXISTS project_removal_data
    ON {schema}.preset_ml_historical_result_archive_members;
CREATE TRIGGER project_removal_data
    BEFORE INSERT OR UPDATE OR DELETE ON {schema}.preset_ml_historical_result_archive_members
    FOR EACH ROW EXECUTE FUNCTION {schema}.guard_project_removal_data();
