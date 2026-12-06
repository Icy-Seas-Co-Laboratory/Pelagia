import { expect, test } from '@playwright/test';
import { evidenceAgreement, prototypeLabel, prototypeSimilarity, type EvidenceItem } from '../src/lib/evidence/evidence';

const packet = (prototype: Record<string, unknown>, primary: Record<string, unknown> = { class_index: 4 }): EvidenceItem => ({
	refinement_id: 'r', candidate_id: 'c', roi_index: 0, status: 'ok', input_sha256: 'a', decision: primary,
	probabilities: [{ class_index: 4, label_name: 'Copepoda', probability: .8 }, { class_index: 9, label_name: 'Diatom', probability: .2 }],
	evidence: { prototype },
});

test('prototype comparison uses recorded class identity and preserves cosine scores', () => {
	const value = packet({ predicted_class: 9, nearest_similarity: -.21 });
	expect(prototypeLabel(value)).toBe('Diatom');
	expect(prototypeSimilarity(value)).toBe(-.21);
	expect(evidenceAgreement(value)).toBe('disagree');
	expect(evidenceAgreement(packet({ predicted_class: 4 }))).toBe('agree');
});

test('missing, abstained or incomparable prototype identities are never agreement', () => {
	expect(evidenceAgreement(packet({ label_name: 'Copepoda' }))).toBe('unavailable');
	expect(evidenceAgreement(packet({ predicted_class: 4 }, { class_index: 4, abstained: true }))).toBe('unavailable');
	const value = packet({ predicted_class: 9 });
	value.evidence = undefined;
	value.clustering_evidence = { decision: { cluster_id: '9', similarity: .9 } };
	expect(prototypeLabel(value)).toBe('Unavailable');
	expect(prototypeSimilarity(value)).toBeNull();
	expect(evidenceAgreement(value)).toBe('unavailable');
});
