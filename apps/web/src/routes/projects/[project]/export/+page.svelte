<script lang="ts">
	import { page } from '$app/state';
	import { onDestroy } from 'svelte';
	import type { Schema } from '@pelagia/api-client';
	import { reviewSelection } from '#lib/review/observationSelection';
	import { getWorkspace } from '#lib/workspace.svelte';
	import WorkbenchPanes from '../../../../lib/workbench/WorkbenchPanes.svelte';

	type Export = { id: string; status: string; created_at: string; artifact_size_bytes?: number | null };
	type Scope = 'generation' | 'selected';
	type GeometryIntent = { generation: string; selection: Schema['GeometrySelection'] | null };
	const workspace = getWorkspace();
	let exports = $state<Export[]>([]);
	let loading = $state(false);
	let error = $state('');
	let generationId = $state('');
	let scopeChoice = $state<Scope | null>(null);
	let generationCount = $state<number | null>(null);
	let previewed = $state.raw<{ intent: GeometryIntent; summary: Schema['GeometrySummary'] } | null>(null);
	let failure = $state.raw<{ intent: GeometryIntent; message: string } | null>(null);
	let preparing = $state.raw<GeometryIntent | null>(null);
	let downloading = $state.raw<GeometryIntent | null>(null);
	let productRequest: AbortController | undefined;
	let inspectorOpen = $state(true);

	$effect(() => { generationId = page.url.searchParams.get('generation') ?? ''; });
	const generation = $derived(generationId.trim().toLowerCase());
	const validGeneration = $derived(/^[a-f\d]{8}(?:-[a-f\d]{4}){3}-[a-f\d]{12}$/.test(generation));
	const requestedSelection = $derived(page.url.searchParams.get('scope') === 'selected' && generation === page.url.searchParams.get('generation')?.toLowerCase());
	const queryHandoff = $derived(requestedSelection && page.url.searchParams.get('from') === 'query');
	const selection = $derived(workspace.client
		? reviewSelection(workspace.client, queryHandoff ? `query-export:${generation}` : generation)
		: undefined);
	const scope = $derived(scopeChoice ?? (requestedSelection ? 'selected' : 'generation'));
	const intent = $derived<GeometryIntent>({
		generation,
		selection: scope === 'selected' ? { observation_ids: [...(selection ?? [])] } : null,
	});
	const ready = $derived(validGeneration && (scope === 'generation' || Boolean(selection?.size)));
	const summary = $derived(previewed?.intent === intent ? previewed.summary : null);
	const geometryError = $derived(failure?.intent === intent ? failure.message : '');

	$effect(() => {
		const client = workspace.client;
		const id = generation;
		scopeChoice = null;
		generationCount = null;
		previewed = null;
		failure = null;
		productRequest?.abort();
		if (!client || !validGeneration) return;
		const request = new AbortController();
		const signal = AbortSignal.any([request.signal, workspace.signal]);
		void client.geometryCount(id, signal).then(({ observation_count }) => {
			if (!signal.aborted) generationCount = observation_count;
		}).catch(() => { /* The whole-generation preview also works with older APIs. */ });
		return () => request.abort();
	});
	onDestroy(() => productRequest?.abort());

	async function preview() {
		const client = workspace.client;
		if (!client || !ready) return;
		const target = intent;
		productRequest?.abort();
		productRequest = new AbortController();
		const signal = AbortSignal.any([productRequest.signal, workspace.signal]);
		preparing = target;
		previewed = null;
		failure = null;
		try {
			const result = target.selection
				? await client.selectedGeometrySummary(target.generation, target.selection, signal)
				: await client.geometrySummary(target.generation, signal);
			if (!signal.aborted && target === intent) {
				previewed = { intent: target, summary: result };
				if (!target.selection) generationCount = result.observation_count;
			}
		} catch (reason) {
			if (!signal.aborted) failure = { intent: target, message: reason instanceof Error ? reason.message : 'Preview failed.' };
		} finally { if (!signal.aborted && preparing === target) preparing = null; }
	}

	async function download() {
		const client = workspace.client;
		if (!client || !summary) return;
		const target = intent;
		productRequest?.abort();
		productRequest = new AbortController();
		const signal = AbortSignal.any([productRequest.signal, workspace.signal]);
		downloading = target;
		failure = null;
		try {
			const archive = target.selection
				? await client.selectedGeometryExport(target.generation, target.selection, signal)
				: await client.geometryExport(target.generation, signal);
			if (signal.aborted || target !== intent) return;
			const url = URL.createObjectURL(archive);
			const link = document.createElement('a');
			link.href = url;
			link.download = `refinement-${target.generation}${target.selection ? '-selected' : ''}.zip`;
			link.click();
			setTimeout(() => URL.revokeObjectURL(url), 1_000);
		} catch (reason) {
			if (!signal.aborted) failure = { intent: target, message: reason instanceof Error ? reason.message : 'Download failed.' };
		} finally { if (!signal.aborted && downloading === target) downloading = null; }
	}

	$effect(() => {
		const client = workspace.client;
		if (!client || !workspace.project) return;
		const request = new AbortController();
		const signal = AbortSignal.any([request.signal, workspace.signal]);
		loading = true;
		error = '';
		exports = [];
		void client.request<{ exports: Export[] }>('/exports?limit=50', { signal }).then((result) => {
			if (!signal.aborted) exports = result.exports;
		}).catch((reason: unknown) => {
			if (!signal.aborted) error = reason instanceof Error ? reason.message : 'Could not load exports.';
		}).finally(() => {
			if (!signal.aborted) loading = false;
		});
		return () => request.abort();
	});
