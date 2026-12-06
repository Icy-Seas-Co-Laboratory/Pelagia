-- Canonical, project-scoped direct ROI interchange.  Oracle Builder SQLite is
-- an import/export boundary; imported observations live in the v2 observation
-- model and deliberately have no fabricated acquisition lineage.

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname='processing_preset_revisions_id_project_unique'
          AND connamespace='{schema}'::regnamespace
    ) THEN
        ALTER TABLE {schema}.processing_preset_revisions
            ADD CONSTRAINT processing_preset_revisions_id_project_unique
            UNIQUE (id, project_id);
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS {schema}.roi_interchange_imports (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    request_id uuid NOT NULL,
    request_digest text NOT NULL,
    requested_by_user_id uuid REFERENCES {schema}.users(id) ON DELETE RESTRICT,
    requested_by_username text NOT NULL,
    source_path text NOT NULL,
    source_sha256 text,
    source_size_bytes bigint CHECK (source_size_bytes IS NULL OR source_size_bytes >= 0),
    source_kind text CHECK (source_kind IS NULL OR source_kind IN ('oracle_sqlite', 'oracle_portable', 'pelagia_archive')),
    oracle_dataset_id text,
    oracle_revision_id text,
    oracle_dataset_type text CHECK (oracle_dataset_type IS NULL OR oracle_dataset_type IN ('classification', 'mask_refinement')),
    oracle_schema_version text,
    collection_id uuid,
    mask_policy text NOT NULL DEFAULT 'preserve'
        CHECK (mask_policy IN ('preserve', 'derive_missing')),
    mask_preset_revision_id uuid,
    mask_derivation_manifest jsonb,
    job_id uuid,
    status text NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued', 'running', 'completed', 'cancelled', 'failed')),
    imported_count bigint NOT NULL DEFAULT 0 CHECK (imported_count >= 0),
    reused_count bigint NOT NULL DEFAULT 0 CHECK (reused_count >= 0),
    report jsonb NOT NULL DEFAULT '{}'::jsonb,
    error text,
    created_at timestamptz NOT NULL DEFAULT now(),
    started_at timestamptz,
    completed_at timestamptz,
    UNIQUE (id, project_id),
    UNIQUE (project_id, request_id),
    FOREIGN KEY (job_id, project_id)
      REFERENCES {schema}.processing_jobs(id, project_id) ON DELETE RESTRICT,
    FOREIGN KEY (mask_preset_revision_id, project_id)
      REFERENCES {schema}.processing_preset_revisions(id, project_id) ON DELETE RESTRICT,
    FOREIGN KEY (collection_id, project_id)
      REFERENCES {schema}.review_collections(id, project_id) ON DELETE RESTRICT,
    CHECK (
      (mask_policy='preserve' AND mask_preset_revision_id IS NULL AND mask_derivation_manifest IS NULL)
      OR (mask_policy='derive_missing' AND mask_preset_revision_id IS NOT NULL)
    )
);

CREATE TABLE IF NOT EXISTS {schema}.roi_interchange_generations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    import_id uuid NOT NULL,
    source_sha256 text NOT NULL,
    source_dataset_id text NOT NULL,
    source_revision_id text NOT NULL,
    source_dataset_type text NOT NULL CHECK (source_dataset_type IN ('classification', 'mask_refinement')),
    source_schema_name text NOT NULL,
    source_schema_version text NOT NULL,
    job_id uuid,
    fingerprint text NOT NULL,
    manifest jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz,
    UNIQUE (id, project_id),
    UNIQUE (project_id, import_id),
    FOREIGN KEY (import_id, project_id)
      REFERENCES {schema}.roi_interchange_imports(id, project_id) ON DELETE RESTRICT,
    FOREIGN KEY (job_id, project_id)
      REFERENCES {schema}.processing_jobs(id, project_id) ON DELETE RESTRICT
);

-- The old table modeled only locally processed observations.  Imported crops
-- can have an exact crop payload without an original Pelagia asset/frame/run or
-- an object bounding box.  Keep generation_id non-null because frozen
-- selections use it as the immutable population identity.
ALTER TABLE {schema}.versioned_refined_rois
    ADD COLUMN IF NOT EXISTS import_generation_id uuid,
    ALTER COLUMN asset_id DROP NOT NULL,
    ALTER COLUMN input_candidate_id DROP NOT NULL,
    ALTER COLUMN acquisition_run_id DROP NOT NULL,
    ALTER COLUMN frame_id DROP NOT NULL,
    ALTER COLUMN bbox_x DROP NOT NULL,
    ALTER COLUMN bbox_y DROP NOT NULL,
    ALTER COLUMN bbox_w DROP NOT NULL,
    ALTER COLUMN bbox_h DROP NOT NULL;

