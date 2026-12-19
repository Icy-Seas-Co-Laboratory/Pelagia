-- A fence persists across export, verification, and independent restore.
CREATE TABLE IF NOT EXISTS {schema}.project_archive_fences (
    project_id uuid PRIMARY KEY REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    id uuid NOT NULL UNIQUE,
    project_updated_at timestamptz NOT NULL,
    lifecycle_revision bigint NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS {schema}.project_archive_restore_receipts (
    archive_id uuid PRIMARY KEY REFERENCES {schema}.project_archives(id) ON DELETE RESTRICT,
    project_id uuid NOT NULL REFERENCES {schema}.projects(id) ON DELETE RESTRICT,
    fence_id uuid NOT NULL,
    lifecycle_revision bigint NOT NULL,
    project_updated_at timestamptz NOT NULL,
    manifest_sha256 text NOT NULL CHECK (manifest_sha256 ~ '^[a-f0-9]{64}$'),
    content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[a-f0-9]{64}$'),
    catalog_sha256 text NOT NULL CHECK (catalog_sha256 ~ '^[a-f0-9]{64}$'),
    catalog_entry_count bigint NOT NULL CHECK (catalog_entry_count >= 0),
    catalog_entries_sha256 text NOT NULL CHECK (catalog_entries_sha256 ~ '^[a-f0-9]{64}$'),
    restored_at timestamptz NOT NULL DEFAULT now(),
    verifier_version text NOT NULL
);

CREATE OR REPLACE FUNCTION {schema}.project_removal_write_fenced(target uuid)
RETURNS boolean LANGUAGE sql STABLE AS $$
    SELECT (EXISTS (SELECT 1 FROM {schema}.project_removal_operations WHERE project_id=target)
         OR EXISTS (SELECT 1 FROM {schema}.project_archive_fences WHERE project_id=target))
        AND NOT {schema}.project_removal_authorized(target);
$$;

CREATE OR REPLACE FUNCTION {schema}.guard_project_removal_state()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF {schema}.project_removal_write_fenced(OLD.id) THEN
        RAISE EXCEPTION 'Project is being removed or has been detached.'
            USING ERRCODE='55000';
    END IF;
    RETURN CASE WHEN TG_OP='DELETE' THEN OLD ELSE NEW END;
END;
$$;
CREATE OR REPLACE FUNCTION {schema}.guard_project_removal_data()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    target uuid;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        target := OLD.project_id;
        IF target IS NOT NULL AND {schema}.project_removal_write_fenced(target) THEN
            RAISE EXCEPTION 'Project scientific data is unavailable during or after removal.' USING ERRCODE='55000';
        END IF;
    END IF;
    IF TG_OP = 'INSERT' OR (TG_OP = 'UPDATE' AND NEW.project_id IS DISTINCT FROM target) THEN
        target := NEW.project_id;
        IF target IS NOT NULL AND {schema}.project_removal_write_fenced(target) THEN
            RAISE EXCEPTION 'Project scientific data is unavailable during or after removal.' USING ERRCODE='55000';
        END IF;
    END IF;
    RETURN CASE WHEN TG_OP='DELETE' THEN OLD ELSE NEW END;
END;
$$;

-- Guard scientific rows whose project ownership comes from a parent.
CREATE OR REPLACE FUNCTION {schema}.guard_indirect_project_archive_owner()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    parent_id uuid;
    previous_parent uuid;
    target uuid;
    row_image record;
    row_index integer;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM {schema}.project_archive_fences)
       AND NOT EXISTS (SELECT 1 FROM {schema}.project_removal_operations WHERE status='deleting') THEN
        RETURN CASE WHEN TG_OP='DELETE' THEN OLD ELSE NEW END;
    END IF;
    -- Read only the owning foreign key. Converting the whole row to JSON
    -- would also fetch the potentially large, out-of-line scientific fields.
    FOR row_index IN 1..(CASE WHEN TG_OP='UPDATE' THEN 2 ELSE 1 END) LOOP
        IF TG_OP='INSERT' OR row_index=2 THEN
            row_image := NEW;
        ELSE
            row_image := OLD;
        END IF;
        CASE TG_ARGV[1]
            WHEN 'asset_id' THEN parent_id := row_image.asset_id;
            WHEN 'frame_id' THEN parent_id := row_image.frame_id;
            WHEN 'detection_id' THEN parent_id := row_image.detection_id;
            WHEN 'evidence_id' THEN parent_id := row_image.evidence_id;
            WHEN 'job_id' THEN parent_id := row_image.job_id;
            WHEN 'model_artifact_id' THEN parent_id := row_image.model_artifact_id;
            WHEN 'series_id' THEN parent_id := row_image.series_id;
            WHEN 'submission_id' THEN parent_id := row_image.submission_id;
            WHEN 'workspace_id' THEN parent_id := row_image.workspace_id;
            WHEN 'annotation_id' THEN parent_id := row_image.annotation_id;
            WHEN 'continuity_run_id' THEN parent_id := row_image.continuity_run_id;
            WHEN 'operation_id' THEN parent_id := row_image.operation_id;
            WHEN 'stream_id' THEN parent_id := row_image.stream_id;
            ELSE RAISE EXCEPTION 'Unknown owning foreign key in %', TG_TABLE_NAME;
        END CASE;
        IF parent_id IS NOT DISTINCT FROM previous_parent THEN CONTINUE; END IF;
        previous_parent := parent_id;
        CASE TG_ARGV[0]
            WHEN 'via_raw_asset' THEN
                SELECT owner.project_id INTO target FROM {schema}.raw_assets owner
                WHERE owner.id = parent_id;
            WHEN 'via_frame_raw_asset' THEN
                SELECT owner.project_id INTO target FROM {schema}.frames frame JOIN {schema}.raw_assets owner ON owner.id = frame.asset_id
                WHERE frame.id = parent_id;
            WHEN 'via_detection_frame_raw_asset' THEN
                SELECT owner.project_id INTO target FROM {schema}.detection_candidate detection JOIN {schema}.frames frame ON frame.id = detection.frame_id JOIN {schema}.raw_assets owner ON owner.id = frame.asset_id
                WHERE detection.id = parent_id;
            WHEN 'via_classification_evidence' THEN
                SELECT owner.project_id INTO target FROM {schema}.classification_evidence owner
                WHERE owner.id = parent_id;
            WHEN 'via_processing_job' THEN
                SELECT owner.project_id INTO target FROM {schema}.processing_jobs owner
                WHERE owner.id = parent_id;
            WHEN 'via_model_artifact' THEN
                SELECT owner.project_id INTO target FROM {schema}.model_artifacts owner
                WHERE owner.id = parent_id;
            WHEN 'via_processing_series' THEN
                SELECT owner.project_id INTO target FROM {schema}.processing_series owner
                WHERE owner.id = parent_id;
            WHEN 'via_processing_submission' THEN
                SELECT owner.project_id INTO target FROM {schema}.processing_submissions owner
                WHERE owner.id = parent_id;
            WHEN 'via_registry_workspace' THEN
                SELECT owner.project_id INTO target FROM {schema}.registry_workspaces owner
                WHERE owner.id = parent_id;
            WHEN 'via_roi_label_annotation' THEN
                SELECT owner.project_id INTO target FROM {schema}.roi_label_annotations owner
                WHERE owner.id = parent_id;
            WHEN 'via_roi_continuity_run' THEN
                SELECT owner.project_id INTO target FROM {schema}.roi_continuity_runs owner
                WHERE owner.id = parent_id;
            WHEN 'via_selection_operation' THEN
                SELECT owner.project_id INTO target FROM {schema}.selection_operations owner
                WHERE owner.id = parent_id;
            WHEN 'via_telemetry_stream' THEN
                SELECT owner.project_id INTO target FROM {schema}.telemetry_streams owner
                WHERE owner.id = parent_id;
            ELSE RAISE EXCEPTION 'Unknown indirect project owner in %', TG_TABLE_NAME;
        END CASE;
        IF target IS NOT NULL AND {schema}.project_removal_write_fenced(target) THEN
            RAISE EXCEPTION 'Project scientific data is unavailable during or after removal.' USING ERRCODE='55000';
        END IF;
    END LOOP;
    RETURN CASE WHEN TG_OP='DELETE' THEN OLD ELSE NEW END;
