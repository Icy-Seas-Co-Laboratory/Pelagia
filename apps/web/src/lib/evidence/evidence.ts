export type EvidenceItem = {
	refinement_id: string; candidate_id: string; roi_index: number; status: 'ok' | 'failed';
	input_sha256: string; duration_ms?: number | null; decision?: Record<string, unknown>;
	probabilities?: Record<string, unknown>[];
	embedding?: { dimension: number; dtype: string; normalized: boolean | null; l2_norm: number } | null;
	evidence?: Record<string, unknown>; clustering_evidence?: Record<string, unknown> | null;
	secondary_heads?: unknown; error?: { type: string; message: string };
};
export type EvidenceRow<T extends { area: number } = { area: number }> = { roi: T; item: EvidenceItem; index: number };

function name(row: Record<string, unknown>): string | null {
	for (const key of ['label_name', 'class_name', 'display_name', 'label']) {
		if (key === 'label' && row.label_source === 'unresolved') continue;
		const value = row[key];
		if (typeof value === 'string' && value.trim()) return value.trim();
	}
	return null;
}
export function classLabel(row: Record<string, unknown>): string {
	return name(row) ?? (typeof row.label === 'string' && row.label.trim() ? row.label : null) ?? (row.class_index != null ? `Class ${row.class_index}` : row.label_id != null ? `Label ${row.label_id}` : row.class_id != null ? `Class ${row.class_id}` : 'Unresolved class');
}
export function probability(row: Record<string, unknown> | undefined): number | null {
	const value = row?.probability ?? row?.score;
	return typeof value === 'number' && Number.isFinite(value) ? value : null;
}
function decisionProbability(item: EvidenceItem): Record<string, unknown> | undefined {
	const decision = item.decision;
	if (!decision) return undefined;
	return item.probabilities?.find((row) => {
		for (const key of ['class_index', 'label_id', 'class_id']) {
			if (decision[key] != null && row[key] != null) return String(decision[key]) === String(row[key]);
		}
		return Boolean(name(decision) && name(decision) === name(row));
	});
}
export function clusterDecision(item: EvidenceItem): Record<string, unknown> | null {
	const decision = item.clustering_evidence?.decision;
	return decision && typeof decision === 'object' && !Array.isArray(decision) ? decision as Record<string, unknown> : null;
}
export function clusterSimilarity(item: EvidenceItem): number | null {
	if (item.status !== 'ok') return null;
	const value = clusterDecision(item)?.similarity;
	return typeof value === 'number' && Number.isFinite(value) ? value : null;
}
export function decisionLabel(item: EvidenceItem): string {
	if (item.status !== 'ok') return 'Inference failed';
	if (item.decision?.abstained === true) return 'Abstained';
	const decision = item.decision ?? {};
	const label = name(decision) ?? name(decisionProbability(item) ?? {});
	if (label) return label;
	if (decision.class_index != null || decision.label_id != null || decision.class_id != null) return classLabel(decision);
	if (decision.cluster_id != null) return String(decision.cluster_id);
	const cluster = clusterDecision(item);
	if (cluster?.novel === true) return 'Novel · no cluster assigned';
	if (cluster?.abstained === true) return 'Abstained · no cluster assigned';
	if (cluster?.cluster_id != null) return String(cluster.cluster_id);
	return item.clustering_evidence ? 'Cluster evidence' : item.embedding ? 'Embedding evidence' : 'No class decision';
}
export function confidence(item: EvidenceItem): number | null {
	if (item.status !== 'ok' || item.decision?.abstained === true) return null;
	return probability(item.decision) ?? probability(decisionProbability(item));
}
/** Recorded prototype evidence is a separate classifier aid, not cluster evidence. */
export function prototypeDecision(item: EvidenceItem): Record<string, unknown> | null {
	const packet = item.evidence?.prototype;
	if (item.status !== 'ok' || !packet || typeof packet !== 'object' || Array.isArray(packet)) return null;
	const row = packet as Record<string, unknown>;
	return { ...row, class_index: row.class_index ?? row.predicted_class };
}
export function prototypeLabel(item: EvidenceItem): string {
	const row = prototypeDecision(item);
	if (!row) return 'Unavailable';
	if (row.abstained === true) return 'Abstained';
	const match = item.probabilities?.find((candidate) => row.class_index != null && candidate.class_index != null && String(row.class_index) === String(candidate.class_index));
	return name(row) ?? (match ? classLabel(match) : classLabel(row));
}
export function prototypeSimilarity(item: EvidenceItem): number | null {
	const row = prototypeDecision(item);
	const score = row?.nearest_similarity ?? row?.similarity;
	return typeof score === 'number' && Number.isFinite(score) ? score : null;
}
export function evidenceAgreement(item: EvidenceItem): 'agree' | 'disagree' | 'unavailable' {
	const primary = item.decision, secondary = prototypeDecision(item);
	if (item.status !== 'ok' || !primary || !secondary || primary.abstained === true || secondary.abstained === true) return 'unavailable';
	for (const key of ['class_index', 'label_id', 'class_id']) {
		if (primary[key] != null && secondary[key] != null) return String(primary[key]) === String(secondary[key]) ? 'agree' : 'disagree';
	}
	return 'unavailable';
}
/** The top-two probability gap is a comparison aid, not calibrated uncertainty. */
export function probabilityGap(item: EvidenceItem): number | null {
	if (item.status !== 'ok') return null;
	const values = (item.probabilities ?? []).map(probability).filter((value): value is number => value !== null).sort((a, b) => b - a);
	return values.length > 1 ? values[0] - values[1] : null;
}
export function percent(value: number | null): string {
	return value === null ? '—' : `${(value * 100).toFixed(1)}%`;
}
export function sortEvidence<T extends EvidenceRow>(rows: T[], sort: string, direction: 'asc' | 'desc', randomSeed = 0): T[] {
	const value = (row: EvidenceRow): number | string | null => {
		if (sort === 'random') { let hash = (2166136261 ^ randomSeed) >>> 0; for (const character of row.item.refinement_id) hash = Math.imul(hash ^ character.charCodeAt(0), 16777619) >>> 0; return hash; }
		if (sort === 'label') return decisionLabel(row.item);
		if (sort === 'confidence') return confidence(row.item);
		if (sort === 'similarity') return clusterSimilarity(row.item);
		if (sort === 'margin') return probabilityGap(row.item);
		if (sort === 'area') return Number.isFinite(row.roi.area) ? row.roi.area : null;
		return row.index;
	};
	return [...rows].sort((a, b) => {
		const left = value(a), right = value(b);
		// Unknown evidence remains last in both directions; ties retain source order.
		if (left === null || right === null) return left === right ? a.index - b.index : left === null ? 1 : -1;
		const result = typeof left === 'string' && typeof right === 'string' ? left.localeCompare(right, undefined, { numeric: true }) : Number(left) - Number(right);
		return (direction === 'asc' ? result : -result) || a.index - b.index;
	});
}
