-- Compact a disjoint observation ID range using the same exact descriptor checks.

CREATE OR REPLACE FUNCTION {schema}.compact_recipe_observation_descriptor_range(
    target_project_id uuid,
    maximum_rows integer,
    start_id uuid,
    last_id uuid
)
RETURNS TABLE(id uuid)
LANGUAGE sql
AS $$
    WITH candidates AS MATERIALIZED (
        SELECT observation.id
        FROM {schema}.versioned_refined_rois observation
        JOIN {schema}.processing_recipe_products roi_product
          ON roi_product.project_id = observation.project_id
         AND roi_product.id = CASE
             WHEN observation.metadata #>> '{recipe_product_ids,roi}' ~*
                  '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
             THEN (observation.metadata #>> '{recipe_product_ids,roi}')::uuid
         END
        JOIN {schema}.processing_recipe_products mask_product
          ON mask_product.project_id = observation.project_id
         AND mask_product.id = CASE
             WHEN observation.metadata #>> '{recipe_product_ids,mask}' ~*
                  '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
             THEN (observation.metadata #>> '{recipe_product_ids,mask}')::uuid
         END
        WHERE maximum_rows BETWEEN 1 AND 10000
          AND observation.project_id = target_project_id
          AND observation.id BETWEEN start_id AND last_id
          AND observation.metadata ? 'recipe_product_descriptors'
          AND observation.metadata #> '{recipe_product_descriptors,roi}' = roi_product.descriptor
          AND observation.metadata #> '{recipe_product_descriptors,mask}' = mask_product.descriptor
          AND observation.metadata #>> '{recipe_checkpoint_id}' = roi_product.checkpoint_id::text
          AND roi_product.checkpoint_id = mask_product.checkpoint_id
          AND observation.metadata #>> '{recipe_product_keys,roi}' = roi_product.product_key
          AND observation.metadata #>> '{recipe_product_keys,mask}' = mask_product.product_key
        ORDER BY observation.id
        LIMIT maximum_rows
        FOR UPDATE OF observation
    ), updated AS (
    UPDATE {schema}.versioned_refined_rois observation
       SET metadata = observation.metadata - 'recipe_product_descriptors'
      FROM candidates
     WHERE observation.id = candidates.id
    RETURNING observation.id
    )
    SELECT id FROM updated ORDER BY id
$$;
