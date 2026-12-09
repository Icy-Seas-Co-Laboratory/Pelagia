CREATE SEQUENCE IF NOT EXISTS {schema}.job_claim_turn_seq AS bigint;

CREATE TABLE IF NOT EXISTS {schema}.job_claim_project_turns (
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE CASCADE,
    priority integer NOT NULL,
    last_turn bigint NOT NULL,
    PRIMARY KEY (project_id, priority)
);

CREATE TABLE IF NOT EXISTS {schema}.job_claim_user_turns (
    project_id uuid NOT NULL,
    priority integer NOT NULL,
    submitter_key text NOT NULL,
    last_turn bigint NOT NULL,
    PRIMARY KEY (project_id, priority, submitter_key),
    FOREIGN KEY (project_id, priority)
        REFERENCES {schema}.job_claim_project_turns(project_id, priority) ON DELETE CASCADE
);
