<script lang="ts">
	import AssetSourceThumbnail, { acquireSourcePreview } from './AssetSourceThumbnail.svelte';
	import type { PelagiaClient } from '@pelagia/api-client';

	export type FilmstripAsset = { assetId: string; assetFilename: string; frameCount: number | null; };

	let {
		assetId, assetFilename, frameCount, frameIndex = $bindable(0), client, signal,
		assets, selectedAssetIds = [], label = 'Source filmstrip', onassetfocus, onassettoggle,
	}: {
		assetId: string; assetFilename: string; frameCount: number | null; frameIndex?: number;
		client: PelagiaClient | null; signal: AbortSignal; assets?: FilmstripAsset[];
		selectedAssetIds?: string[]; label?: string;
		onassetfocus?: (id: string, event: MouseEvent | KeyboardEvent) => void;
		onassettoggle?: (id: string, event: MouseEvent | KeyboardEvent) => void;
	} = $props();

	let previewFrameCount = $state<number | null>(null);
	let previewElement = $state<HTMLElement>();
	let previousAssetId = $state<string | null>(null);
	const sourceAssets = $derived(assets?.length ? assets : [{ assetId, assetFilename, frameCount }]);
	const selected = $derived(new Set(selectedAssetIds));
	const knownCount = $derived(previewFrameCount !== null && previewFrameCount > 0 ? previewFrameCount : frameCount !== null && frameCount > 0 ? frameCount : null);
	const boundedIndex = $derived(knownCount === null ? Math.max(0, frameIndex) : Math.min(Math.max(0, frameIndex), knownCount - 1));
	$effect(() => {
		if (previousAssetId !== null && previousAssetId !== assetId) frameIndex = 0;
		previousAssetId = assetId;
	});

	// Asset listings can omit cardinality. Only the focused source receives a
	// bounded metadata lookup; first-frame asset thumbnails remain lazy.
	$effect(() => {
		previewFrameCount = null;
		if (!client) return;
		let alive = true;
		const request = acquireSourcePreview(client, assetId, 160, 0);
		void request.promise.then((result) => {
			if (alive && !signal.aborted) previewFrameCount = result.source.frame_count;
		}).catch(() => undefined);
		return () => { alive = false; request.release(); };
	});

	function setFrame(next: number): void {
		if (!Number.isSafeInteger(next) || next < 0 || (knownCount !== null && next >= knownCount)) return;
		frameIndex = next;
	}
	function sliderChanged(event: Event): void { setFrame(Number((event.currentTarget as HTMLInputElement).value) - 1); }
	function numberChanged(event: Event): void { setFrame(Number((event.currentTarget as HTMLInputElement).value) - 1); }
	function thumbnailKeydown(item: FilmstripAsset, event: KeyboardEvent): void {
		if (event.key === ' ') { event.preventDefault(); onassettoggle?.(item.assetId, event); }
		else if (event.key === 'Enter') {
			event.preventDefault(); onassetfocus?.(item.assetId, event);
			requestAnimationFrame(() => previewElement?.focus());
		}
	}
</script>

