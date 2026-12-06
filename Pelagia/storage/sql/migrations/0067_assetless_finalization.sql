-- Direct-ROI imports have immutable generations but intentionally no raw asset.
ALTER TABLE {schema}.project_finalization_observations
    ALTER COLUMN asset_id DROP NOT NULL;

DO $$
DECLARE constraint_name text;
BEGIN
    SELECT con.conname INTO constraint_name
      FROM pg_constraint con
     WHERE con.conrelid = '{schema}.project_finalization_observations'::regclass
       AND con.contype = 'f'
       AND pg_get_constraintdef(con.oid) LIKE '%refinement_generations%';
    IF constraint_name IS NOT NULL THEN
        EXECUTE format('ALTER TABLE {schema}.project_finalization_observations DROP CONSTRAINT %I', constraint_name);
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_finalization_observations_project_generation
    ON {schema}.project_finalization_observations
    (project_id, finalization_id, generation_id, position);
