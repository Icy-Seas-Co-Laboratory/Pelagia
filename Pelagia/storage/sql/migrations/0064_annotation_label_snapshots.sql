-- Preserve the label identity rendered at assertion time. Existing annotation
-- history remains explicitly unknown rather than being rewritten from today's
-- mutable label catalog.

ALTER TABLE {schema}.roi_label_annotations
    ADD COLUMN IF NOT EXISTS label_snapshot jsonb;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'roi_label_annotations_label_snapshot_object_check'
          AND connamespace = '{schema}'::regnamespace
    ) THEN
        ALTER TABLE {schema}.roi_label_annotations
            ADD CONSTRAINT roi_label_annotations_label_snapshot_object_check
            CHECK (label_snapshot IS NULL OR jsonb_typeof(label_snapshot) = 'object');
    END IF;
END $$;

CREATE OR REPLACE FUNCTION {schema}.snapshot_annotation_label()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    label {schema}.classification_labels%ROWTYPE;
BEGIN
    SELECT * INTO label
      FROM {schema}.classification_labels
     WHERE id = NEW.label_id AND project_id = NEW.project_id
     FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = '23503',
            MESSAGE = 'Annotation label is unavailable in this project.';
    END IF;
    NEW.label_snapshot := jsonb_build_object(
        'schema', 'pelagia.annotation-label-snapshot.v1',
        'label_id', label.id,
        'project_id', label.project_id,
        'name', label.name,
        'display_name', label.display_name,
        'stable_concept_id', label.stable_concept_id,
        'parent_label_id', label.parent_label_id,
        'rank', label.rank,
        'description', label.description,
        'metadata', label.metadata,
        'vocabulary_revision_id', label.metadata ->> 'vocabulary_revision_id',
        'vocabulary_concept_id', label.metadata ->> 'vocabulary_concept_id'
    );
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS roi_label_annotations_snapshot_label
    ON {schema}.roi_label_annotations;
CREATE TRIGGER roi_label_annotations_snapshot_label
    BEFORE INSERT ON {schema}.roi_label_annotations
    FOR EACH ROW EXECUTE FUNCTION {schema}.snapshot_annotation_label();
