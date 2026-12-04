<script lang="ts">
	import ScientificImageViewer from '../imaging/ScientificImageViewer.svelte';
	import type { ScientificImageViewport } from '../imaging/viewport';
	import SegmentationFrame from './SegmentationFrame.svelte';
	import RoiImage from './RoiImage.svelte';
	import type { ExplorerPreview, ExplorerProduct, PreviewCandidate, PreviewRefinement, RoiOverlay } from './types';
	import { availableProduct, isSegmentationFrame, isBinaryProduct } from './types';

	let { preview, product, inverted = false, title = 'Preview', viewport = null, onViewportChange, publishInitialViewport = true }: {
		preview: ExplorerPreview | null;
		product: ExplorerProduct;
		inverted?: boolean;
		title?: string;
		viewport?: ScientificImageViewport | null;
		onViewportChange?: (viewport: ScientificImageViewport) => void;
		publishInitialViewport?: boolean;
	} = $props();

	let focusedIndex = $state(-1);
	let populationPage = $state(0);
	let overlayChoice = $state<RoiOverlay | null>(null);
	const pageSize = 48;
	const stage = $derived(availableProduct(preview, product));
	const isPopulation = $derived(product === 'candidates' || product === 'refinements');
	const population = $derived<PreviewCandidate[]>(product === 'candidates' ? preview?.preview.candidates ?? [] : preview?.preview.refinements ?? []);
	const visiblePopulation = $derived(population.slice(populationPage * pageSize, (populationPage + 1) * pageSize));
	const focusedRoi = $derived(population[focusedIndex] ?? null);
	const roiOverlay = $derived(overlayChoice ?? (product === 'refinements' ? 'changes' : 'mask'));
	const focusedRefinement = $derived(product === 'refinements' ? focusedRoi as PreviewRefinement | null : null);
	const refinementSummary = $derived(product === 'refinements' ? preview?.preview.refinement_population : null);
	const resultKey = $derived(`${preview?.source.registered_asset_id}:${preview?.source.frame_index}:${preview?.provenance.settings_hash}:${product}`);
	const viewportContextKey = $derived(preview ? `${preview.source.registered_asset_id}:${preview.source.frame_index}` : '');

	$effect(() => { void resultKey; focusedIndex = -1; populationPage = 0; });
	$effect(() => { void product; overlayChoice = null; });

	async function loadRoi(kind: 'roi' | 'mask', signal: AbortSignal): Promise<Blob> {
		const url = kind === 'roi' ? focusedRoi?.roi_data_url : roiOverlay === 'changes' ? focusedRefinement?.change_overlay_data_url : roiOverlay === 'candidate' ? focusedRefinement?.candidate_mask_data_url : focusedRoi?.mask_data_url;
		if (!url) throw new Error(`This ${kind} rendition is unavailable; the scientific geometry remains recorded.`);
		const response = await fetch(url, { signal });
		if (!response.ok) throw new Error('Preview rendition could not be loaded.');
		return response.blob();
	}

	async function loadFrame(kind: 'roi' | 'mask', signal: AbortSignal): Promise<Blob> {
		if (kind === 'mask') throw new Error('This full-frame view has no separate mask layer.');
		if (!stage?.image_data_url) throw new Error('This full-frame rendition is unavailable.');
		const response = await fetch(stage.image_data_url, { signal });
		if (!response.ok) throw new Error('Preview rendition could not be loaded.');
		return response.blob();
	}

	function roiContext(roi: PreviewCandidate, refinement: PreviewRefinement | null): string {
		const lines = [`Candidate ${roi.candidate_id ?? 'identity unavailable'}`];
		if (!refinement) return lines[0];
		if (refinement.mask_change) lines.push(`${refinement.mask_change.added_pixels} added, ${refinement.mask_change.removed_pixels} removed, ${refinement.mask_change.unchanged_foreground_pixels} unchanged foreground pixels. Changes compare this refinement with its primary candidate seed.`);
		const relationships = refinement.relationships;
		if (relationships?.split_parent_candidate_id) lines.push(`Recorded split parent: ${relationships.split_parent_candidate_id}`);
		if (relationships?.split_child_candidate_ids.length) lines.push(`Recorded split children: ${relationships.split_child_candidate_ids.join(', ')}`);
		if (relationships?.merged_candidate_ids.length) lines.push(`Recorded merged candidates: ${relationships.merged_candidate_ids.join(', ')}`);
		if (relationships?.candidate_component_count != null && relationships.refined_component_count != null) lines.push(`Components ${relationships.candidate_component_count} → ${relationships.refined_component_count} within this ROI. Component counts are not recorded split/merge lineage.`);
		return lines.join('\n');
	}
