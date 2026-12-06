<script lang="ts">
	import { onMount } from 'svelte';
	import TableControls from '../workbench/TableControls.svelte';
	import TableSortButton from '../workbench/TableSortButton.svelte';
	import type { TableColumn, TableSettings } from '../workbench/tablePreferences';
	import ScientificImageViewer from '../imaging/ScientificImageViewer.svelte';
	import RoiImage from './RoiImage.svelte';
	import EvidenceSummary from './EvidenceSummary.svelte';
	import { isRowFocusClick } from '../workbench/tableRows';
	import type { PreviewRefinement } from './types';
	import { classLabel, clusterSimilarity, confidence, decisionLabel, percent, probability, probabilityGap, sortEvidence, type EvidenceItem, type EvidenceRow } from './evidence';

	let { items, refinements, inverted = false }: { items: EvidenceItem[]; refinements: PreviewRefinement[]; inverted?: boolean } = $props();
	let view = $state<'thumbnail' | 'list' | 'filmstrip'>('thumbnail');
	let tileSize = $state(256);
	let page = $state(0);
	let randomSeed = $state(0);
	let focused = $state<EvidenceRow | null>(null);
	const pageSize = 48;
	const columns: TableColumn[] = [
		{ id: 'image', label: 'Image', required: true }, { id: 'label', label: 'Predicted label', required: true },
		{ id: 'confidence', label: 'Confidence' }, { id: 'similarity', label: 'Cluster similarity' }, { id: 'margin', label: 'Top-two gap' },
		{ id: 'area', label: 'Area' }, { id: 'status', label: 'Status' },
		{ id: 'embedding', label: 'Embedding' }, { id: 'duration', label: 'Inference time' },
		{ id: 'details', label: 'Evidence details' },
	];
	let settings = $state<TableSettings>({ columns: ['image', 'label', 'confidence', 'margin', 'area', 'details'], sort: 'confidence', direction: 'desc' });
	const sortOptions = [
		{ id: 'confidence', label: 'Confidence' }, { id: 'label', label: 'Predicted label' },
		{ id: 'margin', label: 'Top-two probability gap' }, { id: 'similarity', label: 'Cluster similarity' }, { id: 'area', label: 'ROI area' },
		{ id: 'source', label: 'Source order' }, { id: 'random', label: 'Random' },
	];
	const rows = $derived.by(() => {
		const byId = new Map(items.map((item) => [item.refinement_id, item]));
		return refinements.flatMap((roi, index) => {
			const item = byId.get(roi.refinement_id ?? '');
			return item ? [{ roi, item, index }] : [];
		});
	});
	const sorted = $derived(sortEvidence(rows, settings.sort, settings.direction, randomSeed));
	const pages = $derived(Math.max(1, Math.ceil(sorted.length / pageSize)));
	const visible = $derived(sorted.slice(page * pageSize, (page + 1) * pageSize));
	$effect(() => { void items; void settings.sort; void settings.direction; void randomSeed; page = 0; });
	$effect(() => { void items; focused = null; });
	let preferencesReady = $state(false);
	onMount(() => {
		try {
			const saved = JSON.parse(localStorage.getItem('pelagia.explorer.evidence.views.v1') ?? 'null');
			if (['thumbnail', 'list', 'filmstrip'].includes(saved?.view)) view = saved.view;
			if (typeof saved?.tileSize === 'number' && saved.tileSize >= 200 && saved.tileSize <= 400) tileSize = saved.tileSize;
		} catch { /* View preferences are optional. */ }
		preferencesReady = true;
	});
	$effect(() => {
		if (preferencesReady) {
			try { localStorage.setItem('pelagia.explorer.evidence.views.v1', JSON.stringify({ view, tileSize })); } catch { /* Session remains usable. */ }
		}
	});
	async function loadImage(kind: 'roi' | 'mask', signal: AbortSignal): Promise<Blob> {
		const url = kind === 'roi' ? focused?.roi.roi_data_url : focused?.roi.mask_data_url;
		if (!url) throw new Error(`This ROI ${kind === 'mask' ? 'mask' : 'image'} is unavailable.`);
		const response = await fetch(url, { signal });
		return response.blob();
	}
	function embedding(item: EvidenceItem): string {
		return item.embedding ? `${item.embedding.dimension.toLocaleString()}D${item.embedding.normalized ? ' · normalized' : ''}` : '—';
	}
	function sortColumn(column: string): void {
		settings = { ...settings, sort: column, direction: settings.sort === column && settings.direction === 'asc' ? 'desc' : 'asc' };
	}
</script>

