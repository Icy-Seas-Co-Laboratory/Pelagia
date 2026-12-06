-- Dashboard asset attribution must include released historical submission units.
-- The existing partial reservation index covers active rows only and leads with
-- project/stage, while dashboard pages resolve a bounded asset's unit UUIDs.
CREATE INDEX IF NOT EXISTS processing_submission_units_unit_lookup_idx
    ON {schema}.processing_submission_units (unit_id, stage, job_id);