</script>

<section class="preview-canvas" aria-label={title}>
	<header><h2>{title}</h2></header>
	{#if preview && isSegmentationFrame(product)}
		<div class="segmentation-frame"><SegmentationFrame {preview} {product} {inverted} {viewport} {viewportContextKey} {onViewportChange} {publishInitialViewport} /></div>
	{:else if !isPopulation}
		{#if preview && stage?.image_data_url}
			<div class="full-frame-viewer"><ScientificImageViewer embedded showInspector={false} observationId={`explorer-frame:${resultKey}`} updateToken={resultKey} title={stage.label} loadImage={loadFrame} maskRendering="none" coordinateOrigin={preview.preview.coordinate_system.origin_in_source_pixels} inverted={product !== 'source' && inverted && !isBinaryProduct(product)} {viewport} {viewportContextKey} {onViewportChange} {publishInitialViewport} /></div>
		{:else}<p class="empty">{preview ? stage?.reason ?? 'This product has no available rendition.' : 'No preview has been computed for this configuration.'}</p>{/if}
	{:else if preview}
		<div class="population" aria-label="Independent ROI population">
			<h3>{product === 'candidates' ? 'Candidate population' : 'Refined population'} · {population.length.toLocaleString()}</h3>
			{#if refinementSummary}<p class="population-summary">{refinementSummary.candidate_count.toLocaleString()} original candidates · {refinementSummary.returned_refinement_count.toLocaleString()} refined ROIs · {refinementSummary.synthetic_refinement_count.toLocaleString()} new split candidates · {refinementSummary.recorded_consumed_candidate_count.toLocaleString()} merged candidates</p>
				{#if refinementSummary.unresolved_candidate_count}<details class="unresolved"><summary>{refinementSummary.unresolved_candidate_count.toLocaleString()} candidates without a returned refinement or recorded merge</summary><p>{refinementSummary.unresolved_candidate_ids.join(', ')}</p></details>{/if}
			{/if}
			<label class="overlay-control">ROI overlay<select aria-label="ROI overlay" value={roiOverlay} onchange={(event) => overlayChoice = event.currentTarget.value as RoiOverlay}>
				{#if product === 'refinements'}<option value="changes">Changes from candidate</option>{/if}
				<option value="mask">{product === 'refinements' ? 'Refined mask' : 'Candidate mask'}</option>
				{#if product === 'refinements'}<option value="candidate">Candidate mask</option>{/if}<option value="image">Image only</option>
			</select></label>
			{#if roiOverlay === 'changes'}<p class="change-legend"><span><i class="added"></i>Added pixels</span><span><i class="removed"></i>Removed pixels</span><span>Unchanged pixels remain visible · compared with each primary candidate</span></p>{/if}
			{#if population.length}
				<div class="population-navigation">
					<button type="button" disabled={populationPage === 0} onclick={() => populationPage--}>Previous ROI page</button>
					<span>{populationPage * pageSize + 1}–{Math.min((populationPage + 1) * pageSize, population.length)} of {population.length.toLocaleString()}</span>
					<button type="button" disabled={(populationPage + 1) * pageSize >= population.length} onclick={() => populationPage++}>Next ROI page</button>
				</div>
				<div class="roi-gallery">
					{#each visiblePopulation as roi, index}
						{@const absoluteIndex = populationPage * pageSize + index}
						{@const refinement = product === 'refinements' ? roi as PreviewRefinement : null}
						{@const relationships = refinement?.relationships}
						<button class="roi-item" type="button" aria-label={`Inspect ROI ${absoluteIndex + 1}`} onclick={() => focusedIndex = absoluteIndex}>
							<RoiImage {roi} index={absoluteIndex + 1} overlay={roiOverlay} refined={product === 'refinements'} {inverted} />
							<small title={roi.candidate_id}>ROI {absoluteIndex + 1} · {roi.area.toLocaleString()} px²</small>
							{#if refinement?.mask_change}<small class="change-counts">+{refinement.mask_change.added_pixels.toLocaleString()} added · −{refinement.mask_change.removed_pixels.toLocaleString()} removed</small>{/if}
							{#if relationships?.split_parent_candidate_id}<small class="lineage" title={relationships.split_parent_candidate_id}>Split from candidate {relationships.split_parent_candidate_id}</small>{/if}
							{#if relationships?.split_child_candidate_ids?.length}<small class="lineage">Split into {relationships.split_child_candidate_ids.length} recorded children</small>{/if}
							{#if relationships?.merged_candidate_ids?.length}<small class="lineage">Merge reconciliation · {relationships.merged_candidate_ids.length} consumed</small>{/if}
							{#if relationships?.candidate_component_count != null && relationships.refined_component_count != null && (relationships.candidate_component_count !== 1 || relationships.refined_component_count !== 1)}<small title="Connected components within this ROI; this is not recorded split/merge lineage.">Components {relationships.candidate_component_count} → {relationships.refined_component_count} (within ROI)</small>{/if}
						</button>
					{/each}
				</div>
			{:else}<p class="empty">This exact input and configuration produced zero objects.</p>{/if}
		</div>
	{:else}<p class="empty">No population has been computed for this exact input and configuration.</p>{/if}
</section>

{#if focusedRoi && preview}
	<ScientificImageViewer
		observationId={`explorer:${resultKey}:${focusedIndex}`}
		title={`${product === 'refinements' ? 'Refined' : 'Candidate'} ROI ${focusedIndex + 1}`}
		scientificContext={roiContext(focusedRoi, focusedRefinement)}
		roiIndex={focusedIndex + 1}
		loadImage={loadRoi}
		onclose={() => focusedIndex = -1}
		previous={focusedIndex > 0 ? () => focusedIndex-- : undefined}
		next={focusedIndex + 1 < population.length ? () => focusedIndex++ : undefined}
		{inverted}
		updateToken={`${resultKey}:${roiOverlay}`}
		maskRendering={roiOverlay === 'changes' ? 'rgba' : roiOverlay === 'image' ? 'none' : 'binary'}
		coordinateOrigin={{ x: focusedRoi.crop_bbox.x, y: focusedRoi.crop_bbox.y }}
		overlayRegions={[{ x: focusedRoi.bbox.x, y: focusedRoi.bbox.y, width: focusedRoi.bbox.w, height: focusedRoi.bbox.h, coordinateSpace: 'source', color: '#ff0000', lineStyle: 'solid', label: 'Detection bounds' }]}
	/>
{/if}

<style>
	.preview-canvas { min-width: 0; min-height: 0; height: 100%; display: flex; flex-direction: column; gap: .45rem; padding: .65rem; box-sizing: border-box; overflow: auto; background: var(--wb-surface); color: var(--wb-text); }
	.segmentation-frame { flex: 1; min-height: 12rem; display: flex; flex-direction: column; }
	.preview-canvas header, .population-navigation { display: flex; align-items: center; justify-content: space-between; gap: .5rem; }
	.preview-canvas h2, .preview-canvas h3 { margin: 0; font-size: var(--wb-font-small); }
	.full-frame-viewer { flex: 1; min-height: 12rem; display: flex; }
	.empty { margin: auto; color: var(--wb-text-secondary); text-align: center; }
	.population { display: grid; gap: .5rem; }
	.population-navigation { justify-content: flex-start; font-size: var(--wb-font-caption); }
	.roi-gallery { display: grid; grid-template-columns: repeat(auto-fill, minmax(12rem, 1fr)); gap: .4rem; }
	.roi-item { min-width: 0; padding: .25rem; background: var(--wb-surface-subtle); color: var(--wb-text); border: 1px solid var(--wb-divider-strong); text-align: left; }
	.roi-gallery small { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
	.overlay-control, .change-legend, .change-legend span { display: flex; align-items: center; flex-wrap: wrap; gap: .4rem; font-size: var(--wb-font-caption); }
	.overlay-control select { min-height: var(--wb-control-compact); }
	.change-legend { margin: 0; gap: .8rem; color: var(--wb-text-secondary); }
	.change-legend i { width: .65rem; height: .65rem; }.added { background: #00ff00; }.removed { background: #ff0000; }
	.change-counts { font-variant-numeric: tabular-nums; }.lineage { color: var(--wb-accent-strong); }
	.population-summary { margin: 0; font-size: var(--wb-font-caption); color: var(--wb-text-secondary); }.unresolved { color: var(--wb-warn); font-size: var(--wb-font-caption); }.unresolved p { overflow-wrap: anywhere; }
</style>
