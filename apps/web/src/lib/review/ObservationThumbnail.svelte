<script lang="ts">
	import { onDestroy } from 'svelte';
	import type { PelagiaClient } from '@pelagia/api-client';
	import { galleryImage } from './thumbnailPool';
	import PixelScaleBar from './PixelScaleBar.svelte';

	let {
		observationId,
		domId,
		roiIndex = null,
		source,
		area,
		showImageSize = false,
		imageWidth = null,
		imageHeight = null,
		annotationLabel,
		annotationFirst = false,
		annotationStatus,
		modelDecision,
		modelConfidence,
		descriptorSummary, reviewDecision, evidenceDisagreement = false,
		client,
		signal,
		selected = false,
		focused = false,
		tabbable = false,
		inverted = false,
		compact = false,
		requestOriginal = false,
		onfocus,
		onselect,
		oninspect,
		onnavigate,
	}: {
		observationId: string;
		domId?: string;
		roiIndex?: number | null;
		source?: string;
		area: number | null;
		showImageSize?: boolean;
		imageWidth?: number | null;
		imageHeight?: number | null;
		annotationLabel?: string | null;
		annotationFirst?: boolean;
		annotationStatus?: string | null;
		modelDecision?: string | null; modelConfidence?: string | null;
		descriptorSummary?: string; reviewDecision?: string; evidenceDisagreement?: boolean;
		client: PelagiaClient | null;
		signal: AbortSignal;
		selected?: boolean;
		focused?: boolean;
		tabbable?: boolean;
		inverted?: boolean;
		compact?: boolean;
		/** Only set in original-pixel packing; stays bounded to visible tiles. */
		requestOriginal?: boolean;
		onfocus: () => void;
		onselect: (event: MouseEvent) => void;
		oninspect?: () => void;
		onnavigate: (event: KeyboardEvent) => void;
	} = $props();

	const displayedArea = $derived(showImageSize ? (imageWidth && imageHeight ? imageWidth * imageHeight : null) : area);

	let host = $state<HTMLElement>();
	let visible = $state(false);
	let imageUrl = $state<string | null>(null);
	let failed = $state(false);
	let retryNumber = $state(0);
	let nativeUnavailable = $state(false);
	let loadedNative = $state<boolean | null>(null);

	const requestingNative = $derived(requestOriginal && !nativeUnavailable);
	$effect(() => {
		if (!host) return;
		const observer = new IntersectionObserver(
			(entries) => { visible = entries.some((entry) => entry.isIntersecting); },
			{ rootMargin: '280px' },
		);
		observer.observe(host);
		return () => observer.disconnect();
	});

	$effect(() => {
		if (!visible) {
			if (imageUrl) URL.revokeObjectURL(imageUrl);
			imageUrl = null;
			failed = false;
			nativeUnavailable = false;
			return;
		}
		if (!client || failed) return;
		if (imageUrl && loadedNative === requestingNative) return;
		if (imageUrl) {
			URL.revokeObjectURL(imageUrl);
			imageUrl = null;
		}
		const controller = new AbortController();
		const requestSignal = AbortSignal.any([signal, controller.signal]);
		const retry = retryNumber;
		void galleryImage(client, observationId, requestingNative, requestSignal)
			.then((blob) => {
				if (!requestSignal.aborted && retry === retryNumber) {
					imageUrl = URL.createObjectURL(blob);
					loadedNative = requestingNative;
				}
			})
			.catch(() => {
				if (!requestSignal.aborted && retry === retryNumber) {
					if (requestingNative) {
						nativeUnavailable = true;
						retryNumber += 1;
					} else failed = true;
				}
			});
		return () => controller.abort();
	});

	onDestroy(() => { if (imageUrl) URL.revokeObjectURL(imageUrl); });

	function retry(event: Event): void {
		event.stopPropagation();
		failed = false;
		retryNumber += 1;
	}

	function activate(event: MouseEvent): void {
		onfocus();
		if (failed) retry(event);
	}

	function keydown(event: KeyboardEvent): void {
		if (failed && (event.key === 'Enter' || event.key === ' ')) {
			event.preventDefault();
			retry(event);
			return;
		}
		if (event.key === 'Enter' && oninspect) {
			event.preventDefault();
			oninspect();
		} else onnavigate(event);
	}
</script>

