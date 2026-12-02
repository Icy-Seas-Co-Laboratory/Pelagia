<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { onDestroy, onMount, untrack } from 'svelte';
	import type { Schema } from '@pelagia/api-client';
	import { getWorkspace } from '#lib/workspace.svelte';
	import ObservationThumbnail from '../../../../lib/review/ObservationThumbnail.svelte';

	type Asset = Schema['AssetSummary'];
	type Generation = Schema['Generation'];
	type Observation = Schema['Observation'];
	type Label = Schema['Label'];
	type Annotation = Schema['ObservationAnnotation'];

	const workspace = getWorkspace();
	let generation = $state<Generation | null>(null);
	let assets = $state<Asset[]>([]);
	let nextAssetId = $state<string | null>(null);
	let loadingAssets = $state(false);
	let assetError = $state('');
	let preferredGenerationId = $state<string | null>(null);
	let observations = $state<Observation[]>([]);
	let nextAfterId = $state<string | null>(null);
	let selectedObservationId = $state<string | null>(null);
	let loading = $state(false);
	let loadingMore = $state(false);
	let error = $state<string | null>(null);
	let requestNumber = 0;
	let imageUrl = $state<string | null>(null);
	let imageLoading = $state(false);
	let imageError = $state<string | null>(null);
	let labels = $state<Label[]>([]);
	let annotations = $state<Annotation[]>([]);
	let annotationsLoading = $state(false);
	let annotationError = $state<string | null>(null);
	let chosenLabelId = $state('');
	let annotationNotes = $state('');
	let annotationSaving = $state(false);
	let verification = $state<Schema['PayloadVerificationReport'] | null>(null);
	let verificationError = $state('');
	let verifying = $state(false);
	let viewMode = $state<'gallery' | 'table'>('gallery');
	let methodFilter = $state('all');
	let sortOrder = $state<'recorded' | 'area'>('recorded');
	let inspectorOpen = $state(true);
	let inspectorWidth = $state(340);
	let imageKind = $state<'roi' | 'mask'>('roi');
	let generationRequest: AbortController | null = null;
	const inspectorWidthKey = 'pelagia.review.inspector-width.v1';

	const selectedObservation = $derived(
		observations.find((observation) => observation.id === selectedObservationId) ?? null
	);
	const sourceAsset = $derived(assets.find((asset) => asset.id === generation?.asset_id));
	const generationKind = $derived(
		generation ? (generation.id === preferredGenerationId ? 'Preferred generation' : 'Retained generation') : ''
	);
	const currentAnnotation = $derived(annotations.find((annotation) => annotation.is_current) ?? null);
	const mayAnnotate = $derived(['editor', 'manager', 'admin'].includes(workspace.project?.role ?? ''));
	const mayVerify = $derived(['manager', 'admin'].includes(workspace.project?.role ?? ''));
	const availableMethods = $derived([...new Set(observations.map((observation) => observation.refinement_method).filter(Boolean))]);
	const filteredObservations = $derived.by(() => {
		const filtered = methodFilter === 'all'
			? observations
			: observations.filter((observation) => observation.refinement_method === methodFilter);
		return sortOrder === 'area' ? [...filtered].sort((a, b) => {
			if (a.area === null) return b.area === null ? 0 : 1;
			if (b.area === null) return -1;
			return b.area - a.area;
		}) : filtered;
	});
	const workspaceColumns = $derived(inspectorOpen ? `15rem minmax(0, 1fr) ${inspectorWidth}px` : '15rem minmax(0, 1fr)');

	async function verifyPayloads() {
		const client = workspace.client;
		const signal = workspace.signal;
		const id = generation?.id;
		if (!id || !client) return;
		verification = null;
		verificationError = '';
		verifying = true;
		try {
			const report = await client.request<Schema['PayloadVerificationReport']>(
				`/v2/generations/${encodeURIComponent(id)}/verify-payloads`, { method: 'POST', signal },
			);
			if (!signal.aborted && generation?.id === id) verification = report;
		} catch (reason) {
			if (!signal.aborted && generation?.id === id) verificationError = message(reason);
		} finally { verifying = false; }
	}

	function message(error: unknown): string {
		return error instanceof Error ? error.message : 'The review data could not be loaded.';
	}

	function clearImage(): void {
		if (imageUrl) URL.revokeObjectURL(imageUrl);
		imageUrl = null;
	}

	$effect(() => {
		const observation = inspectorOpen ? selectedObservation : null;
		const kind = imageKind;
		const client = workspace.client;
		const scope = workspace.signal;
		const request = new AbortController();
		let stale = false;
		untrack(clearImage);
		imageError = null;
		imageLoading = Boolean(observation && client);
		if (!observation || !client) return;
		void client.observationImage(
			observation.id,
			kind,
			AbortSignal.any([scope, request.signal])
		).then((image) => {
			if (stale || scope.aborted) return;
			imageUrl = URL.createObjectURL(image);
		}).catch((caught: unknown) => {
			if (!stale && !scope.aborted && (caught as { name?: string }).name !== 'AbortError') imageError = message(caught);
		}).finally(() => {
			if (!stale) imageLoading = false;
		});
		return () => { stale = true; request.abort(); };
	});

	onDestroy(() => { clearImage(); generationRequest?.abort(); });
	onMount(() => {
		const saved = Number(localStorage.getItem(inspectorWidthKey));
		if (Number.isFinite(saved) && saved >= 280 && saved <= 540) inspectorWidth = saved;
		const narrow = window.matchMedia('(max-width: 900px)');
		const collapseOnNarrow = () => { if (narrow.matches) inspectorOpen = false; };
		collapseOnNarrow();
		narrow.addEventListener('change', collapseOnNarrow);
		return () => narrow.removeEventListener('change', collapseOnNarrow);
	});

	function focusObservation(id: string): void {
		selectedObservationId = id;
		if (window.matchMedia('(max-width: 900px)').matches) inspectorOpen = true;
	}

	$effect(() => {
		const observation = inspectorOpen ? selectedObservation : null;
		const client = workspace.client;
		const scope = workspace.signal;
		const request = new AbortController();
		let stale = false;
		annotations = [];
		annotationError = null;
		annotationsLoading = Boolean(observation && client);
		if (!observation || !client) return;
		void Promise.all([
			client.request<{ labels: Label[] }>('/v2/labels', { signal: AbortSignal.any([scope, request.signal]) }),
			client.request<{ annotations: Annotation[] }>(`/v2/observations/${encodeURIComponent(observation.id)}/annotations`, { signal: AbortSignal.any([scope, request.signal]) })
		]).then(([labelResult, annotationResult]) => {
			if (stale || scope.aborted) return;
			labels = labelResult.labels.filter((label) => !label.deprecated_at);
			annotations = annotationResult.annotations;
			chosenLabelId = annotationResult.annotations.find((annotation) => annotation.is_current)?.label_id ?? labelResult.labels.find((label) => !label.deprecated_at)?.id ?? '';
			annotationNotes = '';
		}).catch((caught: unknown) => {
			if (!stale && !scope.aborted && (caught as { name?: string }).name !== 'AbortError') annotationError = message(caught);
		}).finally(() => {
			if (!stale) annotationsLoading = false;
		});
		return () => { stale = true; request.abort(); };
	});

	async function assignAnnotation(): Promise<void> {
		const observation = selectedObservation;
		const client = workspace.client;
		const scope = workspace.signal;
		if (!observation || !client || !chosenLabelId || annotationSaving) return;
		annotationSaving = true;
		annotationError = null;
		try {
			const created = await client.request<Annotation>(`/v2/observations/${encodeURIComponent(observation.id)}/annotations`, {
				method: 'POST', signal: scope,
				body: JSON.stringify({ label_id: chosenLabelId, expected_current_id: currentAnnotation?.id ?? null, notes: annotationNotes || null })
			});
			if (scope.aborted || selectedObservation?.id !== observation.id) return;
			annotations = [...annotations.map((annotation) => ({ ...annotation, is_current: false })), created];
			annotationNotes = '';
		} catch (caught) {
			if (!scope.aborted) annotationError = message(caught);
		} finally {
			if (!scope.aborted) annotationSaving = false;
		}
	}

	function selectGeneration(id: string, replace = false) {
		return goto(`?generation=${encodeURIComponent(id)}`, { replace, reset: false });
	}

	async function loadAssetPage(afterId?: string): Promise<void> {
		const client = workspace.client;
		const signal = workspace.signal;
		if (!client || loadingAssets) return;
		loadingAssets = true;
		assetError = '';
		try {
			const result = await client.preferredAssets(afterId, signal);
			if (signal.aborted) return;
			const preferred = result.assets.filter((asset) => asset.preferred_generation_id !== null);
			assets = afterId ? [...assets, ...preferred] : preferred;
			nextAssetId = result.next_after_id;
		} catch (caught) {
			if (!signal.aborted) assetError = message(caught);
		} finally {
			if (!signal.aborted) loadingAssets = false;
		}
	}

	async function reload(): Promise<void> {
		const client = workspace.client;
		if (!client || !workspace.project) return;
		generationRequest?.abort();
		generationRequest = new AbortController();
		const signal = AbortSignal.any([workspace.signal, generationRequest.signal]);
		const currentRequest = ++requestNumber;
		const generationId = page.url.searchParams.get('generation');
		loading = true;
		error = null;
		generation = null;
		observations = [];
		selectedObservationId = null;
		loadingMore = false;
		nextAfterId = null;
		methodFilter = 'all';
		try {
			if (!generationId) {
				if (!assets.length && !loadingAssets) await loadAssetPage();
				const first = assets[0]?.preferred_generation_id;
				if (first && !signal.aborted) await selectGeneration(first, true);
				return;
			}
			const resolved = await client.request<Generation>(`/v2/generations/${encodeURIComponent(generationId)}`, { signal });
			const [preference, observationPage] = await Promise.all([
				client.productionPreference(resolved.asset_id, signal),
				client.observations(resolved.id, undefined, signal),
			]);
			if (signal.aborted) return;
			preferredGenerationId = preference.generation_id;
			generation = resolved;
			observations = observationPage.observations;
			nextAfterId = observationPage.next_after_id;
			selectedObservationId = observations[0]?.id ?? null;
		} catch (caught) {
			if (!signal.aborted) error = message(caught);
		} finally {
			if (currentRequest === requestNumber) loading = false;
		}
	}

	async function loadMore(): Promise<void> {
		if (!generation || !nextAfterId || loadingMore || !workspace.client || !generationRequest) return;
		const signal = AbortSignal.any([workspace.signal, generationRequest.signal]);
		const currentRequest = requestNumber;
		loadingMore = true;
		error = null;
		try {
			const result = await workspace.client.observations(generation.id, nextAfterId, signal);
			if (currentRequest !== requestNumber) return;
			observations = [...observations, ...result.observations];
			nextAfterId = result.next_after_id;
		} catch (caught) {
			if (currentRequest === requestNumber && !signal.aborted) error = message(caught);
		} finally {
			if (currentRequest === requestNumber) loadingMore = false;
		}
	}

	$effect(() => {
		const client = workspace.client;
		assets = [];
		nextAssetId = null;
		loadingAssets = false;
		assetError = '';
		if (client) untrack(() => { if (page.url.searchParams.has('generation')) void loadAssetPage(); });
	});

	$effect(() => {
		void page.url.searchParams.get('generation');
		void workspace.project?.id;
		void workspace.client;
		untrack(() => void reload());
	});
