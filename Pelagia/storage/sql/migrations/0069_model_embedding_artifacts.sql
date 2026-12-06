-- Batched model-level embedding projections and neighbor graphs.
-- Payloads remain in content-addressed blob storage; PostgreSQL records only
-- product provenance and O(batch-count) references.

ALTER TABLE {schema}.project_analysis_products
    DROP CONSTRAINT IF EXISTS project_analysis_products_kind_check;
ALTER TABLE {schema}.project_analysis_products
    ADD CONSTRAINT project_analysis_products_kind_check
    CHECK (kind IN (
        'geometry_pca', 'embedding_umap_hdbscan',
        'model_embedding_pca', 'model_neighbor_graph'
    ));

CREATE TABLE IF NOT EXISTS {schema}.project_analysis_artifact_batches (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    product_id uuid NOT NULL,
    finalization_id uuid NOT NULL,
    project_id uuid NOT NULL,
    ordinal integer NOT NULL CHECK (ordinal >= 0),
    payload_ref text NOT NULL CHECK (length(trim(payload_ref)) > 0),
    format text NOT NULL CHECK (length(trim(format)) > 0),
    dtype text,
    shape jsonb,
    item_count bigint NOT NULL CHECK (item_count >= 0),
    byte_count bigint NOT NULL CHECK (byte_count >= 0),
    sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(metadata) = 'object'),
    created_at timestamptz NOT NULL DEFAULT NOW(),
    UNIQUE (product_id, ordinal),
    FOREIGN KEY (product_id, finalization_id, project_id)
        REFERENCES {schema}.project_analysis_products(id, finalization_id, project_id)
        ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_project_analysis_artifact_batches_scope
    ON {schema}.project_analysis_artifact_batches
    (project_id, finalization_id, product_id, ordinal);
