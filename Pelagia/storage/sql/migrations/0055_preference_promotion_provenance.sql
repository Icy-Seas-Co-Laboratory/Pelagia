-- Preserve who initialized or changed a Production preference and why.
-- Existing rows retain their historical promoted_by value and an unknown reason.

ALTER TABLE {schema}.preferred_refinement_revisions
    ADD COLUMN IF NOT EXISTS promoted_by_user_id text,
    ADD COLUMN IF NOT EXISTS promotion_reason text;
