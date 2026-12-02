<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { onDestroy, untrack } from 'svelte';
	import type { Schema } from '@pelagia/api-client';
	import { getWorkspace } from '$lib/workspace.svelte';

	type Asset = Schema['AssetSummary'];
	type Generation = Schema['Generation'];
	type Observation = Schema['Observation'];
	type Label = Schema['Label'];
	type Annotation = Schema['ObservationAnnotation'];

	const workspace = getWorkspace();
	let generation = $state<Generation | null>(null);
	let assets = $state<Asset[]>([]);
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

	const selectedObservation = $derived(
		observations.find((observation) => observation.id === selectedObservationId) ?? null
	);
	const preferredGenerationId = $derived.by(() => {
		const currentGeneration = generation;
		return currentGeneration
			? assets.find((asset) => asset.id === currentGeneration.asset_id)?.preferred_generation_id ?? null
			: null;
	});
	const generationKind = $derived(
		generation ? (generation.id === preferredGenerationId ? 'Preferred generation' : 'Experiment / retained generation') : ''
	);
	const currentAnnotation = $derived(annotations.find((annotation) => annotation.is_current) ?? null);
	const mayAnnotate = $derived(['editor', 'manager', 'admin'].includes(workspace.project?.role ?? ''));
	const mayVerify = $derived(['manager', 'admin'].includes(workspace.project?.role ?? ''));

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
		const observation = selectedObservation;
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
			'roi',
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

	onDestroy(clearImage);

	$effect(() => {
		const observation = selectedObservation;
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

	async function loadAssets(signal: AbortSignal, currentRequest: number): Promise<Asset[]> {
		const client = workspace.client;
		if (!client) return [];
		const loaded: Asset[] = [];
		let afterId: string | undefined;
		do {
			const result = await client.assets(afterId, signal);
			if (currentRequest !== requestNumber) return [];
			loaded.push(...result.assets);
			afterId = result.next_after_id ?? undefined;
		} while (afterId);
		return loaded;
	}

	async function loadGeneration(generationId: string, currentRequest: number): Promise<void> {
		const client = workspace.client;
		if (!client) return;
		const signal = workspace.signal;
		const [resolvedGeneration, loadedAssets] = await Promise.all([
			client.request<Generation>(`/v2/generations/${encodeURIComponent(generationId)}`, { signal }),
			loadAssets(signal, currentRequest)
		]);
		if (currentRequest !== requestNumber) return;
		generation = resolvedGeneration;
		assets = loadedAssets;
		const observationPage = await client.observations(resolvedGeneration.id, undefined, signal);
		if (currentRequest !== requestNumber) return;
		observations = observationPage.observations;
		nextAfterId = observationPage.next_after_id;
		selectedObservationId = observationPage.observations[0]?.id ?? null;
	}

	async function chooseDefaultGeneration(currentRequest: number): Promise<void> {
		const client = workspace.client;
		if (!client) return;
		const signal = workspace.signal;
		const loadedAssets = await loadAssets(signal, currentRequest);
		if (currentRequest !== requestNumber) return;
		assets = loadedAssets;
		const preferred = loadedAssets.find((asset) => asset.preferred_generation_id);
		if (!preferred?.preferred_generation_id) {
			generation = null;
			observations = [];
			nextAfterId = null;
			selectedObservationId = null;
			return;
		}
		await goto(`?generation=${encodeURIComponent(preferred.preferred_generation_id)}`, {
			replaceState: true,
			keepFocus: true,
			noScroll: true
		});
	}

	async function reload(): Promise<void> {
		const currentRequest = ++requestNumber;
		const generationId = page.url.searchParams.get('generation');
		loading = true;
		error = null;
		try {
			if (!workspace.client || !workspace.project) return;
			if (generationId) await loadGeneration(generationId, currentRequest);
			else await chooseDefaultGeneration(currentRequest);
		} catch (caught) {
			if (currentRequest === requestNumber && !workspace.signal.aborted) error = message(caught);
		} finally {
			if (currentRequest === requestNumber) loading = false;
		}
	}

	async function loadMore(): Promise<void> {
		if (!generation || !nextAfterId || loadingMore || !workspace.client) return;
		const currentRequest = requestNumber;
		loadingMore = true;
		error = null;
		try {
			const result = await workspace.client.observations(generation.id, nextAfterId, workspace.signal);
			if (currentRequest !== requestNumber) return;
			observations = [...observations, ...result.observations];
			nextAfterId = result.next_after_id;
		} catch (caught) {
			if (currentRequest === requestNumber && !workspace.signal.aborted) error = message(caught);
		} finally {
			if (currentRequest === requestNumber) loadingMore = false;
		}
	}

	$effect(() => {
		void page.url.searchParams.get('generation');
		void workspace.project?.id;
		void workspace.client;
		void reload();
	});
</script>

<svelte:head><title>Review · Pelagia</title></svelte:head>

<section aria-labelledby="review-heading">
	<header>
		<div>
			<p class="eyebrow">Read-only workspace</p>
			<h1 id="review-heading">Review retained observations</h1>
			<p>Inspect a frozen refinement generation and its exact retained ROI geometry.</p>
		</div>
		<button type="button" onclick={reload} disabled={loading}>Refresh</button>
	</header>

	{#if error}
		<p class="notice error" role="alert">{error}</p>
	{:else if loading}
		<p class="notice" aria-live="polite">Loading retained generation…</p>
	{:else if !workspace.project}
		<p class="notice">Sign in and choose a project to review retained generations.</p>
	{:else if !generation}
		<p class="notice">No preferred generation is available for this project. Choose a retained generation from Process to review it here.</p>
	{:else}
		<div class="generation-summary">
			<div>
				<span class:preferred={generationKind === 'Preferred generation'} class="status">{generationKind}</span>
				<p><strong>Generation</strong> <code>{generation.id}</code></p>
				<p><strong>Asset</strong> <code>{generation.asset_id}</code></p>
			</div>
			<div>
				<p><strong>Job</strong> {generation.job_status ?? 'unknown'}</p>
				<p><strong>Completed</strong> {generation.completed_at ?? 'not completed'}</p>
			{#if generation.completed_at}<a href={`/projects/${encodeURIComponent(page.params.project ?? '')}/export?generation=${encodeURIComponent(generation.id)}`}>Export geometry</a>{/if}
			{#if mayVerify && generation.completed_at}
				<button type="button" disabled={verifying} onclick={() => void verifyPayloads()}>{verifying ? 'Checking payloads…' : 'Verify stored payloads'}</button>
				{#if verificationError}<p role="alert">{verificationError}</p>{/if}
				{#if verification?.generation_id === generation.id}
					<p role="status">{verification.present_count} present, {verification.missing_count} missing, {verification.size_conflict_count} size conflicts.</p>
				{/if}
			{/if}
				<p><strong>Fingerprint</strong> <code>{generation.fingerprint}</code></p>
			</div>
		</div>

		<div class="review-grid">
			<div class="observation-list" aria-label="Generation observations">
				<h2>Observations <span>{observations.length}</span></h2>
				{#if observations.length === 0}
					<p class="empty">This retained generation has no observations.</p>
				{:else}
					<ul>
						{#each observations as observation (observation.id)}
							<li>
								<button
									type="button"
									class:selected={observation.id === selectedObservationId}
									aria-pressed={observation.id === selectedObservationId}
									onclick={() => selectedObservationId = observation.id}
								>
									<span>{observation.refinement_method}</span>
									<code>{observation.id}</code>
								</button>
							</li>
						{/each}
					</ul>
				{/if}
				{#if nextAfterId}
					<button type="button" class="more" onclick={loadMore} disabled={loadingMore}>
						{loadingMore ? 'Loading…' : 'Load more observations'}
					</button>
				{/if}
			</div>

			<aside aria-live="polite" aria-label="Selected observation">
				<h2>Focused ROI</h2>
				{#if selectedObservation}
					{#if imageLoading}
						<p class="empty" aria-live="polite">Loading immutable ROI preview…</p>
					{:else if imageError}
						<p class="notice error" role="alert">{imageError}</p>
					{:else if imageUrl}
						<img class="roi-preview" style:filter={workspace.invertImages ? 'invert(1)' : undefined} src={imageUrl} alt={`ROI preview for observation ${selectedObservation.id}`} />
						<label class="preview-setting"><input type="checkbox" checked={workspace.invertImages} onchange={(event) => workspace.setImageInversion(event.currentTarget.checked)} /> Invert image</label>
					{/if}
					<dl>
						<div><dt>Observation</dt><dd><code>{selectedObservation.id}</code></dd></div>
						<div><dt>Candidate</dt><dd><code>{selectedObservation.candidate_detection_id}</code></dd></div>
						<div><dt>Frame</dt><dd><code>{selectedObservation.frame_id}</code></dd></div>
						<div><dt>Method</dt><dd>{selectedObservation.refinement_method}</dd></div>
						<div><dt>Geometry</dt><dd>x {selectedObservation.bbox_x}, y {selectedObservation.bbox_y}, w {selectedObservation.bbox_w}, h {selectedObservation.bbox_h}</dd></div>
						<div><dt>Area</dt><dd>{selectedObservation.area ?? 'not recorded'}</dd></div>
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
			</aside>
		</div>
	{/if}
</section>

<style>
	section { max-width: 1120px; margin: 0 auto; padding: 1.5rem; color: var(--text, #17212b); }
	header, .generation-summary, .review-grid { display: grid; gap: 1rem; }
	header { grid-template-columns: 1fr auto; align-items: start; border-bottom: 1px solid var(--line, #d7dde4); padding-bottom: 1rem; }
	h1, h2, p { margin: 0; }
	h1 { font-size: 1.55rem; }
	h2 { font-size: 1rem; }
	.eyebrow, .status { color: var(--muted, #536273); font-size: .8rem; font-weight: 650; letter-spacing: .04em; text-transform: uppercase; }
	.notice { margin-top: 1rem; padding: .8rem; background: var(--surface, #f3f6f8); border-radius: .35rem; }
	.error { color: #8b1e1e; background: #fff0f0; }
	.generation-summary { grid-template-columns: repeat(2, minmax(0, 1fr)); margin: 1rem 0; padding: 1rem; background: var(--surface, #f3f6f8); border-radius: .35rem; font-size: .9rem; }
	.generation-summary p + p { margin-top: .35rem; }
	.status.preferred { color: #17643a; }
	.review-grid { grid-template-columns: minmax(16rem, 1fr) minmax(19rem, 1.2fr); align-items: start; }
	.observation-list, aside { border: 1px solid var(--line, #d7dde4); border-radius: .35rem; padding: 1rem; }
	.observation-list h2 span { color: var(--muted, #536273); font-weight: 400; }
	ul { list-style: none; margin: .75rem 0; padding: 0; display: grid; gap: .4rem; max-height: 31rem; overflow: auto; }
	.observation-list li button { width: 100%; display: grid; gap: .2rem; text-align: left; background: transparent; border: 1px solid var(--line, #d7dde4); border-radius: .25rem; padding: .55rem; }
	.observation-list li button.selected { border-color: #17643a; box-shadow: inset 3px 0 #17643a; }
	button { cursor: pointer; border: 1px solid #536273; border-radius: .25rem; padding: .45rem .7rem; background: transparent; color: inherit; }
	button:disabled { cursor: wait; opacity: .6; }
	.more { width: 100%; }
	dl { margin: .75rem 0 0; display: grid; gap: .65rem; }
	dl div { display: grid; grid-template-columns: 7rem minmax(0, 1fr); gap: .75rem; }
	dt { color: var(--muted, #536273); }
	dd { margin: 0; min-width: 0; overflow-wrap: anywhere; }
	code { font-size: .78em; overflow-wrap: anywhere; }
	.empty { color: var(--muted, #536273); margin-top: .75rem; }
	.roi-preview { display: block; width: min(100%, 32rem); max-height: 32rem; margin: .75rem 0; object-fit: contain; image-rendering: auto; border: 1px solid var(--line, #d7dde4); border-radius: .25rem; background: #0c1718; }
	.annotation-panel { margin-top: 1.25rem; border-top: 1px solid var(--line, #d7dde4); padding-top: 1rem; }
	.annotation-history { max-height: 12rem; overflow: auto; font-size: .88rem; }
	.annotation-history li { padding: .45rem 0; border-bottom: 1px solid var(--line, #d7dde4); }
	.annotation-history span { color: var(--muted, #536273); }
	.annotation-form { display: grid; gap: .65rem; margin-top: .8rem; }
	.annotation-form label { display: grid; gap: .25rem; font-size: .9rem; }
	.annotation-form textarea { min-height: 4rem; resize: vertical; }
	@media (max-width: 700px) { header, .generation-summary, .review-grid { grid-template-columns: 1fr; } header button { justify-self: start; } }
</style>