</script>

<svelte:head><title>Review · Pelagia</title></svelte:head>

{#snippet assetChooser()}
	<label>Production source
		<select value={preferredGenerationId === generation?.id ? generation?.id : ''}
			onchange={(event) => { if (event.currentTarget.value) void selectGeneration(event.currentTarget.value); }}>
			<option value="" disabled>Choose a source</option>
			{#each assets as asset (asset.id)}<option value={asset.preferred_generation_id}>{asset.filename}</option>{/each}
		</select>
	</label>
	{#if nextAssetId}<button class="more" type="button" disabled={loadingAssets} onclick={() => void loadAssetPage(nextAssetId ?? undefined)}>Load more sources</button>{/if}
	{#if assetError}<p class="error" role="alert">{assetError}</p>{/if}
{/snippet}

<section aria-labelledby="review-heading">
	<header>
		<h1 id="review-heading">Review retained observations</h1>
		<button type="button" onclick={reload} disabled={loading}>Refresh</button>
	</header>

	{#if error}
		<p class="notice error" role="alert">{error}</p>
	{:else if loading}
		<p class="notice" aria-live="polite">Loading retained generation…</p>
	{:else if !workspace.project}
		<p class="notice">Sign in and choose a project to review retained generations.</p>
	{:else if !generation}
		<div class="notice"><p>Choose a Production source or open a retained generation from Process.</p>{@render assetChooser()}</div>
	{:else}
		<div class="review-workspace" style:grid-template-columns={workspaceColumns}>
			<aside class="filter-rail" aria-label="Loaded observation filters">
				<h2>Filters</h2>
				{@render assetChooser()}
				<hr />
				<label>Method
					<select bind:value={methodFilter}><option value="all">All loaded methods</option>{#each availableMethods as method}<option value={method}>{method}</option>{/each}</select>
				</label>
				<p class="filter-note">Filters apply to the {observations.length} observations loaded in this browser session.</p>
				<details class="provenance">
					<summary>Generation provenance</summary>
					<dl>
						<div><dt>Asset</dt><dd><code>{generation.asset_id}</code></dd></div>
						<div><dt>Generation</dt><dd><code>{generation.id}</code></dd></div>
						<div><dt>Run</dt><dd><a href={`/projects/${encodeURIComponent(page.params.project ?? '')}/process?run=${encodeURIComponent(generation.processing_run_id)}`}>{generation.processing_run_id}</a></dd></div>
						<div><dt>Job</dt><dd>{generation.job_status ?? 'Unknown'}</dd></div>
						<div><dt>Completed</dt><dd>{generation.completed_at ? new Date(generation.completed_at).toLocaleString() : 'Pending'}</dd></div>
						<div><dt>Fingerprint</dt><dd><code>{generation.fingerprint}</code></dd></div>
					</dl>
					{#if mayVerify && generation.completed_at}
						<button type="button" disabled={verifying} onclick={() => void verifyPayloads()}>{verifying ? 'Checking payloads…' : 'Verify stored payloads'}</button>
						{#if verificationError}<p role="alert">{verificationError}</p>{/if}
						{#if verification?.generation_id === generation.id}
							<p role="status">{verification.present_count} present, {verification.missing_count} missing, {verification.size_conflict_count} size conflicts.</p>
						{/if}
					{/if}
				</details>
			</aside>

			<div class="gallery-region" aria-label="Generation observations">
				<div class="gallery-toolbar">
					<div><h2>{sourceAsset?.filename ?? 'Observations'}</h2><span class:preferred={generationKind === 'Preferred generation'} class="status">{generationKind}</span> <span>· {filteredObservations.length} / {observations.length} loaded</span></div>
					<label>Sort loaded <select bind:value={sortOrder}><option value="recorded">List order</option><option value="area">Largest area</option></select></label>
					<div class="view-toggle" aria-label="Review layout"><button type="button" aria-pressed={viewMode === 'gallery'} onclick={() => viewMode = 'gallery'}>Gallery</button><button type="button" aria-pressed={viewMode === 'table'} onclick={() => viewMode = 'table'}>Table</button></div>
					{#if !inspectorOpen}<button type="button" onclick={() => inspectorOpen = true}>Open inspector</button>{/if}
					{#if generation.completed_at}<a href={`/projects/${encodeURIComponent(page.params.project ?? '')}/export?generation=${encodeURIComponent(generation.id)}`}>Export geometry</a>{/if}
				</div>
				{#if filteredObservations.length === 0}
					<p class="empty">No loaded observations match this filter.</p>
				{:else if viewMode === 'gallery'}
					<div class="thumbnail-grid">
						{#each filteredObservations as observation (observation.id)}
						<ObservationThumbnail observationId={observation.id} area={observation.area} client={workspace.client} signal={workspace.signal} selected={observation.id === selectedObservationId} inverted={workspace.invertImages} onselect={() => focusObservation(observation.id)} />
						{/each}
					</div>
				{:else}
					<div class="table-wrap"><table aria-label="Observation table"><thead><tr><th scope="col">ROI</th><th scope="col">Method</th><th scope="col">Area (px²)</th></tr></thead><tbody>{#each filteredObservations as observation (observation.id)}<tr class:selected-row={observation.id === selectedObservationId}><td><button type="button" aria-pressed={observation.id === selectedObservationId} onclick={() => focusObservation(observation.id)}>{observation.id}</button></td><td>{observation.refinement_method}</td><td>{observation.area ?? '—'}</td></tr>{/each}</tbody></table></div>
				{/if}
				{#if nextAfterId}<button type="button" class="more" onclick={loadMore} disabled={loadingMore}>{loadingMore ? 'Loading…' : 'Load more observations'}</button>{/if}
			</div>

			{#if inspectorOpen}<aside class="inspector" aria-live="polite" aria-label="Selected observation">
				<div class="inspector-heading"><h2>ROI inspector</h2><button type="button" aria-label="Close inspector" onclick={() => inspectorOpen = false}>×</button></div>
				<label class="width-control">Inspector width <input type="range" min="280" max="540" bind:value={inspectorWidth} onchange={() => localStorage.setItem(inspectorWidthKey, String(inspectorWidth))} /></label>
				{#if selectedObservation}
					<div class="view-toggle" aria-label="Inspector image"><button type="button" aria-pressed={imageKind === 'roi'} onclick={() => imageKind = 'roi'}>ROI</button><button type="button" aria-pressed={imageKind === 'mask'} onclick={() => imageKind = 'mask'}>Mask</button></div>
					{#if imageLoading}
						<p class="empty" aria-live="polite">Loading immutable ROI preview…</p>
					{:else if imageError}
						<p class="notice error" role="alert">{imageError}</p>
					{:else if imageUrl}
						<img class="roi-preview" style:filter={workspace.invertImages && imageKind === 'roi' ? 'invert(1)' : undefined} src={imageUrl} alt={`${imageKind === 'roi' ? 'ROI' : 'Mask'} preview for observation ${selectedObservation.id}`} />
					{/if}
					<dl>
						<div><dt>Observation</dt><dd><code>{selectedObservation.id}</code></dd></div>
						<div><dt>Candidate</dt><dd><code>{selectedObservation.candidate_detection_id}</code></dd></div>
						<div><dt>Frame</dt><dd><code>{selectedObservation.frame_id}</code></dd></div>
						<div><dt>Method</dt><dd>{selectedObservation.refinement_method}</dd></div>
						<div><dt>Geometry (px)</dt><dd>x {selectedObservation.bbox_x}, y {selectedObservation.bbox_y}, w {selectedObservation.bbox_w}, h {selectedObservation.bbox_h}</dd></div>
						<div><dt>Area (px²)</dt><dd>{selectedObservation.area ?? 'Not recorded'}</dd></div>
					</dl>
					<section class="annotation-panel" aria-labelledby="annotation-heading">
						<h3 id="annotation-heading">Human annotation</h3>
						{#if annotationsLoading}<p class="empty">Loading label history…</p>
						{:else if annotationError}<p class="notice error" role="alert">{annotationError}</p>
						{:else}
							{#if annotations.length}
								<ul class="annotation-history">
									{#each annotations as annotation (annotation.id)}
										<li><strong>{labels.find((label) => label.id === annotation.label_id)?.display_name ?? labels.find((label) => label.id === annotation.label_id)?.name ?? annotation.label_id}</strong>{#if annotation.is_current} <span class="status preferred">current</span>{/if}<br /><span>{annotation.actor_username} · {annotation.created_at} · {annotation.status}</span>{#if annotation.notes}<br /><em>{annotation.notes}</em>{/if}</li>
									{/each}
								</ul>
							{:else}<p class="empty">No human annotation has been recorded.</p>{/if}
							{#if mayAnnotate}
								<form class="annotation-form" onsubmit={(event) => { event.preventDefault(); void assignAnnotation(); }}>
									<label>Label <select bind:value={chosenLabelId} required>{#each labels as label}<option value={label.id}>{label.display_name ?? label.name}</option>{/each}</select></label>
									<label>Notes <textarea bind:value={annotationNotes} maxlength="4000"></textarea></label>
									<button disabled={annotationSaving || !chosenLabelId}>{annotationSaving ? 'Saving…' : 'Record label'}</button>
								</form>
							{/if}
						{/if}
					</section>
				{:else}
					<p class="empty">Select an observation to inspect its exact identifiers and geometry.</p>
				{/if}
			</aside>{/if}
		</div>
	{/if}
</section>

<style>
	section[aria-labelledby='review-heading'] {
		height: 100%;
		min-height: 0;
		display: flex;
		flex-direction: column;
		color: var(--wb-text);
		background: var(--wb-bg);
	}
	header, .gallery-toolbar, .inspector-heading { display: flex; align-items: center; justify-content: space-between; gap: .65rem; }
	header { padding: .45rem .8rem; background: var(--wb-surface); border-bottom: 1px solid var(--wb-divider); }
	h1, h2, h3, p { margin: 0; }
	h1 { font-size: 1.15rem; }
	h2 { font-size: .95rem; }
	h3 { font-size: .88rem; }
	.status { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); font-weight: 700; }
	.preferred { color: var(--wb-good); }
	button { min-height: var(--wb-control-compact); padding: .3rem .55rem; color: var(--wb-text); border-color: var(--wb-divider-strong); background: var(--wb-surface-raised); }
	button:hover, button[aria-pressed='true'] { color: var(--wb-accent-strong); background: var(--wb-accent-soft); }
	.notice { margin: 1rem; padding: .75rem; background: var(--wb-surface); }
	.notice label { margin-top: .65rem; max-width: 22rem; }
	.error { color: var(--wb-bad); }
	.review-workspace { min-height: 0; flex: 1; display: grid; overflow: hidden; }
	.filter-rail, .inspector { min-width: 0; min-height: 0; overflow: auto; padding: .65rem .8rem; background: var(--wb-surface-subtle); }
	.filter-rail { border-right: 1px solid var(--wb-divider); }
	.inspector { border-left: 1px solid var(--wb-divider); }
	.filter-rail h2 { margin-bottom: .55rem; }
	hr, .provenance { border: 0; border-top: 1px solid var(--wb-divider); margin: .65rem 0; }
	.provenance { padding-top: .55rem; }
	.provenance button { margin-top: .6rem; }
	summary { font-weight: 700; cursor: pointer; }
	label { display: grid; gap: .25rem; color: var(--wb-text-secondary); font-size: var(--wb-font-small); }
	label select { width: 100%; min-width: 0; }
	.filter-note, .empty { margin-top: .65rem; color: var(--wb-text-secondary); font-size: var(--wb-font-small); }
	.more { margin-top: .55rem; }
	.gallery-region { min-width: 0; min-height: 0; overflow: auto; background: var(--wb-bg); }
	.gallery-toolbar { position: sticky; top: 0; z-index: 2; flex-wrap: wrap; padding: .55rem .65rem; border-bottom: 1px solid var(--wb-divider); background: var(--wb-surface); font-size: var(--wb-font-small); }
	.gallery-toolbar > div:first-child { margin-right: auto; min-width: 0; overflow-wrap: anywhere; }
	.view-toggle { display: flex; gap: .2rem; }
	.thumbnail-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(116px, 1fr)); gap: .5rem; padding: .55rem; }
	.gallery-region > .empty, .gallery-region > .more { margin: .65rem; }
	.table-wrap { overflow: auto; }
	table { width: 100%; border-collapse: collapse; font-size: var(--wb-font-small); }
	th, td { padding: .45rem .55rem; text-align: left; border-bottom: 1px solid var(--wb-divider); }
	.selected-row { background: var(--wb-accent-soft); }
	.width-control { margin: .4rem 0 .75rem; }
	.width-control input { width: 100%; min-height: auto; padding: 0; accent-color: var(--wb-accent); }
	dl { margin: .65rem 0 0; display: grid; gap: .4rem; font-size: var(--wb-font-small); }
	dl div { display: grid; grid-template-columns: 5.6rem minmax(0, 1fr); gap: .35rem; }
	dt, .annotation-history span { color: var(--wb-text-secondary); }
	dd { margin: 0; min-width: 0; overflow-wrap: anywhere; }
	code { font-size: .9em; }
	.roi-preview { display: block; width: 100%; aspect-ratio: 1; max-height: 21rem; margin: .55rem 0; object-fit: contain; border: 1px solid var(--wb-divider); background: var(--wb-stage); }
	.annotation-panel { margin-top: .85rem; border-top: 1px solid var(--wb-divider); padding-top: .65rem; }
	.annotation-history { list-style: none; margin: .5rem 0; padding: 0; max-height: 12rem; overflow: auto; font-size: var(--wb-font-small); }
	.annotation-history li { padding: .4rem 0; border-bottom: 1px solid var(--wb-divider); }
	.annotation-form { display: grid; gap: .55rem; margin-top: .65rem; }
	.annotation-form textarea { min-height: 4rem; resize: vertical; padding: .35rem; color: inherit; background: var(--wb-surface); border: 1px solid var(--wb-divider-strong); }
	@media (max-width: 900px) {
		section[aria-labelledby='review-heading'] { height: auto; min-height: 100%; }
		.review-workspace { grid-template-columns: 1fr !important; overflow: visible; }
		.filter-rail { border: 0; border-bottom: 1px solid var(--wb-divider); }
		.inspector {
			position: fixed;
			inset: auto 0 0;
			z-index: 3;
			max-height: 65dvh;
			padding-bottom: max(.65rem, env(safe-area-inset-bottom));
			border: 0;
			border-top: 1px solid var(--wb-divider-strong);
			box-shadow: 0 -.5rem 1.5rem rgb(0 0 0 / 12%);
		}
		.width-control { display: none; }
		.thumbnail-grid { grid-template-columns: repeat(auto-fill, minmax(94px, 1fr)); }
	}
</style>
