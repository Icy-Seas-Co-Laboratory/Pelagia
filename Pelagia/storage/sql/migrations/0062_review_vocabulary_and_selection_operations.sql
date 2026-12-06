-- Controlled Review vocabulary/tag assertions and durable selection operations.
-- These records are additive: legacy notes and labels remain authoritative history.

CREATE TABLE IF NOT EXISTS {schema}.project_vocabulary_revisions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    parent_id uuid REFERENCES {schema}.project_vocabulary_revisions(id) ON DELETE RESTRICT,
    source_key text,
    name text NOT NULL,
    state text NOT NULL CHECK (state IN ('draft', 'published', 'deprecated')),
    revision integer NOT NULL,
    manifest jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_by_user_id uuid REFERENCES {schema}.users(id) ON DELETE RESTRICT,
    created_by_username text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    published_at timestamptz,
    UNIQUE (project_id, revision)
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_project_vocabulary_one_published
    ON {schema}.project_vocabulary_revisions(project_id) WHERE state = 'published';

CREATE TABLE IF NOT EXISTS {schema}.vocabulary_concepts (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    vocabulary_revision_id uuid NOT NULL REFERENCES {schema}.project_vocabulary_revisions(id) ON DELETE RESTRICT,
    stable_concept_id text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('taxonomy', 'target_tag', 'image_tag')),
    name text NOT NULL,
    display_name text,
    parent_concept_id uuid REFERENCES {schema}.vocabulary_concepts(id) ON DELETE RESTRICT,
    selectable boolean NOT NULL DEFAULT true,
    exclusive_within_parent boolean NOT NULL DEFAULT false,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    deprecated_at timestamptz,
    UNIQUE (vocabulary_revision_id, stable_concept_id),
    UNIQUE (id, project_id)
);

CREATE INDEX IF NOT EXISTS idx_vocabulary_concepts_project_revision_kind
    ON {schema}.vocabulary_concepts(project_id, vocabulary_revision_id, kind, display_name, name);

CREATE TABLE IF NOT EXISTS {schema}.observation_tag_assertions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    versioned_observation_id uuid NOT NULL,
    concept_id uuid NOT NULL,
    actor_user_id uuid REFERENCES {schema}.users(id) ON DELETE RESTRICT,
    actor_username text NOT NULL,
    parent_assertion_id uuid REFERENCES {schema}.observation_tag_assertions(id) ON DELETE RESTRICT,
    operation_id uuid,
    is_current boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (id, project_id),
    FOREIGN KEY (versioned_observation_id, project_id)
      REFERENCES {schema}.versioned_refined_rois(id, project_id) ON DELETE RESTRICT,
    FOREIGN KEY (concept_id, project_id)
      REFERENCES {schema}.vocabulary_concepts(id, project_id) ON DELETE RESTRICT
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_observation_tag_current
    ON {schema}.observation_tag_assertions(project_id, versioned_observation_id, concept_id)
    WHERE is_current;
CREATE INDEX IF NOT EXISTS idx_observation_tag_history
    ON {schema}.observation_tag_assertions(project_id, versioned_observation_id, created_at DESC, id DESC);

-- Review decision is a distinct human assertion from the classification label.
CREATE TABLE IF NOT EXISTS {schema}.observation_review_assertions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    versioned_observation_id uuid NOT NULL,
    actor_user_id uuid REFERENCES {schema}.users(id) ON DELETE RESTRICT,
    actor_username text NOT NULL,
    status text NOT NULL CHECK (status IN ('verified', 'rejected', 'needs_review')),
    parent_review_id uuid REFERENCES {schema}.observation_review_assertions(id) ON DELETE RESTRICT,
    is_current boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (id, project_id),
    FOREIGN KEY (versioned_observation_id, project_id)
      REFERENCES {schema}.versioned_refined_rois(id, project_id) ON DELETE RESTRICT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_observation_review_current
    ON {schema}.observation_review_assertions(project_id, versioned_observation_id) WHERE is_current;

