export type VocabularyConcept = {
	id: string; stable_concept_id: string; kind: 'taxonomy' | 'target_tag' | 'image_tag'; name: string;
	display_name?: string | null; parent_concept_id?: string | null; selectable: boolean;
	exclusive_within_parent?: boolean; deprecated_at?: string | null; metadata?: Record<string, unknown>;
};
export type VocabularyRevision = {
	id: string; name: string; state: string; revision: number; source_key?: string | null;
	manifest: Record<string, unknown>; concepts?: VocabularyConcept[];
};
export const conceptName = (concept: VocabularyConcept) => concept.display_name || concept.name;
