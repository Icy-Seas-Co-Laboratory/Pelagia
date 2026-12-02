import type { PelagiaClient } from '@pelagia/api-client';

// Selections live only within the authenticated client and exact generation.
const selections = new WeakMap<PelagiaClient, Map<string, ReadonlySet<string>>>();

export function reviewSelection(client: PelagiaClient, generationId: string): ReadonlySet<string> | undefined {
	return selections.get(client)?.get(generationId);
}

export function saveReviewSelection(client: PelagiaClient, generationId: string, ids: ReadonlySet<string>): void {
	let session = selections.get(client);
	if (!session) selections.set(client, session = new Map());
	if (ids.size) session.set(generationId, ids);
	else session.delete(generationId);
}
