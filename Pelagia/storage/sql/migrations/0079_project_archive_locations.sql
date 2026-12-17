-- Keep logical archives and their physical copies in the operational catalog.
-- Individual scientific UUIDs live in a rebuildable SQLite search index.
CREATE TABLE IF NOT EXISTS {schema}.project_archives (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    catalog_sha256 text NOT NULL CHECK (catalog_sha256 ~ '^[a-f0-9]{64}$'),
    exported_at timestamptz NOT NULL,
    registered_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS project_archives_project
    ON {schema}.project_archives(project_id, exported_at, id);

CREATE TABLE IF NOT EXISTS {schema}.project_archive_locations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    archive_id uuid NOT NULL REFERENCES {schema}.project_archives(id) ON DELETE RESTRICT,
    locator text NOT NULL UNIQUE,
    artifact_kind text NOT NULL DEFAULT 'file' CHECK (artifact_kind IN ('file','directory')),
    artifact_sha256 text NOT NULL CHECK (artifact_sha256 ~ '^[a-f0-9]{64}$'),
    availability text NOT NULL DEFAULT 'unknown' CHECK (availability IN ('unknown','available','offline')),
    checked_at timestamptz,
    registered_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS project_archive_locations_archive
    ON {schema}.project_archive_locations(archive_id, id);
