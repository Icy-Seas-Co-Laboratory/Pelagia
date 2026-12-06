-- Project-wide scientific asset sealing and durable postprocessing products.
-- Human annotation/vocabulary tables are deliberately not guarded: assertions
-- remain revisioned and editable over a sealed scientific population.

CREATE TABLE IF NOT EXISTS {schema}.project_asset_lifecycle (
    project_id uuid PRIMARY KEY REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    revision bigint NOT NULL DEFAULT 0 CHECK (revision >= 0),
    state text NOT NULL DEFAULT 'open'
        CHECK (state IN ('open', 'sealing', 'postprocessing', 'finalized', 'thawing')),
    active_finalization_id uuid,
    updated_at timestamptz NOT NULL DEFAULT NOW()
);

INSERT INTO {schema}.project_asset_lifecycle (project_id)
SELECT id FROM {schema}.projects
ON CONFLICT (project_id) DO NOTHING;

CREATE TABLE IF NOT EXISTS {schema}.project_finalizations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    request_id uuid NOT NULL,
    lifecycle_revision bigint NOT NULL CHECK (lifecycle_revision > 0),
    status text NOT NULL
        CHECK (status IN ('sealing', 'postprocessing', 'ready', 'failed', 'cancelled', 'archived')),
    selection_id uuid REFERENCES {schema}.scientific_selections(id) ON DELETE RESTRICT,
    job_id uuid,
    manifest jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(manifest) = 'object'),
    observation_count bigint NOT NULL DEFAULT 0 CHECK (observation_count >= 0),
    asset_count bigint NOT NULL DEFAULT 0 CHECK (asset_count >= 0),
    evidence_count bigint NOT NULL DEFAULT 0 CHECK (evidence_count >= 0),
    requested_by_user_id text,
    requested_by_username text NOT NULL,
    failure_message text,
    created_at timestamptz NOT NULL DEFAULT NOW(),
    sealed_at timestamptz,
    ready_at timestamptz,
    archived_at timestamptz,
    updated_at timestamptz NOT NULL DEFAULT NOW(),
    UNIQUE (id, project_id),
    UNIQUE (project_id, request_id),
    UNIQUE (project_id, lifecycle_revision),
    FOREIGN KEY (job_id, project_id)
        REFERENCES {schema}.processing_jobs(id, project_id) ON DELETE RESTRICT
);

ALTER TABLE {schema}.project_asset_lifecycle
    DROP CONSTRAINT IF EXISTS project_asset_lifecycle_active_finalization_fkey;
ALTER TABLE {schema}.project_asset_lifecycle
    ADD CONSTRAINT project_asset_lifecycle_active_finalization_fkey
    FOREIGN KEY (active_finalization_id, project_id)
    REFERENCES {schema}.project_finalizations(id, project_id) ON DELETE RESTRICT;

CREATE UNIQUE INDEX IF NOT EXISTS uq_project_finalizations_active
    ON {schema}.project_finalizations (project_id)
    WHERE status IN ('sealing', 'postprocessing', 'ready');

