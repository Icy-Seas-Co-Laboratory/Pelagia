<script lang="ts">
	import { newRequestId } from '@pelagia/desktop-ui/request-id';
	import { untrack } from 'svelte';
	import type { PelagiaClient, Schema } from '@pelagia/api-client';
	import CollectionPicker, { type CollectionChoice } from './CollectionPicker.svelte';
	import { freezePopulation } from '../review/freezePopulation';
	let { client, signal, selectionId = null, frozenCount = 0, selectedIds = new Set<string>(), scope = { population: 'retained', annotation_state: 'any', review_state: 'any', evidence_state: 'any', evidence_disagreement: false }, currentCollectionId = null, editable = false, ready = true, onchanged = () => {}, onselection = () => {} }: {
		client: PelagiaClient | null; signal: AbortSignal; selectionId?: string | null; frozenCount?: number; selectedIds?: ReadonlySet<string>; scope?: Schema['ObservationScope']; currentCollectionId?: string | null;
		editable?: boolean; ready?: boolean; onchanged?: () => void; onselection?: (id: string | null) => void;
	} = $props();
	type Operation = { id: string; kind: string; status: string; processed_count: number; total_count: number; applied_count: number; conflict_count: number; failed_count: number };
	let collections = $state<CollectionChoice[]>([]), destination = $state<CollectionChoice | null>(null), sourceId = $state(''), draft = $state('');
	let target = $state<'selected' | 'matching' | 'frozen'>('selected'), action = $state<'add' | 'remove' | 'copy' | 'move'>('add');
	let busy = $state(false), error = $state(''), status = $state(''), operation = $state<Operation | null>(null), refreshRevision = $state(0);
	let retryIntent: { key: string; requestId: string; selectionId: string | null } | null = null;
	const operationId = $derived(operation?.id ?? null);
	const effectiveTarget = $derived(target === 'selected' && !selectedIds.size ? (selectionId ? 'frozen' : 'matching') : target);
	const needsSource = $derived(action === 'copy' || action === 'move');
	$effect(() => { sourceId = currentCollectionId ?? ''; });
	$effect(() => {
		const source = client; refreshRevision;
		if (!source) { collections = []; return; }
		const request = new AbortController(), combined = AbortSignal.any([signal, request.signal]);
		void source.request<{ collections: CollectionChoice[] }>('/v2/collections?limit=100', { signal: combined })
			.then((result) => { if (!combined.aborted) collections = result.collections; })
			.catch((reason) => { if (!combined.aborted) error = reason instanceof Error ? reason.message : 'Collections unavailable.'; });
		return () => request.abort();
	});
	$effect(() => { client; untrack(() => { operation = null; destination = null; draft = ''; busy = false; error = ''; status = ''; retryIntent = null; }); });
	$effect(() => {
		const source = client, id = operationId;
		if (!source || !id) return;
		const request = new AbortController(), combined = AbortSignal.any([signal, request.signal]);
		let timer: ReturnType<typeof setTimeout>;
		const poll = async () => {
			try {
				const result = await source.request<Operation>(`/v2/selection-operations/${id}`, { signal: combined });
				if (combined.aborted) return;
				operation = result;
				if (['queued', 'running'].includes(result.status)) timer = setTimeout(() => void poll(), 900);
				else { refreshRevision++; onchanged(); }
			} catch (reason) { if (!combined.aborted) error = reason instanceof Error ? reason.message : 'Collection progress unavailable.'; }
		};
		void poll();
		return () => { request.abort(); clearTimeout(timer); };
	});
	async function apply() {
		const connection = client, chosen = destination;
		if (!connection || !chosen || busy || !ready || !editable || (needsSource && (!sourceId || sourceId === chosen.id))) return;
		const intentKey = JSON.stringify({ destination: chosen.id, sourceId, action, target: effectiveTarget, selectionId, selected: [...selectedIds].sort(), scope });
		if (retryIntent?.key !== intentKey) retryIntent = { key: intentKey, requestId: newRequestId(), selectionId: null };
		const intent = retryIntent;
		busy = true; error = ''; status = 'Saving exact ROI selection…';
		try {
			if (!intent.selectionId) {
				if (effectiveTarget === 'frozen' && selectionId) intent.selectionId = selectionId;
				else {
					const specification = effectiveTarget === 'selected' ? { population: scope.population, annotation_state: 'any' as const, review_state: 'any' as const, evidence_state: 'any' as const, evidence_disagreement: false, observation_ids: [...selectedIds], exclude_ids: [] } : { ...scope, observation_ids: null, exclude_ids: [] };
					const frozen = await freezePopulation(connection, { ...specification, request_id: intent.requestId }, signal);
					intent.selectionId = frozen.id;
				}
			}
			const result = await connection.request<Operation>(`/v2/collections/${chosen.id}/operations`, { method: 'POST', signal, body: JSON.stringify({ request_id: intent.requestId, selection_id: intent.selectionId, action, source_collection_id: needsSource ? sourceId : null }) });
			if (!signal.aborted && connection === client) { operation = result; retryIntent = null; status = ''; }
		} catch (reason) { if (!signal.aborted && connection === client) { status = ''; error = reason instanceof Error ? reason.message : 'Collection operation failed.'; } }
		finally { if (connection === client) busy = false; }
	}
	async function cancel() {
		if (!client || !operation) return;
		try { operation = await client.request<Operation>(`/v2/selection-operations/${operation.id}/cancel`, { method: 'POST', signal, body: JSON.stringify({ request_id: newRequestId() }) }); }
		catch (reason) { if (!signal.aborted) error = reason instanceof Error ? reason.message : 'Cancellation failed.'; }
	}
