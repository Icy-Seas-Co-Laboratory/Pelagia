-- Archived jobs are immutable operational history until explicitly restored.
-- NOT VALID avoids a blocking table scan during upgrade while still fencing
-- every new or updated row. Operators can audit and validate separately.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'processing_jobs_archived_terminal_check'
          AND connamespace = '{schema}'::regnamespace
          AND conrelid = '{schema}.processing_jobs'::regclass
    ) THEN
        ALTER TABLE {schema}.processing_jobs
            ADD CONSTRAINT processing_jobs_archived_terminal_check
            CHECK (
                archived_at IS NULL
                OR status IN ('succeeded', 'failed', 'cancelled', 'dead_lettered')
            ) NOT VALID;
    END IF;
END $$;
