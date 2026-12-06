import type { PelagiaClient, Schema } from '@pelagia/api-client';

export type FreezeTask = { id: string; status: string; selection_id?: string | null; error?: string | null };

/** Explicit membership ignores browse filters but retains the evidence being reviewed. */
export function explicitSelectionScope(scope: Schema['ObservationScope']): Schema['ObservationScope'] {
	return { population: scope.population, model_source_id: scope.model_source_id,
		evidence_source_run_id: scope.evidence_source_run_id, inference_run_id: scope.inference_run_id,
		annotation_state: 'any', review_state: 'any', evidence_state: 'any', evidence_disagreement: false };
}

/** The task captures a single database snapshot; polling never reruns its query. */
export async function freezePopulation(client: PelagiaClient, body: Schema['FreezeObservationSelection'], signal: AbortSignal, onstatus?: (task: FreezeTask) => void): Promise<Schema['FrozenObservationSelection']> {
	let task = await client.request<FreezeTask>('/v2/selections/observations/async', { method: 'POST', signal, body: JSON.stringify(body) });
	onstatus?.(task);
	while (['queued', 'running'].includes(task.status)) {
		await new Promise<void>((resolve, reject) => {
			signal.throwIfAborted();
			const cancelled = () => { window.clearTimeout(timer); reject(signal.reason); };
			const timer = window.setTimeout(() => { signal.removeEventListener('abort', cancelled); resolve(); }, 700);
			signal.addEventListener('abort', cancelled, { once: true });
		});
		task = await client.request<FreezeTask>(`/v2/selections/observations/async/${task.id}`, { signal });
		onstatus?.(task);
	}
	if (task.status !== 'completed' || !task.selection_id) throw new Error(task.error || `Selection preparation ${task.status}.`);
	return client.request<Schema['FrozenObservationSelection']>(`/v2/selections/${task.selection_id}`, { signal });
}
