<script lang="ts">
	import { onMount } from 'svelte';
	import type { PelagiaClient } from '@pelagia/api-client';
	import TableRowPreview from './TableRowPreview.svelte';

	export type TableObservation = {
		id: string;
		asset_filename: string;
		roi_index?: number | null;
		refinement_method: string;
		area: number | null;
		image_width?: number | null;
		image_height?: number | null;
	};

	let {
		observations,
		client,
		signal,
		selectedIds,
		focusedId = null,
		inverted = false,
		onfocus,
		onselect,
		oninspect,
	}: {
		observations: TableObservation[];
		client: PelagiaClient | null;
		signal: AbortSignal;
		selectedIds: ReadonlySet<string>;
		focusedId?: string | null;
		inverted?: boolean;
		onfocus: (id: string) => void;
		onselect: (id: string, action: 'toggle' | 'range', anchorId?: string) => void;
		oninspect: (id: string) => void;
	} = $props();

	let scale = $state(1);
	let preferenceReady = $state(false);
	const size = $derived(Math.round(scale * 56));
	const scalePercent = $derived(Math.round(scale * 100));
	const keyboardTarget = $derived(focusedId && observations.some((row) => row.id === focusedId) ? focusedId : observations[0]?.id);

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

	function activate(row: TableObservation, event: MouseEvent): void {
		onfocus(row.id);
		if (event.shiftKey) onselect(row.id, 'range');
		else if (event.ctrlKey || event.metaKey) onselect(row.id, 'toggle');
	}

	function select(row: TableObservation, event: MouseEvent): void {
		onselect(row.id, event.shiftKey ? 'range' : 'toggle');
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
			onselect(row.id, event.shiftKey ? 'range' : 'toggle');
			return;
		}
		const index = observations.findIndex((item) => item.id === row.id);
		if (index < 0) return;
		const next = event.key === 'ArrowUp' ? index - 1 : event.key === 'ArrowDown' ? index + 1 : null;
		if (next === null) return;
		event.preventDefault();
		const target = observations[Math.max(0, Math.min(observations.length - 1, next))];
		if (event.shiftKey) onselect(target.id, 'range', row.id);
		onfocus(target.id);
		document.getElementById(rowDomId(target.id))?.focus();
	}

	function rowDomId(id: string): string { return `observation-table-row-${id}`; }
</script>

<section class="observation-table" aria-label="Observation table" style:--preview-size={`${size}px`}>
	<div class="table-tools">
		<label for="table-thumbnail-scale">Thumbnail scale
			<input id="table-thumbnail-scale" aria-label="Table thumbnail scale" type="range" min=".5" max="2" step=".1" bind:value={scale} />
			<output for="table-thumbnail-scale">{scalePercent}%</output>
		</label>
		<button type="button" aria-label="Reset table thumbnail scale" disabled={scale === 1} onclick={() => scale = 1}>Reset</button>
	</div>
	<div class="table-wrap">
		<table aria-label="Observation table">
			<thead><tr><th scope="col">Select</th><th scope="col">ROI preview</th><th scope="col">Source</th><th scope="col">Method</th><th scope="col">Area (px²)</th></tr></thead>
			<tbody>
				{#each observations as observation (observation.id)}
					<tr class:focused={observation.id === focusedId} class:selected={selectedIds.has(observation.id)}>
						<td><input type="checkbox" aria-label={`Select ROI ${observation.id}`} checked={selectedIds.has(observation.id)} onclick={(event) => select(observation, event)} /></td>
						<td class="preview-cell">
							<button id={rowDomId(observation.id)} class="preview-button" type="button" tabindex={keyboardTarget === observation.id ? 0 : -1}
								aria-pressed={observation.id === focusedId} aria-label={`ROI ${observation.id}`} title={`ROI ${observation.roi_index ?? observation.id}`} onclick={(event) => activate(observation, event)} onkeydown={(event) => keydown(observation, event)} ondblclick={() => { onfocus(observation.id); oninspect(observation.id); }}>
								<TableRowPreview observationId={observation.id} {client} {signal} {inverted} {size} />
							</button>
						</td>
						<td title={observation.asset_filename}>{observation.asset_filename}</td>
						<td>{observation.refinement_method}</td>
						<td data-area={observation.area ?? undefined}>{observation.area?.toLocaleString(undefined, { maximumFractionDigits: 2 }) ?? '—'}</td>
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
	th:first-child, td:first-child { width: 2.5rem; text-align: center; }
	th:nth-child(2), td:nth-child(2) { width: max(5.5rem, calc(var(--preview-size) + .9rem)); }
	td:nth-child(3), td:nth-child(4) { overflow-wrap: anywhere; }
	td:last-child { text-align: right; font-variant-numeric: tabular-nums; }
	th:last-child { text-align: right; }
	tr:hover { background: var(--wb-surface-subtle); }
	tr.selected { background: var(--wb-accent-soft); }
	tr.focused { box-shadow: inset 3px 0 0 var(--wb-accent); }
	.preview-cell { padding: .25rem .45rem; }
	.preview-button { display: block; width: fit-content; min-height: 0; padding: 0; border: 0; background: transparent; }
	.preview-button:hover { box-shadow: 0 0 0 1px var(--wb-accent-strong); }
	.preview-button:focus-visible { outline: 2px solid var(--wb-accent); outline-offset: 3px; }
</style>
