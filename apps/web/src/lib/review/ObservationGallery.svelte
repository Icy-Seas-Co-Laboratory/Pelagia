<script lang="ts">
	import { onMount, tick, type Snippet } from 'svelte';
	import type { PelagiaClient } from '@pelagia/api-client';
	import ObservationThumbnail from './ObservationThumbnail.svelte';
	import { loadGalleryDisplayPreferences, saveGalleryDisplayPreferences, type GalleryDisplayMode } from './galleryDisplayPreferences';
	import type { ModelEvidence } from './ModelEvidencePanel.svelte';
	import { confidence, evidenceAgreement, decisionLabel, percent, type EvidenceItem } from '../evidence/evidence';

	/** The gallery deliberately uses source dimensions, never decoded thumbnail dimensions. */
	export type GalleryObservation = {
		id: string;
		asset_filename?: string;
		roi_index?: number | null;
		area: number | null;
		image_width?: number | null;
		image_height?: number | null;
		current_annotation?: {
			label_name?: string | null;
			status?: string | null;
		} | null;
		model_evidence?: ModelEvidence | null;
		tags?: { id: string; name: string; kind: string }[];
		review_decision?: { status: string } | null;
	};

	let {
		observations,
		client,
		signal,
		focusedId = null,
		selectedIds,
		inverted = false,
		showSources = false,
		showAnnotations = false,
		showImageSize = false,
		pagination,
		onfocus,
		onselect,
		oninspect,
	}: {
		observations: GalleryObservation[];
		client: PelagiaClient | null;
		signal: AbortSignal;
		focusedId?: string | null;
		selectedIds: ReadonlySet<string>;
		inverted?: boolean;
		showSources?: boolean;
		/** Registry can show the current human assertion inside each image-first tile. */
		showAnnotations?: boolean;
		showImageSize?: boolean;
		pagination?: Snippet;
		onfocus: (id: string) => void;
		onselect: (id: string, action: 'toggle' | 'range', anchorId?: string) => void;
		oninspect: (id: string) => void;
	} = $props();

	type Anchor = { id: string; offset: number };
	let host = $state<HTMLDivElement>();
	let mode = $state<GalleryDisplayMode>('fit');
	let scale = $state(1);
	let viewportWidth = $state(0);
	let preferenceReady = $state(false);
	let selectionAnchor = $state<string | null>(null);

	const scalePercent = $derived(Math.round(scale * 100));
	const hasDimensions = $derived(observations.some(hasSourceDimensions));
	const widestTile = $derived(observations.reduce((widest, observation) => Math.max(widest, displaySize(observation).width + 2), 150));
	const hasFallbackTiles = $derived(!observations.every(hasSourceDimensions));
	const keyboardTarget = $derived(focusedId && observations.some((item) => item.id === focusedId) ? focusedId : observations[0]?.id);

	function hasSourceDimensions(observation: GalleryObservation): boolean {
		return positiveDimension(observation.image_width) !== null && positiveDimension(observation.image_height) !== null;
	}

	function positiveDimension(value: number | null | undefined): number | null {
		return typeof value === 'number' && Number.isFinite(value) && value > 0 && value <= 20_000 ? Math.round(value) : null;
	}

	function displaySize(observation: GalleryObservation): { width: number; height: number; fallback: boolean } {
		const width = positiveDimension(observation.image_width);
		const height = positiveDimension(observation.image_height);
		if (!width || !height) return { width: 150, height: 150, fallback: true };
		return { width: width * scale, height: height * scale, fallback: false };
	}

	function indexOf(id: string): number { return observations.findIndex((observation) => observation.id === id); }

	function inspect(observation: GalleryObservation): void {
		onfocus(observation.id);
		oninspect(observation.id);
	}

	function tileClick(id: string, event: MouseEvent): void {
		if (event.shiftKey) {
			if (event.detail === 1) onselect(id, 'range', rangeAnchor(id));
			return;
		}
		selectionAnchor = id;
	}

	function tileSelect(id: string, event: MouseEvent): void {
		if (event.shiftKey) return;
		selectionAnchor = id;
		onselect(id, 'toggle');
	}

	function rangeAnchor(id: string): string {
		if (!selectionAnchor || !observations.some((observation) => observation.id === selectionAnchor)) selectionAnchor = id;
		return selectionAnchor;
	}

	function galleryClick(event: MouseEvent): void {
		const tile = (event.target as HTMLElement | null)?.closest<HTMLElement>('[data-observation-id]');
		const id = tile?.dataset.observationId;
		if (id) tileClick(id, event);
	}

	function rangeClicks(node: HTMLDivElement): { destroy: () => void } {
		node.addEventListener('click', galleryClick);
		return { destroy: () => node.removeEventListener('click', galleryClick) };
	}

	async function focusByKeyboard(id: string, event: KeyboardEvent): Promise<void> {
		if (event.key === ' ') {
			event.preventDefault();
			if (event.shiftKey) onselect(id, 'range', rangeAnchor(id));
			else { selectionAnchor = id; onselect(id, 'toggle'); }
			return;
		}
		let next = Math.max(0, indexOf(id));
		if (event.key === 'ArrowLeft' || event.key === 'ArrowUp') next = Math.max(0, next - 1);
		else if (event.key === 'ArrowRight' || event.key === 'ArrowDown') next = Math.min(observations.length - 1, next + 1);
		else return;
		event.preventDefault();
		const target = observations[next];
		if (event.shiftKey) onselect(target.id, 'range', rangeAnchor(id));
		else selectionAnchor = target.id;
		onfocus(target.id);
		// The parent owns focused state; wait for its reactive update to make the
		// next tile tabbable before moving DOM focus.
		await tick();
		await new Promise<void>((resolve) => requestAnimationFrame(() => resolve()));
		document.getElementById(tileDomId(target.id))?.focus();
	}

	function tileDomId(id: string): string { return `observation-tile-${id}`; }
	function modelDecision(observation: GalleryObservation): string | null {
		const evidence = observation.model_evidence;
		if (!evidence) return null;
		const item: EvidenceItem = { refinement_id: evidence.id, candidate_id: evidence.id, roi_index: 0, status: 'ok', input_sha256: evidence.input_sha256, decision: evidence.decision ?? undefined, probabilities: evidence.probabilities ?? undefined };
		return decisionLabel(item);
	}
	function modelConfidence(observation: GalleryObservation): string | null {
		const evidence = observation.model_evidence;
		if (!evidence) return null;
		return percent(confidence({ refinement_id: evidence.id, candidate_id: evidence.id, roi_index: 0, status: 'ok', input_sha256: evidence.input_sha256, decision: evidence.decision ?? undefined, probabilities: evidence.probabilities ?? undefined }));
	}

	$effect(() => {
		if (selectionAnchor && !observations.some((observation) => observation.id === selectionAnchor)) selectionAnchor = null;
	});

	function captureAnchor(): Anchor | null {
		if (!host) return null;
		const hostTop = host.getBoundingClientRect().top;
		for (const observation of observations) {
			const tile = document.getElementById(tileDomId(observation.id));
			if (!tile) continue;
			const top = tile.getBoundingClientRect().top;
			if (top >= hostTop - 2) return { id: observation.id, offset: top - hostTop };
		}
		return null;
	}

	async function setScale(next: number): Promise<void> {
		const anchor = captureAnchor();
		scale = Math.max(0.5, Math.min(3, next));
		await tick();
		if (!host || !anchor) return;
		const tile = document.getElementById(tileDomId(anchor.id));
		if (!tile) return;
		host.scrollTop += tile.getBoundingClientRect().top - host.getBoundingClientRect().top - anchor.offset;
	}

	onMount(() => {
		try {
			const parsed = loadGalleryDisplayPreferences();
			mode = parsed.mode; scale = parsed.scale;
		} catch { /* Ignore unavailable or malformed local presentation preferences. */ }
		preferenceReady = true;
	});

	$effect(() => {
		try {
			if (preferenceReady) saveGalleryDisplayPreferences({ mode, scale });
		} catch { /* Keep the in-session presentation preferences. */ }
	});

	function resize(node: HTMLDivElement): { destroy: () => void } {
		const observer = new ResizeObserver(([entry]) => { viewportWidth = entry.contentRect.width; });
		observer.observe(node);
		return { destroy: () => observer.disconnect() };
	}
