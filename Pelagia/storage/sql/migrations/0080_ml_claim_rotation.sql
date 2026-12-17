-- Separate the dedicated classification workers' fair rotation from recipe claims.
CREATE TABLE IF NOT EXISTS {schema}.job_claim_ml_project_turns (
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE CASCADE,
    priority integer NOT NULL,
    last_turn bigint NOT NULL,
    PRIMARY KEY (project_id, priority)
);

CREATE TABLE IF NOT EXISTS {schema}.job_claim_ml_user_turns (
    project_id uuid NOT NULL,
    priority integer NOT NULL,
    submitter_key text NOT NULL,
    last_turn bigint NOT NULL,
    PRIMARY KEY (project_id, priority, submitter_key),
    FOREIGN KEY (project_id, priority)
        REFERENCES {schema}.job_claim_ml_project_turns(project_id, priority) ON DELETE CASCADE
);
