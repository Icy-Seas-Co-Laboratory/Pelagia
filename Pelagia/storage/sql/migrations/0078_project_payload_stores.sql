-- Endpoint identity is persistent; credentials stay in service configuration.
CREATE TABLE IF NOT EXISTS {schema}.project_payload_stores (
    project_id uuid PRIMARY KEY REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    endpoint text NOT NULL UNIQUE,
    marker_key text NOT NULL,
    ready boolean NOT NULL DEFAULT false
);

-- These tables checkpoint the one-time, deployment-wide migration. Ownership
-- rows survive a restart even after a verified source object has been deleted.
CREATE TABLE IF NOT EXISTS {schema}.project_payload_migration (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    cold_endpoint text NOT NULL,
    hot_endpoint text NOT NULL,
    release_source boolean NOT NULL,
    source_markers jsonb NOT NULL DEFAULT '{}'::jsonb,
    inventory_ready boolean NOT NULL DEFAULT false,
    verified_objects bigint,
    completed_at timestamptz
);

CREATE TABLE IF NOT EXISTS {schema}.project_payload_migration_objects (
    object_key text PRIMARY KEY,
    segment_order bigint,
    verified boolean NOT NULL DEFAULT false,
    released boolean NOT NULL DEFAULT false
);

CREATE TABLE IF NOT EXISTS {schema}.project_payload_migration_refs (
    object_key text NOT NULL REFERENCES {schema}.project_payload_migration_objects(object_key) DEFERRABLE INITIALLY DEFERRED,
    project_id uuid NOT NULL REFERENCES {schema}.project_payload_stores(project_id),
    PRIMARY KEY (object_key, project_id)
);

CREATE INDEX IF NOT EXISTS project_payload_migration_pending
    ON {schema}.project_payload_migration_objects (segment_order, object_key) WHERE NOT verified;
CREATE INDEX IF NOT EXISTS project_payload_migration_unreleased
    ON {schema}.project_payload_migration_objects (object_key) WHERE verified AND NOT released;
