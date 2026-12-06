<script lang="ts">
	import { untrack } from 'svelte';
	import type { PelagiaClient } from '@pelagia/api-client';
	import { confidence, decisionLabel, percent, type EvidenceItem } from '../evidence/evidence';
	import TableControls from '../workbench/TableControls.svelte';
	import TableSortButton from '../workbench/TableSortButton.svelte';
	import type { TableColumn, TableSettings } from '../workbench/tablePreferences';
	import TableRowPreview from './TableRowPreview.svelte';
	import type { TableObservation } from './ObservationTable.svelte';

	export type RegistryAnnotationSummary = NonNullable<TableObservation['current_annotation']>;
	export type RegistryObservation = TableObservation & { review_decision?: { status: string } | null };

	let {
		observations,
		client,
		signal,
		inverted = false,
		selectedIds,
		focusedId = null,
		mayAnnotate = false,
		sort = 'recorded', direction = 'asc', onsort,
		onfocus,
		onselect,
		onopen,
		onannotate,
	}: {
		observations: RegistryObservation[];
		client: PelagiaClient | null;
		signal: AbortSignal;
		inverted?: boolean;
		selectedIds: ReadonlySet<string>;
		focusedId?: string | null;
		mayAnnotate?: boolean;
		sort?: string; direction?: 'asc' | 'desc'; onsort?: (sort: string, direction: 'asc' | 'desc') => void;
		onfocus: (id: string) => void;
		onselect: (id: string, action: 'toggle' | 'range', anchorId?: string) => void;
		onopen: (id: string) => void;
		onannotate: (id: string) => void;
	} = $props();

	let selectionAnchor = $state<string | null>(null);
	let table = $state<TableSettings>({ columns: ['preview', 'label', 'ml', 'review', 'source', 'actions'], sort: 'recorded', direction: 'asc' });
	const columns: TableColumn[] = [
		{ id: 'preview', label: 'ROI', required: true }, { id: 'label', label: 'Current label', required: true },
		{ id: 'ml', label: 'ML evidence' }, { id: 'review', label: 'Review' },
		{ id: 'source', label: 'Source' }, { id: 'actions', label: 'Actions' },
	];
	const sortOptions = [
		{ id: 'recorded', label: 'Query order' }, { id: 'annotation', label: 'Human label' },
		{ id: 'ml', label: 'ML label' }, { id: 'ml_confidence', label: 'ML confidence' },
		{ id: 'prototype_similarity', label: 'Prototype similarity' }, { id: 'source', label: 'Source' },
		{ id: 'area', label: 'Area (px²)' }, { id: 'random', label: 'Random' },
	];
	$effect(() => {
		const nextSort = sort === 'ml_label' ? 'ml' : sort;
		untrack(() => { table = { ...table, sort: nextSort, direction }; });
	});
	const keyboardTarget = $derived(focusedId && observations.some((item) => item.id === focusedId) ? focusedId : observations[0]?.id);

	function evidenceItem(observation: RegistryObservation): EvidenceItem | null {
		const evidence = observation.model_evidence;
		return evidence ? { refinement_id: evidence.id, candidate_id: evidence.id, roi_index: 0, status: 'ok', input_sha256: evidence.input_sha256, decision: evidence.decision ?? undefined, probabilities: evidence.probabilities ?? undefined } : null;
	}
	function mlLabel(observation: RegistryObservation): string | null { const evidence = evidenceItem(observation); return evidence ? decisionLabel(evidence) : null; }
	function mlConfidence(observation: RegistryObservation): string | null { const evidence = evidenceItem(observation); return evidence && confidence(evidence) !== null ? percent(confidence(evidence)) : null; }
	function humanLabel(observation: RegistryObservation): string | null { return observation.current_annotation?.label_name?.trim() || null; }
	function primaryLabel(observation: RegistryObservation): string { return humanLabel(observation) || mlLabel(observation) || 'Unlabeled'; }
	function labelSource(observation: RegistryObservation): string { return humanLabel(observation) ? `Human${observation.current_annotation?.status ? ` · ${observation.current_annotation.status}` : ''}` : mlLabel(observation) ? 'ML prediction' : 'No annotation'; }
	function focus(id: string, event: MouseEvent): void { onfocus(id); if (event.shiftKey && event.detail === 1) select(id, 'range'); else if (!event.shiftKey) selectionAnchor = id; }
	function select(id: string, action: 'toggle' | 'range'): void {
		if (action === 'range') { const anchor = selectionAnchor && observations.some((item) => item.id === selectionAnchor) ? selectionAnchor : id; selectionAnchor = anchor; onselect(id, 'range', anchor); return; }
		selectionAnchor = id; onselect(id, 'toggle');
	}
	function keydown(observation: RegistryObservation, event: KeyboardEvent): void {
		if (event.key === 'Enter') { event.preventDefault(); onfocus(observation.id); onopen(observation.id); return; }
		if (event.key === ' ') { event.preventDefault(); onfocus(observation.id); select(observation.id, event.shiftKey ? 'range' : 'toggle'); return; }
		const offset = event.key === 'ArrowLeft' || event.key === 'ArrowUp' ? -1 : event.key === 'ArrowRight' || event.key === 'ArrowDown' ? 1 : 0;
		if (!offset) return;
		event.preventDefault(); const index = observations.findIndex((item) => item.id === observation.id); const next = observations[Math.max(0, Math.min(observations.length - 1, index + offset))];
		if (!next) return; if (event.shiftKey) select(next.id, 'range'); else selectionAnchor = next.id; onfocus(next.id); document.getElementById(rowId(next.id))?.focus();
	}
	function rowId(id: string): string { return `registry-row-${id}`; }
	function setSort(column: string): void {
		const next = column === 'ml' ? 'ml_label' : column;
		onsort?.(next, next === sort && direction === 'asc' ? 'desc' : 'asc');
	}
