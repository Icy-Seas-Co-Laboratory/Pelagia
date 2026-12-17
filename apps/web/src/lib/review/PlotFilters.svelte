<script lang="ts">
	import type { PelagiaClient, Schema } from '@pelagia/api-client';
	import FilterPlot from './FilterPlot.svelte';
	import { newPlot, rangesForPlots, type PlotDefinition } from './plotFilters';
	import type { AnalysisProduct } from './ProjectFinalization.svelte';
	let { client, signal, scope, geometry = [], active, refresh, plots = $bindable<PlotDefinition[]>([]), onfocus, analysisProducts, analysisProductId, onanalysis, clusterFilter = $bindable<number | undefined>(undefined), modelSources, lifecycleState, finalizationStatus }: {
		client: PelagiaClient | null; signal: AbortSignal; scope: Schema['ObservationScope']; active: boolean; refresh: number;
		geometry?: NonNullable<Schema['ObservationScope']['plot_filters']>;
		plots: PlotDefinition[]; onfocus: (id: string) => void;
		analysisProducts: AnalysisProduct[]; analysisProductId: string; onanalysis: (id: string) => void;
		clusterFilter?: number; modelSources: { id: string; model_ref: string }[]; lifecycleState: string; finalizationStatus?: string;
	} = $props();
	const plottableProducts = $derived(analysisProducts.filter((product) => product.status === 'ready' && ['geometry_pca', 'embedding_umap_hdbscan'].includes(product.kind)));
	const unavailable = $derived(analysisProducts.filter((product) => product.kind === 'embedding_umap_hdbscan' && product.status === 'unavailable'));
	const selected = $derived(plottableProducts.find((product) => product.id === analysisProductId));
	const umap = $derived(selected?.kind === 'embedding_umap_hdbscan');
	const clusterCount = $derived(Number(selected?.manifest.cluster_count ?? 0));
	const hasNoise = $derived(Number(selected?.manifest.noise_count ?? 0) > 0);
	function analysisLabel(product: AnalysisProduct): string {
		if (product.kind === 'geometry_pca') return 'Geometry PCA';
		const model = modelSources.find((source) => source.id === product.manifest.model_artifact_id)?.model_ref ?? product.manifest.model_selector ?? 'Model';
		const run = product.manifest.inference_run_id;
		return `${model} · UMAP / HDBSCAN${typeof run === 'string' ? ` · ${run.slice(0, 8)}` : ''}`;
	}
	function addPlot() {
		const plot = newPlot();
		plots = [...plots, selected ? { ...plot, x: 'analysis_component_1', y: 'analysis_component_2' } : plot];
	}
</script>
<section class="plot-filters" aria-label="Linked plot filters">
	<div class="plot-toolbar">
		<header><strong>Plot filters</strong><span>Rectangles filter the complete ROI population</span><button type="button" aria-label="Add plot filter" onclick={addPlot}>＋</button></header>
		<div class="analysis-tools">
			<label>Stored analysis<select aria-label="Stored analysis" value={selected?.id ?? ''} onchange={(event) => onanalysis(event.currentTarget.value)}><option value="">Native measurements</option>{#each plottableProducts as product (product.id)}<option value={product.id}>{analysisLabel(product)} · {product.point_count.toLocaleString()} ROIs</option>{/each}</select></label>
			{#if umap}
				<label>HDBSCAN cluster
					<select aria-label="HDBSCAN cluster" value={clusterFilter ?? ''} onchange={(event) => clusterFilter = event.currentTarget.value === '' ? undefined : Number(event.currentTarget.value)}>
						<option value="">All clusters and noise</option>
						{#each { length: clusterCount } as _, label}<option value={label}>Cluster {label + 1}</option>{/each}
						{#if hasNoise}<option value={-1}>Noise</option>{/if}
					</select>
				</label>
			{/if}
			{#if finalizationStatus === 'failed' || finalizationStatus === 'cancelled'}
				<span role="status">Postprocessing {finalizationStatus}.</span>
			{:else if lifecycleState === 'sealing' || lifecycleState === 'postprocessing'}
				<span role="status">Preparing finalized analyses…</span>
			{:else if !plottableProducts.length && !unavailable.length}
				<span>No query-backed stored analysis is available.</span>
			{/if}
		</div>
	</div>
	{#if unavailable.length}
		<details><summary>Unavailable UMAP / HDBSCAN analyses ({unavailable.length})</summary>
			<ul>{#each unavailable as product (product.id)}<li>{analysisLabel(product)} · {String(product.manifest.reason ?? 'Unavailable')}</li>{/each}</ul>
		</details>
	{/if}
	<div class="plots">{#each plots as plot, index (plot.id)}<div class="plot"><div class="plot-heading"><span>Plot {index + 1}{plot.bounds ? ' · active inclusion' : ''}</span><button type="button" aria-label={`Remove plot ${index + 1}`} disabled={plots.length === 1} onclick={() => plots = plots.filter((item) => item.id !== plot.id)}>−</button></div>
		<FilterPlot {client} {signal} {active} {refresh} {plot} {onfocus} {umap} scope={{ ...scope, plot_filters: [...geometry, ...(analysisProductId && !selected ? [] : rangesForPlots(plots, plot.id))] } as Schema['ObservationScope']} onupdate={(next) => plots = plots.map((item) => item.id === next.id ? next : item)} />
	</div>{/each}</div>
</section>
<style>
	.analysis-tools { display: flex; flex-wrap: wrap; align-items: center; gap: .4rem; padding: .25rem .5rem; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }.analysis-tools label { display: flex; flex-wrap: wrap; align-items: center; gap: .3rem; min-width: 0; }.analysis-tools select { max-width: min(20rem, 100%); }
	.plot-filters { flex: 0 1 auto; box-sizing: border-box; min-height: 0; min-width: 0; background: var(--wb-surface); border-bottom: 1px solid var(--wb-divider); max-height: 55vh; height: 390px; resize: vertical; overflow: auto; }
	.plot-toolbar { position: sticky; top: 0; z-index: 1; background: var(--wb-surface); }header, .plot-heading { display: flex; align-items: center; gap: .4rem; padding: .2rem .5rem; font-size: var(--wb-font-caption); }header span { flex: 1; color: var(--wb-text-secondary); }.plots { display: flex; }.plot { flex: 1 0 min(100%, 330px); min-width: 0; border-right: 1px solid var(--wb-divider); }.plot-heading { justify-content: space-between; }button { min-width: var(--wb-control-compact); }
	details { padding: .25rem .5rem; font-size: var(--wb-font-caption); }
	@media (max-width: 900px) {
		.plot-filters { height: 35vh; }
		.plot-toolbar { position: static; }
		header strong { flex: 1; }
		header span { display: none; }
		.analysis-tools { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); }
		.analysis-tools label { display: grid; }
		.analysis-tools select { box-sizing: border-box; width: 100%; min-width: 0; }
		.analysis-tools span { grid-column: 1 / -1; }
	}
</style>
