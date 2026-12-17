<script lang="ts">
	import { newRequestId } from '@pelagia/desktop-ui/request-id';
	import { untrack } from 'svelte';
	import type { PelagiaClient, Schema } from '@pelagia/api-client';
	import { conceptName, type VocabularyConcept } from './vocabulary';
	import { explicitSelectionScope, freezePopulation } from './freezePopulation';
	let { client, signal, scope, selectedIds, frozenSelection, labels, concepts, ready, onchanged }: {
		client: PelagiaClient | null; signal: AbortSignal; scope: Schema['ObservationScope']; selectedIds: ReadonlySet<string>;
		frozenSelection?: Schema['FrozenObservationSelection'] | null; labels: Schema['Label'][]; concepts: VocabularyConcept[];
		ready: boolean; onchanged: () => void;
	} = $props();
	type Operation = { id: string; status: string; total_count: number; processed_count: number; applied_count: number; conflict_count: number; failed_count: number; kind: string };
	let kind = $state('assign_label'), labelId = $state(''), conceptId = $state(''), reviewStatus = $state('verified');
	let operation = $state<Operation | null>(null), busy = $state(false), error = $state('');
	let retryIntent: { key: string; request_id: string } | null = null;
	const selectionMode = $derived(selectedIds.size ? 'selected' : frozenSelection ? 'frozen' : 'empty');
	const count = $derived(selectionMode === 'selected' ? selectedIds.size : frozenSelection?.member_count ?? 0);
	const selectionLabel = $derived(selectionMode === 'selected' ? `${count.toLocaleString()} selected ROI${count === 1 ? '' : 's'}` : selectionMode === 'frozen' ? `${count.toLocaleString()} matching ROI${count === 1 ? '' : 's'}` : 'No ROIs selected');
	$effect(() => { client; untrack(() => { operation = null; busy = false; error = ''; retryIntent = null; }); });
	$effect(() => {
		const pending = operation;
		if (!client || !pending || !['queued', 'running'].includes(pending.status)) return;
		const source = client, abort = new AbortController(), combined = AbortSignal.any([signal, abort.signal]);
		const timer = window.setTimeout(() => {
			void source.request<Operation>(`/v2/selection-operations/${pending.id}`, { signal: combined }).then((result) => {
				if (combined.aborted) return;
				operation = result;
				if (!['queued', 'running'].includes(result.status)) onchanged();
			}).catch((reason: unknown) => { if (!combined.aborted) error = reason instanceof Error ? reason.message : 'Batch status unavailable.'; });
		}, 1200);
		return () => { window.clearTimeout(timer); abort.abort(); };
	});
	async function submit() {
		const source = client;
		if (!source || busy || !count || !ready) return;
		busy = true; error = '';
		try {
			const ids = [...selectedIds].sort();
			const operationParams = {
				kind,
				...(kind === 'assign_label' ? { label_id: labelId } : kind === 'set_review_status' ? { review_status: reviewStatus } : { concept_ids: [conceptId] }),
			};
			const selectionScope = explicitSelectionScope(scope);
			const intent = JSON.stringify({ selectionMode, scope: selectionScope, ids, frozen: frozenSelection?.id, ...operationParams });
			if (retryIntent?.key !== intent) retryIntent = { key: intent, request_id: newRequestId() };
			const requestId = retryIntent.request_id;
			const selection = selectionMode === 'frozen' ? frozenSelection : await freezePopulation(source, {
				request_id: requestId, ...selectionScope, observation_ids: ids, exclude_ids: [],
			}, signal);
			if (!selection || signal.aborted) return;
			operation = await source.request<Operation>('/v2/selection-operations', { method: 'POST', signal, body: JSON.stringify({
				request_id: requestId, selection_id: selection.id, ...operationParams,
			}) });
			retryIntent = null;
		} catch (reason) { if (!signal.aborted) error = reason instanceof Error ? reason.message : 'Batch could not be submitted.'; }
		finally { if (!signal.aborted) busy = false; }
	}
	async function operationAction(action: 'cancel' | 'undo') {
		if (!client || !operation || busy) return;
		busy = true; error = '';
		try { operation = await client.request<Operation>(`/v2/selection-operations/${operation.id}/${action}`, { method: 'POST', signal, body: JSON.stringify({ request_id: newRequestId() }) }); }
		catch (reason) { if (!signal.aborted) error = reason instanceof Error ? reason.message : 'Operation unavailable.'; }
		finally { if (!signal.aborted) busy = false; }
	}
</script>
<section aria-label="Batch annotation tools" class="batch-tools">
		<div class="controls"><strong>Batch</strong><span class="selection" title="Batch actions apply to the current selection.">{selectionLabel}</span>
		<label>Action<select aria-label="Batch action" bind:value={kind}><option value="assign_label">Assign label</option><option value="add_tags">Add descriptor</option><option value="remove_tags">Remove descriptor</option><option value="set_review_status">Review decision</option></select></label>
		{#if kind === 'assign_label'}<label>Label<select aria-label="Batch label" bind:value={labelId}><option value="">Choose label</option>{#each labels as label}<option value={label.id}>{label.display_name ?? label.name}</option>{/each}</select></label>
		{:else if kind === 'set_review_status'}<label>Decision<select aria-label="Batch review decision" bind:value={reviewStatus}><option value="verified">Verified</option><option value="needs_review">Needs review</option><option value="rejected">Rejected</option></select></label>
		{:else}<label>Descriptor<select aria-label="Batch descriptor" bind:value={conceptId}><option value="">Choose descriptor</option>{#each concepts.filter((concept) => concept.kind !== 'taxonomy' && concept.selectable) as concept}<option value={concept.id}>{concept.kind === 'image_tag' ? 'Image' : 'Target'} · {conceptName(concept)}</option>{/each}</select></label>{/if}
		<button type="button" class="apply" disabled={!ready || busy || !count || (kind === 'assign_label' ? !labelId : kind !== 'set_review_status' && !conceptId)} onclick={() => void submit()}>{busy ? 'Submitting…' : count ? `Apply to ${count.toLocaleString()} ROIs` : 'Apply'}</button>
	</div>
	{#if operation}<div class="progress" role="status"><span>{operation.status} · {operation.processed_count}/{operation.total_count} processed · {operation.applied_count} applied · {operation.conflict_count} conflicts · {operation.failed_count} failed</span>{#if ['queued','running'].includes(operation.status)}<button type="button" disabled={busy} onclick={() => void operationAction('cancel')}>Cancel batch</button>{:else if operation.applied_count > 0 && operation.kind !== 'undo'}<button type="button" disabled={busy} onclick={() => void operationAction('undo')}>Undo batch</button>{/if}</div>{/if}
	{#if error}<p role="alert">{error}</p>{/if}
</section>
<style>
	.batch-tools { border-top: 1px solid var(--wb-divider); padding: .35rem .7rem; font-size: var(--wb-font-caption); }.controls, .progress { display: flex; flex-wrap: wrap; align-items: end; gap: .3rem .45rem; }label { display: grid; gap: .1rem; min-width: 0; max-width: 14rem; }select { max-width: 100%; min-width: 0; }.selection { color: var(--wb-text-secondary); white-space: nowrap; }.apply { color: var(--wb-accent-strong); background: var(--wb-accent-soft); border-color: var(--wb-accent); }.progress { margin-top: .3rem; align-items: center; }p { color: var(--wb-bad); margin: .25rem 0; }
</style>