</script>

<section class="gallery" aria-label="ROI gallery">
	{#if mode === 'original' && hasFallbackTiles}
		<p class="dimension-note">Tiles without recorded source dimensions use a fit fallback.</p>
	{/if}
	<!-- The region owns scrolling, including when it receives keyboard focus. -->
	<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
	<div bind:this={host} use:resize use:rangeClicks role="region" tabindex="0" aria-label="Scrollable ROI gallery" class="scroll-region">
		<div class:original-layout={mode === 'original'} class="tiles" style:--viewport-width={`${viewportWidth}px`} style:--widest-tile={`${widestTile}px`} style:--fit-tile={`${150 * scale}px`}>
			{#each observations as observation (observation.id)}
				{@const size = displaySize(observation)}
				<div data-observation-id={observation.id} class:original-tile={mode === 'original'} class="tile-shell" style={mode === 'original' ? `width:${size.width + 2}px; height:${size.height + 2}px` : undefined}>
					<ObservationThumbnail observationId={observation.id} domId={tileDomId(observation.id)} roiIndex={observation.roi_index} source={showSources ? observation.asset_filename : undefined} area={observation.area} {showImageSize} imageWidth={positiveDimension(observation.image_width)} imageHeight={positiveDimension(observation.image_height)} requestOriginal={mode === 'original' && !size.fallback} annotationFirst={showAnnotations} annotationLabel={showAnnotations ? observation.current_annotation?.label_name : undefined} annotationStatus={showAnnotations ? observation.current_annotation?.status : undefined} modelDecision={modelDecision(observation)} modelConfidence={modelConfidence(observation)} descriptorSummary={observation.tags?.map((tag) => tag.name).join(', ')} reviewDecision={observation.review_decision?.status} evidenceDisagreement={observation.model_evidence ? evidenceAgreement({ refinement_id: observation.id, candidate_id: observation.id, roi_index: 0, status: 'ok', input_sha256: observation.model_evidence.input_sha256, decision: observation.model_evidence.decision ?? undefined, evidence: observation.model_evidence.evidence ?? undefined }) === 'disagree' : false} {client} {signal} selected={selectedIds.has(observation.id)} focused={focusedId === observation.id} tabbable={keyboardTarget === observation.id} {inverted} compact={mode === 'original'} onfocus={() => onfocus(observation.id)} onselect={(event) => tileSelect(observation.id, event)} oninspect={() => inspect(observation)} onnavigate={(event) => void focusByKeyboard(observation.id, event)} />
					{#if mode === 'original' && size.fallback}<span class="dimension-fallback">dimensions unavailable</span>{/if}
				</div>
			{/each}
		</div>
	</div>
	<footer class="gallery-footer" aria-label="ROI gallery controls">
		<div class="display-controls">
			<fieldset aria-label="ROI gallery packing">
				<legend>Tile display</legend>
				<label><input type="radio" name="packing" value="fit" bind:group={mode} /> Fit tiles</label>
				<label title={hasDimensions ? undefined : 'Source image dimensions are not available for the loaded observations.'}><input type="radio" name="packing" value="original" bind:group={mode} disabled={!hasDimensions} /> 1:1 pixels</label>
			</fieldset>
			<div class="scale-control">
				<input id="roi-gallery-scale" aria-label="Gallery scale" type="range" min="0.5" max="3" step="0.1" value={scale} oninput={(event) => void setScale(Number(event.currentTarget.value))} />
				<output for="roi-gallery-scale">{scalePercent}%</output>
				<button type="button" title="Reset gallery scale" onclick={() => void setScale(1)} disabled={scale === 1}>Reset</button>
			</div>
		</div>
		{@render pagination?.()}
	</footer>
</section>

<style>
	.gallery { box-sizing: border-box; width: 100%; height: 100%; min-width: 0; min-height: 0; display: flex; flex-direction: column; background: var(--wb-bg); color: var(--wb-text); }
	.gallery-footer, .display-controls { display: flex; align-items: center; flex-wrap: wrap; gap: .15rem .45rem; }
	.gallery-footer { flex: none; justify-content: space-between; padding: .15rem .4rem; background: var(--wb-surface); border-top: 1px solid var(--wb-divider); font-size: var(--wb-font-caption); }
	fieldset { display: flex; min-width: 0; flex-wrap: wrap; gap: .2rem .5rem; align-items: center; padding: 0; border: 0; margin: 0; font-size: inherit; }
	legend { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); }
	label { display: inline-flex; align-items: center; gap: .2rem; white-space: nowrap; }
	input { accent-color: var(--wb-accent, #5dc7d9); }
	.scale-control { display: flex; align-items: center; gap: .25rem; }
	.scale-control input[type=range] { width: clamp(3.75rem, 10vw, 5.5rem); min-height: var(--wb-control-compact); padding: 0; }
	.scale-control output { min-width: 4ch; color: var(--wb-accent); font-variant-numeric: tabular-nums; }
	.scale-control button { min-height: var(--wb-control-compact); padding: .1rem .35rem; font-size: inherit; }
	.dimension-note { flex: none; margin: 0; padding: .3rem .6rem; border-top: 1px solid var(--wb-divider, #30404c); background: color-mix(in srgb, var(--wb-warning, #e6af55) 12%, var(--wb-surface, #17242e)); color: var(--wb-text-secondary, #b2c1c9); font-size: var(--wb-font-caption, .78rem); }
	.scroll-region { flex: 1; min-width: 0; min-height: 0; overflow: auto; padding: .6rem; }
	.scroll-region:focus-visible { outline-offset: -2px; }
	.tiles { display: grid; grid-template-columns: repeat(auto-fill, min(var(--fit-tile), 100%)); gap: .65rem; align-items: start; }
	.tiles.original-layout { display: flex; flex-wrap: wrap; gap: .6rem; align-content: flex-start; width: max(var(--viewport-width), var(--widest-tile)); }
	.tile-shell { position: relative; min-width: 0; }
	.tile-shell :global(button) { width: 100%; }
	.tile-shell.original-tile :global(button) { height: 100%; box-sizing: border-box; }
	.tile-shell.original-tile { flex: 0 0 auto; }
	.tile-shell.original-tile :global(.image-stage) { aspect-ratio: auto; height: 100%; }
	.tile-shell.original-tile :global(img) { image-rendering: auto; }
	.dimension-fallback { position: absolute; left: .25rem; bottom: .2rem; padding: .08rem .2rem; background: var(--wb-surface-raised); color: var(--wb-text-secondary); font-size: .67rem; }
</style>
