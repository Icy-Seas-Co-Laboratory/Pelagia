import { expect, test } from '@playwright/test';
import { clusterSimilarity, confidence, decisionLabel, probabilityGap, sortEvidence, type EvidenceItem, type EvidenceRow } from '../src/lib/explorer/evidence';

function item(index: number, values: Partial<EvidenceItem> = {}): EvidenceItem {
	return { refinement_id: `refinement-${index}`, candidate_id: `candidate-${index}`, roi_index: index,
		status: 'ok', input_sha256: 'a'.repeat(64), ...values };
}
function row(index: number, value: EvidenceItem): EvidenceRow {
	return { index, item: value, roi: { refinement_id: value.refinement_id, method: 'identity',
		bbox: { x: 0, y: 0, w: 10, h: 10 }, crop_bbox: { x: 0, y: 0, w: 10, h: 10 },
		area: 100, perimeter: 40, coordinate_space: 'source_frame_pixels' } };
}

test('Explorer evidence display resolves the real Oracle decision and matching probability', () => {
	// Real V2 decisions do not carry probability; a decision name can also be
	// absent while its exact indexed probability row still provides the name.
	const value = item(0, {
		decision: { class_index: 30, label_id: 'copepod-id', label: 'Unresolved class 30', label_source: 'unresolved', abstained: false },
		probabilities: [
			{ class_index: 30, label_id: 'copepod-id', label_name: 'Copepoda', probability: 0.632 },
			{ class_index: 22, label_name: 'Other', probability: 0.282 },
		],
	});
	expect(decisionLabel(value)).toBe('Copepoda');
	expect(confidence(value)).toBe(0.632);
	expect(probabilityGap(value)).toBeCloseTo(0.35);
	expect(value.decision?.class_index).toBe(30);
	expect(decisionLabel(item(1, { decision: { class_index: 42, label: 'Unresolved class 42', label_source: 'unresolved' } }))).toBe('Unresolved class 42');
});

test('Explorer evidence display sorts missing and failed scores last in either direction', () => {
	const rows = [
		row(0, item(0, { decision: { class_index: 1 }, probabilities: [{ class_index: 1, probability: 0.9 }] })),
		row(1, item(1, { decision: { class_index: 1 }, probabilities: [{ class_index: 1, probability: 0.5 }] })),
		row(2, item(2, { decision: { abstained: true } })),
		row(3, item(3, { status: 'failed', decision: { probability: 1 } })),
	];
	expect(sortEvidence(rows, 'confidence', 'asc').map((value) => value.index)).toEqual([1, 0, 2, 3]);
	expect(sortEvidence(rows, 'confidence', 'desc').map((value) => value.index)).toEqual([0, 1, 2, 3]);
	expect(rows.map((value) => value.index)).toEqual([0, 1, 2, 3]);
});

test('Explorer evidence display keeps cluster decisions and similarity distinct from confidence', () => {
	const value = item(0, { clustering_evidence: { decision: { cluster_id: 'cluster-0004', similarity: 0.81, novel: false, abstained: false } } });
	expect(decisionLabel(value)).toBe('cluster-0004');
	expect(clusterSimilarity(value)).toBe(0.81);
	expect(confidence(value)).toBeNull();
	expect(probabilityGap(value)).toBeNull();
	value.clustering_evidence = { decision: { cluster_id: null, similarity: -0.12, novel: true, abstained: true } };
	expect(decisionLabel(value)).toBe('Novel · no cluster assigned');
	expect(clusterSimilarity(value)).toBe(-0.12);
	expect(confidence(value)).toBeNull();
});
