-- Exact project-local source duplicate detection must remain bounded as a
-- project accumulates registrations. This is deliberately non-unique: older
-- records may already contain duplicate checksums and must remain readable.
CREATE INDEX IF NOT EXISTS idx_raw_assets_project_checksum_id
    ON {schema}.raw_assets (project_id, checksum, id);
