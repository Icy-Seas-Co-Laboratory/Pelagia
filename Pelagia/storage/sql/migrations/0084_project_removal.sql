-- Keep removal progress and audit evidence outside the project being removed.
CREATE TABLE IF NOT EXISTS {schema}.project_removal_operations (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL UNIQUE,
    project_key text NOT NULL,
    mode text NOT NULL CHECK (mode IN ('delete', 'detach')),
    archive_id uuid,
    actor_id text NOT NULL,
    reason text NOT NULL,
    status text NOT NULL DEFAULT 'deleting' CHECK (status IN ('deleting', 'complete')),
    phase integer NOT NULL DEFAULT 0 CHECK (phase >= 0),
    table_order jsonb NOT NULL,
    deleted_rows jsonb NOT NULL DEFAULT jsonb_build_object(),
    new_payload_candidates bigint NOT NULL DEFAULT 0,
    store_endpoint text,
    store_marker text,
    started_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((mode = 'detach') = (archive_id IS NOT NULL)),
    CHECK ((store_endpoint IS NULL) = (store_marker IS NULL))
);

CREATE OR REPLACE FUNCTION {schema}.project_removal_authorized(target uuid)
RETURNS boolean LANGUAGE sql STABLE AS $$
    SELECT COALESCE(current_setting('pelagia.remove_project', true) = target::text, false)
        AND EXISTS (
            SELECT 1 FROM {schema}.project_removal_operations operation
            JOIN {schema}.projects project ON project.id = operation.project_id
            WHERE operation.project_id = target AND operation.status = 'deleting'
              AND NOT project.is_active
        );
$$;

CREATE OR REPLACE FUNCTION {schema}.guard_project_removal_state()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM {schema}.project_removal_operations operation WHERE operation.project_id=OLD.id)
       AND NOT {schema}.project_removal_authorized(OLD.id) THEN
        RAISE EXCEPTION 'Project is being removed or has been detached.'
            USING ERRCODE='55000';
    END IF;
    RETURN CASE WHEN TG_OP='DELETE' THEN OLD ELSE NEW END;
END;
$$;
DROP TRIGGER IF EXISTS project_removal_state ON {schema}.projects;
CREATE TRIGGER project_removal_state BEFORE UPDATE OR DELETE ON {schema}.projects
    FOR EACH ROW EXECUTE FUNCTION {schema}.guard_project_removal_state();

-- These immutable records may be removed only by the fenced project operation.
-- Their normal UPDATE and DELETE behavior remains enforced by the same triggers.
CREATE OR REPLACE FUNCTION {schema}.reject_processing_recipe_product_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' AND {schema}.project_removal_authorized(OLD.project_id) THEN RETURN OLD; END IF;
    RAISE EXCEPTION 'processing recipe checkpoints and products are immutable';
END; $$;

CREATE OR REPLACE FUNCTION {schema}.reject_processing_preset_revision_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' AND {schema}.project_removal_authorized(OLD.project_id) THEN RETURN OLD; END IF;
    RAISE EXCEPTION 'processing preset revisions are immutable';
END; $$;

CREATE OR REPLACE FUNCTION {schema}.reject_explorer_experiment_revision_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' AND {schema}.project_removal_authorized(OLD.project_id) THEN RETURN OLD; END IF;
    RAISE EXCEPTION 'explorer experiment revisions are immutable';
END; $$;

CREATE OR REPLACE FUNCTION {schema}.reject_project_preset_target_history_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' AND {schema}.project_removal_authorized(OLD.project_id) THEN RETURN OLD; END IF;
    RAISE EXCEPTION 'project preset target history is immutable';
END; $$;

CREATE OR REPLACE FUNCTION {schema}.reject_finalization_product_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' AND {schema}.project_removal_authorized(OLD.project_id) THEN RETURN OLD; END IF;
    RAISE EXCEPTION 'finalization membership and analysis points are immutable';
END; $$;

CREATE OR REPLACE FUNCTION {schema}.guard_staged_interchange_ledger()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE target_import uuid;
BEGIN
  IF TG_OP='DELETE' AND {schema}.project_removal_authorized(OLD.project_id) THEN RETURN OLD; END IF;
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

ALTER TABLE {schema}.project_removal_operations
    ADD COLUMN IF NOT EXISTS payload_phase integer NOT NULL DEFAULT 0 CHECK (payload_phase >= 0);
ALTER TABLE {schema}.project_removal_operations
    ADD COLUMN IF NOT EXISTS batch_after jsonb;

-- The admission transaction waits for existing writers, then installs a
-- durable project fence. Subsequent batches do not take global writer locks.
CREATE OR REPLACE FUNCTION {schema}.guard_project_removal_data()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    target uuid;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        target := OLD.project_id;
        IF target IS NOT NULL AND EXISTS (
            SELECT 1 FROM {schema}.project_removal_operations WHERE project_id=target
        ) AND NOT {schema}.project_removal_authorized(target) THEN
            RAISE EXCEPTION 'Project scientific data is unavailable during or after removal.' USING ERRCODE='55000';
        END IF;
    END IF;
    IF TG_OP = 'INSERT' OR (TG_OP = 'UPDATE' AND NEW.project_id IS DISTINCT FROM target) THEN
        target := NEW.project_id;
        IF target IS NOT NULL AND EXISTS (
            SELECT 1 FROM {schema}.project_removal_operations WHERE project_id=target
        ) AND NOT {schema}.project_removal_authorized(target) THEN
            RAISE EXCEPTION 'Project scientific data is unavailable during or after removal.' USING ERRCODE='55000';
        END IF;
    END IF;
    RETURN CASE WHEN TG_OP='DELETE' THEN OLD ELSE NEW END;
END;
$$;

DO $$
DECLARE project_table text;
BEGIN
    FOR project_table IN
        SELECT c.relname
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        JOIN pg_attribute a ON a.attrelid=c.oid AND a.attname='project_id' AND NOT a.attisdropped
        WHERE n.nspname='{schema}' AND c.relkind IN ('r','p') AND NOT c.relispartition
          AND a.atttypid='uuid'::regtype AND c.relname NOT IN (
            'project_removal_operations','project_memberships','user_sessions',
            'project_archives','project_payload_migration_refs'
          )
        ORDER BY c.relname
    LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS project_removal_data ON {schema}.%I', project_table);
        EXECUTE format(
            'CREATE TRIGGER project_removal_data BEFORE INSERT OR UPDATE OR DELETE ON {schema}.%I '
            'FOR EACH ROW EXECUTE FUNCTION {schema}.guard_project_removal_data()', project_table
        );
    END LOOP;
END;
$$;