END;
$$;
CREATE OR REPLACE TRIGGER guard_project_archive_owner BEFORE INSERT OR UPDATE OR DELETE
    ON {schema}.frames FOR EACH ROW
    EXECUTE FUNCTION {schema}.guard_indirect_project_archive_owner('via_raw_asset', 'asset_id');
CREATE OR REPLACE TRIGGER guard_project_archive_owner BEFORE INSERT OR UPDATE OR DELETE
    ON {schema}.detection_candidate FOR EACH ROW
    EXECUTE FUNCTION {schema}.guard_indirect_project_archive_owner('via_frame_raw_asset', 'frame_id');
CREATE OR REPLACE TRIGGER guard_project_archive_owner BEFORE INSERT OR UPDATE OR DELETE
    ON {schema}.detections_refined FOR EACH ROW
    EXECUTE FUNCTION {schema}.guard_indirect_project_archive_owner('via_frame_raw_asset', 'frame_id');
CREATE OR REPLACE TRIGGER guard_project_archive_owner BEFORE INSERT OR UPDATE OR DELETE
    ON {schema}.classification_results FOR EACH ROW
    EXECUTE FUNCTION {schema}.guard_indirect_project_archive_owner('via_detection_frame_raw_asset', 'detection_id');
CREATE OR REPLACE TRIGGER guard_project_archive_owner BEFORE INSERT OR UPDATE OR DELETE
    ON {schema}.classification_evidence_neighbors FOR EACH ROW
    EXECUTE FUNCTION {schema}.guard_indirect_project_archive_owner('via_classification_evidence', 'evidence_id');
