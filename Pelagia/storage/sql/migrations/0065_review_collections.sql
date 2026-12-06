-- Canonical project collection names with explicit Review ROI membership.
-- Legacy raw_assets.collections remains the v1-compatible source-asset tag.
CREATE TABLE IF NOT EXISTS {schema}.review_collections (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    name text NOT NULL,
    created_by_user_id uuid REFERENCES {schema}.users(id) ON DELETE RESTRICT,
    created_by_username text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    roi_member_count bigint NOT NULL DEFAULT 0,
    membership_revision bigint NOT NULL DEFAULT 0,
    UNIQUE (id, project_id),
    CHECK (length(btrim(name)) BETWEEN 1 AND 160)
);
ALTER TABLE {schema}.review_collections
    ADD COLUMN IF NOT EXISTS roi_member_count bigint NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS membership_revision bigint NOT NULL DEFAULT 0;
CREATE UNIQUE INDEX IF NOT EXISTS idx_review_collections_project_name_lower
    ON {schema}.review_collections(project_id, lower(name));

CREATE TABLE IF NOT EXISTS {schema}.review_collection_members (
    collection_id uuid NOT NULL,
    project_id uuid NOT NULL,
    versioned_observation_id uuid NOT NULL,
    position bigint NOT NULL,
    added_by_user_id uuid REFERENCES {schema}.users(id) ON DELETE RESTRICT,
    added_by_username text NOT NULL,
    added_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (collection_id, versioned_observation_id),
    UNIQUE (collection_id, position),
    FOREIGN KEY (collection_id, project_id)
      REFERENCES {schema}.review_collections(id, project_id) ON DELETE RESTRICT,
    FOREIGN KEY (versioned_observation_id, project_id)
      REFERENCES {schema}.versioned_refined_rois(id, project_id) ON DELETE RESTRICT
);
-- Seed IDs for legacy source-asset tags without changing those compatible arrays.
INSERT INTO {schema}.review_collections (project_id, name, created_by_username)
SELECT assets.project_id, btrim(tag), 'legacy asset collection'
FROM {schema}.raw_assets assets CROSS JOIN LATERAL unnest(assets.collections) AS tag
WHERE btrim(tag) <> '' AND btrim(tag) <> 'none'
ON CONFLICT (project_id, lower(name)) DO NOTHING;
CREATE INDEX IF NOT EXISTS idx_review_collection_members_observation
    ON {schema}.review_collection_members(project_id, versioned_observation_id);
CREATE INDEX IF NOT EXISTS idx_review_collections_project_name
    ON {schema}.review_collections(project_id, name, id);

-- Counters are maintained once per bulk statement.  They make catalog reads
-- bounded even when an individual working set has millions of ROIs.
CREATE OR REPLACE FUNCTION {schema}.review_collection_members_insert_counter()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  UPDATE {schema}.review_collections collection
     SET roi_member_count = roi_member_count + changes.count,
         membership_revision = membership_revision + 1
    FROM (SELECT collection_id, project_id, count(*)::bigint AS count FROM new_rows GROUP BY collection_id, project_id) changes
   WHERE collection.id = changes.collection_id AND collection.project_id = changes.project_id;
  RETURN NULL;
END; $$;
CREATE OR REPLACE FUNCTION {schema}.review_collection_members_delete_counter()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  UPDATE {schema}.review_collections collection
     SET roi_member_count = greatest(0, roi_member_count - changes.count),
         membership_revision = membership_revision + 1
    FROM (SELECT collection_id, project_id, count(*)::bigint AS count FROM old_rows GROUP BY collection_id, project_id) changes
   WHERE collection.id = changes.collection_id AND collection.project_id = changes.project_id;
  RETURN NULL;
END; $$;
DROP TRIGGER IF EXISTS review_collection_members_insert_counter ON {schema}.review_collection_members;
CREATE TRIGGER review_collection_members_insert_counter AFTER INSERT ON {schema}.review_collection_members
  REFERENCING NEW TABLE AS new_rows FOR EACH STATEMENT EXECUTE FUNCTION {schema}.review_collection_members_insert_counter();
DROP TRIGGER IF EXISTS review_collection_members_delete_counter ON {schema}.review_collection_members;
CREATE TRIGGER review_collection_members_delete_counter AFTER DELETE ON {schema}.review_collection_members
  REFERENCING OLD TABLE AS old_rows FOR EACH STATEMENT EXECUTE FUNCTION {schema}.review_collection_members_delete_counter();
UPDATE {schema}.review_collections collection SET roi_member_count = counts.count
FROM (SELECT collection_id, project_id, count(*)::bigint AS count FROM {schema}.review_collection_members GROUP BY collection_id, project_id) counts
WHERE collection.id = counts.collection_id AND collection.project_id = counts.project_id;

ALTER TABLE {schema}.selection_operations DROP CONSTRAINT IF EXISTS selection_operations_kind_check;
ALTER TABLE {schema}.selection_operations ADD CONSTRAINT selection_operations_kind_check
    CHECK (kind IN ('assign_label', 'add_tags', 'remove_tags', 'set_review_status', 'collection_add', 'collection_remove', 'collection_copy', 'collection_move', 'undo'));

-- NULL denotes an older selection whose collection state was not captured.
-- New freezes explicitly capture an empty list or exact memberships.
ALTER TABLE {schema}.scientific_selection_observations
    ADD COLUMN IF NOT EXISTS collection_membership_snapshot jsonb;