</script>
<section class="collection-manager" aria-label="Manage ROI collections">
	<header><h3>Collection actions</h3><button class="quiet" type="button" onclick={() => refreshRevision++}>Refresh</button></header>
	<p>Collections change membership; copying keeps the same ROI and annotation history.</p>
	<CollectionPicker {client} {signal} bind:value={draft} disabled={!editable || busy} label="Destination collection" onselect={(item) => destination = item} oncreated={() => refreshRevision++} />
	{#if destination}<div class="chosen"><strong>{destination.name}</strong><button type="button" onclick={() => onselection(destination?.id ?? null)}>Show collection</button></div>{/if}
	<div class="actions"><button type="button" onclick={() => onselection(null)}>Show all ROIs</button></div>
	{#if editable}
		<label>Target<select aria-label="Collection operation target" bind:value={target}><option value="selected">Selected ROIs ({selectedIds.size})</option><option value="matching">All currently matching ROIs</option><option value="frozen" disabled={!selectionId}>All matching ({frozenCount})</option></select></label>
		<p>Applying to {effectiveTarget === 'selected' ? `${selectedIds.size} selected ROIs` : effectiveTarget === 'frozen' ? `${frozenCount} matching ROIs` : 'the complete current query'}.</p>
		<label>Action<select aria-label="Collection membership action" bind:value={action}><option value="add">Add to collection</option><option value="copy">Copy from collection</option><option value="move">Move from collection</option><option value="remove">Remove from collection</option></select></label>
		{#if needsSource}<label>Source collection<select aria-label="Source collection" bind:value={sourceId}><option value="">Choose source collection</option>{#each collections as collection (collection.id)}<option value={collection.id}>{collection.name}</option>{/each}</select></label>{/if}
		<button class="apply" type="button" disabled={!ready || busy || !destination || (needsSource && (!sourceId || sourceId === destination.id))} onclick={() => void apply()}>{busy ? 'Preparing…' : 'Apply collection action'}</button>
	{/if}
	{#if status}<p role="status">{status}</p>{/if}
	{#if operation}<div role="status">{operation.status} · {operation.processed_count.toLocaleString()}/{operation.total_count.toLocaleString()} processed · {operation.applied_count.toLocaleString()} applied · {operation.conflict_count.toLocaleString()} conflicts{#if operation.failed_count} · {operation.failed_count} failed{/if}</div>{#if ['queued', 'running'].includes(operation.status)}<button type="button" onclick={() => void cancel()}>Cancel collection action</button>{/if}{/if}
	{#if error}<p role="alert">{error}</p>{/if}
</section>
<style>
	.collection-manager{display:grid;gap:.4rem;border-top:1px solid var(--wb-divider);padding-top:.6rem;font-size:var(--wb-font-caption)}header,.actions,.chosen{display:flex;gap:.35rem;align-items:center;justify-content:space-between}h3,p{margin:0}h3{font-size:var(--wb-font-small)}p{color:var(--wb-text-secondary)}label{display:grid;gap:.2rem}select{min-width:0;width:100%}.actions{justify-content:flex-start;flex-wrap:wrap}.chosen strong{overflow-wrap:anywhere}.apply{background:var(--wb-accent-soft);color:var(--wb-accent-strong)}p[role=alert]{color:var(--wb-bad)}
</style>
