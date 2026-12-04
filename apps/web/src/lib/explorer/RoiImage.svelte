<script lang="ts">
	import type { PreviewCandidate, PreviewRefinement, RoiOverlay } from './types';
	let { roi, index, overlay, refined = false, inverted = false }: {
		roi: PreviewCandidate | PreviewRefinement; index: number; overlay: RoiOverlay; refined?: boolean; inverted?: boolean;
	} = $props();
	const refinement = $derived(refined ? roi as PreviewRefinement : null);
	const binaryMask = $derived(overlay === 'candidate' ? refinement?.candidate_mask_data_url : overlay === 'mask' ? roi.mask_data_url : null);
</script>

<span class="roi-image">
	{#if roi.roi_data_url}
		<img class="intensity" src={roi.roi_data_url} alt={`ROI ${index}`} style:filter={inverted ? 'invert(1)' : undefined} loading="lazy" />
		{#if overlay === 'changes' && refinement?.change_overlay_data_url}
			<img class="changes" src={refinement.change_overlay_data_url} alt={`Refinement changes ${index}`} loading="lazy" />
		{:else if binaryMask}
			<span class="binary-overlay" role="img" aria-label={`${overlay === 'candidate' ? 'Candidate' : refined ? 'Refined' : 'Candidate'} mask ${index}`} style:mask-image={`url("${binaryMask}")`}></span>
		{/if}
	{:else}<span class="unavailable">ROI rendition unavailable</span>{/if}
</span>
{#if roi.roi_data_url && ((overlay === 'changes' && !refinement?.change_overlay_data_url) || (['mask', 'candidate'].includes(overlay) && !binaryMask))}
	<small class="unavailable">{overlay === 'changes' ? 'Change overlay unavailable' : 'Mask overlay unavailable'}</small>
{/if}

<style>
	.roi-image { position: relative; display: block; width: 100%; height: 10rem; background: var(--wb-stage); }
	.roi-image img, .binary-overlay { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; }
	.changes { opacity: .65; }
	.binary-overlay { background: rgb(68 205 225 / 45%); mask-repeat: no-repeat; mask-position: center; mask-size: contain; mask-mode: luminance; }
	.unavailable { display: block; padding: .3rem; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }
</style>
