-- Recipe observations can resolve their seed directly in the immutable
-- checkpoint. Standalone observations still reference their frozen input.
ALTER TABLE {schema}.versioned_refined_rois
    DROP CONSTRAINT versioned_refined_rois_origin_check,
    ADD CONSTRAINT versioned_refined_rois_origin_check CHECK (
        (import_generation_id IS NULL
         AND asset_id IS NOT NULL
         AND (input_candidate_id IS NOT NULL OR (
              metadata->>'projection' = 'recipe-observation-projection.v1'
              AND metadata->>'recipe_checkpoint_id' ~*
                  '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
              AND jsonb_typeof(metadata->'recipe_seed_product_ids') = 'object'
              AND (metadata->'recipe_seed_product_ids') ?& ARRAY['roi', 'mask']
              AND COALESCE(metadata#>>'{recipe_seed_product_ids,roi}' ~*
                  '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$', true)
              AND COALESCE(metadata#>>'{recipe_seed_product_ids,mask}' ~*
                  '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$', true)
         ) IS TRUE)
         AND acquisition_run_id IS NOT NULL AND frame_id IS NOT NULL
         AND bbox_x IS NOT NULL AND bbox_y IS NOT NULL
         AND bbox_w IS NOT NULL AND bbox_h IS NOT NULL)
        OR
        (import_generation_id IS NOT NULL
         AND generation_id = import_generation_id
         AND asset_id IS NULL AND input_candidate_id IS NULL
         AND acquisition_run_id IS NULL AND frame_id IS NULL
         AND ((bbox_x IS NULL AND bbox_y IS NULL AND bbox_w IS NULL AND bbox_h IS NULL)
              OR (bbox_x IS NOT NULL AND bbox_y IS NOT NULL AND bbox_w > 0 AND bbox_h > 0)))
    ) NOT VALID;

-- A logical ID can belong to either storage layout. Resolve it within its
-- recorded project and checkpoint, with an explicit candidate role.
CREATE FUNCTION {schema}.recipe_seed_descriptor(
    owner_project uuid,
    observation_metadata jsonb,
    plane text
)
RETURNS jsonb LANGUAGE sql STABLE STRICT AS $$
    SELECT product.descriptor
    FROM {schema}.processing_recipe_logical_products product
    WHERE product.project_id = owner_project
      AND product.checkpoint_id = CASE
        WHEN observation_metadata->>'recipe_checkpoint_id' ~*
             '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
        THEN (observation_metadata->>'recipe_checkpoint_id')::uuid
      END
      AND product.id = CASE
        WHEN observation_metadata->'recipe_seed_product_ids'->>plane ~*
             '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
        THEN (observation_metadata->'recipe_seed_product_ids'->>plane)::uuid
      END
      AND product.role = CASE plane
        WHEN 'roi' THEN 'candidate_roi_image'
        WHEN 'mask' THEN 'candidate_roi_mask'
      END
$$;

CREATE FUNCTION {schema}.refinement_candidate_mask_descriptor(
    owner_project uuid,
    owner_generation uuid,
    frozen_candidate uuid,
    observation_metadata jsonb
)
RETURNS jsonb LANGUAGE sql STABLE AS $$
    SELECT CASE WHEN observation_metadata ? 'recipe_seed_product_ids' THEN
        {schema}.recipe_seed_descriptor(owner_project, observation_metadata, 'mask')
    ELSE (
        SELECT COALESCE(record->'candidate_mask_descriptor', jsonb_build_object(
                   'encoding', record->>'mask_encoding',
                   'format', record->>'mask_format',
                   'shape', record->'mask_shape',
                   'dtype', record->>'mask_dtype',
                   'payload_byte_count', record->'mask_payload_bytes',
                   'sha256', mask_payload_ref
               )) || jsonb_build_object('payload_ref', mask_payload_ref)
        FROM {schema}.refinement_generation_inputs
        WHERE project_id = owner_project
          AND generation_id = owner_generation
          AND candidate_id = frozen_candidate
          AND mask_payload_ref IS NOT NULL
    ) END
$$;

-- Retired synthetic input IDs remain visible to historical API and export
-- callers. New recipe outputs expose the real candidate image UUID.
CREATE FUNCTION {schema}.refinement_candidate_identity(frozen_candidate uuid, observation_metadata jsonb)
RETURNS uuid LANGUAGE sql IMMUTABLE AS $$
    SELECT COALESCE(frozen_candidate, CASE
        WHEN candidate ~* '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
        THEN candidate::uuid
    END)
    FROM (SELECT COALESCE(observation_metadata->>'recipe_legacy_input_id',
                          observation_metadata#>>'{recipe_seed_product_ids,roi}') AS candidate) lookup
$$;
