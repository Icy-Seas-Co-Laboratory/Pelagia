<script lang="ts">
	import type { PelagiaClient, Schema } from '@pelagia/api-client';
	import FilterPlot from './FilterPlot.svelte';
	import { newPlot, rangesForPlots, type PlotDefinition } from './plotFilters';
	import type { AnalysisProduct } from './ProjectFinalization.svelte';
	let { client, signal, scope, active, refresh, plots = $bindable<PlotDefinition[]>([]), onfocus, analysisProducts = [], analysisProductId = $bindable(''), clusterFilter = $bindable<number | undefined>(undefined), modelSources = [] }: {
		client: PelagiaClient | null; signal: AbortSignal; scope: Schema['ObservationScope']; active: boolean; refresh: number;
		plots: PlotDefinition[]; onfocus: (id: string) => void;
		analysisProducts?: AnalysisProduct[]; analysisProductId?: string; clusterFilter?: number; modelSources?: { id: string; model_ref: string }[];
	} = $props();
	const isQueryableAnalysis = (product: AnalysisProduct) => product.status === 'ready' && ['geometry_pca', 'embedding_umap_hdbscan'].includes(product.kind);
	const plottableProducts = $derived(analysisProducts.filter(isQueryableAnalysis));
	function analysisLabel(product: AnalysisProduct): string {
		if (product.kind === 'geometry_pca') return 'Geometry PCA';
		const model = modelSources.find((source) => source.id === product.manifest.model_artifact_id)?.model_ref ?? product.manifest.model_selector ?? 'Model';
		return `${model} UMAP / clusters`;
	}
	function chooseProduct(value: string) {
		analysisProductId = value; clusterFilter = undefined;
		plots = plots.map((plot) => ({ ...plot, bounds: null, x: value ? 'analysis_component_1' : 'area_px2', y: value ? 'analysis_component_2' : 'perimeter_px', xTransform: 'linear', yTransform: 'linear' }));
	}
	$effect(() => { if (analysisProductId && !plottableProducts.some((product) => product.id === analysisProductId)) chooseProduct(''); });
</script>
<section class="plot-filters" aria-label="Linked plot filters">
	<header><strong>Plot filters</strong><span>Rectangles filter the complete ROI population</span><button type="button" aria-label="Add plot filter" onclick={() => plots = [...plots, newPlot()]}>＋</button></header>
	<div class="analysis-tools"><label>Stored analysis<select aria-label="Stored analysis" value={analysisProductId} onchange={(event) => chooseProduct(event.currentTarget.value)}><option value="">Native measurements</option>{#each plottableProducts as product}<option value={product.id}>{analysisLabel(product)} · {product.point_count.toLocaleString()} ROIs</option>{/each}</select></label>
		{#if analysisProductId}<span>Recorded analysis remains fixed while filtering.</span>{:else if !plottableProducts.length}<span>No query-backed stored analysis is available.</span>{/if}
	</div>
	<div class="plots">{#each plots as plot, index (plot.id)}<div class="plot"><div class="plot-heading"><span>Plot {index + 1}{plot.bounds ? ' · active inclusion' : ''}</span><button type="button" aria-label={`Remove plot ${index + 1}`} disabled={plots.length === 1} onclick={() => plots = plots.filter((item) => item.id !== plot.id)}>−</button></div>
		<FilterPlot {client} {signal} {active} {refresh} {plot} {onfocus} scope={{ ...scope, plot_filters: rangesForPlots(plots, plot.id) } as Schema['ObservationScope']} onupdate={(next) => plots = plots.map((item) => item.id === next.id ? next : item)} />
	</div>{/each}</div>
</section>
<style>
	.analysis-tools { display: flex; flex-wrap: wrap; align-items: end; gap: .4rem; padding: .25rem .5rem; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }.analysis-tools label { display: flex; align-items: center; gap: .3rem; }.analysis-tools select { max-width: 20rem; }
	.plot-filters { background: var(--wb-surface); border-bottom: 1px solid var(--wb-divider); min-height: 220px; max-height: 55vh; height: 390px; resize: vertical; overflow: auto; }header, .plot-heading { display: flex; align-items: center; gap: .4rem; padding: .2rem .5rem; font-size: var(--wb-font-caption); }header { position: sticky; top: 0; z-index: 1; background: var(--wb-surface); }header span { flex: 1; color: var(--wb-text-secondary); }.plots { display: flex; }.plot { flex: 1 0 min(100%, 330px); min-width: 0; border-right: 1px solid var(--wb-divider); }.plot-heading { justify-content: space-between; }button { min-width: var(--wb-control-compact); }
</style>
