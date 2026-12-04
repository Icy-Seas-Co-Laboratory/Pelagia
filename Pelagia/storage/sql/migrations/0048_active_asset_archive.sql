-- Keep active asset populations scalable while archive state remains reversible
-- and colocated with the source registration's provenance metadata.
CREATE INDEX IF NOT EXISTS idx_{schema}_raw_assets_active_project_keyset
    ON {schema}.raw_assets (project_id, id)
    WHERE NOT (metadata ? 'asset_archive');

CREATE INDEX IF NOT EXISTS idx_{schema}_raw_assets_archived_project_keyset
    ON {schema}.raw_assets (project_id, id)
    WHERE metadata ? 'asset_archive';