</script>

<section class="registry" aria-label="Annotation registry">
	<header class="registry-tools"><h3>Annotation registry</h3><TableControls {columns} preferenceKey="review.annotation-registry" bind:settings={table} {sortOptions} showSort={false} persistSort={false} /></header>
	<div class="table-wrap"><table aria-label="Annotation registry table"><thead><tr>{#each table.columns as column (column)}
		{#if column === 'preview'}<th scope="col">ROI</th>
		{:else if column === 'label'}<th scope="col">Current label</th>
		{:else if column === 'ml'}<th scope="col" aria-sort={table.sort === 'ml' ? (table.direction === 'asc' ? 'ascending' : 'descending') : 'none'}><TableSortButton label="ML evidence" column="ml" sort={table.sort} direction={table.direction} onsort={setSort} /></th>
		{:else if column === 'review'}<th scope="col">Review</th>
		{:else if column === 'source'}<th scope="col" aria-sort={table.sort === 'source' ? (table.direction === 'asc' ? 'ascending' : 'descending') : 'none'}><TableSortButton label="Source" column="source" sort={table.sort} direction={table.direction} onsort={setSort} /></th>
		{:else if column === 'actions'}<th scope="col" aria-label="Actions"></th>{/if}
	{/each}</tr></thead><tbody>
		{#each observations as observation (observation.id)}
			<tr data-focusable-row class:focused={observation.id === focusedId} class:selected={selectedIds.has(observation.id)} onclick={(event) => focus(observation.id, event)} ondblclick={(event) => { if (!event.shiftKey) select(observation.id, 'toggle'); }}>
				{#each table.columns as column (column)}
					{#if column === 'preview'}<td class="preview"><button id={rowId(observation.id)} type="button" tabindex={keyboardTarget === observation.id ? 0 : -1} aria-pressed={selectedIds.has(observation.id)} aria-label={`${primaryLabel(observation)}; ${labelSource(observation)}`} onkeydown={(event) => keydown(observation, event)}><TableRowPreview observationId={observation.id} {client} {signal} {inverted} size={64} /></button></td>
					{:else if column === 'label'}<td class="label"><strong>{primaryLabel(observation)}</strong><small>{labelSource(observation)}</small></td>
					{:else if column === 'ml'}<td class="ml">{#if mlLabel(observation)}<strong>{mlLabel(observation)}</strong>{#if mlConfidence(observation)}<small>Confidence {mlConfidence(observation)}</small>{/if}{:else}<span>—</span>{/if}</td>
					{:else if column === 'review'}<td>{observation.review_decision?.status?.replaceAll('_', ' ') ?? 'Unreviewed'}</td>
					{:else if column === 'source'}<td class="source" title={observation.asset_filename}>{observation.asset_filename}</td>
					{:else if column === 'actions'}<td class="actions"><button type="button" onclick={(event) => { event.stopPropagation(); onopen(observation.id); }}>Inspect</button>{#if mayAnnotate}<button class="assign" type="button" onclick={(event) => { event.stopPropagation(); onannotate(observation.id); }}>Assign</button>{/if}</td>{/if}
				{/each}
			</tr>
		{/each}
	</tbody></table></div>
</section>

<style>
	.registry { height: 100%; min-height: 0; display: flex; flex-direction: column; color: var(--wb-text); background: var(--wb-bg); }
	.registry-tools { display: flex; align-items: center; gap: .4rem; padding: .35rem .65rem; border-bottom: 1px solid var(--wb-divider); background: var(--wb-surface); }.registry-tools h3 { flex: 1; margin: 0; font-size: var(--wb-font-heading); }
	.table-wrap { flex: 1; min-height: 0; overflow: auto; }table { width: 100%; min-width: 47rem; border-collapse: collapse; font-size: var(--wb-font-small); }th { position: sticky; top: 0; z-index: 1; background: var(--wb-surface-raised); color: var(--wb-text-secondary); font-size: var(--wb-font-caption); text-align: left; }th, td { padding: .3rem .45rem; border-bottom: 1px solid var(--wb-divider); vertical-align: middle; }tbody tr { cursor: pointer; }tbody tr:hover { background: var(--wb-surface-subtle); }tbody tr.focused { background: var(--wb-focused-bg); }tbody tr.selected { background: var(--wb-selection-bg); }.preview { width: 4.5rem; padding: .2rem .4rem; }.preview button { display: block; padding: 0; border: 0; background: transparent; }.preview button:focus-visible { outline: 2px solid var(--wb-accent); outline-offset: 3px; }.label, .ml { min-width: 10rem; }.label strong, .label small, .ml strong, .ml small { display: block; }.label small, .ml small, .source { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }.source { max-width: 15rem; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }.actions { white-space: nowrap; }.actions button { min-height: var(--wb-control-compact); margin-right: .25rem; padding: .14rem .4rem; font-size: var(--wb-font-caption); }.actions .assign { color: var(--wb-accent-strong); background: var(--wb-accent-soft); border-color: var(--wb-accent); }
</style>
