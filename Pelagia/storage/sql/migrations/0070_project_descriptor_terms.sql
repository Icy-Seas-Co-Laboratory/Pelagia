-- Mutable project terms coexist with immutable published vocabulary revisions.
ALTER TABLE {schema}.project_vocabulary_revisions
    DROP CONSTRAINT IF EXISTS project_vocabulary_revisions_state_check;
ALTER TABLE {schema}.project_vocabulary_revisions
    ADD CONSTRAINT project_vocabulary_revisions_state_check
    CHECK (state IN ('draft', 'published', 'deprecated', 'local'));

CREATE UNIQUE INDEX IF NOT EXISTS idx_project_vocabulary_one_local
    ON {schema}.project_vocabulary_revisions(project_id) WHERE state = 'local';

ALTER TABLE {schema}.vocabulary_concepts
    ADD COLUMN IF NOT EXISTS normalized_name text;
CREATE UNIQUE INDEX IF NOT EXISTS idx_project_descriptor_normalized_name
    ON {schema}.vocabulary_concepts(vocabulary_revision_id, kind, normalized_name)
    WHERE normalized_name IS NOT NULL;
