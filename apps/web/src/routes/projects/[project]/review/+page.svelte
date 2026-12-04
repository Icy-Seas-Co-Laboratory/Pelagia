<script lang="ts">
	import { selectionRange } from '#lib/workbench/selection';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { onDestroy, onMount, tick, untrack } from 'svelte';
	import { PelagiaApiError, type PelagiaClient, type Schema } from '@pelagia/api-client';
	import { getWorkspace } from '#lib/workspace.svelte';
	import { reviewSelection, saveReviewSelection } from '#lib/review/observationSelection';
	import ScientificImageViewer from '../../../../lib/imaging/ScientificImageViewer.svelte';
	import ObservationGallery from '../../../../lib/review/ObservationGallery.svelte';
	import ObservationTable from '../../../../lib/review/ObservationTable.svelte';
	import FrozenObservationSelections from '../../../../lib/review/FrozenObservationSelections.svelte';
	import ReviewClassificationBar from '../../../../lib/review/ReviewClassificationBar.svelte';
	import ReviewRegistry from '../../../../lib/review/ReviewRegistry.svelte';
	import ReviewScatterPlot from '../../../../lib/review/ReviewScatterPlot.svelte';
	import ReviewTaxonomy from '../../../../lib/review/ReviewTaxonomy.svelte';
	import WorkbenchPanes from '../../../../lib/workbench/WorkbenchPanes.svelte';
	import WorkspaceRail from '../../../../lib/workbench/WorkspaceRail.svelte';

	type Asset = Schema['AssetSummary'];
	type Generation = Schema['Generation'];
	type Observation = Schema['ObservationQueryItem'];
	type Label = Schema['Label'];
	type Annotation = Schema['ObservationAnnotation'];
	type View = 'gallery' | 'table' | 'plot' | 'registry';

	const workspace = getWorkspace();
	let generation = $state<Generation | null>(null);
	let assets = $state<Asset[]>([]);
	let nextAssetId = $state<string | null>(null);
	let loadingAssets = $state(false);
	let assetError = $state('');
	let preferredGenerationId = $state<string | null>(null);
	let observations = $state<Observation[]>([]);
	let nextCursor = $state<string | null>(null);
	let methods = $state<string[]>([]);
	let selectedObservationId = $state<string | null>(null);
	let offPageObservation = $state<Observation | null>(null);
	let focusError = $state('');
	let loading = $state(false);
	let loadingMore = $state(false);
	let pageError = $state<string | null>(null);
	let error = $state<string | null>(null);
	let requestNumber = 0;
	let imageUrl = $state<string | null>(null);
	let imageLoading = $state(false);
	let imageError = $state<string | null>(null);
	let labels = $state<Label[]>([]);
	const activeLabels = $derived(labels.filter((label) => !label.deprecated_at));
	let annotations = $state<Annotation[]>([]);
	let annotationsLoading = $state(false);
	let annotationError = $state<string | null>(null);
	let chosenLabelId = $state('');
	let annotationNotes = $state('');
	let annotationSaving = $state(false);
	let annotationSaveError = $state('');
	let annotationSuccess = $state('');
	let annotationHistoryFor = $state<string | null>(null);
	let annotationHistoryRevision = $state(0);
	let newLabelName = $state('');
	let labelEditorOpen = $state(false);
	let creatingLabel = $state(false);
	let labelError = $state('');
	let verification = $state<Schema['PayloadVerificationReport'] | null>(null);
	let verificationError = $state('');
	let verifying = $state(false);
	const views = [['gallery', 'Gallery'], ['table', 'Table'], ['plot', 'Plot'], ['registry', 'Registry']] as const;
	let viewMode = $state<View>('gallery');
	let registryLayout = $state<'images' | 'list'>('images');
	let classificationOpen = $state(true);
	let stagedClassification = $state('');
	let plotVisited = $state(false);
	let plotRevision = $state(0);
	let methodFilter = $state('');
	let search = $state('');
	let searchTerm = $state('');
	let sortOrder = $state<'recorded' | 'area'>('recorded');
	let annotationState = $state<NonNullable<Schema['ObservationScope']['annotation_state']>>('any');
	let labelFilter = $state('');
	let filterOpen = $state(true);
	let inspectorOpen = $state(true);
	let imageKind = $state<'roi' | 'mask'>('roi');
	let selectedIds = $state<ReadonlySet<string>>(new Set());
	let frozenSelectionsOpen = $state(false);
	let frozenSelection = $state<Schema['FrozenObservationSelection'] | null>(null);
	let selectionAnchor: string | null = null;
	let viewerId = $state<string | null>(null);
	let copied = $state(false);
	let copyError = $state(false);
	let labelPalette: { client: PelagiaClient; pending: Promise<{ labels: Label[] }> } | null = null;
	let observationRequest: AbortController | null = null;
	const viewPreferencesKey = 'pelagia.review.view.v1';
	const generationId = $derived(page.url.searchParams.get('generation'));
	const runId = $derived(generationId ? null : page.url.searchParams.get('run'));
	const assetId = $derived(generationId || runId ? null : page.url.searchParams.get('asset'));
	const selectionKey = $derived(generationId ?? (runId ? `run:${runId}` : 'production'));
	const scope = $derived<Schema['ObservationScope']>({
		generation_id: generationId, run_id: runId, asset_id: assetId, search: searchTerm || null,
		method: methodFilter || null, annotation_state: annotationState, label_id: labelFilter || null,
	});
	const query = $derived<Schema['ObservationQuery']>({ ...scope, sort: sortOrder, limit: 50 });

	const loadedObservation = $derived(observations.find((observation) => observation.id === selectedObservationId));
	const selectedObservation = $derived(loadedObservation ?? (offPageObservation?.id === selectedObservationId ? offPageObservation : null));
	const sourceName = $derived(assets.find((asset) => asset.id === (generation?.asset_id ?? assetId))?.filename
		?? ((generationId || assetId) ? observations[0]?.asset_filename : undefined));
	const generationKind = $derived(
		generationId ? (generation?.id && generation.id === preferredGenerationId ? 'Preferred generation' : 'Retained generation')
			: runId ? 'As of selected run' : 'Production profile'
	);
	const currentAnnotation = $derived(annotations.find((annotation) => annotation.is_current) ?? null);
	const mayAnnotate = $derived(['editor', 'manager', 'admin'].includes(workspace.project?.role ?? ''));
	const mayVerify = $derived(['manager', 'admin'].includes(workspace.project?.role ?? ''));
	const loadedSelection = $derived(observations.filter((item) => selectedIds.has(item.id)));
	const hiddenSelectedCount = $derived(selectedIds.size - loadedSelection.length);
	const exportGenerationId = $derived.by(() => {
		if (generationId) return generation?.completed_at ? generation.id : null;
		if (!selectedIds.size) return selectedObservation?.generation_id ?? null;
		const first = loadedSelection[0]?.generation_id;
		return hiddenSelectedCount === 0 && loadedSelection.every((item) => item.generation_id === first) ? first : null;
	});
	const viewerObservation = $derived(observations.find((observation) => observation.id === viewerId) ?? (offPageObservation?.id === viewerId ? offPageObservation : null));
	const viewerIndex = $derived(observations.findIndex((observation) => observation.id === viewerId));
	const registryIndex = $derived(observations.findIndex((observation) => observation.id === selectedObservationId));
	const classificationPreferenceScope = $derived(`${workspace.server}:${workspace.project?.id ?? ''}`);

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

	onDestroy(() => { clearImage(); observationRequest?.abort(); });
	onMount(() => {
		try {
			const view = localStorage.getItem(viewPreferencesKey);
			const saved = views.find(([mode]) => mode === view);
			if (saved) { viewMode = saved[0]; plotVisited = viewMode === 'plot'; }
			if (localStorage.getItem('pelagia.review.registry-layout.v1') === 'list') registryLayout = 'list';
		} catch { /* The workspace remains usable if preferences cannot be read. */ }
	});

	function setViewMode(mode: View): void {
		viewMode = mode;
		if (mode === 'plot') plotVisited = true;
		try { localStorage.setItem(viewPreferencesKey, mode); } catch { /* Keep the in-session preference. */ }
	}

	function setRegistryLayout(layout: 'images' | 'list'): void {
		registryLayout = layout;
		try { localStorage.setItem('pelagia.review.registry-layout.v1', layout); } catch { /* Keep the in-session layout. */ }
	}

	function registryTileHasKeyboardFocus(): boolean {
		return document.activeElement?.id.startsWith('observation-tile-') ?? false;
	}

	async function revealRegistryFocus(id: string, moveKeyboard = false): Promise<void> {
		await tick();
		if (viewMode !== 'registry' || selectedObservationId !== id) return;
		const element = document.getElementById(registryLayout === 'images' ? `observation-tile-${id}` : `registry-row-${id}`);
		if (moveKeyboard && registryTileHasKeyboardFocus() && registryLayout === 'images') element?.focus({ preventScroll: true });
		element?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
	}

	async function stepRegistry(offset: -1 | 1): Promise<void> {
		const focused = selectedObservationId;
		const index = registryIndex + offset;
		const revision = requestNumber;
		if (offset === 1 && index >= observations.length && nextCursor) await loadMore();
		if (requestNumber !== revision || selectedObservationId !== focused) return;
		const item = observations[index];
		if (item) { focusObservation(item.id); await revealRegistryFocus(item.id, registryTileHasKeyboardFocus()); }
	}

	function toggleRail(which: 'filters' | 'inspector'): void {
		const narrow = window.matchMedia('(max-width: 900px)').matches;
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

	$effect(() => {
		const id = selectedObservationId;
		const client = workspace.client;
		const known = loadedObservation;
		focusError = '';
		if (!client || !id || known || untrack(() => offPageObservation?.id) === id) return;
		const request = new AbortController();
		const signal = AbortSignal.any([workspace.signal, request.signal]);
		void client.observationContext(id, signal).then((item) => {
			if (!signal.aborted) offPageObservation = item;
		}).catch((caught: unknown) => {
			if (!signal.aborted) focusError = message(caught);
		});
		return () => request.abort();
	});

	async function openAnnotation(id: string): Promise<void> {
		focusObservation(id);
		inspectorOpen = true;
		if (window.matchMedia('(max-width: 900px)').matches) filterOpen = false;
		await tick();
		const heading = document.getElementById('annotation-heading');
		heading?.scrollIntoView({ block: 'start' });
		heading?.focus({ preventScroll: true });
	}

	function openImageViewer(id: string): void {
		focusObservation(id);
		viewerId = id;
	}

	function stepViewer(offset: number): void {
		const observation = observations[viewerIndex + offset];
		if (observation && viewerIndex >= 0) openImageViewer(observation.id);
	}

	function loadViewerImage(kind: 'roi' | 'mask', signal: AbortSignal): Promise<Blob> {
		const client = workspace.client;
		if (!client || !viewerId) return Promise.reject(new Error('The selected ROI is unavailable.'));
		return client.observationOriginal(viewerId, kind, AbortSignal.any([signal, workspace.signal]));
	}

	function saveSelection(next: ReadonlySet<string>): void {
		const client = workspace.client;
		if (!client) return;
		saveReviewSelection(client, selectionKey, next);
		selectedIds = next;
	}

	function changeSelection(id: string, action: 'toggle' | 'range', anchorId?: string): void {
		const next = new Set(selectedIds);
		if (action === 'range' && anchorId) selectionAnchor = anchorId;
		const anchor = observations.findIndex((observation) => observation.id === selectionAnchor);
		const position = observations.findIndex((observation) => observation.id === id);
		if (action === 'range' && anchor >= 0 && position >= 0) {
			for (const item of selectionRange(observations, (item) => item.id, selectionAnchor, id)) next.add(item.id);
		} else if (action === 'range') {
			next.add(id);
		} else if (next.has(id)) next.delete(id);
		else next.add(id);
		if (action === 'toggle' || anchor < 0) selectionAnchor = id;
		saveSelection(next);
	}

	function addPlottedSelection(ids: string[]): void {
		saveSelection(new Set([...selectedIds, ...ids]));
		selectionAnchor = null;
	}

	async function copyObservationId(id: string): Promise<void> {
		copyError = false;
		try { await navigator.clipboard.writeText(id); if (selectedObservationId === id) copied = true; }
		catch { if (selectedObservationId === id) copyError = true; }
	}

	function getLabelPalette(client: PelagiaClient, signal: AbortSignal) {
		if (labelPalette?.client !== client) {
			const pending = client.request<{ labels: Label[] }>('/v2/labels?include_deprecated=true', { signal });
			labelPalette = { client, pending };
			void pending.catch(() => { if (labelPalette?.pending === pending) labelPalette = null; });
		}
		return labelPalette.pending;
	}

	$effect(() => {
		const client = workspace.client;
		const signal = workspace.signal;
		labels = [];
		stagedClassification = '';
		annotationSuccess = '';
		if (client) void getLabelPalette(client, signal).then((result) => {
			if (!signal.aborted) labels = result.labels;
		}).catch(() => { /* The annotation editor reports a failed palette alongside history. */ });
	});

	$effect(() => {
		const observation = inspectorOpen ? selectedObservation : null;
		annotationHistoryRevision;
		const client = workspace.client;
		const scope = workspace.signal;
		const request = new AbortController();
		let stale = false;
		annotations = [];
		annotationHistoryFor = null;
		annotationError = null;
		annotationSaveError = '';
		annotationsLoading = Boolean(observation && client);
		if (!observation || !client) return;
		void Promise.all([
			getLabelPalette(client, scope),
			client.request<{ annotations: Annotation[] }>(`/v2/observations/${encodeURIComponent(observation.id)}/annotations`, { signal: AbortSignal.any([scope, request.signal]) })
		]).then(([labelResult, annotationResult]) => {
			if (stale || scope.aborted) return;
			labels = labelResult.labels;
			annotations = annotationResult.annotations;
			annotationHistoryFor = observation.id;
			const current = annotationResult.annotations.find((annotation) => annotation.is_current);
			const active = labelResult.labels.filter((label) => !label.deprecated_at);
			chosenLabelId = active.find((label) => label.id === current?.label_id)?.id ?? active[0]?.id ?? '';
			if (!active.length) labelEditorOpen = true;
			annotationNotes = '';
		}).catch((caught: unknown) => {
			if (!stale && !scope.aborted && (caught as { name?: string }).name !== 'AbortError') annotationError = message(caught);
		}).finally(() => {
			if (!stale) annotationsLoading = false;
		});
		return () => { stale = true; request.abort(); };
	});

	async function assignAnnotation(labelId = chosenLabelId, notes = annotationNotes, advance = false): Promise<void> {
		const observation = selectedObservation;
		const client = workspace.client;
		const scope = workspace.signal;
		if (!observation || !client || !mayAnnotate || !labelId || annotationSaving) return;
		const expected = annotationHistoryFor === observation.id ? currentAnnotation?.id : observation.current_annotation?.id;
		const revision = requestNumber;
		annotationSaving = true;
		annotationSaveError = '';
		annotationSuccess = '';
		try {
			const created = await client.request<Annotation>(`/v2/observations/${encodeURIComponent(observation.id)}/annotations`, {
				method: 'POST', signal: scope,
				body: JSON.stringify({ label_id: labelId, expected_current_id: expected ?? null, notes: notes || null })
			});
			if (scope.aborted) return;
			if (selectedObservation?.id === observation.id) {
				if (annotationHistoryFor === observation.id) annotations = [...annotations.map((annotation) => ({ ...annotation, is_current: false })), created];
				else if (inspectorOpen) annotationHistoryRevision++;
				annotationNotes = '';
			}
			const label = labels.find((item) => item.id === created.label_id);
			const summary = { id: created.id, label_id: created.label_id, label_name: label?.display_name ?? label?.name ?? created.label_id,
				status: created.status, actor_username: created.actor_username, created_at: created.created_at };
			// Keep the ordered results and exact focused record consistent with the saved revision.
			const loaded = observations.find((item) => item.id === observation.id);
			if (loaded) loaded.current_annotation = summary;
			else if (offPageObservation?.id === observation.id) offPageObservation.current_annotation = summary;
			plotRevision++;
			annotationSuccess = `${summary.label_name} recorded for ${observationTitle(observation)}.`;
			if (requestNumber !== revision) return;
			const canAdvance = advance && viewMode === 'registry' && selectedObservationId === observation.id;
			if (labelFilter || annotationState !== 'any') {
				const index = observations.findIndex((item) => item.id === observation.id);
				const next = canAdvance && index >= 0 ? observations[index + 1]?.id : selectedObservationId;
				await reload(query, next);
				if (next) await revealRegistryFocus(next);
			} else if (canAdvance) await stepRegistry(1);
		} catch (caught) {
			if (!scope.aborted && selectedObservation?.id === observation.id) {
				if (caught instanceof PelagiaApiError && caught.status === 409) {
					const current = await client.observationContext(observation.id, scope).catch(() => null);
					if (scope.aborted || selectedObservationId !== observation.id) return;
					const row = observations.find((item) => item.id === observation.id) ?? offPageObservation;
					if (row?.id === observation.id && current) row.current_annotation = current.current_annotation;
					annotationHistoryRevision++;
					await tick();
					annotationSaveError = 'The current label changed. Review the new label before trying again.';
				} else annotationSaveError = message(caught);
			}
		} finally {
			annotationSaving = false;
		}
	}

	function observationTitle(observation: Observation): string {
		return `ROI ${observation.roi_index ?? observation.id.slice(-8)}`;
	}

	async function createLabel(): Promise<void> {
		const client = workspace.client;
		const signal = workspace.signal;
		const name = newLabelName.trim();
		if (!client || !name || creatingLabel) return;
		creatingLabel = true;
		labelError = '';
		try {
			const label = await client.request<Label>('/v2/labels', { method: 'POST', body: JSON.stringify({ name }), signal });
			if (signal.aborted) return;
			labels = [...labels, label].sort((left, right) => (left.display_name ?? left.name).localeCompare(right.display_name ?? right.name));
			labelPalette = { client, pending: Promise.resolve({ labels }) };
			chosenLabelId = label.id;
			newLabelName = '';
			labelEditorOpen = false;
		} catch (caught) {
			if (!signal.aborted) labelError = message(caught);
		} finally { creatingLabel = false; }
	}

	function reviewHref(parameter?: 'asset' | 'generation' | 'run', id?: string) {
		return `${page.url.pathname}${parameter && id ? `?${parameter}=${encodeURIComponent(id)}` : ''}`;
	}

	function exportHref(id: string): string {
		const scope = selectedIds.size ? `&scope=selected${generationId ? '' : '&from=query'}` : '';
		return `/projects/${encodeURIComponent(page.params.project ?? '')}/export?generation=${encodeURIComponent(id)}${scope}`;
	}

	function carryExportSelection(id: string): void {
		const client = workspace.client;
		if (client && selectedIds.size && !generationId) saveReviewSelection(client, `query-export:${id}`, selectedIds);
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

	async function reload(requested = query, previousFocus = selectedObservationId): Promise<void> {
		const client = workspace.client;
		if (!client || !workspace.project) return;
		observationRequest?.abort();
		observationRequest = new AbortController();
		const signal = AbortSignal.any([workspace.signal, observationRequest.signal]);
		const currentRequest = ++requestNumber;
		selectedObservationId = null;
		offPageObservation = null;
		loading = true;
		error = null;
		viewerId = null;
		selectionAnchor = null;
		observations = [];
		loadingMore = false;
		pageError = null;
		nextCursor = null;
		try {
			const result = await client.queryObservations(requested, signal);
			if (signal.aborted) return;
			observations = result.observations;
			methods = result.methods;
			nextCursor = result.next_cursor;
			selectedObservationId = observations.find((item) => item.id === previousFocus)?.id ?? observations[0]?.id ?? null;
		} catch (caught) {
			if (!signal.aborted) error = message(caught);
		} finally {
			if (currentRequest === requestNumber) loading = false;
		}
	}

	async function loadMore(): Promise<void> {
		if (!nextCursor || loadingMore || !workspace.client || !observationRequest) return;
		const signal = AbortSignal.any([workspace.signal, observationRequest.signal]);
		const currentRequest = requestNumber;
		loadingMore = true;
		pageError = null;
		try {
			const result = await workspace.client.queryObservations({ ...query, cursor: nextCursor }, signal);
			if (currentRequest !== requestNumber || signal.aborted) return;
			const seen = new Set(observations.map((item) => item.id));
			observations = [...observations, ...result.observations.filter((item) => !seen.has(item.id))];
			nextCursor = result.next_cursor;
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
		if (client) untrack(() => void loadAssetPage());
	});

	$effect(() => {
		const client = workspace.client;
		selectedIds = client ? reviewSelection(client, selectionKey) ?? new Set() : new Set();
	});
	$effect(() => { workspace.client; frozenSelection = null; });

	$effect(() => {
		const value = search.trim();
		const timer = window.setTimeout(() => searchTerm = value, 220);
		return () => window.clearTimeout(timer);
	});

	$effect(() => {
		const requested = query;
		const client = workspace.client;
		if (client) untrack(() => void reload(requested));
	});

	$effect(() => {
		const id = generationId;
		const client = workspace.client;
		generation = null;
		preferredGenerationId = null;
		if (!id || !client) return;
		const request = new AbortController();
		const signal = AbortSignal.any([workspace.signal, request.signal]);
		void client.request<Generation>(`/v2/generations/${encodeURIComponent(id)}`, { signal }).then(async (result) => {
			const preference = await client.productionPreference(result.asset_id, signal);
			if (!signal.aborted) {
				generation = result;
				preferredGenerationId = preference.generation_id;
			}
		}).catch(() => { /* The observation query reports scope errors in the main pane. */ });
		return () => request.abort();
	});
</script>

<svelte:head><title>Review · Pelagia</title></svelte:head>

{#snippet filters()}
	<WorkspaceRail title="Review" onclose={() => toggleRail('filters')}>
	<div class="filter-rail">
		<section class="rail-section"><h3>Browse</h3><p class="scope-label">ROIs</p></section>
		<section class="rail-section"><h3>Scope</h3>
		{#if generationId || runId}
			<p class="scope-label">{generationId ? 'Exact generation' : 'Processing run results'}</p>
			<a href={reviewHref()}>Back to project Production</a>
			{#if runId}<p><a href={`/projects/${encodeURIComponent(page.params.project ?? '')}/process?run=${encodeURIComponent(runId)}`}>Open processing run</a></p>{/if}
		{:else}
			<label>Production source
				<select value={assetId ?? ''} onchange={(event) => void goto(reviewHref('asset', event.currentTarget.value), { reset: false })}>
					<option value="">All Production sources</option>
					{#if assetId && !assets.some((asset) => asset.id === assetId)}<option value={assetId}>{sourceName ?? assetId}</option>{/if}
					{#each assets as asset (asset.id)}<option value={asset.id}>{asset.filename}</option>{/each}
				</select>
			</label>
			{#if nextAssetId}<button class="more" type="button" disabled={loadingAssets} onclick={() => void loadAssetPage(nextAssetId ?? undefined)}>Load more sources</button>{/if}
			{#if assetError}<p class="error" role="alert">{assetError}</p>{/if}
		{/if}
		</section>
		<hr />
		<h3 class="rail-heading">Filters</h3>
		<label>Search observations <input type="search" bind:value={search} maxlength="120" placeholder="Source, ROI index, ID or method" /></label>
		<label>Method
			<select bind:value={methodFilter}>
				<option value="">All methods</option>
				{#if methodFilter && !methods.includes(methodFilter)}<option value={methodFilter}>{methodFilter}</option>{/if}
				{#each methods as method}<option value={method}>{method}</option>{/each}
			</select>
		</label>
		<label>Sort <select aria-label="Sort observations" bind:value={sortOrder}><option value="recorded">Record order</option><option value="area">Largest area</option></select></label>
		<details class="provenance" open={viewMode === 'registry' || annotationState !== 'any' || Boolean(labelFilter)}>
			<summary>Annotation filters{labelFilter || annotationState !== 'any' ? ` · ${Number(Boolean(labelFilter)) + Number(annotationState !== 'any')} active` : ''}</summary>
			<label>Human annotation <select aria-label="Human annotation state" value={annotationState} onchange={(event) => {
				annotationState = event.currentTarget.value as typeof annotationState;
				if (annotationState === 'unannotated') labelFilter = '';
			}}><option value="any">Any</option><option value="annotated">Annotated</option><option value="unannotated">Unannotated</option></select></label>
			{#if viewMode !== 'registry'}
				<label>Human label <select aria-label="Filter by human label" bind:value={labelFilter} disabled={annotationState === 'unannotated'}><option value="">Any label</option>{#each labels as label (label.id)}<option value={label.id}>{label.display_name ?? label.name}{label.deprecated_at ? ' (deprecated)' : ''}</option>{/each}</select></label>
			{/if}
		</details>
		{#if viewMode === 'registry'}
			<ReviewTaxonomy {labels} activeId={labelFilter}
				onfilter={(id) => { if (id && annotationState === 'unannotated') annotationState = 'any'; labelFilter = id; }}
				onpick={mayAnnotate ? (id) => { stagedClassification = id; classificationOpen = true; } : undefined} />
		{/if}
		{#if search || methodFilter || labelFilter || annotationState !== 'any'}
			<button type="button" onclick={() => { search = ''; searchTerm = ''; methodFilter = ''; labelFilter = ''; annotationState = 'any'; }}>Clear filters</button>
		{/if}
		<FrozenObservationSelections {scope} {selectedIds} projectKey={page.params.project ?? ''} ready={!loading && !error && search.trim() === searchTerm}
			bind:open={frozenSelectionsOpen} bind:active={frozenSelection}
			onfocus={(id) => { focusObservation(id); inspectorOpen = true; if (window.matchMedia('(max-width: 900px)').matches) filterOpen = false; }} />
		{#if generation}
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
		{/if}
	</div>
	</WorkspaceRail>
{/snippet}

{#snippet classification()}
	<ReviewClassificationBar labels={activeLabels} target={selectedObservation ? observationTitle(selectedObservation) : null}
		targetLabel={selectedObservation?.current_annotation?.label_name ?? null} preferenceScope={classificationPreferenceScope}
		ready={Boolean(selectedObservation && !loading)} busy={annotationSaving} error={annotationSaveError} status={annotationSuccess}
		canPrevious={registryIndex > 0} canNext={(registryIndex + 1 < observations.length) || Boolean(nextCursor && !loadingMore)}
		bind:stagedLabel={stagedClassification} shortcutsEnabled={!viewerId}
		onassign={(id, advance) => void assignAnnotation(id, '', advance)}
		onprevious={() => void stepRegistry(-1)} onnext={() => void stepRegistry(1)} onclose={() => classificationOpen = false} />
{/snippet}

<section aria-labelledby="review-heading">
	<h1 id="review-heading" class="visually-hidden">Retained ROIs</h1>
	{#if workspace.project}
		<WorkbenchPanes mode="review" bind:filtersOpen={filterOpen} bind:inspectorOpen bind:lowerOpen={classificationOpen}
			{filters} {inspector} lower={viewMode === 'registry' && mayAnnotate ? classification : undefined}
			initialLowerHeight={152} minimumLowerHeight={115}>

			<div class="gallery-region" aria-label="Observation results">
				<div class="gallery-toolbar">
					<div><h2>{sourceName ?? (generationId ? 'Generation observations' : runId ? 'Run observations' : 'Project observations')}</h2><span class:preferred={generationKind === 'Preferred generation'} class="status">{generationKind}</span> {#if viewMode !== 'plot'}<span>· {observations.length} loaded</span>{/if}</div>
					<div class="view-toggle" aria-label="Review layout">{#each views as [mode, label] (mode)}<button type="button" aria-pressed={viewMode === mode} onclick={() => setViewMode(mode)}>{label}</button>{/each}</div>
					{#if selectedIds.size}<button type="button" aria-label="Clear observation selection" onclick={() => { saveSelection(new Set()); selectionAnchor = null; }}>{selectedIds.size} selected{hiddenSelectedCount ? ` · ${hiddenSelectedCount} hidden` : ''} ×</button>{/if}
					{#if !filterOpen}<button type="button" onclick={() => toggleRail('filters')}>Open filters</button>{/if}
					{#if !inspectorOpen}<button type="button" onclick={() => toggleRail('inspector')}>Open inspector</button>{/if}
					{#if viewMode === 'registry' && mayAnnotate && !classificationOpen}<button type="button" onclick={() => classificationOpen = true}>Open classification</button>{/if}
					{#if exportGenerationId && !loading && !error}
						{@const target = exportGenerationId}
						<a href={exportHref(target)} onclick={() => carryExportSelection(target)}>
							{selectedIds.size ? `Export ${selectedIds.size} selected` : generationId ? 'Export geometry' : 'Export focused generation'}
						</a>
					{:else if selectedIds.size && !loading && !error}
						<span class="scope-label">Freeze selected in Filters to export across generations.</span>
					{/if}
					<button type="button" onclick={() => { plotRevision++; void reload(); }} disabled={loading}>Refresh</button>
				</div>
				{#if plotVisited}
					<div class="renderer" hidden={viewMode !== 'plot'}>
						<ReviewScatterPlot client={workspace.client} signal={workspace.signal} {scope} active={viewMode === 'plot'} refresh={plotRevision}
							{selectedIds} focusedId={selectedObservationId} onfocus={focusObservation} oninspect={openImageViewer}
							onselect={(id) => changeSelection(id, 'toggle')} onbrush={addPlottedSelection} />
					</div>
				{/if}
				{#if viewMode !== 'plot'}
				{#if error}
					<p class="notice error" role="alert">{error}</p>
				{:else if loading}
					<p class="notice" role="status">Loading observations…</p>
				{:else if observations.length === 0}
					<p class="empty">{searchTerm || methodFilter || labelFilter || annotationState !== 'any' ? 'No observations match these filters.' : generationId || runId ? 'This scope has no published observations.' : 'No preferred observations in this scope. Open an exact generation from Process to inspect historical results.'}</p>
				{:else if viewMode === 'gallery'}
					<div class="renderer">
						<ObservationGallery observations={observations} client={workspace.client} signal={workspace.signal} showSources={!generationId && !assetId}
							focusedId={selectedObservationId} {selectedIds} inverted={workspace.invertImages}
							onfocus={focusObservation} onselect={changeSelection} oninspect={openImageViewer} />
					</div>
				{:else if viewMode === 'registry'}
					<div class="registry-toolbar">
						<div class="view-toggle" aria-label="Registry layout">
							<button type="button" aria-pressed={registryLayout === 'images'} onclick={() => setRegistryLayout('images')}>Images</button>
							<button type="button" aria-pressed={registryLayout === 'list'} onclick={() => setRegistryLayout('list')}>List</button>
						</div>
						{#if mayAnnotate && selectedObservation && registryLayout === 'images'}
							<button type="button" onclick={() => void openAnnotation(selectedObservation!.id)}>Edit focused annotation</button>
						{/if}
					</div>
					<div class="renderer">
						{#if registryLayout === 'images'}
							<ObservationGallery {observations} client={workspace.client} signal={workspace.signal} showSources={!generationId && !assetId} showAnnotations
								focusedId={selectedObservationId} {selectedIds} inverted={workspace.invertImages}
								onfocus={focusObservation} onselect={changeSelection} oninspect={openImageViewer} />
						{:else}
					<ReviewRegistry {observations} {selectedIds} focusedId={selectedObservationId} {mayAnnotate} client={workspace.client} signal={workspace.signal} inverted={workspace.invertImages}
						onfocus={focusObservation} onselect={changeSelection}
							onopen={openImageViewer} onannotate={openAnnotation} />
						{/if}
					</div>
				{:else}
					<div class="renderer">
						<ObservationTable {observations} client={workspace.client} signal={workspace.signal} {selectedIds}
							focusedId={selectedObservationId} inverted={workspace.invertImages}
							onfocus={focusObservation} onselect={changeSelection} oninspect={openImageViewer} />
					</div>
				{/if}
				{#if nextCursor}
					<div class="paging">
						{#if pageError}<p class="error" role="alert">{pageError}</p>{/if}
						<button type="button" onclick={loadMore} disabled={loadingMore}>{loadingMore ? 'Loading…' : 'Load more observations'}</button>
					</div>
				{/if}
				{/if}
			</div>

		</WorkbenchPanes>
	{/if}
</section>

{#snippet inspector()}
	<div class="inspector" aria-label="Selected observation" role="complementary">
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
			{#if selectedIds.size}<details class="selection-summary"><summary>{selectedIds.size} selected</summary><p>Focus and selection are independent. {hiddenSelectedCount} selected {hiddenSelectedCount === 1 ? 'ROI is' : 'ROIs are'} outside the loaded results.</p></details>{/if}
			<dl>
				{#if selectedObservation.roi_index != null}<div><dt>ROI index</dt><dd>{selectedObservation.roi_index}</dd></div>{/if}
				{#if selectedObservation.image_width && selectedObservation.image_height}<div><dt>Crop (px)</dt><dd>{selectedObservation.image_width} × {selectedObservation.image_height}</dd></div>{/if}
				<div><dt>Source</dt><dd>{selectedObservation.asset_filename}</dd></div>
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
					<div><dt>Generation</dt><dd><a href={reviewHref('generation', selectedObservation.generation_id)}>{selectedObservation.generation_id}</a></dd></div>
				</dl>
			</details>
			<section class="annotation-panel" aria-labelledby="annotation-heading">
				<h3 id="annotation-heading" tabindex="-1">Human annotation</h3>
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
							<label>Label <select aria-label="Label" bind:value={chosenLabelId} required>{#each activeLabels as label}<option value={label.id}>{label.display_name ?? label.name}</option>{/each}</select></label>
							<label>Notes <textarea bind:value={annotationNotes} maxlength="4000"></textarea></label>
							<button disabled={annotationSaving || !chosenLabelId}>{annotationSaving ? 'Saving…' : 'Record label'}</button>
							{#if annotationSaveError}<p class="error" role="alert">{annotationSaveError}</p>{/if}
						</form>
						<details class="provenance" bind:open={labelEditorOpen}>
							<summary>Add project label</summary>
							<form class="annotation-form" onsubmit={(event) => { event.preventDefault(); void createLabel(); }}>
								<label>New label name <input bind:value={newLabelName} maxlength="120" required /></label>
								<button disabled={creatingLabel || !newLabelName.trim()}>{creatingLabel ? 'Creating…' : 'Create label'}</button>
								{#if labelError}<p class="error" role="alert">{labelError}</p>{/if}
							</form>
						</details>
					{/if}
				{/if}
			</section>
		{:else if focusError}
			<p class="notice error" role="alert">{focusError}</p>
		{:else if selectedObservationId}
			<p class="empty" role="status">Loading focused observation…</p>
		{:else}
			<p class="empty">Select an observation to inspect its exact identifiers and geometry.</p>
		{/if}
	</div>
{/snippet}

{#if viewerObservation}
	<ScientificImageViewer observationId={viewerObservation.id} roiIndex={viewerObservation.roi_index} loadImage={loadViewerImage} onclose={() => viewerId = null}
		previous={viewerIndex > 0 ? () => stepViewer(-1) : undefined}
		next={viewerIndex >= 0 && viewerIndex < observations.length - 1 ? () => stepViewer(1) : undefined}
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
	.gallery-toolbar, .pane-heading, .inspector-actions { display: flex; align-items: center; gap: .5rem; }
	.pane-heading { justify-content: space-between; }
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
	.error { color: var(--wb-bad); }
	.filter-rail, .inspector { min-width: 0; padding: .65rem .8rem; }
	.pane-heading { margin-bottom: .65rem; }
	.pane-heading button { width: var(--wb-control-compact); padding: 0; font-size: 1.05rem; }
	hr, .provenance { border: 0; border-top: 1px solid var(--wb-divider); margin: .65rem 0; }
	.provenance { padding-top: .55rem; }
	.provenance > button { margin-top: .6rem; }
	summary { font-weight: 700; cursor: pointer; }
	label { display: grid; gap: .25rem; color: var(--wb-text-secondary); font-size: var(--wb-font-small); }
	label :is(input, select) { width: 100%; min-width: 0; }
	.filter-rail label + label, .filter-rail label + button { margin-top: .55rem; }
	.scope-label, .empty { margin-top: .65rem; color: var(--wb-text-secondary); font-size: var(--wb-font-small); }
	.more { margin-top: .55rem; }
	.gallery-region { display: flex; flex-direction: column; height: 100%; min-width: 0; min-height: 0; overflow: hidden; background: var(--wb-bg); }
	.gallery-toolbar { flex-wrap: wrap; padding: .4rem .65rem; border-bottom: 1px solid var(--wb-divider); background: var(--wb-surface); font-size: var(--wb-font-small); }
	.registry-toolbar { display: flex; flex-wrap: wrap; justify-content: space-between; gap: .35rem; padding: .35rem .65rem; border-bottom: 1px solid var(--wb-divider); background: var(--wb-surface-subtle); }
	.gallery-toolbar > div:first-child { margin-right: auto; min-width: 0; overflow-wrap: anywhere; }
	.view-toggle { display: flex; gap: .2rem; }
	.renderer { flex: 1; min-height: 0; display: grid; grid-template: minmax(0, 1fr) / minmax(0, 1fr); }
	.renderer[hidden] { display: none; }
	.gallery-region > .empty { margin: .65rem; }
	.paging { display: grid; justify-items: center; gap: .35rem; padding: .45rem; border-top: 1px solid var(--wb-divider); }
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
</style>