ALTER TABLE {schema}.scientific_selection_observations
    ADD COLUMN IF NOT EXISTS review_id uuid,
    ADD COLUMN IF NOT EXISTS review_snapshot jsonb,
    ADD COLUMN IF NOT EXISTS tag_assertion_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS tag_assertion_snapshots jsonb NOT NULL DEFAULT '[]'::jsonb;

ALTER TABLE {schema}.scientific_selections
    ADD COLUMN IF NOT EXISTS provenance_snapshot jsonb NOT NULL DEFAULT '{}'::jsonb;

CREATE TABLE IF NOT EXISTS {schema}.selection_operations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    selection_id uuid NOT NULL,
    request_id uuid NOT NULL,
    kind text NOT NULL CHECK (kind IN ('assign_label', 'add_tags', 'remove_tags', 'set_review_status', 'undo')),
    request jsonb NOT NULL,
    request_digest text NOT NULL,
    source_operation_id uuid REFERENCES {schema}.selection_operations(id) ON DELETE RESTRICT,
    job_id uuid,
    status text NOT NULL CHECK (status IN ('queued', 'running', 'completed', 'cancelled', 'failed')),
    total_count bigint NOT NULL DEFAULT 0,
    processed_count bigint NOT NULL DEFAULT 0,
    applied_count bigint NOT NULL DEFAULT 0,
    conflict_count bigint NOT NULL DEFAULT 0,
    failed_count bigint NOT NULL DEFAULT 0,
    created_by_user_id uuid REFERENCES {schema}.users(id) ON DELETE RESTRICT,
    created_by_username text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    started_at timestamptz,
    completed_at timestamptz,
    UNIQUE (project_id, request_id),
    FOREIGN KEY (selection_id, project_id)
      REFERENCES {schema}.scientific_selections(id, project_id) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS {schema}.selection_operation_results (
    operation_id uuid NOT NULL REFERENCES {schema}.selection_operations(id) ON DELETE RESTRICT,
    position bigint NOT NULL,
    observation_id uuid NOT NULL,
    status text NOT NULL CHECK (status IN ('applied', 'unchanged', 'conflict', 'failed', 'undone')),
    detail jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (operation_id, position)
);

CREATE INDEX IF NOT EXISTS idx_selection_operations_project_status
    ON {schema}.selection_operations(project_id, status, created_at DESC);

CREATE TABLE IF NOT EXISTS {schema}.scientific_selection_freeze_requests (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    owner_user_id uuid REFERENCES {schema}.users(id) ON DELETE RESTRICT,
    request_id uuid NOT NULL,
    request jsonb NOT NULL,
    request_digest text NOT NULL,
    status text NOT NULL CHECK (status IN ('queued', 'running', 'completed', 'cancelled', 'failed')),
    selection_id uuid REFERENCES {schema}.scientific_selections(id) ON DELETE RESTRICT,
    job_id uuid,
    backend_pid integer,
    backend_started_at timestamptz,
    backend_application_name text,
    error text,
    created_at timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz,
    UNIQUE NULLS NOT DISTINCT (project_id, owner_user_id, request_id),
    CHECK (
        (backend_pid IS NULL AND backend_started_at IS NULL AND backend_application_name IS NULL)
        OR
        (backend_pid IS NOT NULL AND backend_started_at IS NOT NULL AND backend_application_name IS NOT NULL)
    )
);

-- Review queues exact frozen-selection geometry exports through the existing
-- durable export worker. The JSON request keys are part of the persisted API
-- contract and provide cross-process idempotency without another artifact table.
CREATE UNIQUE INDEX IF NOT EXISTS idx_selection_geometry_export_request
    ON {schema}.export_artifacts (
        project_id,
        (request ->> 'selection_owner_key'),
        (request ->> 'request_id')
    )
    WHERE request ->> 'kind' = 'frozen_selection_geometry';