CREATE OR REPLACE TRIGGER guard_project_archive_owner BEFORE INSERT OR UPDATE OR DELETE
    ON {schema}.job_events FOR EACH ROW
    EXECUTE FUNCTION {schema}.guard_indirect_project_archive_owner('via_processing_job', 'job_id');
CREATE OR REPLACE TRIGGER guard_project_archive_owner BEFORE INSERT OR UPDATE OR DELETE
    ON {schema}.processing_job_dependencies FOR EACH ROW
    EXECUTE FUNCTION {schema}.guard_indirect_project_archive_owner('via_processing_job', 'job_id');
CREATE OR REPLACE TRIGGER guard_project_archive_owner BEFORE INSERT OR UPDATE OR DELETE
    ON {schema}.model_class_mappings FOR EACH ROW
    EXECUTE FUNCTION {schema}.guard_indirect_project_archive_owner('via_model_artifact', 'model_artifact_id');
CREATE OR REPLACE TRIGGER guard_project_archive_owner BEFORE INSERT OR UPDATE OR DELETE
    ON {schema}.processing_series_steps FOR EACH ROW
    EXECUTE FUNCTION {schema}.guard_indirect_project_archive_owner('via_processing_series', 'series_id');
CREATE OR REPLACE TRIGGER guard_project_archive_owner BEFORE INSERT OR UPDATE OR DELETE
    ON {schema}.processing_work_units FOR EACH ROW
    EXECUTE FUNCTION {schema}.guard_indirect_project_archive_owner('via_processing_series', 'series_id');
CREATE OR REPLACE TRIGGER guard_project_archive_owner BEFORE INSERT OR UPDATE OR DELETE
    ON {schema}.processing_submission_jobs FOR EACH ROW
    EXECUTE FUNCTION {schema}.guard_indirect_project_archive_owner('via_processing_submission', 'submission_id');
CREATE OR REPLACE TRIGGER guard_project_archive_owner BEFORE INSERT OR UPDATE OR DELETE
    ON {schema}.registry_annotations FOR EACH ROW
    EXECUTE FUNCTION {schema}.guard_indirect_project_archive_owner('via_registry_workspace', 'workspace_id');
CREATE OR REPLACE TRIGGER guard_project_archive_owner BEFORE INSERT OR UPDATE OR DELETE
    ON {schema}.registry_assets FOR EACH ROW
    EXECUTE FUNCTION {schema}.guard_indirect_project_archive_owner('via_registry_workspace', 'workspace_id');
CREATE OR REPLACE TRIGGER guard_project_archive_owner BEFORE INSERT OR UPDATE OR DELETE
    ON {schema}.registry_contract_records FOR EACH ROW
    EXECUTE FUNCTION {schema}.guard_indirect_project_archive_owner('via_registry_workspace', 'workspace_id');
CREATE OR REPLACE TRIGGER guard_project_archive_owner BEFORE INSERT OR UPDATE OR DELETE
    ON {schema}.registry_dataset_events FOR EACH ROW
    EXECUTE FUNCTION {schema}.guard_indirect_project_archive_owner('via_registry_workspace', 'workspace_id');
CREATE OR REPLACE TRIGGER guard_project_archive_owner BEFORE INSERT OR UPDATE OR DELETE
    ON {schema}.registry_descriptor_annotations FOR EACH ROW
    EXECUTE FUNCTION {schema}.guard_indirect_project_archive_owner('via_registry_workspace', 'workspace_id');
CREATE OR REPLACE TRIGGER guard_project_archive_owner BEFORE INSERT OR UPDATE OR DELETE
    ON {schema}.registry_descriptors FOR EACH ROW
    EXECUTE FUNCTION {schema}.guard_indirect_project_archive_owner('via_registry_workspace', 'workspace_id');
CREATE OR REPLACE TRIGGER guard_project_archive_owner BEFORE INSERT OR UPDATE OR DELETE
    ON {schema}.registry_evidence_arrays FOR EACH ROW
    EXECUTE FUNCTION {schema}.guard_indirect_project_archive_owner('via_registry_workspace', 'workspace_id');
