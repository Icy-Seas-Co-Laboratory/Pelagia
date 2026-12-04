-- Durable, immutable frozen membership for scientific observation operations.

CREATE TABLE IF NOT EXISTS {schema}.scientific_selections (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    -- Auth-disabled development mode has no durable user row.  A NULL owner is
    -- deliberately scoped to that configured project's shared dev principal.
    owner_user_id uuid REFERENCES {schema}.users(id) ON DELETE RESTRICT,
    request_id uuid NOT NULL,
    entity_type text NOT NULL CHECK (entity_type = 'observation'),
    scope jsonb NOT NULL,
    requested_excluded_observation_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
    requested_exclusion_count integer NOT NULL DEFAULT 0 CHECK (requested_exclusion_count >= 0),
    scope_digest text NOT NULL,
    selection_mode text NOT NULL CHECK (selection_mode IN ('matching', 'explicit')),
    member_count bigint NOT NULL DEFAULT 0 CHECK (member_count >= 0),
    created_at timestamptz NOT NULL DEFAULT NOW(),
    UNIQUE NULLS NOT DISTINCT (project_id, owner_user_id, request_id)
);

CREATE TABLE IF NOT EXISTS {schema}.scientific_selection_observations (
    selection_id uuid NOT NULL,
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    position bigint NOT NULL CHECK (position >= 0),
    observation_id uuid NOT NULL,
    generation_id uuid NOT NULL,
    annotation_id uuid,
    annotation_snapshot jsonb,
    PRIMARY KEY (selection_id, observation_id),
    UNIQUE (selection_id, position)
);

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'scientific_selections_id_project_unique'
                   AND connamespace = '{schema}'::regnamespace) THEN
        ALTER TABLE {schema}.scientific_selections
            ADD CONSTRAINT scientific_selections_id_project_unique UNIQUE (id, project_id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'versioned_refined_rois_id_project_generation_unique'
                   AND connamespace = '{schema}'::regnamespace) THEN
        ALTER TABLE {schema}.versioned_refined_rois
            ADD CONSTRAINT versioned_refined_rois_id_project_generation_unique UNIQUE (id, project_id, generation_id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'roi_label_annotations_id_project_unique'
                   AND connamespace = '{schema}'::regnamespace) THEN
        ALTER TABLE {schema}.roi_label_annotations
            ADD CONSTRAINT roi_label_annotations_id_project_unique UNIQUE (id, project_id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'scientific_selection_membership_selection_fkey'
                   AND connamespace = '{schema}'::regnamespace) THEN
        ALTER TABLE {schema}.scientific_selection_observations
            ADD CONSTRAINT scientific_selection_membership_selection_fkey
            FOREIGN KEY (selection_id, project_id)
            REFERENCES {schema}.scientific_selections(id, project_id) ON DELETE RESTRICT;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'scientific_selection_membership_observation_fkey'
                   AND connamespace = '{schema}'::regnamespace) THEN
        ALTER TABLE {schema}.scientific_selection_observations
            ADD CONSTRAINT scientific_selection_membership_observation_fkey
            FOREIGN KEY (observation_id, project_id, generation_id)
            REFERENCES {schema}.versioned_refined_rois(id, project_id, generation_id) ON DELETE RESTRICT;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'scientific_selection_membership_annotation_fkey'
                   AND connamespace = '{schema}'::regnamespace) THEN
        ALTER TABLE {schema}.scientific_selection_observations
            ADD CONSTRAINT scientific_selection_membership_annotation_fkey
            FOREIGN KEY (annotation_id, project_id)
            REFERENCES {schema}.roi_label_annotations(id, project_id) ON DELETE RESTRICT;
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_scientific_selections_owner
    ON {schema}.scientific_selections(project_id, owner_user_id, created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_scientific_selection_observations_page
    ON {schema}.scientific_selection_observations(selection_id, position);
