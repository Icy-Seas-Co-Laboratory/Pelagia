-- New ROI image rows own the mask descriptor and their shared metadata.
-- Existing checkpoint rows stay in place so migration cost is independent of
-- the size of the historical product tables.

CREATE TABLE IF NOT EXISTS {schema}.processing_recipe_roi_products (
    id uuid PRIMARY KEY,
    mask_id uuid NOT NULL UNIQUE CHECK (mask_id <> id),
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    checkpoint_id uuid NOT NULL,
    roi_key text NOT NULL CHECK (
        length(roi_key) <= 506 AND roi_key ~ '^(candidate|refined)/[0-9]+$'
    ),
    image_descriptor jsonb NOT NULL CHECK (jsonb_typeof(image_descriptor) = 'object'),
    mask_descriptor jsonb NOT NULL CHECK (jsonb_typeof(mask_descriptor) = 'object'),
    metadata jsonb NOT NULL CHECK (jsonb_typeof(metadata) = 'object'),
    created_at timestamptz NOT NULL DEFAULT NOW(),
    UNIQUE (project_id, checkpoint_id, roi_key),
    FOREIGN KEY (checkpoint_id, project_id)
        REFERENCES {schema}.processing_recipe_checkpoints(id, project_id) ON DELETE RESTRICT
);

CREATE TRIGGER processing_recipe_roi_products_immutable
    BEFORE UPDATE OR DELETE ON {schema}.processing_recipe_roi_products
    FOR EACH ROW EXECUTE FUNCTION {schema}.reject_processing_recipe_product_pair_mutation();

CREATE TRIGGER project_assets_open
    BEFORE INSERT OR UPDATE OR DELETE ON {schema}.processing_recipe_roi_products
    FOR EACH ROW EXECUTE FUNCTION {schema}.guard_project_assets_open();

CREATE TRIGGER project_removal_data
    BEFORE INSERT OR UPDATE OR DELETE ON {schema}.processing_recipe_roi_products
    FOR EACH ROW EXECUTE FUNCTION {schema}.guard_project_removal_data();

-- Existing API keys, product UUIDs and descriptors keep their logical shape.
-- Separate UNION branches let UUID lookups use each plane's unique index.
CREATE OR REPLACE VIEW {schema}.processing_recipe_logical_products AS
SELECT product.id, product.project_id, product.checkpoint_id, product.product_key,
       product.role, product.descriptor,
       COALESCE(pair.metadata, product.metadata) AS metadata,
       product.created_at, product.pair_id
FROM {schema}.processing_recipe_products product
LEFT JOIN {schema}.processing_recipe_product_pairs pair
  ON pair.id = product.pair_id
 AND pair.project_id = product.project_id
 AND pair.checkpoint_id = product.checkpoint_id
UNION ALL
SELECT id, project_id, checkpoint_id, roi_key || '/image',
       split_part(roi_key, '/', 1) || '_roi_image', image_descriptor,
       metadata, created_at, NULL::uuid
FROM {schema}.processing_recipe_roi_products
UNION ALL
SELECT mask_id, project_id, checkpoint_id, roi_key || '/mask',
       split_part(roi_key, '/', 1) || '_roi_mask', mask_descriptor,
       metadata, created_at, NULL::uuid
FROM {schema}.processing_recipe_roi_products;
