-- Project immutable packet fields into indexed Review scalars.  Packets stay
-- untouched; this is a derived, repeatable projection for pre-0063 evidence.
UPDATE {schema}.classification_evidence AS evidence
SET prototype_class_index = COALESCE(
        evidence.prototype_class_index,
        NULLIF(evidence.evidence_packet #>> '{evidence,prototype,predicted_class}', '')::integer
    ),
    prototype_similarity = COALESCE(
        evidence.prototype_similarity,
        NULLIF(evidence.evidence_packet #>> '{evidence,prototype,nearest_similarity}', '')::double precision,
        NULLIF((evidence.evidence_packet #> '{evidence,prototype,similarities}')
            ->> (evidence.evidence_packet #>> '{evidence,prototype,predicted_class}'), '')::double precision
    ),
    prototype_margin = COALESCE(
        evidence.prototype_margin,
        NULLIF(evidence.evidence_packet #>> '{evidence,prototype,similarity_margin}', '')::double precision
    ),
    predicted_label_id = COALESCE(
        evidence.predicted_label_id,
        (
            SELECT mapping.project_label_id
            FROM {schema}.model_class_mappings AS mapping
            WHERE mapping.model_artifact_id = run.model_artifact_id
              AND mapping.class_index = evidence.predicted_class_index
        )
    )
FROM {schema}.classification_inference_runs AS run
WHERE evidence.inference_run_id = run.id
  AND evidence.versioned_observation_id IS NOT NULL
  AND NOT EXISTS (
      SELECT 1 FROM {schema}.project_asset_lifecycle lifecycle
      WHERE lifecycle.project_id = evidence.project_id
        AND lifecycle.state IN ('sealing', 'postprocessing', 'finalized', 'thawing')
  );
