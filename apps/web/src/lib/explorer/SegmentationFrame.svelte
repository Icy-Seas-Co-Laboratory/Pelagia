<script lang="ts">
	import ScientificImageViewer from '../imaging/ScientificImageViewer.svelte';
	import type { ScientificImageViewport } from '../imaging/viewport';
	import { availableProduct, productLabels, isBinaryProduct, type ExplorerPreview, type ExplorerProduct } from './types';

	let { preview, product, inverted = false, token = '', stale = false, viewport = null, viewportContextKey = '', onViewportChange, publishInitialViewport = true }: {
		preview: ExplorerPreview;
		product: ExplorerProduct;
		inverted?: boolean;
		token?: string;
		stale?: boolean;
		viewport?: ScientificImageViewport | null;
		viewportContextKey?: string;
		onViewportChange?: (viewport: ScientificImageViewport) => void;
		publishInitialViewport?: boolean;
	} = $props();
	const primary = $derived(availableProduct(preview, product));
	const mask = $derived(product === 'threshold_overlay' ? preview.preview.stages.find((stage) => stage.id === 'threshold_mask' && stage.available) : null);
	const origin = $derived(preview.preview.coordinate_system.origin_in_source_pixels);
	const boxes = $derived.by(() => {
		if (product !== 'segmentation') return [];
		const regions = preview.preview.candidates.map((candidate, index) => {
			const coordinateSpace = candidate.coordinate_space === 'processed_frame_pixels_with_source_origin' ? 'source' as const : 'image' as const;
			return {
				crop: { x: candidate.crop_bbox.x, y: candidate.crop_bbox.y, width: candidate.crop_bbox.w, height: candidate.crop_bbox.h,
					label: `Candidate ${index + 1} · crop including padding`, color: '#b38f00', lineStyle: 'solid' as const, coordinateSpace },
				detection: { x: candidate.bbox.x, y: candidate.bbox.y, width: candidate.bbox.w, height: candidate.bbox.h,
					label: `Candidate ${index + 1} · detection`, color: '#ff0000', lineStyle: 'solid' as const, coordinateSpace },
			};
		});
		// Keep every detection above every crop, including overlapping candidates.
		return [...regions.map((region) => region.crop), ...regions.map((region) => region.detection)];
	});
	const identity = $derived(`${preview.source.registered_asset_id}:${preview.source.frame_index}:segmentation:${product}`);

	async function loadImage(kind: 'roi' | 'mask', signal: AbortSignal): Promise<Blob> {
		const url = kind === 'mask' ? mask?.image_data_url : primary?.image_data_url;
		if (!url) throw new Error(kind === 'mask' ? 'Threshold overlay is unavailable.' : 'This segmentation rendition is unavailable.');
		const response = await fetch(url, { signal });
		if (!response.ok) throw new Error('Segmentation rendition could not be loaded.');
		return response.blob();
	}
</script>

{#if primary?.image_data_url}
	{#if product === 'segmentation'}<p class="box-legend" aria-label="Segmentation outlines"><span><i class="detection"></i>Detection</span><span><i class="crop"></i>Crop including padding</span></p>{/if}
	<ScientificImageViewer embedded observationId={identity} updateToken={`${token}:${preview.provenance.settings_hash}:${product}`} title={`${productLabels[product] ?? primary.label}${stale ? ' · stale snapshot' : ''}`} {loadImage} inverted={inverted && !isBinaryProduct(product)} showInspector={false} overlayRegions={boxes} coordinateOrigin={origin} maskTint={product === 'threshold_overlay' ? 'red' : undefined} {viewport} {viewportContextKey} {onViewportChange} {publishInitialViewport} />
	{#if product === 'threshold_overlay' && !mask?.image_data_url}<p class="unavailable" role="status">Threshold mask rendition unavailable; showing the preprocessed frame.</p>{/if}
{:else}
	<p class="unavailable" role="status">{primary?.reason ?? 'This segmentation frame has no available rendition.'}</p>
{/if}

<style>
	.unavailable { margin: .5rem; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }
	.box-legend { display: flex; flex-wrap: wrap; gap: .8rem; margin: 0; padding: .2rem .4rem; font-size: var(--wb-font-caption); color: var(--wb-text-secondary); }
	.box-legend span { display: inline-flex; align-items: center; gap: .3rem; }
	.box-legend i { width: .8rem; height: .55rem; border: 1.5px solid; }
	.box-legend .detection { border-color: #ff0000; }
	.box-legend .crop { border-color: #b38f00; }
</style>