CREATE OR REPLACE TRIGGER guard_project_archive_owner BEFORE INSERT OR UPDATE OR DELETE
    ON {schema}.registry_inference_runs FOR EACH ROW
    EXECUTE FUNCTION {schema}.guard_indirect_project_archive_owner('via_registry_workspace', 'workspace_id');
CREATE OR REPLACE TRIGGER guard_project_archive_owner BEFORE INSERT OR UPDATE OR DELETE
    ON {schema}.registry_items FOR EACH ROW
    EXECUTE FUNCTION {schema}.guard_indirect_project_archive_owner('via_registry_workspace', 'workspace_id');
CREATE OR REPLACE TRIGGER guard_project_archive_owner BEFORE INSERT OR UPDATE OR DELETE
    ON {schema}.registry_labels FOR EACH ROW
    EXECUTE FUNCTION {schema}.guard_indirect_project_archive_owner('via_registry_workspace', 'workspace_id');
CREATE OR REPLACE TRIGGER guard_project_archive_owner BEFORE INSERT OR UPDATE OR DELETE
    ON {schema}.registry_mask_annotations FOR EACH ROW
    EXECUTE FUNCTION {schema}.guard_indirect_project_archive_owner('via_registry_workspace', 'workspace_id');
CREATE OR REPLACE TRIGGER guard_project_archive_owner BEFORE INSERT OR UPDATE OR DELETE
    ON {schema}.registry_model_evidence FOR EACH ROW
    EXECUTE FUNCTION {schema}.guard_indirect_project_archive_owner('via_registry_workspace', 'workspace_id');
CREATE OR REPLACE TRIGGER guard_project_archive_owner BEFORE INSERT OR UPDATE OR DELETE
    ON {schema}.registry_reviews FOR EACH ROW
    EXECUTE FUNCTION {schema}.guard_indirect_project_archive_owner('via_registry_workspace', 'workspace_id');
CREATE OR REPLACE TRIGGER guard_project_archive_owner BEFORE INSERT OR UPDATE OR DELETE
    ON {schema}.roi_annotation_reviews FOR EACH ROW
    EXECUTE FUNCTION {schema}.guard_indirect_project_archive_owner('via_roi_label_annotation', 'annotation_id');
CREATE OR REPLACE TRIGGER guard_project_archive_owner BEFORE INSERT OR UPDATE OR DELETE
    ON {schema}.roi_continuity_assemblies FOR EACH ROW
    EXECUTE FUNCTION {schema}.guard_indirect_project_archive_owner('via_roi_continuity_run', 'continuity_run_id');
CREATE OR REPLACE TRIGGER guard_project_archive_owner BEFORE INSERT OR UPDATE OR DELETE
    ON {schema}.roi_continuity_links FOR EACH ROW
    EXECUTE FUNCTION {schema}.guard_indirect_project_archive_owner('via_roi_continuity_run', 'continuity_run_id');
CREATE OR REPLACE TRIGGER guard_project_archive_owner BEFORE INSERT OR UPDATE OR DELETE
    ON {schema}.selection_operation_results FOR EACH ROW
    EXECUTE FUNCTION {schema}.guard_indirect_project_archive_owner('via_selection_operation', 'operation_id');
CREATE OR REPLACE TRIGGER guard_project_archive_owner BEFORE INSERT OR UPDATE OR DELETE
    ON {schema}.telemetry_observations FOR EACH ROW
    EXECUTE FUNCTION {schema}.guard_indirect_project_archive_owner('via_telemetry_stream', 'stream_id');

-- A retiring dedicated namespace is reclaimed as a whole. Its content
-- addresses do not belong in the deployment-wide legacy candidate queue.
CREATE OR REPLACE FUNCTION {schema}.enqueue_object_gc_candidates()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    column_name text;
    old_hash text;
    new_hash text;
BEGIN
    IF TG_OP='DELETE' AND EXISTS (
        SELECT 1 FROM {schema}.project_removal_operations
        WHERE project_id::text=current_setting('pelagia.remove_project',true)
          AND store_marker IS NOT NULL AND {schema}.project_removal_authorized(project_id)
    ) THEN RETURN OLD; END IF;
    FOREACH column_name IN ARRAY TG_ARGV LOOP
        old_hash := to_jsonb(OLD) ->> column_name;
        IF old_hash IS NULL OR btrim(old_hash) = '' THEN
            CONTINUE;
        END IF;

        IF TG_OP = 'UPDATE' THEN
            new_hash := to_jsonb(NEW) ->> column_name;
            IF old_hash IS NOT DISTINCT FROM new_hash THEN
                CONTINUE;
            END IF;
        END IF;

        INSERT INTO {schema}.object_gc_candidates (hash)
        VALUES (old_hash)
        ON CONFLICT (hash) DO UPDATE
        SET enqueued_at = EXCLUDED.enqueued_at;
    END LOOP;

    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$;