<button bind:this={host} id={domId} style:--source-width={imageWidth ?? 1} style:--source-height={imageHeight ?? 1} class:selected class:focused class:compact type="button" tabindex={tabbable ? 0 : -1} aria-pressed={selected} title={source ? `${annotationLabel || modelDecision || 'Unlabeled'} · ${source} · ${observationId}` : observationId} aria-label={failed ? `Retry ROI ${observationId} preview` : `ROI ${observationId}${annotationLabel ? `, human label ${annotationLabel}` : ''}`} onclick={activate} onkeydown={keydown} ondblclick={onselect}>
	<span class="image-stage">
		{#if imageUrl}
			<img src={imageUrl} alt={`ROI ${observationId}`} decoding="async" style:filter={inverted ? 'invert(1)' : undefined} />
		{:else if failed}
			<span class="unavailable">Preview unavailable <span>Activate to retry</span></span>
		{:else}
			<span class="skeleton" aria-hidden="true"></span>
		{/if}
		{#if descriptorSummary || reviewDecision || evidenceDisagreement || modelConfidence}<span class="indicators">{#if modelConfidence}<span class="ml-confidence" title="Classifier confidence">ML {modelConfidence}</span>{/if}{#if reviewDecision}<span title={`Review: ${reviewDecision}`}>{reviewDecision === 'verified' ? '✓' : reviewDecision === 'needs_review' ? '?' : '×'}</span>{/if}{#if descriptorSummary}<span title={`Descriptors: ${descriptorSummary}`} aria-label={`Descriptors: ${descriptorSummary}`}>◆</span>{/if}{#if evidenceDisagreement}<span class="disagreement" title="Classifier differs from prototype" aria-label="Classifier differs from prototype">⚠</span>{/if}</span>{/if}
		{#if imageUrl}<PixelScaleBar sourceWidth={imageWidth} sourceHeight={imageHeight} />{/if}
	</span>
	{#if compact && imageUrl && !loadedNative}<span class="resolution" title="Thumbnail proxy; open the viewer for the original-size image.">Proxy</span>{/if}
	{#if modelDecision && !annotationFirst}<span class="ml-evidence" title={`ML model decision: ${modelDecision}`}>ML · {modelDecision}</span>{/if}
	{#if !compact}
		<span class="caption">
			{#if annotationFirst}<strong>{annotationLabel || modelDecision || 'Unlabeled'}</strong>{#if annotationLabel || modelDecision}<small class="label-origin">{annotationLabel ? 'DATA' : 'ML'}</small>{/if}{:else}<strong>ROI {roiIndex ?? observationId.slice(-8)}</strong>{/if}
			{#if displayedArea !== null && !annotationFirst}<small title={showImageSize ? 'ROI image size (width × height)' : 'Mask area'}>{displayedArea.toLocaleString(undefined, { maximumFractionDigits: 2 })} px²</small>{/if}
			{#if source && !annotationFirst}<small class="source" title={source}>{source}</small>{/if}
			{#if annotationLabel && !annotationFirst}<small class="annotation" title={annotationLabel}>{annotationLabel}{annotationStatus ? ` · ${annotationStatus}` : ''}</small>{/if}
		</span>
	{/if}
</button>

<style>
	.indicators { position: absolute; top: .25rem; right: .25rem; display: flex; gap: .2rem; }.indicators > span { padding: .05rem .2rem; color: var(--wb-text); background: var(--wb-surface-raised); border: 1px solid var(--wb-divider); font-size: var(--wb-font-caption); }.indicators .ml-confidence{color:#b8e6ec;background:var(--wb-stage);border-color:var(--wb-stage);font-weight:700;font-variant-numeric:tabular-nums}.indicators .disagreement{color:var(--wb-warn, var(--wb-text));}
	button { display: flex; flex-direction: column; min-width: 0; overflow: hidden; border: 1px solid var(--wb-divider-strong); border-radius: var(--wb-radius-control); background: var(--wb-surface); color: var(--wb-text); cursor: pointer; padding: 0; text-align: left; }
	button:hover { border-color: var(--wb-accent, #5dc7d9); }
	button { touch-action: manipulation; }
	button.focused { background: var(--wb-focused-bg); }
	button.selected { background: var(--wb-selection-bg); }
	button:focus-visible { outline: 3px solid var(--wb-accent, #5dc7d9); outline-offset: 2px; }
	button.compact { border-radius: 3px; }
	.image-stage { position: relative; display: block; width: 100%; flex: none; aspect-ratio: 1; background: var(--wb-stage); }
	.compact .image-stage { aspect-ratio: var(--source-width, 1) / var(--source-height, 1); }
	img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; display: block; }
	button.focused .image-stage { background: var(--wb-focused-bg); }
	button.selected .image-stage { background: var(--wb-selection-bg); }
	.caption { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 0 .35rem; width: 100%; padding: .25rem .4rem; font-size: var(--wb-font-caption); }
	.label-origin { border: 1px solid var(--wb-divider-strong); padding: 0 .15rem; font-size: var(--wb-font-micro); font-weight: 700; }.caption strong { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }.caption small { font-size: var(--wb-font-caption); font-weight: 500; color: var(--wb-text-secondary); }
	.caption .source { flex-basis: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
	.caption .annotation { flex-basis: 100%; overflow: hidden; color: var(--wb-accent-strong); font-weight: 700; text-overflow: ellipsis; white-space: nowrap; }
	.skeleton { display: block; width: 100%; height: 100%; background: var(--wb-surface-subtle); }
	.unavailable { display: grid; place-items: center; width: 100%; height: 100%; padding: .5rem; color: var(--wb-text-secondary); background: var(--wb-surface-subtle); font-size: .72rem; gap: .3rem; }
	.unavailable span { color: var(--wb-accent-strong); }
	.resolution { position: absolute; right: .2rem; bottom: .15rem; padding: .06rem .18rem; background: var(--wb-surface-raised); color: var(--wb-text-secondary); font: 600 .65rem ui-monospace, SFMono-Regular, monospace; }
	.ml-evidence { position: absolute; left: .2rem; top: .15rem; max-width: calc(100% - .4rem); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; padding: .08rem .22rem; border-radius: 2px; background: var(--wb-accent-soft); color: var(--wb-accent-strong); font-size: .68rem; font-weight: 700; }
</style>
