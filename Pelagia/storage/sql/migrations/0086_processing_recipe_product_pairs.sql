-- Normalize shared ROI-pair metadata without changing the recipe-product read contract.

CREATE TABLE IF NOT EXISTS {schema}.processing_recipe_product_pairs (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    checkpoint_id uuid NOT NULL,
    pair_key text NOT NULL CHECK (length(trim(pair_key)) BETWEEN 1 AND 510),
    metadata jsonb NOT NULL CHECK (jsonb_typeof(metadata) = 'object'),
    created_at timestamptz NOT NULL DEFAULT NOW(),
    UNIQUE (id, project_id, checkpoint_id),
    UNIQUE (project_id, checkpoint_id, pair_key),
    FOREIGN KEY (checkpoint_id, project_id)
        REFERENCES {schema}.processing_recipe_checkpoints(id, project_id) ON DELETE RESTRICT
);

-- A nullable, no-default column is catalog-only on supported PostgreSQL
-- versions.  Historical rows keep their inline metadata until the resumable
-- application backfill has safely recorded an identical pair row.
ALTER TABLE {schema}.processing_recipe_products
    ADD COLUMN IF NOT EXISTS pair_id uuid;

ALTER TABLE {schema}.processing_recipe_products
    DROP CONSTRAINT IF EXISTS processing_recipe_products_pair_scope_fk;
ALTER TABLE {schema}.processing_recipe_products
    ADD CONSTRAINT processing_recipe_products_pair_scope_fk
    FOREIGN KEY (pair_id, project_id, checkpoint_id)
    REFERENCES {schema}.processing_recipe_product_pairs(id, project_id, checkpoint_id)
    ON DELETE RESTRICT NOT VALID;

-- Indexes on this multi-terabyte table are built by the explicit concurrent
-- maintenance operation, never inside a deployment migration transaction.

CREATE OR REPLACE FUNCTION {schema}.reject_processing_recipe_product_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' AND {schema}.project_removal_authorized(OLD.project_id) THEN
        RETURN OLD;
    END IF;
    -- The sole permitted update is lossless normalization: the old inline
    -- object must be retained verbatim by a same-scope immutable pair record.
    IF TG_OP = 'UPDATE'
       AND NEW.id = OLD.id
       AND NEW.project_id = OLD.project_id
       AND NEW.checkpoint_id = OLD.checkpoint_id
       AND NEW.product_key = OLD.product_key
       AND NEW.role = OLD.role
       AND NEW.descriptor = OLD.descriptor
       AND NEW.created_at = OLD.created_at
       AND OLD.pair_id IS NULL
       AND NEW.pair_id IS NOT NULL
       AND NEW.metadata = '{}'::jsonb
       AND EXISTS (
           SELECT 1
           FROM {schema}.processing_recipe_product_pairs pair
           WHERE pair.id = NEW.pair_id
             AND pair.project_id = OLD.project_id
             AND pair.checkpoint_id = OLD.checkpoint_id
             AND pair.metadata = OLD.metadata
       ) THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'processing recipe checkpoints and products are immutable';
END;
$$;

CREATE OR REPLACE FUNCTION {schema}.reject_processing_recipe_product_pair_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' AND {schema}.project_removal_authorized(OLD.project_id) THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION 'processing recipe product pairs are immutable';
END;
$$;

DROP TRIGGER IF EXISTS processing_recipe_product_pairs_immutable
    ON {schema}.processing_recipe_product_pairs;
CREATE TRIGGER processing_recipe_product_pairs_immutable
    BEFORE UPDATE OR DELETE ON {schema}.processing_recipe_product_pairs
    FOR EACH ROW EXECUTE FUNCTION {schema}.reject_processing_recipe_product_pair_mutation();

-- Migration 0084 installs this fence for tables known at that time.  This new
-- project-scoped table must opt in explicitly so removal admission also fences
-- future pair writes.
DROP TRIGGER IF EXISTS project_removal_processing_recipe_product_pairs
    ON {schema}.processing_recipe_product_pairs;
CREATE TRIGGER project_removal_processing_recipe_product_pairs
    BEFORE INSERT OR UPDATE OR DELETE ON {schema}.processing_recipe_product_pairs
    FOR EACH ROW EXECUTE FUNCTION {schema}.guard_project_removal_data();
