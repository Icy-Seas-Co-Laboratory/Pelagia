<script module lang="ts">
	import type { PelagiaClient } from '@pelagia/api-client';
	const selectionsBySession = new WeakMap<PelagiaClient, Map<string, ReadonlySet<string>>>();
</script>

<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { onDestroy, onMount, untrack } from 'svelte';
	import type { Schema } from '@pelagia/api-client';
	import { getWorkspace } from '#lib/workspace.svelte';
	import ScientificImageViewer from '../../../../lib/imaging/ScientificImageViewer.svelte';
	import ObservationGallery from '../../../../lib/review/ObservationGallery.svelte';
	import PaneResizeHandle from '../../../../lib/review/PaneResizeHandle.svelte';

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
	let pageError = $state<string | null>(null);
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
	let search = $state('');
	let sortOrder = $state<'recorded' | 'area'>('recorded');
	let filterOpen = $state(true);
	let inspectorOpen = $state(true);
	let filterWidth = $state(260);
	let inspectorWidth = $state(320);
	let workbenchWidth = $state(1280);
	let imageKind = $state<'roi' | 'mask'>('roi');
	let selectedIds = $state<ReadonlySet<string>>(new Set());
	let selectionAnchor: string | null = null;
	let viewerId = $state<string | null>(null);
	let copied = $state(false);
	let copyError = $state(false);
	let labelPalette: { client: PelagiaClient; pending: Promise<{ labels: Label[] }> } | null = null;
	let generationRequest: AbortController | null = null;
	const paneWidthsKey = 'pelagia.review.pane-widths.v1';
	const viewPreferencesKey = 'pelagia.review.view.v1';
	const narrowQuery = '(max-width: 900px)';
	const minFilters = 204;
	const minInspector = 260;
	const minGallery = 340;
	const separatorWidth = 4;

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
		const term = search.trim().toLowerCase();
		const filtered = observations.filter((observation) =>
			(methodFilter === 'all' || observation.refinement_method === methodFilter) &&
			(!term || `${observation.id} ${observation.refinement_method} ${observation.roi_index ?? ''}`.toLowerCase().includes(term)),
		);
		return sortOrder === 'area' ? [...filtered].sort((a, b) => {
			if (a.area === null) return b.area === null ? 0 : 1;
			if (b.area === null) return -1;
			return b.area - a.area;
		}) : filtered;
	});
	const maxFilters = $derived(Math.max(minFilters, Math.min(440,
		workbenchWidth - minGallery - (inspectorOpen ? minInspector + separatorWidth : 0) - separatorWidth)));
	const actualFilters = $derived(Math.min(filterWidth, maxFilters));
	const maxInspector = $derived(Math.max(minInspector, Math.min(540,
		workbenchWidth - minGallery - (filterOpen ? actualFilters + separatorWidth : 0) - separatorWidth)));
	const actualInspector = $derived(Math.min(inspectorWidth, maxInspector));
	const workspaceColumns = $derived([
		filterOpen ? `${actualFilters}px ${separatorWidth}px` : '',
		'minmax(0, 1fr)',
		inspectorOpen ? `${separatorWidth}px ${actualInspector}px` : '',
	].filter(Boolean).join(' '));
	const filteredIds = $derived(new Set(filteredObservations.map((observation) => observation.id)));
	const hiddenSelectedCount = $derived([...selectedIds].filter((id) => !filteredIds.has(id)).length);
	const viewerObservation = $derived(observations.find((observation) => observation.id === viewerId));
	const viewerIndex = $derived(filteredObservations.findIndex((observation) => observation.id === viewerId));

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
		try {
			const saved = JSON.parse(localStorage.getItem(paneWidthsKey) ?? '{}');
			if (Number.isInteger(saved.filters) && saved.filters >= minFilters && saved.filters <= 440) filterWidth = saved.filters;
			if (Number.isInteger(saved.inspector) && saved.inspector >= minInspector && saved.inspector <= 540) inspectorWidth = saved.inspector;
			const view = localStorage.getItem(viewPreferencesKey);
			if (view === 'table' || view === 'gallery') viewMode = view;
		} catch { /* The workspace remains usable if preferences cannot be read. */ }
		const narrow = window.matchMedia(narrowQuery);
		const collapseOnNarrow = () => {
			filterOpen = !narrow.matches;
			inspectorOpen = !narrow.matches;
		};
		collapseOnNarrow();
		narrow.addEventListener('change', collapseOnNarrow);
		return () => narrow.removeEventListener('change', collapseOnNarrow);
	});

	function persistPaneWidths(): void {
		try {
			localStorage.setItem(paneWidthsKey, JSON.stringify({ filters: filterWidth, inspector: inspectorWidth }));
		} catch { /* Keep the in-session dimensions. */ }
	}

	function setViewMode(mode: 'gallery' | 'table'): void {
		viewMode = mode;
		try { localStorage.setItem(viewPreferencesKey, mode); } catch { /* Keep the in-session preference. */ }
	}

	function toggleRail(which: 'filters' | 'inspector'): void {
		const narrow = window.matchMedia(narrowQuery).matches;
		if (which === 'filters') {
			filterOpen = !filterOpen;
			if (narrow && filterOpen) inspectorOpen = false;
		} else {
			inspectorOpen = !inspectorOpen;
			if (narrow && inspectorOpen) filterOpen = false;
		}
	}

	function focusObservation(id: string): void {
		selectedObservationId = id;
		copied = false;
		copyError = false;
	}

	function openImageViewer(id: string): void {
		focusObservation(id);
		viewerId = id;
	}

	function stepViewer(offset: number): void {
		const observation = filteredObservations[viewerIndex + offset];
		if (observation && viewerIndex >= 0) openImageViewer(observation.id);
	}

	function loadViewerImage(kind: 'roi' | 'mask', signal: AbortSignal): Promise<Blob> {
		const client = workspace.client;
		if (!client || !viewerId) return Promise.reject(new Error('The selected ROI is unavailable.'));
		return client.observationOriginal(viewerId, kind, AbortSignal.any([signal, workspace.signal]));
	}

	function saveSelection(next: ReadonlySet<string>): void {
		const client = workspace.client;
		if (!client || !generation) return;
		let sessionSelections = selectionsBySession.get(client);
		if (!sessionSelections) selectionsBySession.set(client, sessionSelections = new Map());
		sessionSelections.set(generation.id, next);
		selectedIds = next;
	}

	function changeSelection(id: string, action: 'toggle' | 'range'): void {
		const next = new Set(selectedIds);
		const anchor = filteredObservations.findIndex((observation) => observation.id === selectionAnchor);
		const position = filteredObservations.findIndex((observation) => observation.id === id);
		if (action === 'range' && anchor >= 0 && position >= 0) {
			for (const item of filteredObservations.slice(Math.min(anchor, position), Math.max(anchor, position) + 1)) next.add(item.id);
		} else if (next.has(id)) next.delete(id);
		else next.add(id);
		if (action === 'toggle' || anchor < 0) selectionAnchor = id;
		saveSelection(next);
	}

	async function copyObservationId(id: string): Promise<void> {
		copyError = false;
		try { await navigator.clipboard.writeText(id); if (selectedObservationId === id) copied = true; }
		catch { if (selectedObservationId === id) copyError = true; }
	}

	function getLabelPalette(client: PelagiaClient, signal: AbortSignal) {
		if (labelPalette?.client !== client) {
			const pending = client.request<{ labels: Label[] }>('/v2/labels', { signal });
			labelPalette = { client, pending };
			void pending.catch(() => { if (labelPalette?.pending === pending) labelPalette = null; });
		}
		return labelPalette.pending;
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
			getLabelPalette(client, scope),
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
			if (!scope.aborted && selectedObservation?.id === observation.id) annotationError = message(caught);
		} finally {
			annotationSaving = false;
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
		viewerId = null;
		selectedIds = new Set();
		selectionAnchor = null;
		observations = [];
		selectedObservationId = null;
		loadingMore = false;
		pageError = null;
		nextAfterId = null;
		methodFilter = 'all';
		search = '';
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
			selectedIds = selectionsBySession.get(client)?.get(resolved.id) ?? new Set();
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
		pageError = null;
		try {
			const result = await workspace.client.observations(generation.id, nextAfterId, signal);
			if (currentRequest !== requestNumber) return;
			observations = [...observations, ...result.observations];
			nextAfterId = result.next_after_id;
		} catch (caught) {
			if (currentRequest === requestNumber && !signal.aborted) pageError = message(caught);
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
	<header class:visually-hidden={generation && !loading && !error}>
		<h1 id="review-heading">Retained ROIs</h1>
		{#if !generation || loading || error}<button type="button" onclick={reload} disabled={loading}>Refresh</button>{/if}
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
		<div class="review-workspace" bind:clientWidth={workbenchWidth} style:grid-template-columns={workspaceColumns}>
			{#if filterOpen}<aside class="filter-rail" aria-label="Loaded observation filters">
				<div class="pane-heading"><h2>Filters</h2><button type="button" aria-label="Close filters" onclick={() => toggleRail('filters')}>×</button></div>
				{@render assetChooser()}
				<hr />
				<label>Search loaded <input type="search" bind:value={search} placeholder="ROI index, ID or method" /></label>
				<label>Method
					<select bind:value={methodFilter}><option value="all">All loaded methods</option>{#each availableMethods as method}<option value={method}>{method}</option>{/each}</select>
				</label>
				<label>Sort loaded <select bind:value={sortOrder}><option value="recorded">List order</option><option value="area">Largest area</option></select></label>
				{#if search || methodFilter !== 'all'}<button type="button" onclick={() => { search = ''; methodFilter = 'all'; }}>Clear filters</button>{/if}
				{#if nextAfterId}<p class="filter-note">Filters apply to loaded observations.</p>{/if}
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
			<PaneResizeHandle label="Resize filters" value={actualFilters} min={minFilters} max={maxFilters} direction={1}
				onresize={(value) => filterWidth = value} oncommit={persistPaneWidths} />
			{/if}

			<div class="gallery-region" aria-label="Generation observations">
				<div class="gallery-toolbar">
					<div><h2>{sourceAsset?.filename ?? 'Observations'}</h2><span class:preferred={generationKind === 'Preferred generation'} class="status">{generationKind}</span> <span>· {filteredObservations.length} / {observations.length} loaded</span></div>
					<div class="view-toggle" aria-label="Review layout"><button type="button" aria-pressed={viewMode === 'gallery'} onclick={() => setViewMode('gallery')}>Gallery</button><button type="button" aria-pressed={viewMode === 'table'} onclick={() => setViewMode('table')}>Table</button></div>
					{#if selectedIds.size}<button type="button" aria-label="Clear observation selection" onclick={() => { saveSelection(new Set()); selectionAnchor = null; }}>{selectedIds.size} selected{#if hiddenSelectedCount} · {hiddenSelectedCount} hidden{/if} ×</button>{/if}
					{#if !filterOpen}<button type="button" onclick={() => toggleRail('filters')}>Open filters</button>{/if}
					{#if !inspectorOpen}<button type="button" onclick={() => toggleRail('inspector')}>Open inspector</button>{/if}
					{#if generation.completed_at}<a href={`/projects/${encodeURIComponent(page.params.project ?? '')}/export?generation=${encodeURIComponent(generation.id)}`}>Export geometry</a>{/if}
					<button type="button" onclick={reload}>Refresh</button>
				</div>
				{#if filteredObservations.length === 0}
					<p class="empty">No loaded observations match this filter.</p>
				{:else if viewMode === 'gallery'}
					<div class="renderer">
						<ObservationGallery observations={filteredObservations} client={workspace.client} signal={workspace.signal}
							focusedId={selectedObservationId} {selectedIds} inverted={workspace.invertImages}
							onfocus={focusObservation} onselect={changeSelection} oninspect={openImageViewer} />
					</div>
				{:else}
					<div class="table-wrap"><table aria-label="Observation table"><thead><tr><th scope="col">Select</th><th scope="col">ROI</th><th scope="col">Method</th><th scope="col">Area (px²)</th></tr></thead><tbody>
						{#each filteredObservations as observation (observation.id)}
							<tr class:focused-row={observation.id === selectedObservationId} class:selected-row={selectedIds.has(observation.id)}>
								<td><input type="checkbox" aria-label={`Select ROI ${observation.id}`} checked={selectedIds.has(observation.id)} onclick={(event) => changeSelection(observation.id, event.shiftKey ? 'range' : 'toggle')} /></td>
								<td><button type="button" aria-pressed={observation.id === selectedObservationId} onclick={() => focusObservation(observation.id)} ondblclick={() => openImageViewer(observation.id)}>{observation.id}</button></td>
								<td>{observation.refinement_method}</td><td>{observation.area ?? '—'}</td>
							</tr>
						{/each}
					</tbody></table></div>
				{/if}
				{#if nextAfterId}
					<div class="paging">
						{#if pageError}<p class="error" role="alert">{pageError}</p>{/if}
						<button type="button" onclick={loadMore} disabled={loadingMore}>{loadingMore ? 'Loading…' : 'Load more observations'}</button>
					</div>
				{/if}
			</div>

			{#if inspectorOpen}
			<PaneResizeHandle label="Resize inspector" value={actualInspector} min={minInspector} max={maxInspector} direction={-1}
				onresize={(value) => inspectorWidth = value} oncommit={persistPaneWidths} />
			<aside class="inspector" aria-label="Selected observation">
				<div class="pane-heading"><h2>ROI inspector</h2><button type="button" aria-label="Close inspector" onclick={() => toggleRail('inspector')}>×</button></div>
				{#if selectedObservation}
					{#if imageLoading}
						<p class="empty" aria-live="polite">Loading immutable ROI preview…</p>
					{:else if imageError}
						<p class="notice error" role="alert">{imageError}</p>
					{:else if imageUrl}
						<div class="roi-preview"><img style:filter={imageKind === 'mask' ? 'brightness(255)' : workspace.invertImages ? 'invert(1)' : undefined} src={imageUrl} alt={`${imageKind === 'roi' ? 'ROI' : 'Mask'} preview for observation ${selectedObservation.id}`} /></div>
					{/if}
					<div class="inspector-actions">
						<div class="view-toggle" aria-label="Inspector image"><button type="button" aria-pressed={imageKind === 'roi'} onclick={() => imageKind = 'roi'}>ROI</button><button type="button" aria-pressed={imageKind === 'mask'} onclick={() => imageKind = 'mask'}>Mask</button></div>
						<button type="button" onclick={() => openImageViewer(selectedObservation!.id)}>Open image viewer</button>
					</div>
					{#if selectedIds.size}<details class="selection-summary"><summary>{selectedIds.size} selected</summary><p>Focus and selection are independent. {hiddenSelectedCount} selected {hiddenSelectedCount === 1 ? 'ROI is' : 'ROIs are'} outside the loaded filter.</p></details>{/if}
					<dl>
						{#if selectedObservation.roi_index != null}<div><dt>ROI index</dt><dd>{selectedObservation.roi_index}</dd></div>{/if}
						{#if selectedObservation.image_width && selectedObservation.image_height}<div><dt>Crop (px)</dt><dd>{selectedObservation.image_width} × {selectedObservation.image_height}</dd></div>{/if}
						<div><dt>Method</dt><dd>{selectedObservation.refinement_method}</dd></div>
						<div><dt>Frame box (px)</dt><dd>x {selectedObservation.bbox_x}, y {selectedObservation.bbox_y}, w {selectedObservation.bbox_w}, h {selectedObservation.bbox_h}</dd></div>
						<div><dt>Area (px²)</dt><dd>{selectedObservation.area?.toLocaleString(undefined, { maximumFractionDigits: 2 }) ?? 'Not recorded'}</dd></div>
					</dl>
					<details class="provenance">
						<summary>Observation provenance</summary>
						<dl>
							<div><dt>Observation</dt><dd><code>{selectedObservation.id}</code> <button type="button" class="copy" aria-label="Copy observation UUID" onclick={() => void copyObservationId(selectedObservation!.id)}>Copy</button>{#if copied}<span role="status"> Copied</span>{/if}{#if copyError}<span role="alert"> Clipboard unavailable</span>{/if}</dd></div>
							<div><dt>Candidate</dt><dd><code>{selectedObservation.candidate_detection_id}</code></dd></div>
							<div><dt>Frame</dt><dd><code>{selectedObservation.frame_id}</code></dd></div>
							<div><dt>Generation</dt><dd><code>{selectedObservation.generation_id}</code></dd></div>
						</dl>
					</details>
					<section class="annotation-panel" aria-labelledby="annotation-heading">
						<h3 id="annotation-heading">Human annotation</h3>
						{#if annotationsLoading}<p class="empty">Loading label history…</p>
						{:else if annotationError}<p class="notice error" role="alert">{annotationError}</p>
						{:else}
							{#if annotations.length}
								<ul class="annotation-history">
									{#each annotations as annotation (annotation.id)}
										{@const label = labels.find((item) => item.id === annotation.label_id)}
										<li>
											<div class="annotation-label"><strong>{label?.display_name ?? label?.name ?? annotation.label_id}</strong>{#if annotation.is_current}<span class="status preferred">Current</span>{/if}</div>
											<span>{annotation.actor_username} · <time datetime={annotation.created_at}>{new Date(annotation.created_at).toLocaleString()}</time> · {annotation.status}</span>
											{#if annotation.notes}<p>{annotation.notes}</p>{/if}
										</li>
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

{#if viewerObservation}
	<ScientificImageViewer observationId={viewerObservation.id} roiIndex={viewerObservation.roi_index} loadImage={loadViewerImage} onclose={() => viewerId = null}
		previous={viewerIndex > 0 ? () => stepViewer(-1) : undefined}
		next={viewerIndex >= 0 && viewerIndex < filteredObservations.length - 1 ? () => stepViewer(1) : undefined}
		inverted={workspace.invertImages} region={viewerObservation.bbox_in_crop ?? undefined} />
{/if}

<style>
	section[aria-labelledby='review-heading'] {
		height: 100%;
		min-height: 0;
		display: flex;
		flex-direction: column;
		color: var(--wb-text);
		background: var(--wb-bg);
	}
	header, .gallery-toolbar, .pane-heading, .inspector-actions { display: flex; align-items: center; gap: .5rem; }
	header, .pane-heading { justify-content: space-between; }
	header { padding: .35rem .75rem; background: var(--wb-surface); border-bottom: 1px solid var(--wb-divider); }
	.visually-hidden { position: absolute; width: 1px; height: 1px; padding: 0; overflow: hidden; border: 0; clip-path: inset(50%); white-space: nowrap; }
	h1, h2, h3, p { margin: 0; }
	h1 { font-size: 1rem; }
	h2 { font-size: .95rem; }
	h3 { font-size: .88rem; }
	.status { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); font-weight: 700; }
	.preferred { color: var(--wb-good); }
	button { min-height: var(--wb-control-compact); padding: .25rem .52rem; color: var(--wb-text); border: 1px solid var(--wb-divider-strong); background: var(--wb-surface-raised); }
	button:hover, button[aria-pressed='true'] { color: var(--wb-accent-strong); background: var(--wb-accent-soft); }
	.notice { margin: 1rem; padding: .75rem; background: var(--wb-surface); }
	.notice label { margin-top: .65rem; max-width: 22rem; }
	.error { color: var(--wb-bad); }
	.review-workspace { min-height: 0; flex: 1; display: grid; overflow: hidden; }
	.filter-rail, .inspector { min-width: 0; min-height: 0; overflow: auto; padding: .65rem .8rem; background: var(--wb-surface-subtle); }
	.pane-heading { margin-bottom: .65rem; }
	.pane-heading button { width: var(--wb-control-compact); padding: 0; font-size: 1.05rem; }
	hr, .provenance { border: 0; border-top: 1px solid var(--wb-divider); margin: .65rem 0; }
	.provenance { padding-top: .55rem; }
	.provenance > button { margin-top: .6rem; }
	summary { font-weight: 700; cursor: pointer; }
	label { display: grid; gap: .25rem; color: var(--wb-text-secondary); font-size: var(--wb-font-small); }
	label :is(input, select) { width: 100%; min-width: 0; }
	.filter-rail label + label, .filter-rail label + button { margin-top: .55rem; }
	.filter-note, .empty { margin-top: .65rem; color: var(--wb-text-secondary); font-size: var(--wb-font-small); }
	.more { margin-top: .55rem; }
	.gallery-region { display: flex; flex-direction: column; min-width: 0; min-height: 0; overflow: hidden; background: var(--wb-bg); }
	.gallery-toolbar { flex-wrap: wrap; padding: .4rem .65rem; border-bottom: 1px solid var(--wb-divider); background: var(--wb-surface); font-size: var(--wb-font-small); }
	.gallery-toolbar > div:first-child { margin-right: auto; min-width: 0; overflow-wrap: anywhere; }
	.view-toggle { display: flex; gap: .2rem; }
	.renderer { flex: 1; min-height: 0; display: grid; grid-template-rows: minmax(0, 1fr); }
	.gallery-region > .empty { margin: .65rem; }
	.paging { display: grid; justify-items: center; gap: .35rem; padding: .45rem; border-top: 1px solid var(--wb-divider); }
	.table-wrap { flex: 1; min-height: 0; overflow: auto; }
	table { width: 100%; border-collapse: collapse; font-size: var(--wb-font-small); }
	th, td { padding: .45rem .55rem; text-align: left; border-bottom: 1px solid var(--wb-divider); }
	th { position: sticky; top: 0; background: var(--wb-surface); }
	.selected-row { background: var(--wb-accent-soft); }
	.focused-row td:nth-child(2) button { border-color: var(--wb-accent-strong); }
	.inspector-actions { flex-wrap: wrap; justify-content: space-between; }
	.selection-summary { font-size: var(--wb-font-small); margin-top: .6rem; }
	.selection-summary p { margin-top: .3rem; color: var(--wb-text-secondary); }
	.copy { min-height: 1.35rem; padding: 0 .3rem; font-size: var(--wb-font-caption); }
	dl { margin: .65rem 0 0; display: grid; gap: .4rem; font-size: var(--wb-font-small); }
	dl div { display: grid; grid-template-columns: 5.6rem minmax(0, 1fr); gap: .35rem; }
	dt, .annotation-history span { color: var(--wb-text-secondary); }
	dd { margin: 0; min-width: 0; overflow-wrap: anywhere; }
	code { font-size: .9em; }
	.roi-preview { position: relative; width: 100%; aspect-ratio: 1; max-height: 21rem; margin: .55rem 0; border: 1px solid var(--wb-divider); background: var(--wb-stage); }
	.roi-preview img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; }
	.annotation-panel { margin-top: .85rem; border-top: 1px solid var(--wb-divider); padding-top: .65rem; }
	.annotation-history { list-style: none; margin: .5rem 0; padding: 0; max-height: 12rem; overflow: auto; font-size: var(--wb-font-small); }
	.annotation-history li { padding: .4rem 0; border-bottom: 1px solid var(--wb-divider); }
	.annotation-label { display: flex; align-items: baseline; flex-wrap: wrap; gap: .35rem; }
	.annotation-history li .preferred { color: var(--wb-good); }
	.annotation-form { display: grid; gap: .55rem; margin-top: .65rem; }
	.annotation-form textarea { min-height: 4rem; resize: vertical; padding: .35rem; color: inherit; background: var(--wb-surface); border: 1px solid var(--wb-divider-strong); }
	@media (max-width: 900px) {
		.review-workspace { grid-template-columns: minmax(0, 1fr) !important; }
		.filter-rail, .inspector {
			position: fixed;
			z-index: 5;
			max-height: 65dvh;
			border: 1px solid var(--wb-divider-strong);
		}
		.filter-rail { inset: 3.5rem auto auto 0; width: min(22rem, 100%); }
		.inspector {
			inset: auto 0 0;
			padding-bottom: max(.65rem, env(safe-area-inset-bottom));
		}
	}
</style>