<section class="evidence-results" aria-label="Evidence results">
	<div class="results-toolbar">
		<div class="view-options" role="group" aria-label="Evidence view">
			{#each ['thumbnail', 'list', 'filmstrip'] as option}<button type="button" aria-pressed={view === option} onclick={() => view = option as typeof view}>{option === 'thumbnail' ? 'Thumbnail' : option === 'list' ? 'List' : 'Filmstrip'}</button>{/each}
		</div>
		<TableControls {columns} preferenceKey="explorer-evidence" bind:settings {sortOptions} showColumns={view === 'list'} showSort={view !== 'list'} />
		{#if view === 'thumbnail'}<label class="size-control">Size<input aria-label="Evidence tile size" type="range" min="200" max="400" step="20" bind:value={tileSize} /></label>{/if}
		{#if settings.sort === 'random'}<label>Seed<input aria-label="Evidence random seed" type="number" min="0" step="1" bind:value={randomSeed} /></label>{/if}
		<span class="count">{rows.length.toLocaleString()} preview results</span>
		{#if pages > 1}<div class="pagination"><button type="button" aria-label="Previous evidence page" disabled={page === 0} onclick={() => page -= 1}>←</button><span>{page * pageSize + 1}–{Math.min((page + 1) * pageSize, rows.length)} of {rows.length.toLocaleString()}</span><button type="button" aria-label="Next evidence page" disabled={page + 1 >= pages} onclick={() => page += 1}>→</button></div>{/if}
	</div>
	{#if view === 'list'}
		<div class="table-scroll"><table aria-label="ML evidence results"><thead><tr>{#each settings.columns as column}<th scope="col" aria-sort={sortOptions.some((option) => option.id === column) ? (settings.sort === column ? (settings.direction === 'asc' ? 'ascending' : 'descending') : 'none') : undefined} title={column === 'margin' ? 'Largest minus second-largest class probability; not calibrated uncertainty' : undefined}>{#if sortOptions.some((option) => option.id === column)}<TableSortButton label={columns.find((item) => item.id === column)?.label ?? column} {column} sort={settings.sort} direction={settings.direction} onsort={sortColumn} />{:else}{columns.find((item) => item.id === column)?.label}{/if}</th>{/each}</tr></thead><tbody>
			{#each visible as row (row.item.refinement_id)}<!-- svelte-ignore a11y_click_events_have_key_events a11y_no_noninteractive_element_interactions (the thumbnail button provides keyboard activation) --><tr data-focusable-row data-refinement-id={row.item.refinement_id} class:failed={row.item.status !== 'ok'} onclick={(event) => { if (isRowFocusClick(event)) focused = row; }}>
				{#each settings.columns as column}<td>
					{#if column === 'image'}{@render image(row)}
					{:else if column === 'label'}<strong>{decisionLabel(row.item)}</strong>{#if row.item.error}<p class="item-error">{row.item.error.message}</p>{/if}
					{:else if column === 'confidence'}{percent(confidence(row.item))}
					{:else if column === 'similarity'}{clusterSimilarity(row.item)?.toFixed(3) ?? '—'}
					{:else if column === 'margin'}{percent(probabilityGap(row.item))}
					{:else if column === 'area'}{row.roi.area.toLocaleString()} px²
					{:else if column === 'embedding'}{embedding(row.item)}
					{:else if column === 'duration'}{row.item.duration_ms != null ? `${row.item.duration_ms.toFixed(1)} ms` : '—'}
					{:else if column === 'status'}{row.item.status === 'ok' ? 'Complete' : 'Failed'}
					{:else if column === 'details'}{@render details(row)}{/if}
				</td>{/each}
			</tr>{/each}
		</tbody></table></div>
	{:else}
		<div class="evidence-gallery" class:filmstrip={view === 'filmstrip'} style:--tile-size={`${tileSize}px`} aria-label={view === 'filmstrip' ? 'Evidence filmstrip' : 'Evidence thumbnails'}>
			{#each visible as row (row.item.refinement_id)}<article data-refinement-id={row.item.refinement_id} class:failed={row.item.status !== 'ok'}>
				{@render image(row)}
				<div class="evidence-body"><EvidenceSummary item={row.item} />
					{#if row.item.status !== 'ok'}<p class="item-error">{row.item.error?.message ?? 'Oracle Builder rejected this ROI.'}</p>{/if}
					{@render details(row)}
				</div>
			</article>{/each}
		</div>
	{/if}
</section>

{#snippet image(row: EvidenceRow)}<button class="thumbnail" type="button" aria-label={`Inspect ${decisionLabel(row.item)}`} onclick={() => focused = row}><RoiImage roi={row.roi} index={row.index + 1} overlay="image" refined {inverted} /></button>{/snippet}
{#snippet details(row: EvidenceRow)}<details class="evidence-details" data-row-control><summary>Evidence details</summary><dl>
	<dt>Refinement</dt><dd>{row.item.refinement_id}</dd><dt>Candidate</dt><dd>{row.item.candidate_id}</dd><dt>Source order</dt><dd>{row.index + 1}</dd>
	{#if clusterSimilarity(row.item) !== null}<dt>Cluster similarity</dt><dd>{clusterSimilarity(row.item)!.toFixed(3)}</dd>{/if}
	<dt>Area</dt><dd>{row.roi.area.toLocaleString()} px²</dd><dt>Top-two gap</dt><dd title="Largest minus second-largest class probability; not calibrated uncertainty">{percent(probabilityGap(row.item))}</dd>
	{#if row.item.embedding}<dt>Embedding</dt><dd>{embedding(row.item)} · ‖v‖ {row.item.embedding.l2_norm.toFixed(3)}</dd>{/if}
	<dt>Input SHA-256</dt><dd>{row.item.input_sha256}</dd>{#if row.item.duration_ms != null}<dt>Inference time</dt><dd>{row.item.duration_ms.toFixed(1)} ms</dd>{/if}
	</dl><details><summary>Model outputs and evidence</summary><pre>{JSON.stringify({ decision: row.item.decision, probabilities: row.item.probabilities, ...row.item.evidence, cluster: row.item.clustering_evidence, secondary_heads: row.item.secondary_heads }, null, 2)}</pre></details></details>{/snippet}
{#if focused}<ScientificImageViewer observationId={`explorer-evidence:${focused.item.refinement_id}:${focused.item.input_sha256}`} title={decisionLabel(focused.item)} loadImage={loadImage} {inverted} showInspector={false} maskRendering="none" onclose={() => focused = null} />{/if}

<style>
	.evidence-results { min-width: 0; display: grid; align-content: start; gap: .55rem; }
	.results-toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: .4rem .65rem; }
	.view-options { display: flex; gap: .15rem; }.view-options button, .pagination button { min-height: var(--wb-control-compact); padding: .2rem .45rem; }
	.view-options button { background: var(--wb-surface); color: var(--wb-text-secondary); border-color: var(--wb-divider-strong); }.view-options button[aria-pressed='true'] { background: var(--wb-accent-soft); color: var(--wb-accent-strong); border-color: var(--wb-accent-strong); }
	.count, .pagination, .size-control { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }.size-control, .pagination { display: flex; align-items: center; gap: .3rem; }.size-control input { width: 5rem; }.count { margin-left: auto; }
	.evidence-gallery { min-width: 0; display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, var(--tile-size)), 1fr)); gap: .6rem; align-items: start; }
	.evidence-gallery.filmstrip { display: flex; overflow-x: auto; align-items: flex-start; padding-bottom: .5rem; scroll-snap-type: x proximity; }.filmstrip article { flex: 0 0 min(85vw, 20rem); scroll-snap-align: start; }
	article { min-width: 0; border: 1px solid var(--wb-divider-strong); background: var(--wb-surface); }article.failed { border-color: var(--wb-bad); }
	.thumbnail { display: block; width: 100%; height: 12rem; padding: 0; border: 0; border-radius: 0; background: var(--wb-stage); cursor: zoom-in; }.thumbnail :global(.roi-image) { height: 100%; }
	.evidence-body { display: grid; gap: .5rem; padding: .55rem; min-width: 0; }
	.evidence-details { min-width: 0; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }.evidence-details summary { cursor: pointer; }.evidence-details dl { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: .2rem .4rem; }.evidence-details dd { margin: 0; overflow-wrap: anywhere; }.evidence-details pre { max-height: 14rem; max-width: 100%; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; color: var(--wb-text); }
	.table-scroll { overflow: auto; min-width: 0; }table { width: 100%; border-collapse: collapse; font-size: var(--wb-font-caption); }th, td { padding: .35rem .5rem; text-align: left; border-bottom: 1px solid var(--wb-divider); vertical-align: middle; }th { color: var(--wb-text-secondary); white-space: nowrap; }td { min-width: 5rem; }td .thumbnail { width: 4rem; height: 4rem; }td .evidence-details { min-width: 9rem; max-width: 26rem; }td strong { color: var(--wb-accent-strong); }.item-error { color: var(--wb-bad); margin: 0; }.failed td { border-left-color: var(--wb-bad); }
	@media (max-width: 560px) { .evidence-gallery .thumbnail { height: 8rem; }.count { margin-left: 0; }.size-control { margin-left: auto; }.results-toolbar { gap: .4rem; }.evidence-gallery { grid-template-columns: minmax(0, 1fr); }.evidence-gallery.filmstrip { display: flex; } }
</style>
