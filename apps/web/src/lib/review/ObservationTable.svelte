<script lang="ts">
	import { selectionRange } from '#lib/workbench/selection';
	import { onMount, untrack } from 'svelte';
	import type { PelagiaClient } from '@pelagia/api-client';
	import TableRowPreview from './TableRowPreview.svelte';
	import TableControls from '../workbench/TableControls.svelte';
	import TableSortButton from '../workbench/TableSortButton.svelte';
	import type { TableColumn, TableSettings } from '../workbench/tablePreferences';
	import type { ModelEvidence } from './ModelEvidencePanel.svelte';
	import { confidence, decisionLabel, percent, type EvidenceItem } from '../evidence/evidence';

	export type TableObservation = {
		id: string;
		asset_filename: string;
		roi_index?: number | null;
		refinement_method: string;
		area: number | null;
		image_width?: number | null;
		image_height?: number | null;
		model_evidence?: ModelEvidence | null;
	current_annotation?: {
		label_name?: string | null;
		status?: string | null;
		actor_username?: string | null;
		created_at?: string | null;
	} | null;
	};

	let {
		observations,
		client,
		signal,
		selectedIds,
		focusedId = null,
		inverted = false,
		workflow = 'review',
		mayAnnotate = false,
		sort = 'recorded',
		direction = 'asc',
		onsort,
		onfocus,
		onselect,
		oninspect,
		onannotate,
	}: {
		observations: TableObservation[];
		client: PelagiaClient | null;
		signal: AbortSignal;
		selectedIds: ReadonlySet<string>;
		focusedId?: string | null;
		inverted?: boolean;
		workflow?: 'review' | 'registry';
		mayAnnotate?: boolean;
		sort?: string;
		direction?: 'asc' | 'desc';
		onsort?: (sort: string, direction: 'asc' | 'desc') => void;
		onfocus: (id: string) => void;
		onselect: (id: string, action: 'toggle' | 'range', anchorId?: string) => void;
		oninspect: (id: string) => void;
		onannotate?: (id: string) => void;
	} = $props();

	let scale = $state(1);
	let preferenceReady = $state(false);
	let tableSettings = $state<TableSettings>({
		columns: untrack(() => workflow === 'registry' ? ['preview', 'id', 'source', 'annotation', 'actions'] : ['preview', 'source', 'method', 'area', 'image_area']),
		sort: 'recorded', direction: 'asc',
	});
	let selectionAnchor = $state<string | null>(null);
	const reviewColumns: TableColumn[] = [
		{ id: 'preview', label: 'ROI preview', required: true },
		{ id: 'source', label: 'Source' },
		{ id: 'method', label: 'Method' },
		{ id: 'area', label: 'Mask area (px²)' },
		{ id: 'image_area', label: 'ROI image size' },
		{ id: 'model_decision', label: 'ML decision' },
		{ id: 'model_confidence', label: 'ML confidence' },
		{ id: 'id', label: 'Observation ID' },
	];
	const registryColumns: TableColumn[] = [
		{ id: 'preview', label: 'ROI preview', required: true },
		{ id: 'id', label: 'Observation', required: true },
		{ id: 'source', label: 'Source and crop' },
		{ id: 'annotation', label: 'Human annotation' },
		{ id: 'model_decision', label: 'ML decision' },
		{ id: 'model_confidence', label: 'ML confidence' },
		{ id: 'actions', label: 'Actions' },
		{ id: 'method', label: 'Method' },
		{ id: 'area', label: 'Mask area (px²)' },
		{ id: 'image_area', label: 'ROI image size' },
	];
	const tableColumns = $derived(workflow === 'registry' ? registryColumns : reviewColumns);
	const sortOptions = [
		{ id: 'recorded', label: 'Query order' },
		{ id: 'source', label: 'Source' },
		{ id: 'method', label: 'Method' },
		{ id: 'area', label: 'Mask area (px²)' },
		{ id: 'image_area', label: 'ROI image size' },
		{ id: 'annotation', label: 'Human annotation' },
		{ id: 'model_decision', label: 'ML decision' },
		{ id: 'model_confidence', label: 'ML confidence' },
		{ id: 'prototype_similarity', label: 'Prototype similarity' },
		{ id: 'random', label: 'Random' },
	];
	const size = $derived(Math.round(scale * (workflow === 'registry' ? 48 : 56)));
	const scalePercent = $derived(Math.round(scale * 100));
	const sortedObservations = $derived(observations);
	function tableKey(key: string): string { return key === 'ml_label' ? 'model_decision' : key === 'ml_confidence' ? 'model_confidence' : key; }
	function serverSort(key: string, nextDirection: 'asc' | 'desc'): void {
		onsort?.(key === 'model_decision' ? 'ml_label' : key === 'model_confidence' ? 'ml_confidence' : key, nextDirection);
	}
	$effect(() => {
		const key = tableKey(sort), order = direction;
		untrack(() => { tableSettings = { ...tableSettings, sort: key, direction: order }; });
	});
	const keyboardTarget = $derived(focusedId && sortedObservations.some((row) => row.id === focusedId) ? focusedId : sortedObservations[0]?.id);

	onMount(() => {
		try {
			const stored = Number(localStorage.getItem('pelagia.review.table-thumbnail-scale.v1'));
			if (Number.isFinite(stored) && stored >= .5 && stored <= 2) scale = stored;
		} catch { /* Table stays usable when browser preferences are unavailable. */ }
		preferenceReady = true;
	});

	$effect(() => {
		if (!preferenceReady) return;
		try { localStorage.setItem('pelagia.review.table-thumbnail-scale.v1', String(scale)); }
		catch { /* Keep the session value. */ }
	});

	function select(rowId: string, action: 'toggle' | 'range', anchorId?: string): void {
		if (action !== 'range') {
			selectionAnchor = rowId;
			onselect(rowId, action, anchorId);
			return;
		}
		const anchor = selectionAnchor ?? anchorId;
		if (!anchor) {
			selectionAnchor = rowId;
			onselect(rowId, 'range', rowId);
			return;
		}
		selectionAnchor = anchor;
		const start = sortedObservations.findIndex((item) => item.id === anchor);
		const end = sortedObservations.findIndex((item) => item.id === rowId);
		if (start < 0 || end < 0) {
			selectionAnchor = rowId;
			onselect(rowId, 'range', rowId);
			return;
		}
		for (const item of selectionRange(sortedObservations, (item) => item.id, anchor, rowId)) {
			if (!selectedIds.has(item.id)) onselect(item.id, 'toggle');
		}
	}

	function rowClick(rowId: string, event: MouseEvent): void {
		onfocus(rowId);
		if (event.shiftKey) {
			if (event.detail === 1) select(rowId, 'range');
			return;
		}
		selectionAnchor = rowId;
	}

	function setSort(sort: string): void {
		serverSort(sort, tableSettings.sort === sort && tableSettings.direction === 'asc' ? 'desc' : 'asc');
	}

	function keydown(row: TableObservation, event: KeyboardEvent): void {
		if (event.key === 'Enter') {
			event.preventDefault();
			onfocus(row.id);
			oninspect(row.id);
			return;
		}
		if (event.key === ' ') {
			event.preventDefault();
			onfocus(row.id);
			select(row.id, event.shiftKey ? 'range' : 'toggle');
			return;
		}
		const index = sortedObservations.findIndex((item) => item.id === row.id);
		if (index < 0) return;
		const next = event.key === 'ArrowUp' ? index - 1 : event.key === 'ArrowDown' ? index + 1 : null;
		if (next === null) return;
		event.preventDefault();
		const target = sortedObservations[Math.max(0, Math.min(sortedObservations.length - 1, next))];
		if (event.shiftKey) select(target.id, 'range', row.id);
		else selectionAnchor = target.id;
		onfocus(target.id);
		document.getElementById(rowDomId(target.id))?.focus();
	}

	function rowDomId(id: string): string { return `observation-table-row-${id}`; }
	function rowId(id: string): string { return workflow === 'registry' ? `registry-row-${id}` : `observation-table-record-${id}`; }
	function observationTitle(observation: TableObservation): string { return `ROI ${observation.roi_index ?? observation.id.slice(-8)}`; }
	function dimensions(observation: TableObservation): string | null {
		return observation.image_width && observation.image_height ? `${observation.image_width} × ${observation.image_height} px` : null;
	}
	function annotationText(observation: TableObservation): string {
		const annotation = observation.current_annotation;
		if (!annotation?.label_name) return 'No human label';
		return annotation.status ? `${annotation.label_name} · ${annotation.status}` : annotation.label_name;
	}
	function evidenceItem(evidence: ModelEvidence | null | undefined): EvidenceItem | null {
		return evidence ? { refinement_id: evidence.id, candidate_id: evidence.id, roi_index: 0, status: 'ok', input_sha256: evidence.input_sha256, decision: evidence.decision ?? undefined, probabilities: evidence.probabilities ?? undefined, evidence: evidence.evidence ?? undefined, clustering_evidence: evidence.clustering_evidence ?? undefined, embedding: evidence.embedding ?? undefined } : null;
	}
	function modelDecision(observation: TableObservation): string | null { const evidence = evidenceItem(observation.model_evidence); return evidence ? decisionLabel(evidence) : null; }
	function modelConfidence(observation: TableObservation): number | null { const evidence = evidenceItem(observation.model_evidence); return evidence ? confidence(evidence) : null; }
