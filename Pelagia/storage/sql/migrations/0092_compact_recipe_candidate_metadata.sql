-- Keep candidate metadata's logical representation for replay and readers.
-- Store identical values by reference to the candidate geometry or checkpoint.
CREATE FUNCTION {schema}.recipe_candidate_metadata_sources(
    candidate jsonb, roi_key text, result_metadata jsonb, input_binding jsonb
)
RETURNS jsonb LANGUAGE sql IMMUTABLE STRICT AS $$
    SELECT jsonb_build_object(
        'frame_id', input_binding->'frame_id',
        'roi_index', CASE WHEN split_part(roi_key, '/', 2) ~ '^[0-9]{1,9}$'
                          THEN to_jsonb(split_part(roi_key, '/', 2)::integer) END,
        'record_metadata', COALESCE((
                SELECT jsonb_object_agg(field.key, field.value)
                FROM (VALUES
                    ('object_bbox', candidate->'bbox'),
                    ('roi_bbox', candidate->'crop_bbox'),
                    ('parent_frame_id', input_binding->'frame_id'),
                    ('stage_counts', CASE WHEN jsonb_typeof(result_metadata->'counts')='object'
                                          THEN (result_metadata->'counts') - 'refined_detection_count'::text END),
                    ('collections', input_binding#>'{source_metadata,collections}'),
                    ('source_frame_number', input_binding#>'{source_metadata,source_frame_number}'),
                    ('padding', result_metadata#>'{settings,segmentation,padding}'),
                    ('assembly_method', result_metadata#>'{settings,segmentation,roi_assembly_method}'),
                    ('threshold_method', result_metadata#>'{settings,segmentation,threshold_method}'),
                    ('mask_augmentation_layers', result_metadata#>'{settings,segmentation,mask_augmentation_layers}'),
                    ('mask_augmentation_steps', result_metadata#>'{settings,segmentation,mask_augmentation_steps}')
                ) field(key, value) WHERE field.value IS NOT NULL
            ), '{}') || COALESCE(result_metadata->'candidate_metadata_context', '{}')
    )
$$;

CREATE FUNCTION {schema}.store_recipe_candidate_metadata(
    candidate jsonb, roi_key text, result_metadata jsonb, input_binding jsonb
)
RETURNS jsonb LANGUAGE sql IMMUTABLE STRICT AS $$
    WITH shared AS (
        SELECT {schema}.recipe_candidate_metadata_sources(candidate, roi_key, result_metadata, input_binding) AS value
    ), keys AS (
        SELECT
            ARRAY(SELECT key FROM unnest(ARRAY['frame_id','roi_index']) key
                  WHERE (candidate->key)::text = (shared.value->key)::text) AS top,
            ARRAY(SELECT field.key
                  FROM jsonb_each(CASE WHEN jsonb_typeof(candidate->'record_metadata')='object'
                                       THEN candidate->'record_metadata' ELSE '{}' END) field
                  WHERE field.value::text = (shared.value->'record_metadata'->field.key)::text ORDER BY field.key) AS nested
        FROM shared
    )
    SELECT CASE
        WHEN roi_key !~ '^candidate/[0-9]+$' OR candidate ? '_pelagia_candidate_refs'
          OR cardinality(top) + cardinality(nested) = 0 THEN candidate
        ELSE (candidate - top)
            || CASE WHEN cardinality(nested) > 0
                    THEN jsonb_build_object('record_metadata', (candidate->'record_metadata') - nested)
                    ELSE '{}' END
            || jsonb_build_object('_pelagia_candidate_refs', jsonb_build_object('top', top, 'record', nested))
        END
    FROM keys
$$;

CREATE FUNCTION {schema}.read_recipe_candidate_metadata(
    candidate jsonb, roi_key text, result_metadata jsonb, input_binding jsonb
)
RETURNS jsonb LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE WHEN NOT candidate ? '_pelagia_candidate_refs' THEN candidate ELSE
        (candidate - '_pelagia_candidate_refs')
        || COALESCE((
            SELECT jsonb_object_agg(key, shared->key)
            FROM jsonb_array_elements_text(candidate#>'{_pelagia_candidate_refs,top}') key
        ), '{}')
        || COALESCE((
            SELECT jsonb_build_object('record_metadata',
                (candidate->'record_metadata') || jsonb_object_agg(key, shared->'record_metadata'->key))
            FROM jsonb_array_elements_text(candidate#>'{_pelagia_candidate_refs,record}') key
            HAVING count(*) > 0
        ), '{}')
        END
    FROM (SELECT {schema}.recipe_candidate_metadata_sources(candidate, roi_key, result_metadata, input_binding) AS shared) refs
$$;

CREATE OR REPLACE VIEW {schema}.processing_recipe_logical_products AS
SELECT product.id, product.project_id, product.checkpoint_id, product.product_key,
       product.role, product.descriptor,
       {schema}.read_recipe_candidate_metadata(
           COALESCE(pair.metadata, product.metadata), pair.pair_key,
           checkpoint.result_metadata, checkpoint.input_binding
       ) AS metadata, product.created_at, product.pair_id
FROM {schema}.processing_recipe_products product
LEFT JOIN {schema}.processing_recipe_product_pairs pair
  ON pair.id = product.pair_id
 AND pair.project_id = product.project_id
 AND pair.checkpoint_id = product.checkpoint_id
LEFT JOIN {schema}.processing_recipe_checkpoints checkpoint
  ON checkpoint.id = product.checkpoint_id AND checkpoint.project_id = product.project_id
 AND pair.metadata ? '_pelagia_candidate_refs'
UNION ALL
SELECT roi.id, roi.project_id, roi.checkpoint_id, roi.roi_key || '/image',
       split_part(roi.roi_key, '/', 1) || '_roi_image', roi.image_descriptor,
       {schema}.read_recipe_candidate_metadata(
           roi.metadata, roi.roi_key, checkpoint.result_metadata, checkpoint.input_binding
       ), roi.created_at, NULL::uuid
FROM {schema}.processing_recipe_roi_products roi
LEFT JOIN {schema}.processing_recipe_checkpoints checkpoint
  ON checkpoint.id = roi.checkpoint_id AND checkpoint.project_id = roi.project_id
 AND roi.metadata ? '_pelagia_candidate_refs'
UNION ALL
SELECT roi.mask_id, roi.project_id, roi.checkpoint_id, roi.roi_key || '/mask',
       split_part(roi.roi_key, '/', 1) || '_roi_mask', roi.mask_descriptor,
       {schema}.read_recipe_candidate_metadata(
           roi.metadata, roi.roi_key, checkpoint.result_metadata, checkpoint.input_binding
       ), roi.created_at, NULL::uuid
FROM {schema}.processing_recipe_roi_products roi
LEFT JOIN {schema}.processing_recipe_checkpoints checkpoint
  ON checkpoint.id = roi.checkpoint_id AND checkpoint.project_id = roi.project_id
 AND roi.metadata ? '_pelagia_candidate_refs';

CREATE OR REPLACE FUNCTION {schema}.reject_processing_recipe_product_pair_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' AND {schema}.project_removal_authorized(OLD.project_id) THEN
        RETURN OLD;
    END IF;
    IF TG_OP = 'UPDATE' AND TG_TABLE_NAME = 'processing_recipe_product_pairs' THEN
        IF (to_jsonb(NEW) - 'metadata') = (to_jsonb(OLD) - 'metadata')
           AND NOT OLD.metadata ? '_pelagia_candidate_refs'
           AND NEW.metadata ? '_pelagia_candidate_refs'
           AND EXISTS (
               SELECT 1 FROM {schema}.processing_recipe_checkpoints checkpoint
               WHERE checkpoint.id=OLD.checkpoint_id AND checkpoint.project_id=OLD.project_id
                 AND NEW.metadata={schema}.store_recipe_candidate_metadata(
                     OLD.metadata, OLD.pair_key, checkpoint.result_metadata, checkpoint.input_binding
                 )
                 AND OLD.metadata={schema}.read_recipe_candidate_metadata(
                     NEW.metadata, OLD.pair_key, checkpoint.result_metadata, checkpoint.input_binding
                 )
           ) THEN
            RETURN NEW;
        END IF;
    END IF;
    RAISE EXCEPTION 'processing recipe product pairs are immutable';
END;
$$;