<section class="filmstrip" aria-label={label}>
	<div class="focused-preview" bind:this={previewElement} tabindex="-1">
		<div class="preview-image"><AssetSourceThumbnail assetId={assetId} frameIndex={boundedIndex} {client} {signal} maxEdge={1024} size={1024} alt={`${assetFilename}, frame ${boundedIndex + 1}`} /></div>
		<div class="preview-caption"><strong>{assetFilename}</strong><span>Frame {boundedIndex + 1}{knownCount ? ` of ${knownCount.toLocaleString()}` : ''}</span></div>
	</div>
	<div class="scrub-controls">
		<button type="button" class="secondary" onclick={() => setFrame(boundedIndex - 1)} disabled={boundedIndex <= 0}>Previous frame</button>
		<label>Frame <input aria-label="Frame number" type="number" min="1" max={knownCount ?? undefined} value={boundedIndex + 1} onchange={numberChanged} /></label>
		{#if knownCount}<input class="slider" aria-label="Frame slider" type="range" min="1" max={knownCount} value={boundedIndex + 1} oninput={sliderChanged} />{/if}
		<button type="button" class="secondary" onclick={() => setFrame(boundedIndex + 1)} disabled={knownCount !== null && boundedIndex >= knownCount - 1}>Next frame</button>
	</div>
	<div class="thumbnail-strip" aria-label="Source assets">
		{#each sourceAssets as item (item.assetId)}
			<button type="button" class:active={item.assetId === assetId} class:chosen={selected.has(item.assetId)} aria-current={item.assetId === assetId ? 'true' : undefined} aria-pressed={selected.has(item.assetId)} aria-label={`${item.assetFilename}${item.frameCount ? `, ${item.frameCount.toLocaleString()} frames` : ''}${item.assetId === assetId ? ', focused' : ''}`} onclick={(event) => onassetfocus?.(item.assetId, event)} ondblclick={(event) => onassettoggle?.(item.assetId, event)} onkeydown={(event) => thumbnailKeydown(item, event)}>
				<AssetSourceThumbnail assetId={item.assetId} frameIndex={0} {client} {signal} maxEdge={160} size={88} alt="" />
				<span>{item.assetFilename}</span>
				<small>{item.frameCount ? `${item.frameCount.toLocaleString()} frames` : 'Source asset'}</small>
			</button>
		{/each}
	</div>
</section>

<style>
	.filmstrip { container-type: inline-size; min-height: 0; height: 100%; display: flex; flex-direction: column; gap: .55rem; }
	.focused-preview { min-height: 10rem; flex: 1 1 16rem; display: flex; flex-direction: column; position: relative; overflow: hidden; background: var(--wb-stage); border: 1px solid var(--wb-divider-strong); }
	.preview-image { position: relative; flex: 1; min-height: 0; width: 100%; overflow: hidden; }
	.focused-preview :global(.asset-thumb) { width: 100% !important; height: 100% !important; position: absolute; inset: 0; border: 0; }
	.focused-preview :global(.asset-thumb > img) { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; }
	.preview-caption { display: flex; flex: 0 0 auto; justify-content: space-between; gap: .5rem; padding: .35rem .55rem; background: var(--wb-surface); color: var(--wb-text); font-size: var(--wb-font-caption); }
	.preview-caption strong { min-width: 0; overflow-wrap: anywhere; }.preview-caption span { flex-shrink: 0; }
	.scrub-controls { display: grid; grid-template-columns: auto auto minmax(5rem, 1fr) auto; align-items: center; gap: .45rem; flex: 0 0 auto; }
	.scrub-controls label { display: inline-flex; align-items: center; gap: .3rem; font-size: var(--wb-font-caption); }.scrub-controls input[type='number'] { width: 5.5rem; }
	.thumbnail-strip { display: flex; gap: .4rem; min-height: 7.7rem; flex: 0 0 7.7rem; overflow-x: auto; overflow-y: hidden; padding-bottom: .15rem; }
	.thumbnail-strip button { display: grid; grid-template-columns: 88px; grid-template-rows: 88px auto auto; flex: 0 0 88px; gap: .08rem; padding: 0; overflow: hidden; border: 2px solid transparent; background: var(--wb-surface); color: var(--wb-text); text-align: left; font-size: var(--wb-font-caption); }.thumbnail-strip button.active { background: var(--wb-focused-bg); }.thumbnail-strip button.chosen { background: var(--wb-selection-bg); }.thumbnail-strip span, .thumbnail-strip small { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; padding-inline: .15rem; }.thumbnail-strip small { color: var(--wb-text-secondary); }
	@container (max-width: 34rem) { .scrub-controls { grid-template-columns: auto minmax(4.5rem, 1fr) auto; }.scrub-controls .slider { grid-column: 1 / -1; grid-row: 2; }.scrub-controls > button:last-child { grid-column: 3; grid-row: 1; } }
	@media (max-width: 800px) { .focused-preview { min-height: 8rem; }.scrub-controls { grid-template-columns: auto auto auto; }.scrub-controls .slider { grid-column: 1 / -1; grid-row: 2; }.scrub-controls > button:last-child { grid-column: 3; grid-row: 1; } }
</style>