</script>

<section class:registry-workflow={workflow === 'registry'} class="observation-table" aria-label={workflow === 'registry' ? 'Observation registry' : 'Observation table'} style:--preview-size={`${size}px`}>
	{#if workflow === 'registry'}<header class="registry-header"><h3>Annotation registry</h3></header>{/if}
	<div class="table-tools">
		<label for="table-thumbnail-scale">Thumbnail scale
			<input id="table-thumbnail-scale" aria-label="Table thumbnail scale" type="range" min=".5" max="2" step=".1" bind:value={scale} />
			<output for="table-thumbnail-scale">{scalePercent}%</output>
		</label>
		<button type="button" aria-label="Reset table thumbnail scale" disabled={scale === 1} onclick={() => scale = 1}>Reset</button>
		<TableControls columns={tableColumns} preferenceKey={workflow === 'registry' ? 'review.registry-table' : 'review.observation-table'} bind:settings={tableSettings} {sortOptions} showSort={false} persistSort={false} onsort={serverSort} />
	</div>
	<div class="table-wrap">
		<table aria-label={workflow === 'registry' ? 'Observation registry' : 'Observation table'}>
			<thead><tr>{#each tableSettings.columns as column (column)}
				{#if column === 'preview'}<th scope="col">ROI preview</th>
				{:else if column === 'source'}<th scope="col" aria-sort={tableSettings.sort === 'source' ? (tableSettings.direction === 'asc' ? 'ascending' : 'descending') : 'none'}><TableSortButton label="Source" column="source" sort={tableSettings.sort} direction={tableSettings.direction} onsort={setSort} /></th>
				{:else if column === 'method'}<th scope="col" aria-sort={tableSettings.sort === 'method' ? (tableSettings.direction === 'asc' ? 'ascending' : 'descending') : 'none'}><TableSortButton label="Method" column="method" sort={tableSettings.sort} direction={tableSettings.direction} onsort={setSort} /></th>
				{:else if column === 'area'}<th class="area" scope="col" aria-sort={tableSettings.sort === 'area' ? (tableSettings.direction === 'asc' ? 'ascending' : 'descending') : 'none'}><TableSortButton label="Mask area (px²)" column="area" sort={tableSettings.sort} direction={tableSettings.direction} onsort={setSort} /></th>
				{:else if column === 'image_area'}<th scope="col" title="Sort by image width × height in pixels" aria-sort={tableSettings.sort === 'image_area' ? (tableSettings.direction === 'asc' ? 'ascending' : 'descending') : 'none'}><TableSortButton label="ROI image size" column="image_area" sort={tableSettings.sort} direction={tableSettings.direction} onsort={setSort} /></th>
				{:else if column === 'id'}<th scope="col">{workflow === 'registry' ? 'Observation' : 'Observation ID'}</th>
				{:else if column === 'annotation'}<th scope="col" aria-sort={tableSettings.sort === 'annotation' ? (tableSettings.direction === 'asc' ? 'ascending' : 'descending') : 'none'}><TableSortButton label="Human annotation" column="annotation" sort={tableSettings.sort} direction={tableSettings.direction} onsort={setSort} /></th>
				{:else if column === 'model_decision'}<th scope="col" aria-sort={tableSettings.sort === 'model_decision' ? (tableSettings.direction === 'asc' ? 'ascending' : 'descending') : 'none'}><TableSortButton label="ML decision" column="model_decision" sort={tableSettings.sort} direction={tableSettings.direction} onsort={setSort} /></th>
				{:else if column === 'model_confidence'}<th scope="col" aria-sort={tableSettings.sort === 'model_confidence' ? (tableSettings.direction === 'asc' ? 'ascending' : 'descending') : 'none'}><TableSortButton label="ML confidence" column="model_confidence" sort={tableSettings.sort} direction={tableSettings.direction} onsort={setSort} /></th>
				{:else if column === 'actions'}<th scope="col" aria-label="Actions"></th>{/if}
			{/each}</tr></thead>
			<tbody>
				{#each sortedObservations as observation (observation.id)}
					<!-- svelte-ignore a11y_click_events_have_key_events a11y_no_noninteractive_element_interactions (the preview button provides keyboard access) -->
					<tr data-focusable-row id={rowId(observation.id)} class:focused={observation.id === focusedId} class:selected={selectedIds.has(observation.id)} onclick={(event) => rowClick(observation.id, event)} ondblclick={(event) => { if (!event.shiftKey) select(observation.id, 'toggle'); }}>
						{#each tableSettings.columns as column (column)}
							{#if column === 'preview'}<td class="preview-cell">
								<button id={rowDomId(observation.id)} class="preview-button" type="button" tabindex={keyboardTarget === observation.id ? 0 : -1}
									aria-pressed={selectedIds.has(observation.id)} aria-label={`ROI ${observation.id}`} title={observationTitle(observation)} onkeydown={(event) => keydown(observation, event)}>
									<TableRowPreview observationId={observation.id} {client} {signal} {inverted} {size} />
								</button>
							</td>
							{:else if column === 'source'}<td class:registry-source={workflow === 'registry'} title={observation.asset_filename}>{#if workflow === 'registry'}<strong>{observation.asset_filename}</strong><span>{dimensions(observation) ?? 'Crop dimensions unavailable'}{#if observation.area !== null} · {observation.area.toLocaleString(undefined, { maximumFractionDigits: 2 })} px²{/if} · {observation.refinement_method}</span>{:else}{observation.asset_filename}{/if}</td>
							{:else if column === 'method'}<td>{observation.refinement_method}</td>
							{:else if column === 'area'}<td class="area" data-area={observation.area ?? undefined}>{observation.area?.toLocaleString(undefined, { maximumFractionDigits: 2 }) ?? '—'}</td>
							{:else if column === 'image_area'}<td class="image-size">{dimensions(observation) ?? '—'}</td>
							{:else if column === 'id'}<td class="identifier">{#if workflow === 'registry'}<strong>{observationTitle(observation)}</strong>{/if}<code title={observation.id}>{observation.id}</code></td>
							{:else if column === 'annotation'}<td class="annotation"><strong class:empty={!observation.current_annotation?.label_name}>{annotationText(observation)}</strong>{#if observation.current_annotation?.actor_username}<span>{observation.current_annotation.actor_username}{#if observation.current_annotation.created_at} · {new Date(observation.current_annotation.created_at).toLocaleString()}{/if}</span>{/if}</td>
							{:else if column === 'model_decision'}<td class="model-evidence">{#if modelDecision(observation)}<span class="ml-tag">ML</span> {modelDecision(observation)}{:else}—{/if}</td>
							{:else if column === 'model_confidence'}<td class="model-evidence">{modelConfidence(observation) === null ? '—' : percent(modelConfidence(observation))}</td>
							{:else if column === 'actions'}<td class="actions">{#if mayAnnotate && onannotate}<button class="primary-action" type="button" onclick={(event) => { event.stopPropagation(); onannotate?.(observation.id); }} ondblclick={(event) => event.stopPropagation()}>Annotate</button>{:else}<button type="button" onclick={(event) => { event.stopPropagation(); oninspect(observation.id); }} ondblclick={(event) => event.stopPropagation()}>Inspect</button>{/if}</td>{/if}
						{/each}
					</tr>
				{/each}
			</tbody>
		</table>
	</div>
</section>

<style>
	.observation-table { height: 100%; min-height: 0; display: flex; flex-direction: column; background: var(--wb-bg); color: var(--wb-text); }
	.table-tools { display: flex; align-items: center; flex-wrap: wrap; gap: .35rem .7rem; padding: .35rem .65rem; border-bottom: 1px solid var(--wb-divider); background: var(--wb-surface); font-size: var(--wb-font-caption); }
	.table-tools label { display: flex; align-items: center; gap: .35rem; font-weight: 700; }
	.table-tools input[type='range'] { width: min(8rem, 28vw); min-height: 1.5rem; padding: 0; accent-color: var(--wb-accent); }
	output { min-width: 2.8rem; color: var(--wb-accent); font: 700 var(--wb-font-caption) ui-monospace, SFMono-Regular, monospace; }
	.table-tools button { min-height: var(--wb-control-compact); padding: .2rem .45rem; }
	.table-wrap { flex: 1; min-height: 0; overflow: auto; }
	table { width: 100%; min-width: max(19rem, calc(var(--preview-size) + 13rem)); border-collapse: collapse; font-size: var(--wb-font-small); }
	th { position: sticky; top: 0; z-index: 1; background: var(--wb-surface-raised); color: var(--wb-text-secondary); font-size: var(--wb-font-caption); text-align: left; }
	th, td { padding: .35rem .5rem; border-bottom: 1px solid var(--wb-divider); vertical-align: middle; }
	.preview-cell { width: max(5.5rem, calc(var(--preview-size) + .9rem)); }
	.image-size { white-space: nowrap; font-variant-numeric: tabular-nums; }
	td { overflow-wrap: anywhere; }
	.area { text-align: right; font-variant-numeric: tabular-nums; }
	.identifier { max-width: 14rem; font-size: .85em; overflow-wrap: anywhere; }
	.identifier strong, .identifier code, .registry-source strong, .registry-source span, .annotation strong, .annotation span { display: block; }
	.identifier code, .registry-source span, .annotation span { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }
	.model-evidence { font-variant-numeric: tabular-nums; }.ml-tag { display: inline-block; padding: .05rem .2rem; border-radius: 2px; background: var(--wb-accent-soft); color: var(--wb-accent-strong); font-size: .7em; font-weight: 700; }
	.registry-source strong, .annotation strong { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: var(--wb-font-caption); }
	.annotation strong.empty { color: var(--wb-text-secondary); font-weight: 500; }
	.actions { white-space: nowrap; }
	.actions button { min-height: var(--wb-control-compact); padding: .2rem .45rem; }
	.actions .primary-action { border-color: var(--wb-accent); color: var(--wb-accent-strong); background: var(--wb-accent-soft); }
	.registry-header { padding: .45rem .7rem; border-bottom: 1px solid var(--wb-divider); background: var(--wb-surface); }
	.registry-header h3 { margin: 0; font-size: var(--wb-font-heading); }
	.registry-workflow table { min-width: max(38rem, calc(var(--preview-size) + 32rem)); }
	tbody tr { cursor: pointer; touch-action: manipulation; }
	tbody tr:hover { background: var(--wb-surface-subtle); }
	tbody tr.focused { background: var(--wb-focused-bg); }
	tbody tr.selected { background: var(--wb-selection-bg); }
	.preview-cell { padding: .25rem .45rem; }
	.preview-button { display: block; width: fit-content; min-height: 0; padding: 0; border: 0; background: transparent; }
	.preview-button:hover { box-shadow: 0 0 0 1px var(--wb-accent-strong); }
	.preview-button:focus-visible { outline: 2px solid var(--wb-accent); outline-offset: 3px; }
</style>