-- Replace the local-only generation FK with a deferred polymorphic integrity
-- check.  It still verifies every local row against refinement_generations and
-- every imported row against roi_interchange_generations.
DO $$
DECLARE
    constraint_name text;
BEGIN
    SELECT con.conname INTO constraint_name
      FROM pg_constraint con
     WHERE con.conrelid = '{schema}.versioned_refined_rois'::regclass
       AND con.confrelid = '{schema}.refinement_generations'::regclass
       AND con.contype = 'f'
     LIMIT 1;
    IF constraint_name IS NOT NULL THEN
        EXECUTE format('ALTER TABLE {schema}.versioned_refined_rois DROP CONSTRAINT %I', constraint_name);
    END IF;
END $$;

ALTER TABLE {schema}.versioned_refined_rois
    DROP CONSTRAINT IF EXISTS versioned_refined_rois_origin_check;
ALTER TABLE {schema}.versioned_refined_rois
    ADD CONSTRAINT versioned_refined_rois_origin_check CHECK (
        (import_generation_id IS NULL
         AND asset_id IS NOT NULL AND input_candidate_id IS NOT NULL
         AND acquisition_run_id IS NOT NULL AND frame_id IS NOT NULL
         AND bbox_x IS NOT NULL AND bbox_y IS NOT NULL
         AND bbox_w IS NOT NULL AND bbox_h IS NOT NULL)
        OR
        (import_generation_id IS NOT NULL
         AND generation_id = import_generation_id
         AND asset_id IS NULL AND input_candidate_id IS NULL
         AND acquisition_run_id IS NULL AND frame_id IS NULL
         AND ((bbox_x IS NULL AND bbox_y IS NULL AND bbox_w IS NULL AND bbox_h IS NULL)
              OR (bbox_x IS NOT NULL AND bbox_y IS NOT NULL AND bbox_w > 0 AND bbox_h > 0)))
    );

DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='versioned_refined_rois_local_generation_fkey' AND connamespace='{schema}'::regnamespace) THEN
    ALTER TABLE {schema}.versioned_refined_rois ADD CONSTRAINT versioned_refined_rois_local_generation_fkey
      FOREIGN KEY (generation_id, project_id, asset_id) REFERENCES {schema}.refinement_generations(id, project_id, asset_id) ON DELETE RESTRICT;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='versioned_refined_rois_import_generation_fkey' AND connamespace='{schema}'::regnamespace) THEN
    ALTER TABLE {schema}.versioned_refined_rois ADD CONSTRAINT versioned_refined_rois_import_generation_fkey
      FOREIGN KEY (import_generation_id, project_id) REFERENCES {schema}.roi_interchange_generations(id, project_id) ON DELETE RESTRICT;
  END IF;
END $$;

CREATE OR REPLACE FUNCTION {schema}.validate_observation_generation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.import_generation_id IS NULL THEN
        IF NOT EXISTS (
            SELECT 1 FROM {schema}.refinement_generations generation
             WHERE generation.id=NEW.generation_id
               AND generation.project_id=NEW.project_id
               AND generation.asset_id=NEW.asset_id
        ) THEN
            RAISE EXCEPTION USING ERRCODE='23503',
                MESSAGE='Local observation generation is unavailable in this project.';
        END IF;
    ELSIF NOT EXISTS (
        SELECT 1 FROM {schema}.roi_interchange_generations generation
         WHERE generation.id=NEW.import_generation_id
           AND generation.project_id=NEW.project_id
    ) THEN
        RAISE EXCEPTION USING ERRCODE='23503',
            MESSAGE='Imported observation generation is unavailable in this project.';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS versioned_refined_rois_generation_integrity
    ON {schema}.versioned_refined_rois;
CREATE CONSTRAINT TRIGGER versioned_refined_rois_generation_integrity
    AFTER INSERT OR UPDATE OF generation_id, import_generation_id, project_id, asset_id
    ON {schema}.versioned_refined_rois
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION {schema}.validate_observation_generation();