CREATE TABLE IF NOT EXISTS {schema}.project_finalization_observations (
    finalization_id uuid NOT NULL,
    project_id uuid NOT NULL,
    position bigint NOT NULL CHECK (position >= 0),
    observation_id uuid NOT NULL,
    generation_id uuid NOT NULL,
    asset_id uuid NOT NULL,
    scientific_snapshot jsonb NOT NULL CHECK (jsonb_typeof(scientific_snapshot) = 'object'),
    annotation_id uuid,
    annotation_snapshot jsonb,
    created_at timestamptz NOT NULL DEFAULT NOW(),
    PRIMARY KEY (finalization_id, position),
    UNIQUE (finalization_id, observation_id),
    UNIQUE (finalization_id, observation_id, project_id),
    FOREIGN KEY (finalization_id, project_id)
        REFERENCES {schema}.project_finalizations(id, project_id) ON DELETE RESTRICT,
    FOREIGN KEY (observation_id, project_id)
        REFERENCES {schema}.versioned_refined_rois(id, project_id) ON DELETE RESTRICT,
    FOREIGN KEY (generation_id, project_id, asset_id)
        REFERENCES {schema}.refinement_generations(id, project_id, asset_id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_finalization_observations_project_asset
    ON {schema}.project_finalization_observations
    (project_id, finalization_id, asset_id, position);

CREATE UNIQUE INDEX IF NOT EXISTS idx_classification_evidence_id_project
    ON {schema}.classification_evidence (id, project_id);

CREATE TABLE IF NOT EXISTS {schema}.project_finalization_evidence (
    finalization_id uuid NOT NULL,
    project_id uuid NOT NULL,
    observation_id uuid NOT NULL,
    evidence_id uuid NOT NULL,
    inference_run_id uuid NOT NULL,
    evidence_snapshot jsonb NOT NULL CHECK (jsonb_typeof(evidence_snapshot) = 'object'),
    created_at timestamptz NOT NULL DEFAULT NOW(),
    PRIMARY KEY (finalization_id, evidence_id),
    FOREIGN KEY (finalization_id, observation_id, project_id)
        REFERENCES {schema}.project_finalization_observations(
            finalization_id, observation_id, project_id
        )
        ON DELETE RESTRICT,
    FOREIGN KEY (evidence_id, project_id)
        REFERENCES {schema}.classification_evidence(id, project_id) ON DELETE RESTRICT,
    FOREIGN KEY (inference_run_id, project_id)
        REFERENCES {schema}.classification_inference_runs(id, project_id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_finalization_evidence_observation
    ON {schema}.project_finalization_evidence
    (project_id, finalization_id, observation_id, inference_run_id);

CREATE TABLE IF NOT EXISTS {schema}.project_analysis_products (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    finalization_id uuid NOT NULL,
    project_id uuid NOT NULL,
    product_key text NOT NULL CHECK (length(trim(product_key)) BETWEEN 1 AND 128),
    kind text NOT NULL CHECK (kind IN ('geometry_pca', 'embedding_umap_hdbscan')),
    status text NOT NULL CHECK (status IN ('queued', 'working', 'ready', 'unavailable', 'failed', 'archived')),
    manifest jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(manifest) = 'object'),
    point_count bigint NOT NULL DEFAULT 0 CHECK (point_count >= 0),
    created_at timestamptz NOT NULL DEFAULT NOW(),
    completed_at timestamptz,
    archived_at timestamptz,
    UNIQUE (id, project_id),
    UNIQUE (id, finalization_id, project_id),
    UNIQUE (finalization_id, product_key),
    FOREIGN KEY (finalization_id, project_id)
        REFERENCES {schema}.project_finalizations(id, project_id) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS {schema}.project_analysis_points (
    product_id uuid NOT NULL,
    finalization_id uuid NOT NULL,
    project_id uuid NOT NULL,
    observation_id uuid NOT NULL,
    coordinates double precision[] NOT NULL,
    cluster_label integer,
    membership_strength double precision,
    created_at timestamptz NOT NULL DEFAULT NOW(),
    PRIMARY KEY (product_id, observation_id),
    FOREIGN KEY (product_id, finalization_id, project_id)
        REFERENCES {schema}.project_analysis_products(
            id, finalization_id, project_id
        ) ON DELETE RESTRICT,
    FOREIGN KEY (finalization_id, observation_id, project_id)
        REFERENCES {schema}.project_finalization_observations(
            finalization_id, observation_id, project_id
        )
        ON DELETE RESTRICT,
    CHECK (cardinality(coordinates) > 0),
    CHECK (membership_strength IS NULL OR (membership_strength >= 0.0 AND membership_strength <= 1.0))
);

CREATE INDEX IF NOT EXISTS idx_project_analysis_points_finalization
    ON {schema}.project_analysis_points
    (project_id, finalization_id, product_id, observation_id);

CREATE OR REPLACE FUNCTION {schema}.create_project_asset_lifecycle()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO {schema}.project_asset_lifecycle (project_id) VALUES (NEW.id)
    ON CONFLICT (project_id) DO NOTHING;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS project_asset_lifecycle_create ON {schema}.projects;
CREATE TRIGGER project_asset_lifecycle_create
    AFTER INSERT ON {schema}.projects
    FOR EACH ROW EXECUTE FUNCTION {schema}.create_project_asset_lifecycle();

CREATE OR REPLACE FUNCTION {schema}.guard_project_assets_open()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    target_project uuid;
    prior_project uuid;
    lifecycle_state text;
BEGIN
    target_project := CASE WHEN TG_OP = 'DELETE' THEN OLD.project_id ELSE NEW.project_id END;
    IF TG_OP = 'UPDATE' AND OLD.project_id IS DISTINCT FROM NEW.project_id THEN
        prior_project := OLD.project_id;
        SELECT state INTO lifecycle_state
          FROM {schema}.project_asset_lifecycle
         WHERE project_id = prior_project
         FOR SHARE;
        IF lifecycle_state IS DISTINCT FROM 'open' THEN
            RAISE EXCEPTION USING
                ERRCODE = '55000',
                MESSAGE = 'Project assets are finalized or changing lifecycle; thaw them before moving scientific data.';
        END IF;
    END IF;
    SELECT state INTO lifecycle_state
      FROM {schema}.project_asset_lifecycle
     WHERE project_id = target_project
     FOR SHARE;
    IF lifecycle_state IS DISTINCT FROM 'open' THEN
        RAISE EXCEPTION USING
            ERRCODE = '55000',
            MESSAGE = 'Project assets are finalized or changing lifecycle; thaw them before scientific processing changes.';
    END IF;
    RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END;
$$;

CREATE OR REPLACE FUNCTION {schema}.guard_project_processing_job()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    lifecycle_state text;
    allowed_stage boolean;
    becoming_active boolean;
BEGIN
    allowed_stage := NEW.stage::text IN (
        'feature_space_analysis', 'export_bundle', 'registry_export',
        'storage_reencode', 'interchange_create'
    );
    becoming_active := NEW.status::text IN ('queued', 'leased', 'working', 'paused')
        AND (TG_OP = 'INSERT' OR OLD.status::text NOT IN ('queued', 'leased', 'working', 'paused'));
    IF allowed_stage OR NOT becoming_active THEN
        RETURN NEW;
    END IF;
    SELECT state INTO lifecycle_state
      FROM {schema}.project_asset_lifecycle
     WHERE project_id = NEW.project_id
     FOR SHARE;
    IF lifecycle_state IS DISTINCT FROM 'open' THEN
        RAISE EXCEPTION USING
            ERRCODE = '55000',
            MESSAGE = 'Project assets are finalized or changing lifecycle; thaw them before queueing scientific processing.';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS processing_jobs_project_assets_open ON {schema}.processing_jobs;
CREATE TRIGGER processing_jobs_project_assets_open
    BEFORE INSERT OR UPDATE OF status ON {schema}.processing_jobs
    FOR EACH ROW EXECUTE FUNCTION {schema}.guard_project_processing_job();

DO $$
DECLARE
    guarded_table text;
BEGIN
    FOREACH guarded_table IN ARRAY ARRAY[
        'runs', 'raw_assets', 'processing_runs', 'processing_run_targets',
        'refinement_generations', 'refinement_run_results',
        'refinement_generation_inputs', 'versioned_refined_rois',
        'preferred_refinement_revisions', 'processing_recipe_checkpoints',
        'processing_recipe_products', 'classification_inference_runs',
        'classification_inference_batches', 'classification_inference_batch_items',
        'classification_evidence', 'clustering_evidence', 'embedding_evidence',
        'roi_continuity_runs', 'recipe_analysis_reuse_index',
        'recipe_analysis_reuse_consumers',
        'recipe_observation_projection_checkpoints'
    ] LOOP
        IF to_regclass('{schema}.' || guarded_table) IS NOT NULL THEN
            EXECUTE format('DROP TRIGGER IF EXISTS project_assets_open ON {schema}.%I', guarded_table);
            EXECUTE format(
                'CREATE TRIGGER project_assets_open BEFORE INSERT OR UPDATE OR DELETE ON {schema}.%I '
                'FOR EACH ROW EXECUTE FUNCTION {schema}.guard_project_assets_open()',
                guarded_table
            );
        END IF;
    END LOOP;
END $$;

-- Legacy frame/ROI products predate project_id on every row. Resolve their
-- owning project through the immutable parent chain, then take the same shared
-- lifecycle lock as project-keyed writers. This keeps v1/CLI workers inside the
-- seal boundary without changing their public contracts.
CREATE OR REPLACE FUNCTION {schema}.guard_legacy_project_assets_open()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    target_id uuid;
    prior_id uuid;
    target_project uuid;
    prior_project uuid;
    lifecycle_state text;
BEGIN
    IF TG_TABLE_NAME = 'frames' THEN
        target_id := CASE WHEN TG_OP = 'DELETE' THEN OLD.run_id ELSE NEW.run_id END;
        SELECT project_id INTO target_project FROM {schema}.runs WHERE id = target_id;
        IF TG_OP = 'UPDATE' AND OLD.run_id IS DISTINCT FROM NEW.run_id THEN
            prior_id := OLD.run_id;
            SELECT project_id INTO prior_project FROM {schema}.runs WHERE id = prior_id;
        END IF;
    ELSIF TG_TABLE_NAME IN ('detection_candidate', 'detections_refined') THEN
        target_id := CASE WHEN TG_OP = 'DELETE' THEN OLD.run_id ELSE NEW.run_id END;
        SELECT project_id INTO target_project FROM {schema}.runs WHERE id = target_id;
        IF TG_OP = 'UPDATE' AND OLD.run_id IS DISTINCT FROM NEW.run_id THEN
            prior_id := OLD.run_id;
            SELECT project_id INTO prior_project FROM {schema}.runs WHERE id = prior_id;
        END IF;
    ELSIF TG_TABLE_NAME = 'classification_results' THEN
        target_id := CASE WHEN TG_OP = 'DELETE' THEN OLD.detection_id ELSE NEW.detection_id END;
        SELECT asset.project_id INTO target_project
          FROM {schema}.detection_candidate detection
          JOIN {schema}.frames frame ON frame.id = detection.frame_id
          JOIN {schema}.raw_assets asset ON asset.id = frame.asset_id
         WHERE detection.id = target_id;
        IF TG_OP = 'UPDATE' AND OLD.detection_id IS DISTINCT FROM NEW.detection_id THEN
            prior_id := OLD.detection_id;
            SELECT asset.project_id INTO prior_project
              FROM {schema}.detection_candidate detection
              JOIN {schema}.frames frame ON frame.id = detection.frame_id
              JOIN {schema}.raw_assets asset ON asset.id = frame.asset_id
             WHERE detection.id = prior_id;
        END IF;
    ELSIF TG_TABLE_NAME = 'classification_evidence_neighbors' THEN
        target_id := CASE WHEN TG_OP = 'DELETE' THEN OLD.evidence_id ELSE NEW.evidence_id END;
        SELECT project_id INTO target_project
          FROM {schema}.classification_evidence WHERE id = target_id;
        IF TG_OP = 'UPDATE' AND OLD.evidence_id IS DISTINCT FROM NEW.evidence_id THEN
            prior_id := OLD.evidence_id;
            SELECT project_id INTO prior_project
              FROM {schema}.classification_evidence WHERE id = prior_id;
        END IF;
    ELSIF TG_TABLE_NAME IN ('roi_continuity_assemblies', 'roi_continuity_links') THEN
        target_id := CASE WHEN TG_OP = 'DELETE' THEN OLD.continuity_run_id ELSE NEW.continuity_run_id END;
        SELECT project_id INTO target_project
          FROM {schema}.roi_continuity_runs WHERE id = target_id;
        IF TG_OP = 'UPDATE' AND OLD.continuity_run_id IS DISTINCT FROM NEW.continuity_run_id THEN
            prior_id := OLD.continuity_run_id;
            SELECT project_id INTO prior_project
              FROM {schema}.roi_continuity_runs WHERE id = prior_id;
        END IF;
    END IF;
    -- PostgreSQL cascading deletes may run after the guarded parent is no
    -- longer query-visible. In that case the parent trigger already acquired
    -- the lifecycle lock and authorized the delete.
    IF target_project IS NULL AND TG_OP = 'DELETE' THEN
        RETURN OLD;
    ELSIF target_project IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '23503',
            MESSAGE = 'Cannot resolve the project owning this scientific product.';
    END IF;
    IF prior_project IS NOT NULL THEN
        SELECT state INTO lifecycle_state
          FROM {schema}.project_asset_lifecycle
         WHERE project_id = prior_project
         FOR SHARE;
        IF lifecycle_state IS DISTINCT FROM 'open' THEN
            RAISE EXCEPTION USING ERRCODE = '55000',
                MESSAGE = 'Project assets are finalized or changing lifecycle; thaw them before moving scientific data.';
        END IF;
    END IF;
    SELECT state INTO lifecycle_state
      FROM {schema}.project_asset_lifecycle
     WHERE project_id = target_project
     FOR SHARE;
    IF lifecycle_state IS DISTINCT FROM 'open' THEN
        RAISE EXCEPTION USING ERRCODE = '55000',
            MESSAGE = 'Project assets are finalized or changing lifecycle; thaw them before scientific processing changes.';
    END IF;
    RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END;
$$;

DO $$
DECLARE
    guarded_table text;
BEGIN
    FOREACH guarded_table IN ARRAY ARRAY[
        'frames', 'detection_candidate', 'detections_refined', 'classification_results',
        'classification_evidence_neighbors', 'roi_continuity_assemblies',
        'roi_continuity_links'
    ] LOOP
        IF to_regclass('{schema}.' || guarded_table) IS NOT NULL THEN
            EXECUTE format('DROP TRIGGER IF EXISTS project_assets_open_legacy ON {schema}.%I', guarded_table);
            EXECUTE format(
                'CREATE TRIGGER project_assets_open_legacy BEFORE INSERT OR UPDATE OR DELETE ON {schema}.%I '
                'FOR EACH ROW EXECUTE FUNCTION {schema}.guard_legacy_project_assets_open()',
                guarded_table
            );
        END IF;
    END LOOP;
END $$;

CREATE OR REPLACE FUNCTION {schema}.reject_finalization_product_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'finalization membership and analysis points are immutable';
END;
$$;

DROP TRIGGER IF EXISTS finalization_observations_immutable ON {schema}.project_finalization_observations;
CREATE TRIGGER finalization_observations_immutable
    BEFORE UPDATE OR DELETE ON {schema}.project_finalization_observations
    FOR EACH ROW EXECUTE FUNCTION {schema}.reject_finalization_product_mutation();
DROP TRIGGER IF EXISTS finalization_evidence_immutable ON {schema}.project_finalization_evidence;
CREATE TRIGGER finalization_evidence_immutable
    BEFORE UPDATE OR DELETE ON {schema}.project_finalization_evidence
    FOR EACH ROW EXECUTE FUNCTION {schema}.reject_finalization_product_mutation();
DROP TRIGGER IF EXISTS analysis_points_immutable ON {schema}.project_analysis_points;
CREATE TRIGGER analysis_points_immutable
    BEFORE UPDATE OR DELETE ON {schema}.project_analysis_points
    FOR EACH ROW EXECUTE FUNCTION {schema}.reject_finalization_product_mutation();
