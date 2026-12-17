import type { PelagiaClient, Schema } from '@pelagia/api-client';
import type { PlotDefinition } from './plotFilters';
import type { GeometryRanges } from './geometryFilters';

export type ReviewQuerySession = {
	search: string; method: string; sort: Schema['ObservationQuery']['sort']; direction: 'asc' | 'desc';
	pageSize: 100 | 250; seed: number; annotationState: Schema['ObservationScope']['annotation_state']; labelId: string;
	reviewState: Schema['ObservationScope']['review_state']; evidenceState: Schema['ObservationScope']['evidence_state'];
	confidenceMin?: number; confidenceMax?: number; prototypeMin?: number; prototypeMax?: number;
	disagreement: boolean; tagIds: string[]; tagMode: 'any' | 'all' | 'none'; plots: PlotDefinition[];
	analysisProductId: string; cluster?: number; collectionId?: string; geometry?: GeometryRanges;
};

// Connection identity includes authorization. No tokens or scientific results go
// into localStorage, and a new login cannot restore another user's query state.
const sessions = new WeakMap<PelagiaClient, Map<string, ReviewQuerySession>>();
export function reviewQuerySession(client: PelagiaClient, project: string): ReviewQuerySession | undefined {
	return sessions.get(client)?.get(project);
}
export function saveReviewQuerySession(client: PelagiaClient, project: string, value: ReviewQuerySession): void {
	const projects = sessions.get(client) ?? new Map<string, ReviewQuerySession>();
	projects.set(project, JSON.parse(JSON.stringify(value)) as ReviewQuerySession);
	sessions.set(client, projects);
}
