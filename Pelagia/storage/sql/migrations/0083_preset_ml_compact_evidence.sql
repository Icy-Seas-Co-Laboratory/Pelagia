-- Keep historical DOUBLE PRECISION evidence immutable.  New claim-path writes
-- additionally retain the float32 values emitted by Oracle so indexable Review
-- predicates avoid JSON parsing without a table-wide type rewrite.
ALTER TABLE {schema}.classification_evidence
    ADD COLUMN IF NOT EXISTS ml_confidence_real real,
    ADD COLUMN IF NOT EXISTS ml_probability_margin_real real,
    ADD COLUMN IF NOT EXISTS ml_prototype_similarity_real real,
    ADD COLUMN IF NOT EXISTS ml_prototype_margin_real real,
    ADD COLUMN IF NOT EXISTS ml_knn_agreement_real real,
    ADD COLUMN IF NOT EXISTS ml_knn_weighted_support_real real,
    ADD COLUMN IF NOT EXISTS ml_knn_margin_real real;

CREATE INDEX IF NOT EXISTS idx_{schema}_classification_evidence_ml_real_review
    ON {schema}.classification_evidence
       (project_id, ml_confidence_real DESC NULLS LAST, ml_probability_margin_real DESC NULLS LAST)
    WHERE ml_claim_id IS NOT NULL;