CREATE TABLE IF NOT EXISTS {schema}.roi_interchange_items (
    import_id uuid NOT NULL,
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    source_item_id text NOT NULL,
    source_observation_id text,
    source_image_asset_id text NOT NULL,
    source_candidate_mask_asset_id text,
    source_mask_asset_id text,
    observation_id uuid NOT NULL,
    identity_map jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_extensions jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (import_id, source_item_id),
    UNIQUE (import_id, observation_id),
    FOREIGN KEY (import_id, project_id)
      REFERENCES {schema}.roi_interchange_imports(id, project_id) ON DELETE RESTRICT,
    FOREIGN KEY (observation_id, project_id)
      REFERENCES {schema}.versioned_refined_rois(id, project_id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_roi_interchange_items_project_observation
    ON {schema}.roi_interchange_items(project_id, observation_id);

-- Retain every source payload, including historical masks which are not the
-- observation's currently rendered mask.  Blob bytes stay in the configured
-- object store; this table is the immutable source-ID/ref/checksum ledger.
CREATE TABLE IF NOT EXISTS {schema}.roi_interchange_payloads (
    import_id uuid NOT NULL,
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    source_asset_id text NOT NULL,
    payload_ref text NOT NULL,
    payload_sha256 text NOT NULL CHECK (payload_sha256 ~ '^[0-9a-f]{64}$'),
    payload_bytes bigint NOT NULL CHECK (payload_bytes >= 0),
    encoding text NOT NULL,
    media_type text,
    shape jsonb,
    dtype text,
    original_filename text,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    PRIMARY KEY (import_id, source_asset_id),
    FOREIGN KEY (import_id, project_id)
      REFERENCES {schema}.roi_interchange_imports(id, project_id) ON DELETE RESTRICT
);

-- Unknown archive record kinds and future Oracle/Pelagia extension fields are
-- opaque data, not instructions.  Keeping them here makes a later export
-- lossless even when this Pelagia build cannot interpret them.
CREATE TABLE IF NOT EXISTS {schema}.roi_interchange_extension_records (
    import_id uuid NOT NULL,
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    position bigint NOT NULL CHECK (position >= 0),
    record_type text NOT NULL,
    source_id text,
    record jsonb NOT NULL CHECK (jsonb_typeof(record) = 'object'),
    PRIMARY KEY (import_id, position),
    FOREIGN KEY (import_id, project_id)
      REFERENCES {schema}.roi_interchange_imports(id, project_id) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS {schema}.roi_interchange_exports (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    owner_user_id uuid REFERENCES {schema}.users(id) ON DELETE RESTRICT,
    request_id uuid NOT NULL,
    request_digest text NOT NULL,
    selection_id uuid NOT NULL,
    task text NOT NULL CHECK (task IN ('classification', 'mask_refinement')),
    name text NOT NULL,
    require_verified boolean NOT NULL DEFAULT true,
    job_id uuid,
    status text NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued', 'running', 'completed', 'cancelled', 'failed')),
    artifact_path text,
    artifact_sha256 text,
    artifact_size_bytes bigint CHECK (artifact_size_bytes IS NULL OR artifact_size_bytes >= 0),
    report jsonb NOT NULL DEFAULT '{}'::jsonb,
    error text,
    created_at timestamptz NOT NULL DEFAULT now(),
    started_at timestamptz,
    completed_at timestamptz,
    UNIQUE (id, project_id),
    UNIQUE NULLS NOT DISTINCT (project_id, owner_user_id, request_id),
    FOREIGN KEY (selection_id, project_id)
      REFERENCES {schema}.scientific_selections(id, project_id) ON DELETE RESTRICT,
    FOREIGN KEY (job_id, project_id)
      REFERENCES {schema}.processing_jobs(id, project_id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_roi_interchange_imports_project_created
    ON {schema}.roi_interchange_imports(project_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_roi_interchange_exports_project_created
    ON {schema}.roi_interchange_exports(project_id, created_at DESC);

-- Imported scientific rows obey the same finalized-project guard.  Export
-- records are operational and may be created for a finalized project.
DROP TRIGGER IF EXISTS project_assets_open ON {schema}.roi_interchange_imports;
CREATE TRIGGER project_assets_open
    BEFORE INSERT OR UPDATE OR DELETE ON {schema}.roi_interchange_imports
    FOR EACH ROW EXECUTE FUNCTION {schema}.guard_project_assets_open();
DROP TRIGGER IF EXISTS project_assets_open ON {schema}.roi_interchange_generations;
CREATE TRIGGER project_assets_open
    BEFORE INSERT OR UPDATE OR DELETE ON {schema}.roi_interchange_generations
    FOR EACH ROW EXECUTE FUNCTION {schema}.guard_project_assets_open();
DROP TRIGGER IF EXISTS project_assets_open ON {schema}.roi_interchange_items;
CREATE TRIGGER project_assets_open
    BEFORE INSERT OR UPDATE OR DELETE ON {schema}.roi_interchange_items
    FOR EACH ROW EXECUTE FUNCTION {schema}.guard_project_assets_open();
DROP TRIGGER IF EXISTS project_assets_open ON {schema}.roi_interchange_payloads;
CREATE TRIGGER project_assets_open
    BEFORE INSERT OR UPDATE OR DELETE ON {schema}.roi_interchange_payloads
    FOR EACH ROW EXECUTE FUNCTION {schema}.guard_project_assets_open();
DROP TRIGGER IF EXISTS project_assets_open ON {schema}.roi_interchange_extension_records;
CREATE TRIGGER project_assets_open
    BEFORE INSERT OR UPDATE OR DELETE ON {schema}.roi_interchange_extension_records
    FOR EACH ROW EXECUTE FUNCTION {schema}.guard_project_assets_open();
