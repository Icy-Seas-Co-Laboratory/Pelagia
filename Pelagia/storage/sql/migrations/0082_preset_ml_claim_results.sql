ALTER TABLE {schema}.preset_ml_handoff_units ADD COLUMN IF NOT EXISTS claim_group_id uuid;
ALTER TABLE {schema}.classification_evidence ADD COLUMN IF NOT EXISTS ml_claim_id uuid;

CREATE TABLE IF NOT EXISTS {schema}.preset_ml_result_chunks (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE CASCADE,
    -- Frozen selections can outlive the source run. Retain their raw evidence
    -- until the project is deleted.
    inference_run_id uuid NOT NULL,
    claim_id uuid NOT NULL,
    raw_bytes integer NOT NULL CHECK (raw_bytes > 0),
    payload_zstd bytea NOT NULL
);

CREATE INDEX IF NOT EXISTS preset_ml_result_chunks_run_idx
    ON {schema}.preset_ml_result_chunks (inference_run_id);

-- The archive is already compressed by its writer.
ALTER TABLE {schema}.preset_ml_result_chunks ALTER COLUMN payload_zstd SET STORAGE EXTERNAL;
