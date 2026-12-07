<script lang="ts">
	import { appPath } from '#lib/app-path';
	import { page } from '$app/state';
	import HelpChip from '../../../../lib/help/HelpChip.svelte';
	import { onDestroy } from 'svelte';
	import type { Schema } from '@pelagia/api-client';
	import { reviewSelection } from '#lib/review/observationSelection';
	import { getWorkspace } from '#lib/workspace.svelte';
	import WorkbenchPanes from '../../../../lib/workbench/WorkbenchPanes.svelte';
	import TrainingDatasetExport from '../../../../lib/review/TrainingDatasetExport.svelte';
	import FrozenGeometryExport from '../../../../lib/review/FrozenGeometryExport.svelte';
	import TableControls from '../../../../lib/workbench/TableControls.svelte';
	import TableSortButton from '../../../../lib/workbench/TableSortButton.svelte';
	import WorkspaceRail from '../../../../lib/workbench/WorkspaceRail.svelte';
	import type { TableColumn, TableSettings } from '../../../../lib/workbench/tablePreferences';
	import { saveDownload } from '../../../../lib/downloads';

	type Export = { id: string; status: string; created_at: string; artifact_size_bytes?: number | null };
	type Scope = 'generation' | 'selected';
	type GeometryIntent = { generation: string; selection: Schema['GeometrySelection'] | null };
	const workspace = getWorkspace();
	const frozenSelectionId = $derived(page.url.searchParams.get('selection'));
	let exports = $state<Export[]>([]);
	let loading = $state(false);
	let error = $state('');
	let generationId = $state('');
	let exactResultOpen = $state(false);
	let scopeChoice = $state<Scope | null>(null);
	let generationCount = $state<number | null>(null);
	let previewed = $state.raw<{ intent: GeometryIntent; summary: Schema['GeometrySummary'] } | null>(null);
	let failure = $state.raw<{ intent: GeometryIntent; message: string } | null>(null);
	let preparing = $state.raw<GeometryIntent | null>(null);
	let downloading = $state.raw<GeometryIntent | null>(null);
	let productRequest: AbortController | undefined;
	let filtersOpen = $state(true);
	let inspectorOpen = $state(true);
	const historyColumns: TableColumn[] = [
		{ id: 'id', label: 'Artifact UUID', required: true }, { id: 'status', label: 'Status' },
		{ id: 'created', label: 'Created' }, { id: 'size', label: 'Size (bytes)' },
	];
	const historySorts = historyColumns.map(({ id, label }) => ({ id, label }));
	let historyTable = $state<TableSettings>({ columns: ['id', 'status', 'created'], sort: 'created', direction: 'desc' });
	const orderedExports = $derived(exports);
	function sortHistory(id: string) { historyTable = { ...historyTable, sort: id, direction: historyTable.sort === id && historyTable.direction === 'asc' ? 'desc' : 'asc' }; }

	$effect(() => { generationId = page.url.searchParams.get('generation') ?? ''; });
	const generation = $derived(generationId.trim().toLowerCase());
	const validGeneration = $derived(/^[a-f\d]{8}(?:-[a-f\d]{4}){3}-[a-f\d]{12}$/.test(generation));
	const requestedSelection = $derived(page.url.searchParams.get('scope') === 'selected' && generation === page.url.searchParams.get('generation')?.toLowerCase());
	const queryHandoff = $derived(requestedSelection && page.url.searchParams.get('from') === 'query');
	const population = $derived(page.url.searchParams.get('population') === 'production' ? 'production' : 'retained');
	const selection = $derived(workspace.client
		? reviewSelection(workspace.client, queryHandoff ? `query-export:${population}:${generation}` : `${population}:${generation}`)
			?? reviewSelection(workspace.client, queryHandoff ? `query-export:${generation}` : generation)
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
			await saveDownload(`refinement-${target.generation}${target.selection ? '-selected' : ''}.zip`, signal, async (active) => {
				const archive = target.selection
					? await client.selectedGeometryExportResponse(target.generation, target.selection, active)
					: await client.geometryExportResponse(target.generation, active);
				if (active.aborted || target !== intent) throw new DOMException('Selection changed.', 'AbortError');
				return archive;
			});
		} catch (reason) {
			if (!signal.aborted && (!(reason instanceof DOMException) || reason.name !== 'AbortError')) failure = { intent: target, message: reason instanceof Error ? reason.message : 'Download failed.' };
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
		const parameters = new URLSearchParams({ limit: '50', sort: historyTable.sort === 'created' ? 'created_at' : historyTable.sort === 'size' ? 'byte_size' : historyTable.sort, direction: historyTable.direction });
		void client.request<{ exports: Export[] }>(`/exports?${parameters}`, { signal }).then((result) => {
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
	{#snippet filters()}
		<WorkspaceRail title="Export workspace" onclose={() => filtersOpen = false}>
			<h3 class="rail-label">Browse</h3>
			<nav class="rail-nav" aria-label="Export entities">
				<a href="#exports-heading" aria-current="page">Refinement geometry</a>
				{#if frozenSelectionId}<a href="#training-export-heading">Oracle training dataset</a>{/if}
				<a href="#export-history-heading" onclick={() => inspectorOpen = true}>Previous exports</a>
			</nav>
			<h3 class="rail-label">Scope</h3>
			<div class="rail-scope">
				{#if frozenSelectionId}<strong>Selected ROIs</strong><span>Exact selected population</span>
				{:else if validGeneration}<strong>{scope === 'selected' ? 'Selected observations' : 'Whole generation'}</strong><span>Generation {generation}</span>
				{:else}<strong>No ROIs selected</strong><span>Choose ROIs in Review to start an export.</span>{/if}
			</div>
			<div class="rail-boundary">
				<h3 class="rail-label">History</h3>
				<p title="This view shows up to 50 previous exports, not a complete-history search.">{exports.length} recent exports · up to 50 shown</p>
			</div>
		</WorkspaceRail>
	{/snippet}
<WorkbenchPanes mode="export" bind:filtersOpen bind:inspectorOpen {filters}>
	{#snippet inspector()}
		<section class="history" aria-labelledby="export-history-heading">
			<div class="section-heading"><h2 id="export-history-heading">Export history</h2><button class="quiet" type="button" aria-label="Close history" onclick={() => inspectorOpen = false}>×</button></div>
			{#if loading}<p role="status">Loading export history…</p>
			{:else if error}<p role="alert">{error}</p>
			{:else if exports.length === 0}<p>This project has no export artifacts.</p>
			{:else}
				<TableControls columns={historyColumns} preferenceKey="export.history" bind:settings={historyTable} sortOptions={historySorts} showSort={false} />
				<div class="history-table"><table aria-label="Export history"><thead><tr>{#each historyTable.columns as id (id)}<th scope="col" aria-sort={historyTable.sort === id ? historyTable.direction === 'asc' ? 'ascending' : 'descending' : 'none'}><TableSortButton label={historyColumns.find((column) => column.id === id)?.label ?? id} column={id} sort={historyTable.sort} direction={historyTable.direction} onsort={sortHistory} /></th>{/each}</tr></thead><tbody>{#each orderedExports as item (item.id)}<tr>{#each historyTable.columns as id (id)}<td>{id === 'id' ? item.id : id === 'status' ? item.status : id === 'created' ? new Date(item.created_at).toLocaleString() : item.artifact_size_bytes?.toLocaleString() ?? '—'}</td>{/each}</tr>{/each}</tbody></table></div>
			{/if}
		</section>
	{/snippet}
	<section class="geometry" aria-labelledby="geometry-export-heading">
		<header><div class="title"><h1 id="exports-heading">Exports</h1><HelpChip topic="exports" /></div><div class="pane-actions">{#if !filtersOpen}<button class="quiet" type="button" onclick={() => filtersOpen = true}>Open sidebar</button>{/if}{#if !inspectorOpen}<button class="quiet" type="button" onclick={() => inspectorOpen = true}>Show history</button>{/if}</div></header>
	{#if frozenSelectionId}
		<FrozenGeometryExport selectionId={frozenSelectionId} />
		<TrainingDatasetExport selectionId={frozenSelectionId} />
	{:else}
	{#if !validGeneration}
		<section class="export-start" aria-label="Choose export ROIs">
			<h2>Choose ROIs to export</h2>
			<p>In Review, select ROIs or all matching results, then use the Export selected action.</p>
			<a class="review-link" href={appPath(`/projects/${page.params.project}/review`)}>Choose ROIs in Review</a>
		</section>
	{/if}
	{#if !validGeneration && !exactResultOpen}
		<button type="button" class="quiet" onclick={() => exactResultOpen = true}>Export a specific processing result…</button>
	{:else}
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
	{/if}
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
	{/if}
</section>
</WorkbenchPanes>
</section>

<style>
	.title { display: flex; align-items: center; gap: .5rem; }
	.export-start { max-width: 36rem; margin-block: 1rem 1.5rem; }
	.export-start p { color: var(--wb-text-secondary); line-height: 1.5; }
	.review-link { display: inline-block; padding: .45rem .65rem; color: var(--wb-accent-text, white); background: var(--wb-accent); border-radius: var(--wb-radius-control); text-decoration: none; }
	.export-workbench { height: 100%; min-height: 0; }
	.geometry { height: 100%; overflow: auto; padding: clamp(1rem, 3vw, 2rem); background: var(--wb-bg); }
	header { display: flex; justify-content: space-between; gap: 1rem; max-width: 64rem; margin-bottom: 1.5rem; }
	h1 { margin: 0 0 .35rem; font-size: 1.2rem; }
	h2 { margin: 0 0 .5rem; font-size: 1rem; }
	.history { min-width: 0; padding: .65rem .8rem; }
	.history-table { overflow: auto; margin-top: .5rem; }
	.history-table th { position: sticky; top: 0; }
	.section-heading { display: flex; justify-content: space-between; gap: 1rem; align-items: start; } .quiet { color: var(--wb-accent-strong); background: transparent; border: 0; padding: .35rem; font-weight: 650; }
	.pane-actions { display: flex; flex-wrap: wrap; gap: .4rem; }
	.rail-label { margin: 0 0 .35rem; color: var(--wb-text-secondary); font-size: .7rem; letter-spacing: .08em; text-transform: uppercase; }
	.rail-nav { display: grid; gap: .25rem; margin-bottom: .9rem; }
	.rail-nav a { padding: .4rem .5rem; border-radius: .3rem; color: inherit; text-decoration: none; }
	.rail-nav a:hover, .rail-nav a[aria-current='page'] { background: var(--wb-accent-soft); color: var(--wb-accent-strong); }
	.rail-scope { display: grid; gap: .25rem; margin-bottom: .9rem; overflow-wrap: anywhere; }
	.rail-scope span, .rail-boundary p { color: var(--wb-text-secondary); font-size: .8rem; }
	.rail-boundary p { margin: 0; }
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