</script>

<svelte:head><title>Exports · Pelagia</title></svelte:head>

<section class="export-workbench" aria-labelledby="exports-heading">
<WorkbenchPanes mode="export" bind:inspectorOpen>
	{#snippet inspector()}
		<section class="history" aria-labelledby="export-history-heading">
			<div class="section-heading"><h2 id="export-history-heading">Export history</h2><button class="quiet" type="button" aria-label="Close history" onclick={() => inspectorOpen = false}>×</button></div>
			{#if loading}<p role="status">Loading export history…</p>
			{:else if error}<p role="alert">{error}</p>
			{:else if exports.length === 0}<p>This project has no export artifacts.</p>
			{:else}<table><thead><tr><th scope="col">Artifact UUID</th><th scope="col">Status</th><th scope="col">Created</th></tr></thead><tbody>{#each exports as item (item.id)}<tr><td>{item.id}</td><td>{item.status}</td><td>{new Date(item.created_at).toLocaleString()}</td></tr>{/each}</tbody></table>{/if}
		</section>
	{/snippet}
	<section class="geometry" aria-labelledby="geometry-export-heading">
		<header><h1 id="exports-heading">Exports</h1>{#if !inspectorOpen}<button class="quiet" type="button" onclick={() => inspectorOpen = true}>Show history</button>{/if}</header>
	<h2 id="geometry-export-heading">Refinement geometry</h2>
	<form onsubmit={(event) => { event.preventDefault(); void preview(); }}>
		<label>Generation UUID <input bind:value={generationId} required spellcheck="false" /></label>
		{#if validGeneration}
			<fieldset>
				<legend>Export scope</legend>
				{#if requestedSelection || selection?.size}
					<label><input type="radio" name="scope" checked={scope === 'selected'} onchange={() => scopeChoice = 'selected'} /> Selected ROIs ({selection?.size ?? 0})</label>
				{/if}
				<label><input type="radio" name="scope" checked={scope === 'generation'} onchange={() => scopeChoice = 'generation'} /> Whole generation{generationCount === null ? '' : ` (${generationCount})`}</label>
			</fieldset>
		{/if}
		{#if scope === 'selected' && !selection?.size}<p>Select ROIs in Review in this tab, or choose Whole generation.</p>{/if}
		<button disabled={!ready || preparing === intent || downloading === intent}>{preparing === intent ? 'Preparing…' : 'Preview geometry'}</button>
	</form>
	{#if geometryError}<p role="alert">{geometryError}</p>{/if}
	{#if summary}
		<p>{summary.observation_count} {summary.observation_count === 1 ? 'observation' : 'observations'}. {summary.missing_area_count} missing area values.</p>
		<table>
			<thead><tr><th scope="col">Area range (px²)</th><th scope="col">Observations</th></tr></thead>
			<tbody>{#each summary.area_bins as interval}
				<tr><td>{interval.lower_inclusive}{interval.upper_exclusive === null ? ' and above' : ` to under ${interval.upper_exclusive}`}</td><td>{interval.count}</td></tr>
			{/each}</tbody>
		</table>
		<button onclick={() => void download()} disabled={downloading === intent}>{downloading === intent ? 'Downloading…' : 'Download geometry ZIP'}</button>
	{/if}
</section>
</WorkbenchPanes>
</section>

<style>
	.export-workbench { height: 100%; min-height: 0; }
	.geometry { height: 100%; overflow: auto; padding: clamp(1rem, 3vw, 2rem); background: var(--wb-bg); }
	header { display: flex; justify-content: space-between; gap: 1rem; max-width: 64rem; margin-bottom: 1.5rem; }
	h1 { margin: 0 0 .35rem; font-size: 1.2rem; }
	h2 { margin: 0 0 .5rem; font-size: 1rem; }
	.history { min-width: 0; padding: .65rem .8rem; }
	.section-heading { display: flex; justify-content: space-between; gap: 1rem; align-items: start; } .quiet { color: var(--wb-accent-strong); background: transparent; border: 0; padding: .35rem; font-weight: 650; }
	.geometry form { justify-items: start; margin: .55rem 0 .75rem; }
	.geometry form > label { width: 100%; }
	fieldset { display: flex; flex-wrap: wrap; gap: .45rem 1.25rem; width: 100%; margin: 0; padding: .45rem .65rem; border: 1px solid var(--wb-divider); }
	legend { padding-inline: .2rem; font-size: var(--wb-font-small); font-weight: 700; }
	fieldset label { display: flex; align-items: center; gap: .35rem; }
	fieldset input { min-height: auto; width: 1rem; height: 1rem; margin: 0; accent-color: var(--wb-accent-strong); }
	.geometry table { margin-bottom: .75rem; }
	table { width: 100%; border-collapse: collapse; }
	th, td { padding: .45rem; border-bottom: 1px solid var(--wb-divider); text-align: left; overflow-wrap: anywhere; }
	th { background: var(--wb-surface-subtle); }
	@media (max-width: 600px) { .geometry { padding: 1rem; } header { display: block; } }
</style>
