-- Freeze the complete observation history by transaction visibility, not by
-- actor-controlled scientific timestamps. Payload bytes remain content-addressed.

ALTER TABLE {schema}.scientific_selection_observations
    ADD COLUMN IF NOT EXISTS history_snapshot_version text,
    ADD COLUMN IF NOT EXISTS payload_snapshot jsonb;

DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='scientific_selection_observations_history_unique' AND connamespace='{schema}'::regnamespace) THEN
    ALTER TABLE {schema}.scientific_selection_observations ADD CONSTRAINT scientific_selection_observations_history_unique UNIQUE (selection_id, project_id, observation_id);
  END IF;
END $$;

CREATE TABLE IF NOT EXISTS {schema}.scientific_selection_observation_history (
    selection_id uuid NOT NULL,
    project_id uuid NOT NULL,
    observation_id uuid NOT NULL,
    kind text NOT NULL CHECK (kind IN ('annotation', 'review', 'tag', 'evidence')),
    position bigint NOT NULL CHECK (position >= 0),
    record_id uuid NOT NULL,
    record_snapshot jsonb NOT NULL CHECK (jsonb_typeof(record_snapshot)='object'),
    PRIMARY KEY (selection_id, observation_id, kind, position),
    UNIQUE (selection_id, observation_id, kind, record_id),
    FOREIGN KEY (selection_id, project_id, observation_id)
      REFERENCES {schema}.scientific_selection_observations(selection_id, project_id, observation_id)
      ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_selection_observation_history_export
    ON {schema}.scientific_selection_observation_history(selection_id, project_id, observation_id, kind, position);

DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='roi_interchange_extension_records_project_unique' AND connamespace='{schema}'::regnamespace) THEN
    ALTER TABLE {schema}.roi_interchange_extension_records ADD CONSTRAINT roi_interchange_extension_records_project_unique UNIQUE (import_id, project_id, position);
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='roi_interchange_payloads_project_unique' AND connamespace='{schema}'::regnamespace) THEN
    ALTER TABLE {schema}.roi_interchange_payloads ADD CONSTRAINT roi_interchange_payloads_project_unique UNIQUE (import_id, project_id, source_asset_id);
  END IF;
END $$;

ALTER TABLE {schema}.roi_interchange_extension_records
    ADD COLUMN IF NOT EXISTS source_item_id text,
    ADD COLUMN IF NOT EXISTS graph_scope text NOT NULL DEFAULT 'opaque_unscoped'
      CHECK (graph_scope IN ('item','dataset','opaque_unscoped'));

ALTER TABLE {schema}.roi_interchange_generations
    ADD COLUMN IF NOT EXISTS extension_stage_count bigint,
    ADD COLUMN IF NOT EXISTS extension_stage_digest text,
    ADD COLUMN IF NOT EXISTS extension_staged_at timestamptz;

CREATE OR REPLACE FUNCTION {schema}.guard_staged_interchange_ledger()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE target_import uuid;
BEGIN
  target_import := CASE WHEN TG_OP='DELETE' THEN OLD.import_id ELSE NEW.import_id END;
  IF EXISTS (SELECT 1 FROM {schema}.roi_interchange_generations
             WHERE import_id=target_import AND extension_staged_at IS NOT NULL) THEN
    IF TG_OP='INSERT' AND TG_TABLE_NAME='roi_interchange_extension_records' AND EXISTS (
      SELECT 1 FROM {schema}.roi_interchange_extension_records existing
      WHERE existing.import_id=NEW.import_id AND existing.position=NEW.position
        AND to_jsonb(existing)=to_jsonb(NEW)) THEN RETURN NULL; END IF;
    IF TG_OP='INSERT' AND TG_TABLE_NAME='roi_interchange_payloads' AND EXISTS (
      SELECT 1 FROM {schema}.roi_interchange_payloads existing
      WHERE existing.import_id=NEW.import_id AND existing.source_asset_id=NEW.source_asset_id
        AND to_jsonb(existing)=to_jsonb(NEW)) THEN RETURN NULL; END IF;
    RAISE EXCEPTION 'Staged ROI interchange ledger is immutable.' USING ERRCODE='55000';
  END IF;
  IF TG_OP='DELETE' THEN RETURN OLD; END IF;
  RETURN NEW;
END; $$;
DROP TRIGGER IF EXISTS roi_interchange_extension_records_staged_immutable ON {schema}.roi_interchange_extension_records;
CREATE TRIGGER roi_interchange_extension_records_staged_immutable BEFORE INSERT OR UPDATE OR DELETE ON {schema}.roi_interchange_extension_records
FOR EACH ROW EXECUTE FUNCTION {schema}.guard_staged_interchange_ledger();
DROP TRIGGER IF EXISTS roi_interchange_payloads_staged_immutable ON {schema}.roi_interchange_payloads;
CREATE TRIGGER roi_interchange_payloads_staged_immutable BEFORE INSERT OR UPDATE OR DELETE ON {schema}.roi_interchange_payloads
FOR EACH ROW EXECUTE FUNCTION {schema}.guard_staged_interchange_ledger();
ALTER TABLE {schema}.roi_interchange_payloads
    ADD COLUMN IF NOT EXISTS source_item_id text,
    ADD COLUMN IF NOT EXISTS graph_scope text NOT NULL DEFAULT 'opaque_unscoped'
      CHECK (graph_scope IN ('item','dataset','opaque_unscoped'));

CREATE TABLE IF NOT EXISTS {schema}.scientific_selection_source_extension_records (
    selection_id uuid NOT NULL,
    project_id uuid NOT NULL,
    import_id uuid NOT NULL,
    position bigint NOT NULL,
    record_sha256 text NOT NULL CHECK (record_sha256 ~ '^[0-9a-f]{64}$'),
    PRIMARY KEY (selection_id, import_id, position),
    FOREIGN KEY (selection_id, project_id)
      REFERENCES {schema}.scientific_selections(id, project_id) ON DELETE RESTRICT,
    FOREIGN KEY (import_id, project_id, position)
      REFERENCES {schema}.roi_interchange_extension_records(import_id, project_id, position) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS {schema}.scientific_selection_source_payloads (
    selection_id uuid NOT NULL,
    project_id uuid NOT NULL,
    import_id uuid NOT NULL,
    source_asset_id text NOT NULL,
    payload_sha256 text NOT NULL CHECK (payload_sha256 ~ '^[0-9a-f]{64}$'),
    PRIMARY KEY (selection_id, import_id, source_asset_id),
    FOREIGN KEY (selection_id, project_id)
      REFERENCES {schema}.scientific_selections(id, project_id) ON DELETE RESTRICT,
    FOREIGN KEY (import_id, project_id, source_asset_id)
      REFERENCES {schema}.roi_interchange_payloads(import_id, project_id, source_asset_id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_selection_source_extension_records_project
    ON {schema}.scientific_selection_source_extension_records(project_id, selection_id, import_id);
CREATE INDEX IF NOT EXISTS idx_selection_source_payloads_project
    ON {schema}.scientific_selection_source_payloads(project_id, selection_id, import_id);
