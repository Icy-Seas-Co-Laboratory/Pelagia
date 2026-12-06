-- Scoped queue inspection and completion reconcile generations by their job.
CREATE INDEX IF NOT EXISTS idx_refinement_generations_project_job
    ON {schema}.refinement_generations (project_id, job_id)
    WHERE job_id IS NOT NULL;
