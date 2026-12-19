<script lang="ts">
	import { newRequestId } from '@pelagia/desktop-ui/request-id';
	import { appPath } from '#lib/app-path';
	import { selectionRange } from '#lib/workbench/selection';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { onDestroy, onMount, tick, untrack } from 'svelte';
	import { PelagiaApiError, type PelagiaClient, type Schema } from '@pelagia/api-client';
	import { getWorkspace } from '#lib/workspace.svelte';
	import { reviewSelection, saveReviewSelection } from '#lib/review/observationSelection';
	import ScientificImageViewer from '../../../../lib/imaging/ScientificImageViewer.svelte';
	import ObservationGallery from '../../../../lib/review/ObservationGallery.svelte';
	import PixelScaleBar from '../../../../lib/review/PixelScaleBar.svelte';
	import OrderControl from '../../../../lib/workbench/OrderControl.svelte';
	import ObservationTable from '../../../../lib/review/ObservationTable.svelte';
	import ReviewClassificationBar from '../../../../lib/review/ReviewClassificationBar.svelte';
	import PlotFilters from '../../../../lib/review/PlotFilters.svelte';
	import { rangesForPlots, type PlotDefinition } from '../../../../lib/review/plotFilters';
	import GeometryRange from '../../../../lib/review/GeometryRange.svelte';
	import { geometryFields, geometryPlotRanges, geometryRangeLabel, type GeometryDomains, type GeometryRanges } from '../../../../lib/review/geometryFilters';
	import ReviewTaxonomy from '../../../../lib/review/ReviewTaxonomy.svelte';
	import ProductionPreference from '../../../../lib/review/ProductionPreference.svelte';
	import CollectionPicker from '../../../../lib/collections/CollectionPicker.svelte';
	import CollectionManager from '../../../../lib/collections/CollectionManager.svelte';
	import ObservationCollections from '../../../../lib/collections/ObservationCollections.svelte';
	import ControlledTagChips from '../../../../lib/review/ControlledTagChips.svelte';
	import SelectionActions from '../../../../lib/review/SelectionActions.svelte';
	import ProjectFinalization from '../../../../lib/review/ProjectFinalization.svelte';
	import { reviewQuerySession, saveReviewQuerySession } from '../../../../lib/review/querySession';
	import { explicitSelectionScope, freezePopulation } from '../../../../lib/review/freezePopulation';
	import type { VocabularyConcept, VocabularyRevision } from '../../../../lib/review/vocabulary';
	import FocusedReviewActions from '../../../../lib/review/FocusedReviewActions.svelte';
	import ModelEvidencePanel, { type ModelEvidence } from '../../../../lib/review/ModelEvidencePanel.svelte';
	import WorkbenchPanes from '../../../../lib/workbench/WorkbenchPanes.svelte';
	import WorkspaceRail from '../../../../lib/workbench/WorkspaceRail.svelte';
	import HelpChip from '../../../../lib/help/HelpChip.svelte';

	type Asset = Schema['AssetSummary'];
	type Generation = Schema['Generation'];
	type Observation = Schema['ObservationQueryItem'] & { model_evidence?: ModelEvidence | null };
	type Label = Schema['Label'];
	type Annotation = Schema['ObservationAnnotation'] & { label_snapshot?: Record<string, unknown> | null };
	type View = 'gallery' | 'table' | 'plot' | 'registry';
	type ObservationPopulation = 'retained' | 'production';
	type ReviewModelSource = { id: string; model_ref: string; model_fingerprint_sha256?: string | null; model_task: string; latest_evidence_at: string | null; observation_count: number | null; run_count: number };
	type ReviewScope = Schema['ObservationScope'] & { inference_run_id?: string | null; model_source_id?: string | null };

	const workspace = getWorkspace();
	let generation = $state<Generation | null>(null);
	let assets = $state<Asset[]>([]);
	let nextAssetId = $state<string | null>(null);
	let loadingAssets = $state(false);
	let assetError = $state('');
	let preferredGenerationId = $state<string | null>(null);
	let observations = $state<Observation[]>([]);
	let nextCursor = $state<string | null>(null);
	let pageCursors = $state<(string | null)[]>([null]);
	let pageIndex = $state(0);
	let pageSize = $state<100 | 250>(100);
	let matchingCount = $state<number | null>(null);
	let countStatus = $state('unknown');
	let resultsStatus = $state<string>('complete');
	let sortDirection = $state<'asc' | 'desc'>('asc');
	let randomSeed = $state(0);
	let plots = $state<PlotDefinition[]>([{ id: 'primary', x: 'area_px2', y: 'perimeter_px', xTransform: 'linear', yTransform: 'linear', bounds: null }]);
	let geometry = $state<GeometryRanges>({});
	let geometryDomains = $state<GeometryDomains>();
	let geometryLoading = $state(false);
	let geometryError = $state('');
	const geometryRanges = $derived(geometryPlotRanges(geometry));
	let methods = $state<string[]>([]);
	let inferenceRunsError = $state('');
	let modelSources = $state<ReviewModelSource[]>([]);
	let inferenceCatalogRevision = $state(0);
	let selectedObservationId = $state<string | null>(null);
	let offPageObservation = $state<Observation | null>(null);
	let focusError = $state('');
	let loading = $state(false);
	let error = $state<string | null>(null);
	let requestNumber = 0;
	let imageUrl = $state<string | null>(null);
	let imageLoading = $state(false);
	let imageError = $state<string | null>(null);
	let labels = $state<Label[]>([]);
	let vocabularyConcepts = $state<VocabularyConcept[]>([]);
	let descriptorChoices = $state<VocabularyConcept[]>([]);
	const descriptorConcepts = $derived([...vocabularyConcepts.filter((concept) => concept.kind === 'taxonomy'), ...descriptorChoices]);
	let vocabularyError = $state('');
	let descriptorCatalogError = $state('');
	let projectConfigurationRevision = $state(0);
	let collectionActionsOpen = $state(false);
	let collectionActionsDialog = $state<HTMLDialogElement>();
	async function openCollectionActions(): Promise<void> { collectionActionsOpen = true; await tick(); collectionActionsDialog?.showModal(); }
	let taxonomyFacets = $state<{ label_id: string; verified_count: number; unverified_count: number; ml_count: number }[]>([]);
	let taxonomyCountStatus = $state('exact');
	let matchingSelectionBusy = $state(false);
	let matchingSelectionError = $state('');
	let previousActiveJobs = $state<number | null>(null);
	let jobRefreshPending = $state(false);
	let classificationAutoAdvance = $state(true);
	let finalizationControl = $state<{ showProjectAction: () => Promise<void> } | null>(null);
	let lifecycleState = $state('');
	let finalizationStatus = $state<string>();
	let exporting = $state(false);
	let exportError = $state('');
	const vocabularyHref = $derived(appPath(`/projects/${encodeURIComponent(page.params.project ?? '')}/review?project_settings=vocabulary`));
	const activeLabels = $derived(labels.filter((label) => !label.deprecated_at));
	let annotations = $state<Annotation[]>([]);
	let annotationsLoading = $state(false);
	let annotationError = $state<string | null>(null);
	let chosenLabelId = $state('');
	let annotationSaving = $state(false);
	let annotationSaveError = $state('');
	let annotationSuccess = $state('');
	let focusedEvidence = $state<ModelEvidence | null>(null);
	let evidenceLoading = $state(false);
	let evidenceError = $state('');
	let annotationHistoryFor = $state<string | null>(null);
	let annotationHistoryRevision = $state(0);
	let newLabelName = $state('');
	let labelEditorOpen = $state(false);
	let creatingLabel = $state(false);
	let labelError = $state('');
	let verification = $state<Schema['PayloadVerificationReport'] | null>(null);
	let verificationError = $state('');
	let verifying = $state(false);
	const views = [['gallery', 'Gallery'], ['table', 'Table'], ['plot', 'Plot'], ['registry', 'Annotate']] as const;
	let viewMode = $state<View>('gallery');
	let sidebarTab = $state<'labels' | 'filters' | 'ml' | 'source'>('labels');
	let stagedClassification = $state('');
	let plotVisited = $state(false);
	let plotRevision = $state(0);
	let methodFilter = $state('');
	let methodTerm = $state('');
	let lastQuery: { client: PelagiaClient; key: string } | null = null;
	let search = $state('');
	let searchTerm = $state('');
	let sortOrder = $state<Schema['ObservationQuery']['sort']>('recorded');
	let reviewState = $state<Schema['ObservationScope']['review_state']>('any');
	let evidenceState = $state<Schema['ObservationScope']['evidence_state']>('any');
	let confidenceMin = $state<number | undefined>(undefined), confidenceMax = $state<number | undefined>(undefined);
	let prototypeMin = $state<number | undefined>(undefined), prototypeMax = $state<number | undefined>(undefined);
	let evidenceDisagreement = $state(false);
	let tagFilterIds = $state<string[]>([]), tagFilterMode = $state<'any' | 'all' | 'none'>('any');
	let analysisProducts = $state<import('../../../../lib/review/ProjectFinalization.svelte').AnalysisProduct[]>([]);
	let analysisProductId = $state('');
	let clusterFilter = $state<number | undefined>(undefined);
	const readyUmap = $derived(analysisProducts.find((product) => product.kind === 'embedding_umap_hdbscan' && product.status === 'ready'));
	const activeAnalysis = $derived(analysisProducts.find((product) => product.id === analysisProductId && product.status === 'ready'));
	let annotationState = $state<NonNullable<Schema['ObservationScope']['annotation_state']>>('any');
	let labelFilter = $state('');
	let collectionFilterId = $state(''), collectionFilterName = $state(''), collectionDraft = $state('');
	let focusedContext = $state<Observation | null>(null);
	let filterOpen = $state(true);
	let inspectorOpen = $state(true);
	let imageKind = $state<'roi' | 'mask'>('roi');
	let selectedIds = $state<ReadonlySet<string>>(new Set());
	let frozenSelection = $state<Schema['FrozenObservationSelection'] | null>(null);
	let selectionAnchor: string | null = null;
	let viewerId = $state<string | null>(null);
	let copied = $state(false);
	let copyError = $state(false);
	let labelPalette: { client: PelagiaClient; revision: number; pending: Promise<{ labels: Label[] }> } | null = null;
	let observationRequest: AbortController | null = null;
	let matchingSelectionRequest: AbortController | null = null;
	const viewPreferencesKey = 'pelagia.review.view.v1';
	const generationId = $derived(page.url.searchParams.get('generation'));
	const runId = $derived(generationId ? null : page.url.searchParams.get('run'));
	const assetId = $derived(generationId || runId ? null : page.url.searchParams.get('asset'));
	const requestedObservationId = $derived(page.url.searchParams.get('observation_id'));
	const inferenceRunId = $derived(page.url.searchParams.get('inference_run'));
	const modelSourceId = $derived(page.url.searchParams.get('model_source'));
	// Review deliberately defaults to every completed retained generation. The API
	// retains its production default for backwards-compatible non-Review callers.
	const population = $derived<ObservationPopulation>(page.url.searchParams.get('population') === 'production' ? 'production' : 'retained');
	const inferenceScope = $derived<Omit<ReviewScope, 'inference_run_id'>>({
		generation_id: generationId, run_id: runId, asset_id: assetId, collection_id: collectionFilterId || null, search: searchTerm || null,
		method: methodTerm || null, annotation_state: annotationState, label_id: labelFilter || null,
		population, review_state: 'any', evidence_state: 'any', evidence_disagreement: false,
	});
	const querySettled = $derived(search.trim() === searchTerm && methodFilter.trim() === methodTerm);
	// Model choice is independent of execution history. Unpinned evidence is
	// resolved automatically for each ROI by the server.
	const effectiveInferenceRunId = $derived(inferenceRunId);
	const selectionKey = $derived(`${population}:${generationId ?? (runId ? `run:${runId}` : 'project')}`);
	const scope = $derived<ReviewScope>({ ...inferenceScope, model_source_id: modelSourceId, evidence_source_run_id: effectiveInferenceRunId, plot_filters: [...geometryRanges, ...(analysisProductId && !activeAnalysis ? [] : rangesForPlots(plots))], review_state: reviewState, evidence_state: evidenceState, confidence_min: confidenceMin ?? null, confidence_max: confidenceMax ?? null, prototype_similarity_min: prototypeMin ?? null, prototype_similarity_max: prototypeMax ?? null, evidence_disagreement: evidenceDisagreement, tag_ids_any: tagFilterMode === 'any' ? tagFilterIds : [], tag_ids_all: tagFilterMode === 'all' ? tagFilterIds : [], tag_ids_none: tagFilterMode === 'none' ? tagFilterIds : [], analysis_product_id: activeAnalysis?.id ?? null, analysis_cluster_labels: activeAnalysis && clusterFilter !== undefined ? [clusterFilter] : [] } as ReviewScope);
	const query = $derived<Schema['ObservationQuery']>({ ...scope, sort: sortOrder, direction: sortDirection, random_seed: randomSeed, limit: pageSize });

	const displayObservations = $derived(observations);
	const loadedObservation = $derived(observations.find((observation) => observation.id === selectedObservationId));
	const selectedObservation = $derived(loadedObservation ?? (offPageObservation?.id === selectedObservationId ? offPageObservation : null));
	const sourceName = $derived(assets.find((asset) => asset.id === (generation?.asset_id ?? assetId))?.filename
		?? ((generationId || assetId) ? observations[0]?.asset_filename : undefined));
	const generationKind = $derived(
		generationId ? (generation?.id && generation.id === preferredGenerationId ? 'Preferred generation' : 'Retained generation')
			: runId ? 'As of selected run'
				: population === 'production' ? 'Production-preferred generations' : 'All completed retained generations'
	);
	const currentAnnotation = $derived(annotations.find((annotation) => annotation.is_current) ?? null);
	const mayAnnotate = $derived(['editor', 'manager', 'admin'].includes(workspace.project?.role ?? ''));
	const mayVerify = $derived(workspace.canManageProject);
	const loadedSelection = $derived(observations.filter((item) => selectedIds.has(item.id)));
	const hiddenSelectedCount = $derived(selectedIds.size - loadedSelection.length);

	const viewerObservation = $derived(observations.find((observation) => observation.id === viewerId) ?? (offPageObservation?.id === viewerId ? offPageObservation : null));
	const viewerIndex = $derived(observations.findIndex((observation) => observation.id === viewerId));
	const registryIndex = $derived(observations.findIndex((observation) => observation.id === selectedObservationId));
	const classificationPreferenceScope = $derived(`${workspace.server}:${workspace.project?.id ?? ''}`);
	const classificationLabels = $derived.by(() => {
		const concepts = new Map(descriptorConcepts.filter((concept) => concept.kind === 'taxonomy').map((concept) => [concept.stable_concept_id, concept]));
		return activeLabels.map((label) => ({ ...label, searchText: label.stable_concept_id ? JSON.stringify(concepts.get(label.stable_concept_id)?.metadata ?? {}) : '' }));
	});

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
		const configurationChanged = (event: Event) => {
			if ((event as CustomEvent<{ projectId: string }>).detail?.projectId !== workspace.project?.id) return;
			labelPalette = null;
			projectConfigurationRevision++;
			annotationHistoryRevision++;
			plotRevision++;
			void reload();
		};
		window.addEventListener('pelagia:project-configuration-changed', configurationChanged);
		try {
			const view = localStorage.getItem(viewPreferencesKey);
			const saved = views.find(([mode]) => mode === view);
			if (saved) { viewMode = saved[0]; plotVisited = viewMode === 'plot'; }
		} catch { /* The workspace remains usable if preferences cannot be read. */ }
		return () => window.removeEventListener('pelagia:project-configuration-changed', configurationChanged);
	});

	function setViewMode(mode: View): void {
		viewMode = mode;
		if (mode === 'registry') sidebarTab = 'labels';
		if (mode === 'plot') plotVisited = true;
		try { localStorage.setItem(viewPreferencesKey, mode); } catch { /* Keep the in-session preference. */ }
	}

	function chooseAnalysis(id: string): void {
		if (id === analysisProductId) return;
		analysisProductId = id;
		clusterFilter = undefined;
		plots = plots.map((plot) => ({
			...plot, bounds: null,
			x: id ? 'analysis_component_1' : 'area_px2',
			y: id ? 'analysis_component_2' : 'perimeter_px',
			xTransform: 'linear', yTransform: 'linear'
		}));
	}

	function openUmap(): void {
		if (readyUmap && activeAnalysis?.kind !== 'embedding_umap_hdbscan') chooseAnalysis(readyUmap.id);
		setViewMode('plot');
	}

	function registryTileHasKeyboardFocus(): boolean {
		return document.activeElement?.id.startsWith('observation-tile-') ?? false;
	}

	async function revealRegistryFocus(id: string, moveKeyboard = false): Promise<void> {
		await tick();
		if (viewMode !== 'registry' || selectedObservationId !== id) return;
		const element = document.getElementById(`observation-tile-${id}`);
		if (moveKeyboard && registryTileHasKeyboardFocus()) element?.focus({ preventScroll: true });
		element?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
	}

	async function stepRegistry(offset: -1 | 1): Promise<void> {
		const index = registryIndex + offset;
		if (offset === 1 && index >= observations.length && nextCursor) {
			await goToPage(pageIndex + 1);
			if (observations[0]) focusObservation(observations[0].id);
		} else if (offset === -1 && index < 0 && pageIndex > 0) {
			await goToPage(pageIndex - 1);
			if (observations.length) focusObservation(observations[observations.length - 1].id);
		} else if (observations[index]) focusObservation(observations[index].id);
		if (selectedObservationId) await revealRegistryFocus(selectedObservationId, registryTileHasKeyboardFocus());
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
		void observationContext(id, signal).then((item) => {
			if (!signal.aborted) offPageObservation = item;
		}).catch((caught: unknown) => {
			if (!signal.aborted) focusError = message(caught);
		});
		return () => request.abort();
	});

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
		frozenSelection = null;
		saveSelection(next);
	}


	async function copyObservationId(id: string): Promise<void> {
		copyError = false;
		try { await navigator.clipboard.writeText(id); if (selectedObservationId === id) copied = true; }
		catch { if (selectedObservationId === id) copyError = true; }
	}

	function getLabelPalette(client: PelagiaClient, signal: AbortSignal) {
		if (labelPalette?.client !== client || labelPalette.revision !== inferenceCatalogRevision) {
			const pending = client.request<{ labels: Label[] }>('/v2/labels?include_deprecated=true', { signal });
			labelPalette = { client, revision: inferenceCatalogRevision, pending };
			void pending.catch(() => { if (labelPalette?.pending === pending) labelPalette = null; });
		}
		return labelPalette.pending;
	}

	$effect(() => {
		const client = workspace.client;
		const request = new AbortController(), signal = AbortSignal.any([workspace.signal, request.signal]);
		projectConfigurationRevision;
		labels = [];
		stagedClassification = '';
		annotationSuccess = '';
		if (client) void getLabelPalette(client, signal).then((result) => {
			if (!signal.aborted) labels = result.labels;
		}).catch(() => { /* The annotation editor reports a failed palette alongside history. */ });
		return () => request.abort();
	});

	$effect(() => {
		const observation = inspectorOpen ? selectedObservation : null, client = workspace.client;
		modelSourceId; effectiveInferenceRunId;
		const abort = new AbortController(), signal = AbortSignal.any([workspace.signal, abort.signal]);
		focusedContext = null; focusedEvidence = observation?.model_evidence ?? null; evidenceLoading = false; evidenceError = '';
		if (!observation || !client) return;
		evidenceLoading = true;
		void observationContext(observation.id, signal).then((result) => { if (!signal.aborted) { focusedEvidence = result.model_evidence ?? null; focusedContext = result; } }).catch((reason: unknown) => { if (!signal.aborted) evidenceError = message(reason); }).finally(() => { if (!signal.aborted) evidenceLoading = false; });
		return () => abort.abort();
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
		}).catch((caught: unknown) => {
			if (!stale && !scope.aborted && (caught as { name?: string }).name !== 'AbortError') annotationError = message(caught);
		}).finally(() => {
			if (!stale) annotationsLoading = false;
		});
		return () => { stale = true; request.abort(); };
	});

	async function assignAnnotation(labelId = chosenLabelId, notes = '', advance = false): Promise<void> {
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
					const current = await observationContext(observation.id, scope).catch(() => null);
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

	function historicalLabel(annotation: Annotation): string {
		const snapshot = annotation.label_snapshot;
		if (typeof snapshot?.display_name === 'string' && snapshot.display_name) return snapshot.display_name;
		if (typeof snapshot?.name === 'string') return snapshot.name;
		const label = labels.find((item) => item.id === annotation.label_id);
		return label?.display_name ?? label?.name ?? annotation.label_id;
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
			labelPalette = { client, revision: inferenceCatalogRevision, pending: Promise.resolve({ labels }) };
			chosenLabelId = label.id;
			newLabelName = '';
			labelEditorOpen = false;
		} catch (caught) {
			if (!signal.aborted) labelError = message(caught);
		} finally { creatingLabel = false; }
	}

	function reviewHref(parameter?: 'asset' | 'generation' | 'run', id?: string) {
		const query = new URLSearchParams();
		if (population === 'production') query.set('population', population);
		if (inferenceRunId) query.set('inference_run', inferenceRunId);
		if (modelSourceId) query.set('model_source', modelSourceId);
		if (parameter && id) query.set(parameter, id);
		return `${page.url.pathname}${query.size ? `?${query}` : ''}`;
	}

	function clearSourceScopeHref(): string {
		const query = new URLSearchParams(Array.from(page.url.searchParams.entries()));
		for (const key of ['asset', 'generation', 'run']) query.delete(key);
		return `${page.url.pathname}${query.size ? `?${query}` : ''}`;
	}

	function modelSourceHref(nextId: string): string {
		const query = new URLSearchParams(Array.from(page.url.searchParams.entries()));
		query.delete('inference_run');
		if (nextId) query.set('model_source', nextId); else query.delete('model_source');
		return `${page.url.pathname}${query.size ? `?${query}` : ''}`;
	}

	function observationContext(id: string, signal: AbortSignal): Promise<Observation> {
		const client = workspace.client;
		if (!client) return Promise.reject(new Error('Pelagia API is unavailable.'));
		const query = new URLSearchParams();
		if (effectiveInferenceRunId) query.set('inference_run_id', effectiveInferenceRunId);
		if (modelSourceId) query.set('model_source_id', modelSourceId);
		return client.request<Observation>(`/v2/observations/${encodeURIComponent(id)}/context${query.size ? `?${query}` : ''}`, { signal });
	}

	function resetFilters(): void {
		search = ''; searchTerm = ''; methodFilter = ''; methodTerm = ''; labelFilter = ''; annotationState = 'any'; reviewState = 'any'; evidenceState = 'any'; confidenceMin = undefined; confidenceMax = undefined; prototypeMin = undefined; prototypeMax = undefined; evidenceDisagreement = false; tagFilterIds = []; clusterFilter = undefined; collectionFilterId = ''; collectionFilterName = ''; collectionDraft = ''; plots = plots.map((plot) => ({ ...plot, bounds: null }));
		geometry = {};
		const url = new URL(page.url.href); for (const key of ['collection_id', 'model_source', 'inference_run']) url.searchParams.delete(key);
		void goto(`${url.pathname}${url.search}`, { reset: false });
	}

	async function exportPopulation(): Promise<void> {
		const client = workspace.client, signal = workspace.signal;
		if (!client || exporting || (!selectedIds.size && !frozenSelection)) return;
		exporting = true; exportError = '';
		try {
			const target = frozenSelection ?? await freezePopulation(client, { ...explicitSelectionScope(scope), request_id: newRequestId(), observation_ids: [...selectedIds], exclude_ids: [] }, signal);
			if (!signal.aborted) await goto(appPath(`/projects/${encodeURIComponent(page.params.project ?? '')}/export?selection=${target.id}`));
		} catch (reason) { if (!signal.aborted) exportError = message(reason); }
		finally { if (!signal.aborted) exporting = false; }
	}

	function populationHref(next: ObservationPopulation): string {
		const params = new URLSearchParams(); if (next === 'production') params.set('population', next); if (modelSourceId) params.set('model_source', modelSourceId); return `${page.url.pathname}${params.size ? `?${params}` : ''}`;
	}


	async function selectAllMatching(): Promise<void> {
		const client = workspace.client;
		if (!client || matchingSelectionBusy || loading || !querySettled) return;
		matchingSelectionRequest?.abort();
		const request = new AbortController();
		matchingSelectionRequest = request;
		const signal = AbortSignal.any([workspace.signal, request.signal]);
		matchingSelectionBusy = true; matchingSelectionError = '';
		try {
			const selection = await freezePopulation(client, { ...scope, request_id: newRequestId(), observation_ids: null, exclude_ids: [] }, signal);
			if (signal.aborted || client !== workspace.client) return;
			saveSelection(new Set()); frozenSelection = selection; selectionAnchor = null;
		} catch (reason) {
			if (!signal.aborted && client === workspace.client) matchingSelectionError = message(reason);
		} finally {
			if (matchingSelectionRequest === request) matchingSelectionRequest = null;
			if (!signal.aborted && client === workspace.client) matchingSelectionBusy = false;
		}
	}

	async function loadAssetPage(afterId?: string, requestedPopulation: ObservationPopulation = population): Promise<void> {
		const client = workspace.client;
		const signal = workspace.signal;
		if (!client || loadingAssets) return;
		loadingAssets = true;
		assetError = '';
		try {
			const result = requestedPopulation === 'production'
				? await client.preferredAssets(afterId, signal)
				: await client.assets(afterId, signal);
			if (signal.aborted || requestedPopulation !== population) return;
			assets = afterId ? [...assets, ...result.assets] : result.assets;
			nextAssetId = result.next_after_id;
		} catch (caught) {
			if (!signal.aborted) assetError = message(caught);
		} finally {
			if (!signal.aborted) loadingAssets = false;
		}
	}

	async function reload(requested: Schema['ObservationQuery'] = { ...query, cursor: pageCursors[pageIndex] ?? undefined }, previousFocus = selectedObservationId): Promise<void> {
		const client = workspace.client;
		if (!client || !workspace.project) return;
		observationRequest?.abort();
		observationRequest = new AbortController();
		const signal = AbortSignal.any([workspace.signal, observationRequest.signal]);
		const currentRequest = ++requestNumber;
		const requestedFocus = requestedObservationId ?? previousFocus;
		selectedObservationId = requestedFocus;
		offPageObservation = null;
		loading = true;
		error = null;
		viewerId = null;
		selectionAnchor = null;
		observations = [];
		nextCursor = null;
		resultsStatus = 'complete';
		try {
			const result = await client.queryObservations(requested, signal);
			if (signal.aborted) return;
			observations = result.observations;
			if (!requested.cursor) methods = result.methods;
			nextCursor = result.next_cursor;
			const summary = result;
			resultsStatus = summary.results_status ?? 'complete';
			if (!requested.cursor || summary.matching_count != null) {
				matchingCount = summary.matching_count ?? null;
				countStatus = summary.count_status ?? 'unknown';
			}
			selectedObservationId = observations.find((item) => item.id === requestedFocus)?.id ?? requestedFocus ?? observations[0]?.id ?? null;
		} catch (caught) {
			if (!signal.aborted) error = message(caught);
		} finally {
			if (currentRequest === requestNumber) loading = false;
		}
	}

	async function goToPage(index: number): Promise<void> {
		if (loading || index < 0 || index > pageIndex + 1) return;
		if (index === pageIndex + 1) {
			if (!nextCursor) return;
			pageCursors = [...pageCursors.slice(0, index), nextCursor];
		}
		pageIndex = index;
		await reload({ ...query, cursor: pageCursors[index] ?? undefined });
	}
	function changeSort(key: string, direction: 'asc' | 'desc'): void { sortOrder = key as typeof sortOrder; sortDirection = direction; }
	const orderOptions = [{ id: 'recorded', label: 'Record order' }, { id: 'image_area', label: 'ROI image size' }, { id: 'area', label: 'Mask area' }, { id: 'source', label: 'Source' }, { id: 'method', label: 'Method' }, { id: 'annotation', label: 'Human label' }, { id: 'ml_label', label: 'Classifier label' }, { id: 'ml_confidence', label: 'Classifier confidence' }, { id: 'prototype_similarity', label: 'Prototype similarity' }, { id: 'random', label: 'Random' }];
	async function chooseCollection(id: string | null, name = ''): Promise<void> {
		collectionFilterId = id ?? ''; collectionFilterName = name; collectionDraft = '';
		const url = new URL(page.url.href);
		if (id) url.searchParams.set('collection_id', id); else url.searchParams.delete('collection_id');
		await goto(`${url.pathname}${url.search}`, { replace: true, reset: false });
	}
	$effect(() => {
		const id = page.url.searchParams.get('collection_id');
		if (id) collectionFilterId = id;
	});

	$effect(() => {
		const source = workspace.client, id = collectionFilterId;
		if (!source || !id) return;
		const abort = new AbortController(), signal = AbortSignal.any([workspace.signal, abort.signal]);
		void source.request<{ name: string }>(`/v2/collections/${encodeURIComponent(id)}`, { signal }).then((item) => {
			if (!signal.aborted) collectionFilterName = item.name;
		}).catch(() => {});
		return () => abort.abort();
	});

	async function projectAssetAction(): Promise<void> {
		if (!finalizationControl) await tick();
		await finalizationControl?.showProjectAction();
	}
	$effect(() => {
		const client = workspace.client, project = page.params.project ?? '';
		if (!client) return;
		untrack(() => {
			const saved = reviewQuerySession(client, project);
			search = saved?.search ?? ''; searchTerm = search.trim(); methodFilter = saved?.method ?? ''; methodTerm = methodFilter.trim();
			sortOrder = saved?.sort ?? 'recorded'; sortDirection = saved?.direction ?? 'asc'; pageSize = saved?.pageSize ?? 100; randomSeed = saved?.seed ?? 0;
			collectionFilterId = page.url.searchParams.get('collection_id') ?? saved?.collectionId ?? ''; collectionFilterName = ''; collectionDraft = '';
			annotationState = saved?.annotationState ?? 'any'; labelFilter = saved?.labelId ?? ''; reviewState = saved?.reviewState ?? 'any'; evidenceState = saved?.evidenceState ?? 'any';
			confidenceMin = saved?.confidenceMin; confidenceMax = saved?.confidenceMax; prototypeMin = saved?.prototypeMin; prototypeMax = saved?.prototypeMax;
			evidenceDisagreement = saved?.disagreement ?? false; tagFilterIds = saved?.tagIds ?? []; tagFilterMode = saved?.tagMode ?? 'any';
			plots = saved?.plots ?? [{ id: 'primary', x: 'area_px2', y: 'perimeter_px', xTransform: 'linear', yTransform: 'linear', bounds: null }];
			geometry = saved?.geometry ?? {};
			analysisProductId = saved?.analysisProductId ?? ''; clusterFilter = saved?.cluster;
		});
	});
	$effect(() => {
		const client = workspace.client, project = page.params.project ?? '';
		if (client) saveReviewQuerySession(client, project, $state.snapshot({ search, method: methodFilter, sort: sortOrder, direction: sortDirection, pageSize, seed: randomSeed, annotationState, labelId: labelFilter, collectionId: collectionFilterId, reviewState, evidenceState, confidenceMin, confidenceMax, prototypeMin, prototypeMax, disagreement: evidenceDisagreement, tagIds: tagFilterIds, tagMode: tagFilterMode, plots, geometry, analysisProductId, cluster: clusterFilter }));
	});

	$effect(() => {
		const client = workspace.client;
		if (sidebarTab !== 'filters' || !filterOpen || !client) return;
		const request = new AbortController();
		const signal = AbortSignal.any([workspace.signal, request.signal]);
		const body = { population, generation_id: generationId, run_id: runId, asset_id: assetId, collection_id: collectionFilterId || null };
		geometryDomains = undefined;
		geometryLoading = true;
		geometryError = '';
		void client.request<GeometryDomains>('/v2/observations/geometry-bounds', { method: 'POST', signal, body: JSON.stringify(body) })
			.then((bounds) => { if (!signal.aborted) geometryDomains = bounds; })
			.catch(() => { if (!signal.aborted) geometryError = 'Slider limits unavailable. You can enter limits directly.'; })
			.finally(() => { if (!signal.aborted) geometryLoading = false; });
		return () => request.abort();
	});

	$effect(() => {
		const client = workspace.client;
		const requestedPopulation = population;
		assets = [];
		nextAssetId = null;
		loadingAssets = false;
		assetError = '';
		if (client) untrack(() => void loadAssetPage(undefined, requestedPopulation));
	});

	$effect(() => {
		const client = workspace.client;
		inferenceCatalogRevision;
		const abort = new AbortController(), signal = AbortSignal.any([workspace.signal, abort.signal]);
		modelSources = []; inferenceRunsError = '';
		if (client) void client.request<{ model_sources: ReviewModelSource[] }>('/v2/review/model-sources', { signal })
			.then((result) => { if (!signal.aborted) modelSources = result.model_sources; })
			.catch((reason) => { if (!signal.aborted) inferenceRunsError = message(reason); });
		return () => abort.abort();
	});

	$effect(() => {
		const client = workspace.client, requested = scope, mode = viewMode;
		projectConfigurationRevision;
		annotationHistoryRevision;
		const abort = new AbortController(), signal = AbortSignal.any([workspace.signal, abort.signal]);
		if (!client || mode !== 'registry') return;
		void client.request<{ facets: typeof taxonomyFacets; count_status: string }>('/v2/review/taxonomy-facets', { method: 'POST', signal, body: JSON.stringify(requested) }).then((result) => { if (!signal.aborted) { taxonomyFacets = result.facets; taxonomyCountStatus = result.count_status; } }).catch(() => { if (!signal.aborted) taxonomyFacets = []; });
		return () => abort.abort();
	});

	$effect(() => {
		const source = workspace.client, abort = new AbortController(), signal = AbortSignal.any([workspace.signal, abort.signal]);
		projectConfigurationRevision;
		inferenceCatalogRevision;
		vocabularyConcepts = []; vocabularyError = '';
		if (source) void source.request<VocabularyRevision[]>('/v2/vocabularies', { signal }).then(async (revisions) => {
			const published = revisions.filter((revision) => revision.state === 'published');
			const details = await Promise.all(published.map((revision) => source.request<VocabularyRevision>(`/v2/vocabularies/${revision.id}`, { signal })));
			if (!signal.aborted) vocabularyConcepts = details.flatMap((revision) => revision.concepts ?? []);
		}).catch((reason: unknown) => { if (!signal.aborted) vocabularyError = message(reason); });
		return () => abort.abort();
	});

	$effect(() => {
		const client = workspace.client;
		projectConfigurationRevision;
		inferenceCatalogRevision;
		const request = new AbortController(), signal = AbortSignal.any([workspace.signal, request.signal]);
		descriptorChoices = []; descriptorCatalogError = '';
		if (client) void client.request<{ concepts: VocabularyConcept[] }>('/v2/descriptors', { signal })
			.then((result) => { if (!signal.aborted) descriptorChoices = result.concepts; })
			.catch((reason) => { if (!signal.aborted) descriptorCatalogError = message(reason); });
		return () => request.abort();
	});

	$effect(() => {
		const client = workspace.client;
		selectedIds = client ? reviewSelection(client, selectionKey) ?? new Set() : new Set();
	});
	$effect(() => { workspace.client; matchingSelectionRequest?.abort(); matchingSelectionRequest = null; frozenSelection = null; matchingSelectionBusy = false; matchingSelectionError = ''; lifecycleState = ''; analysisProducts = []; collectionActionsOpen = false; collectionActionsDialog?.close(); });

	$effect(() => {
		const value = search.trim();
		const timer = window.setTimeout(() => searchTerm = value, 220);
		return () => window.clearTimeout(timer);
	});

	$effect(() => {
		const summary = workspace.jobSummary;
		if (workspace.jobStatus !== 'current' || !summary) { previousActiveJobs = null; return; }
		const active = summary.queued + summary.leased + summary.working + summary.paused;
		if (previousActiveJobs !== null && previousActiveJobs > 0 && active === 0) jobRefreshPending = true;
		previousActiveJobs = active;
	});

	$effect(() => {
		if (!jobRefreshPending || loading || annotationSaving || !querySettled) return;
		jobRefreshPending = false;
		// The shared queue footer only observes this browser's current workspace.
		// Cross-client annotation changes still appear on the next explicit query.
		inferenceCatalogRevision++;
		plotRevision++;
		void reload();
	});

	$effect(() => { const value = methodFilter.trim(); const timer = window.setTimeout(() => methodTerm = value, 220); return () => window.clearTimeout(timer); });

	$effect(() => {
		const requested = query;
		const client = workspace.client;
		const key = JSON.stringify(requested);
		if (!client || (lastQuery?.client === client && lastQuery.key === key)) return;
		lastQuery = { client, key };
		if (client) untrack(() => { pageIndex = 0; pageCursors = [null]; matchingCount = null; countStatus = 'unknown'; void reload(requested); });
	});

	$effect(() => {
		const id = requestedObservationId;
		if (!id) return;
		selectedObservationId = id;
		offPageObservation = null;
		inspectorOpen = true;
		setViewMode('registry');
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
			const preference = result.asset_id ? await client.productionPreference(result.asset_id, signal) : null;
			if (!signal.aborted) {
				generation = result;
				preferredGenerationId = preference?.generation_id ?? null;
			}
		}).catch(() => { /* The observation query reports scope errors in the main pane. */ });
		return () => request.abort();
	});
</script>

<svelte:head><title>Review · Pelagia</title></svelte:head>
{#snippet activeFilterChips()}
	{#if annotationState !== 'any' || reviewState !== 'any' || searchTerm || labelFilter || tagFilterIds.length || collectionFilterId || generationId || runId || assetId || population === 'production' || modelSourceId || inferenceRunId || evidenceState !== 'any' || confidenceMin !== undefined || confidenceMax !== undefined || prototypeMin !== undefined || prototypeMax !== undefined || evidenceDisagreement || methodTerm || analysisProductId || clusterFilter !== undefined || geometryRanges.length || plots.some((plot) => plot.bounds)}
	<div class="page-filter-chips" aria-label="Active filters">
		<div class="filter-chips">
			{#if annotationState !== 'any'}<button type="button" onclick={() => annotationState = 'any'}>Annotation: {annotationState === 'unannotated' ? 'Unlabeled' : 'Labeled'} ×</button>{/if}
			{#if reviewState !== 'any'}<button type="button" onclick={() => reviewState = 'any'}>Review: {reviewState.replaceAll('_', ' ')} ×</button>{/if}
			{#if searchTerm}<button type="button" onclick={() => { search = ''; searchTerm = ''; }}>Search ×</button>{/if}
			{#if labelFilter}<button type="button" onclick={() => labelFilter = ''}>Label: {labels.find((label) => label.id === labelFilter)?.display_name ?? labels.find((label) => label.id === labelFilter)?.name ?? labelFilter} ×</button>{/if}
			{#each tagFilterIds as id}<button type="button" onclick={() => tagFilterIds = tagFilterIds.filter((value) => value !== id)}>{descriptorConcepts.find((concept) => concept.id === id)?.display_name ?? descriptorConcepts.find((concept) => concept.id === id)?.name ?? id} ×</button>{/each}
			{#if collectionFilterId}<button type="button" onclick={() => void chooseCollection(null)}>Collection: {collectionFilterName || 'selected'} ×</button>{/if}
			{#if generationId}<a href={clearSourceScopeHref()}>Generation ×</a>{:else if runId}<a href={clearSourceScopeHref()}>Run ×</a>{:else if assetId}<a href={clearSourceScopeHref()}>Source: {sourceName ?? 'selected'} ×</a>{/if}
			{#if population === 'production'}<button type="button" onclick={() => void goto(populationHref('retained'), { reset: false })}>Production-preferred ×</button>{/if}
			{#if modelSourceId}<button type="button" onclick={() => void goto(modelSourceHref(''), { reset: false })}>Model selected ×</button>{/if}
			{#if inferenceRunId}<button type="button" onclick={() => void goto(modelSourceHref(modelSourceId ?? ''), { reset: false })}>Historical evidence ×</button>{/if}
			{#if evidenceState !== 'any'}<button type="button" onclick={() => evidenceState = 'any'}>Evidence: {evidenceState} ×</button>{/if}
			{#if confidenceMin !== undefined}<button type="button" onclick={() => confidenceMin = undefined}>Confidence ≥ {confidenceMin} ×</button>{/if}
			{#if confidenceMax !== undefined}<button type="button" onclick={() => confidenceMax = undefined}>Confidence ≤ {confidenceMax} ×</button>{/if}
			{#if prototypeMin !== undefined}<button type="button" onclick={() => prototypeMin = undefined}>Similarity ≥ {prototypeMin} ×</button>{/if}
			{#if prototypeMax !== undefined}<button type="button" onclick={() => prototypeMax = undefined}>Similarity ≤ {prototypeMax} ×</button>{/if}
			{#if evidenceDisagreement}<button type="button" onclick={() => evidenceDisagreement = false}>Classifier differs ×</button>{/if}
			{#if methodTerm}<button type="button" onclick={() => { methodFilter = ''; methodTerm = ''; }}>Method: {methodTerm} ×</button>{/if}
			{#if activeAnalysis}<button type="button" onclick={() => chooseAnalysis('')}>{activeAnalysis.kind === 'embedding_umap_hdbscan' ? 'UMAP / HDBSCAN' : 'Geometry PCA'} ×</button>{/if}
			{#if activeAnalysis && clusterFilter !== undefined}<button type="button" onclick={() => clusterFilter = undefined}>{clusterFilter === -1 ? 'HDBSCAN noise' : `HDBSCAN cluster ${clusterFilter + 1}`} ×</button>{/if}
			{#each geometryFields as field (field.key)}
				{@const range = geometry[field.key]}
				{#if range && (range.minimum !== undefined || range.maximum !== undefined)}
					<button type="button" onclick={() => geometry = { ...geometry, [field.key]: {} }}>{field.label} {geometryRangeLabel(range)} ×</button>
				{/if}
			{/each}
			{#if plots.some((plot) => plot.bounds)}<button type="button" onclick={() => plots = plots.map((plot) => ({ ...plot, bounds: null }))}>Plot bounds ×</button>{/if}
		</div>
		<button class="reset-filters" type="button" onclick={resetFilters}>Reset</button>
	</div>
	{/if}
{/snippet}
{#snippet filters()}
	<WorkspaceRail title="Review" fill onclose={() => toggleRail('filters')}>
	<div class="filter-rail filter-rail-tabs">
		<div class="rail-core">
		<section class="rail-section" aria-label="Annotation state">
			<div class="rail-heading">
				<div class="annotation-states">{#each [['any', 'All'], ['unannotated', 'Unlabeled'], ['annotated', 'Labeled']] as [value, label]}<button type="button" aria-pressed={annotationState === value} onclick={() => { annotationState = value as typeof annotationState; if (value === 'unannotated') labelFilter = ''; }}>{label}</button>{/each}</div>
				<HelpChip topic="annotation" label="Annotation help" />
			</div>
		</section>
		<select aria-label="Filter by review decision" bind:value={reviewState}><option value="any">All review states</option><option value="unreviewed">Unreviewed</option><option value="verified">Verified</option><option value="needs_review">Flagged</option><option value="rejected">Rejected</option></select>
		<input aria-label="Search observations" type="search" bind:value={search} maxlength="120" placeholder="Search ROIs" />
		<CollectionPicker client={workspace.client} signal={workspace.signal} bind:value={collectionDraft} allowCreate={false} label="Filter by ROI collection" onselect={(item) => void chooseCollection(item.id, item.name)} />
		{#if collectionFilterId}<div class="collection-filter"><span>{collectionFilterName || 'Selected collection'}</span><button type="button" aria-label="Clear collection filter" onclick={() => void chooseCollection(null)}>×</button></div>{/if}
		</div>

		<div class="rail-tabs" role="tablist" aria-label="Review filters">
			{#each [['labels', 'Labels'], ['filters', 'Filters'], ['ml', 'ML'], ['source', 'Source']] as [value, label]}
				<button type="button" role="tab" aria-selected={sidebarTab === value} onclick={() => sidebarTab = value as typeof sidebarTab}>{label}</button>
			{/each}
		</div>
		<div class="rail-tab-panel" role="tabpanel" aria-label={`${sidebarTab === 'ml' ? 'ML' : sidebarTab[0].toUpperCase() + sidebarTab.slice(1)} filters`}>
		{#if sidebarTab === 'labels'}
			{#if viewMode === 'registry'}
				<ReviewTaxonomy facets={taxonomyFacets} countStatus={taxonomyCountStatus} labels={classificationLabels} activeId={labelFilter}
					onfilter={(id) => { if (id && annotationState === 'unannotated') annotationState = 'any'; labelFilter = id; }}
					onpick={mayAnnotate ? (id) => { stagedClassification = id; } : undefined} />
			{:else}<label>Label<select aria-label="Filter by human label" bind:value={labelFilter} disabled={annotationState === 'unannotated'}><option value="">All labels</option>{#each labels as label (label.id)}<option value={label.id}>{label.display_name ?? label.name}{label.deprecated_at ? ' (deprecated)' : ''}</option>{/each}</select></label>{/if}
		{:else if sidebarTab === 'filters'}
			<section class="geometry-controls" aria-label="ROI geometry">
				<h3>ROI geometry</h3>
				{#if geometryLoading}<span role="status">Loading slider limits…</span>{:else if geometryError}<span role="status">{geometryError}</span>{/if}
				{#each geometryFields as field (field.key)}
					<GeometryRange {field} domain={geometryDomains?.[field.key]} range={geometry[field.key]}
						onchange={(range) => geometry = { ...geometry, [field.key]: range }} />
				{/each}
			</section>
			{#if descriptorConcepts.some((concept) => concept.kind !== 'taxonomy')}
			<label>Match<select aria-label="Descriptor matching" bind:value={tagFilterMode}><option value="any">Any selected</option><option value="all">All selected</option><option value="none">None selected</option></select></label>
			{#each [['target_tag', 'Target'], ['image_tag', 'Image']] as [kind, label]}<label>{label}<select aria-label={`Add ${label.toLowerCase()} descriptor filter`} value="" onchange={(event) => { const id = event.currentTarget.value; if (id && !tagFilterIds.includes(id)) tagFilterIds = [...tagFilterIds, id]; }}><option value="">Choose descriptor</option>{#each descriptorConcepts.filter((concept) => concept.kind === kind && concept.selectable && !concept.deprecated_at) as concept}<option value={concept.id}>{concept.display_name || concept.name}</option>{/each}</select></label>{/each}
			<div class="filter-chips">{#each tagFilterIds as id}<button type="button" onclick={() => tagFilterIds = tagFilterIds.filter((value) => value !== id)}>{descriptorConcepts.find((concept) => concept.id === id)?.name ?? id} ×</button>{/each}</div>
			{:else}<span class="scope-label">No project descriptors</span>{/if}
			{#if vocabularyError || descriptorCatalogError}<p role="alert">{vocabularyError || descriptorCatalogError}</p>{/if}
		{:else if sidebarTab === 'ml'}
			<div class="rail-heading"><strong>ML evidence</strong><HelpChip topic="ml-evidence" label="ML evidence help" /></div><label>Model<select aria-label="ML model source" value={modelSourceId ?? ''} onchange={(event) => void goto(modelSourceHref(event.currentTarget.value), { reset: false })}><option value="">Automatic</option>{#if modelSourceId && !modelSources.some((source) => source.id === modelSourceId)}<option value={modelSourceId}>Selected model</option>{/if}{#each modelSources as source (source.id)}<option value={source.id} title={source.model_fingerprint_sha256 ?? source.id}>{source.model_ref}{modelSources.some((other) => other.id !== source.id && other.model_ref === source.model_ref) ? ` · ${(source.model_fingerprint_sha256 ?? source.id).slice(0, 8)}` : ''}</option>{/each}</select></label>
			{#if inferenceRunId}<div class="filter-chips"><span>Historical run</span><button type="button" onclick={() => void goto(modelSourceHref(''), { reset: false })}>Use automatic evidence</button></div>{/if}
			{#if inferenceRunsError}<p class="error" role="alert">{inferenceRunsError}</p>{/if}
			<label>Coverage<select aria-label="Evidence coverage" bind:value={evidenceState}><option value="any">All ROIs</option><option value="with">With evidence</option><option value="without">Without evidence</option></select></label>
			<div class="range-fields"><label title="Probability from 0 to 1; 0.8 means 80% confidence.">Confidence ≥ (0–1)<input aria-label="Minimum confidence" type="number" min="0" max="1" step=".01" bind:value={confidenceMin} /></label><label title="Probability from 0 to 1; 0.8 means 80% confidence.">Confidence ≤ (0–1)<input aria-label="Maximum confidence" type="number" min="0" max="1" step=".01" bind:value={confidenceMax} /></label><label>Similarity ≥<input aria-label="Minimum prototype similarity" type="number" step=".01" bind:value={prototypeMin} /></label><label>Similarity ≤<input aria-label="Maximum prototype similarity" type="number" step=".01" bind:value={prototypeMax} /></label></div>
			<label class="check-filter"><input type="checkbox" bind:checked={evidenceDisagreement} /> Classifier differs from prototype</label>
		{:else}
			{#if generationId || runId}<p class="scope-label">{generationId ? 'Generation' : 'Processing run'}</p><a href={clearSourceScopeHref()}>All results</a>
			{:else}
				<fieldset class="population-scope"><legend>Results <HelpChip topic="production-results" label="Result scope help" /></legend><label title="Includes alternative generations of the same source targets"><input type="radio" name="observation-population" value="retained" checked={population === 'retained'} onchange={() => void goto(populationHref('retained'), { reset: false })} /> All completed retained results</label><label><input type="radio" name="observation-population" value="production" checked={population === 'production'} onchange={() => void goto(populationHref('production'), { reset: false })} /> Production-preferred results</label></fieldset>
				<label>Asset<select aria-label="Source asset" value={assetId ?? ''} onchange={(event) => void goto(reviewHref('asset', event.currentTarget.value), { reset: false })}><option value="">All sources</option>{#if assetId && !assets.some((asset) => asset.id === assetId)}<option value={assetId}>{sourceName ?? assetId}</option>{/if}{#each assets as asset (asset.id)}<option value={asset.id}>{asset.filename}</option>{/each}</select></label>
				{#if nextAssetId}<button class="more" type="button" disabled={loadingAssets} onclick={() => void loadAssetPage(nextAssetId ?? undefined)}>More sources</button>{/if}{#if assetError}<p class="error" role="alert">{assetError}</p>{/if}
			{/if}
			<label>Method<input aria-label="Method" list="review-method-suggestions" bind:value={methodFilter} placeholder="Any method" /></label><datalist id="review-method-suggestions">{#each methods as method}<option value={method}></option>{/each}</datalist>
			{#if generation}<section class="generation-details" aria-label="Generation details"><h3>Generation details</h3><dl><dt>Generation</dt><dd><code>{generation.id}</code></dd><dt>Run</dt><dd>{generation.processing_run_id ?? 'Imported ROIs'}</dd><dt>Completed</dt><dd>{generation.completed_at ? new Date(generation.completed_at).toLocaleString() : 'Pending'}</dd></dl>{#if generation.asset_id}<ProductionPreference client={workspace.client} signal={workspace.signal} assetId={generation.asset_id} generationId={generation.id} preferredId={preferredGenerationId} mayManage={mayVerify} ready={Boolean(generation.completed_at && (!generation.job_status || generation.job_status === 'succeeded'))} projectOpen={lifecycleState === 'open'} onpreferred={(id) => { preferredGenerationId = id; plotRevision++; if (population === 'production') void reload(); }} />{/if}{#if mayVerify && generation.completed_at}<button type="button" disabled={verifying} onclick={() => void verifyPayloads()}>{verifying ? 'Checking…' : 'Verify stored payloads'}</button>{#if verificationError}<p class="error" role="alert">{verificationError}</p>{/if}{#if verification?.generation_id === generation.id}<span role="status">{verification.present_count} present · {verification.missing_count} missing</span>{/if}{/if}</section>{/if}
		{/if}
		</div>
	</div>
	</WorkspaceRail>
{/snippet}

{#snippet classification()}
	<aside class="annotation-tray" aria-label="Annotation tools">
		<ReviewClassificationBar bind:autoAdvance={classificationAutoAdvance} labels={classificationLabels} target={selectedObservation ? observationTitle(selectedObservation) : null}
			targetLabel={selectedObservation?.current_annotation?.label_name ?? null} preferenceScope={classificationPreferenceScope}
			ready={Boolean(selectedObservation && !loading)} busy={annotationSaving} error={annotationSaveError} status={annotationSuccess}
			canPrevious={registryIndex > 0 || pageIndex > 0} canNext={(registryIndex + 1 < observations.length) || Boolean(nextCursor && !loading)}
			bind:stagedLabel={stagedClassification} shortcutsEnabled={!viewerId}
			onassign={(id, advance) => void assignAnnotation(id, '', advance)}
			onprevious={() => void stepRegistry(-1)} onnext={() => void stepRegistry(1)} />
		<SelectionActions client={workspace.client} signal={workspace.signal} {scope} {selectedIds} {frozenSelection} labels={activeLabels} concepts={descriptorConcepts} ready={!loading && !matchingSelectionBusy && !error && querySettled} onchanged={() => { annotationHistoryRevision++; plotRevision++; void reload(); }} />
	</aside>
{/snippet}

<section aria-labelledby="review-heading">
	<h1 id="review-heading" class="visually-hidden">Retained ROIs</h1>
	{#if workspace.project}
		<WorkbenchPanes mode="review" bind:filtersOpen={filterOpen} bind:inspectorOpen {filters} {inspector}>

			<div class="gallery-region" class:plot-view={viewMode === 'plot'} aria-label="Observation results">
				<div class="gallery-toolbar">
					<div class="results-summary"><h2>{sourceName ?? (generationId ? 'Generation ROIs' : runId ? 'Run ROIs' : population === 'production' ? 'Production ROIs' : 'ROIs')}</h2><span class:preferred={generationKind === 'Preferred generation'} class="status">{generationKind}</span> <span role="status">· {matchingCount === null ? 'Count unavailable' : `${matchingCount.toLocaleString()}${countStatus === 'exact' ? '' : '+'} matching ROIs`}</span></div>
					<div class="toolbar-group toolbar-layout"><div class="view-toggle" aria-label="Review view">{#each views as [mode, label] (mode)}<button type="button" aria-pressed={viewMode === mode} onclick={() => setViewMode(mode)}>{label}</button>{/each}</div>{#if viewMode !== 'table'}<OrderControl options={orderOptions} sort={sortOrder} direction={sortDirection} onchange={changeSort} />{/if}<button type="button" aria-label="Shuffle matching ROIs" title="Random order across all matching ROIs" onclick={() => { randomSeed = Math.floor(Math.random() * 2147483647); changeSort('random', 'asc'); }}>⤨</button>{#if sortOrder === 'random'}<label class="random-seed">Seed<input aria-label="Random seed" type="number" min="0" max="2147483647" step="1" bind:value={randomSeed} /></label>{/if}</div>
					<div class="toolbar-group toolbar-actions">
						<button type="button" disabled={loading || matchingSelectionBusy || Boolean(error) || !querySettled} title="Create an exact server-side selection from every current match." onclick={() => void selectAllMatching()}>{matchingSelectionBusy ? 'Selecting…' : 'Select all matching'}{matchingCount === null ? '' : ` (${matchingCount.toLocaleString()}${countStatus === 'exact' ? '' : '+'})`}</button>
						{#if mayAnnotate}<button type="button" onclick={() => void openCollectionActions()}>Collection actions</button>{/if}
						{#if readyUmap && viewMode !== 'plot'}<button type="button" onclick={openUmap}>UMAP / HDBSCAN</button>{/if}
						{#if mayVerify && lifecycleState}<button type="button" aria-label="Project lifecycle actions" onclick={() => void projectAssetAction()}>{lifecycleState === 'open' ? 'Finalize project' : 'Revert to Processing'}</button>{/if}
						{#if selectedIds.size || frozenSelection}<button type="button" aria-label="Clear observation selection" onclick={() => { saveSelection(new Set()); frozenSelection = null; selectionAnchor = null; }}>{selectedIds.size || frozenSelection?.member_count.toLocaleString()} selected ×</button><button type="button" disabled={loading || exporting || Boolean(error) || !querySettled} onclick={() => void exportPopulation()}>{exporting ? 'Preparing export…' : `Export ${(selectedIds.size || (frozenSelection?.member_count ?? 0)).toLocaleString()} selected`}</button>{/if}
						{#if !filterOpen}<button type="button" onclick={() => toggleRail('filters')}>Open filters</button>{/if}{#if !inspectorOpen}<button type="button" onclick={() => toggleRail('inspector')}>Open inspector</button>{/if}
					</div>
					{#if matchingSelectionError || exportError}<span class="toolbar-error" role="alert">{matchingSelectionError || exportError}</span>{/if}
				</div>
				{@render activeFilterChips()}
				{#if plotVisited}
					<div hidden={viewMode !== 'plot'} class="plot-strip"><PlotFilters {modelSources} {analysisProducts} {analysisProductId} {lifecycleState} {finalizationStatus} onanalysis={chooseAnalysis} bind:clusterFilter client={workspace.client} signal={workspace.signal} {scope} geometry={geometryRanges} active={viewMode === 'plot'} refresh={plotRevision} bind:plots onfocus={focusObservation} /></div>
				{/if}
				{#if resultsStatus === 'partial'}
					<p class="notice" role="status">{sortOrder === 'area' ? 'Showing a limited area search.' : 'Showing results from a limited evidence search.'} Narrow the scope or add a filter to get a complete page.</p>
				{/if}
				{#if error}
					<p class="notice error" role="alert">{error}</p>
				{:else if resultsStatus === 'timed_out'}
					<p class="notice" role="status">This search exceeded the time limit. Narrow the scope or add a filter.</p>
				{:else if loading}
					<p class="notice" role="status">Loading observations…</p>
				{:else if observations.length === 0 && resultsStatus === 'partial'}
					<p class="empty">{sortOrder === 'area' ? 'No matches in the area range checked.' : 'No matches in the evidence checked.'}</p>
				{:else if observations.length === 0}
					<p class="empty">{searchTerm || methodFilter || labelFilter || annotationState !== 'any' || evidenceState !== 'any' || confidenceMin !== undefined || confidenceMax !== undefined || prototypeMin !== undefined || prototypeMax !== undefined || evidenceDisagreement || activeAnalysis || geometryRanges.length || plots.some((plot) => plot.bounds) ? 'No observations match these filters.' : generationId || runId ? 'This scope has no published observations.' : population === 'production' ? 'No production-preferred observations in this scope. Choose All completed retained results to inspect completed historical generations.' : 'No completed retained observations in this scope.'}</p>
				{/if}
				{#if viewMode !== 'table'}
					<div class="renderer">
						<ObservationGallery observations={displayObservations} client={workspace.client} signal={workspace.signal} showSources={!generationId && !assetId} showAnnotations={viewMode === 'registry'} showImageSize={sortOrder === 'image_area'} {pagination}
							focusedId={selectedObservationId} {selectedIds} inverted={workspace.invertImages}
							onfocus={focusObservation} onselect={changeSelection} oninspect={openImageViewer} />
					</div>
				{:else}
					{#if !loading && !error && observations.length}
						<div class="renderer">
							<ObservationTable sort={sortOrder} direction={sortDirection} onsort={changeSort} observations={displayObservations} client={workspace.client} signal={workspace.signal} {selectedIds}
								focusedId={selectedObservationId} inverted={workspace.invertImages}
								onfocus={focusObservation} onselect={changeSelection} oninspect={openImageViewer} />
						</div>
					{/if}
					<div class="table-footer">{@render pagination()}</div>
				{/if}
				{#if viewMode === 'registry' && mayAnnotate}{@render classification()}{/if}
			</div>

		</WorkbenchPanes>
	{/if}
</section>

{#snippet pagination()}
	<nav class="paging" aria-label="Observation pages">
		<select aria-label="ROIs per page" bind:value={pageSize}><option value={100}>100 / page</option><option value={250}>250 / page</option></select>
		<button type="button" aria-label="Previous page" title="Previous page" disabled={loading || pageIndex === 0} onclick={() => void goToPage(pageIndex - 1)}>‹</button>
		<span>Page {pageIndex + 1} · {observations.length} shown</span>
		<button type="button" aria-label="Next page" title="Next page" disabled={loading || !nextCursor} onclick={() => void goToPage(pageIndex + 1)}>›</button>
	</nav>
{/snippet}

{#snippet inspector()}
	<div class="inspector" class:annotation-inspector={viewMode === 'registry'} aria-label="Selected observation" role="complementary">
		<div class="pane-heading"><h2>ROI inspector</h2><button type="button" aria-label="Close inspector" onclick={() => toggleRail('inspector')}>×</button></div>
		{#if selectedObservation}
			{#if imageLoading}
				<p class="empty" aria-live="polite">Loading immutable ROI preview…</p>
			{:else if imageError}
				<p class="notice error" role="alert">{imageError}</p>
			{:else if imageUrl}
				<div class="roi-preview"><img style:filter={imageKind === 'mask' ? 'brightness(255)' : workspace.invertImages ? 'invert(1)' : undefined} src={imageUrl} alt={`${imageKind === 'roi' ? 'ROI' : 'Mask'} preview for observation ${selectedObservation.id}`} />{#if imageKind === 'roi'}<PixelScaleBar sourceWidth={selectedObservation.image_width} sourceHeight={selectedObservation.image_height} />{/if}</div>
			{/if}
			<div class="inspector-actions">
				<div class="view-toggle" aria-label="Inspector image"><button type="button" aria-pressed={imageKind === 'roi'} onclick={() => imageKind = 'roi'}>ROI</button><button type="button" disabled={!selectedObservation.has_mask} title={!selectedObservation.has_mask ? 'No recorded mask is available.' : undefined} aria-pressed={imageKind === 'mask'} onclick={() => imageKind = 'mask'}>Mask</button></div>
				<button type="button" onclick={() => openImageViewer(selectedObservation!.id)}>Open image viewer</button>
			</div>
			{#if focusedEvidence}<ModelEvidencePanel evidence={focusedEvidence} />{:else if !evidenceLoading && !evidenceError}<section class="model-evidence-empty" aria-label="ML evidence"><h3>ML evidence</h3><p>{modelSourceId ? 'No recorded ML result for this model.' : 'No recorded ML result for this ROI.'}</p></section>{/if}
			{#if evidenceLoading}<p class="scope-label" role="status">Loading recorded evidence details…</p>{/if}{#if evidenceError}<p class="error" role="alert">{evidenceError}</p>{/if}
			{#if viewMode === 'registry' && mayAnnotate}
				<FocusedReviewActions client={workspace.client} signal={workspace.signal} observationId={selectedObservation.id} reviewStatus={selectedObservation.review_decision?.status} editable={mayAnnotate} mayVerify={mayAnnotate} ready={!loading && querySettled} onchanged={(id) => { annotationHistoryRevision++; plotRevision++; void reload(); }} onadvance={classificationAutoAdvance ? () => void stepRegistry(1) : undefined} />
			{/if}
			{#if selectedIds.size}<details class="selection-summary"><summary>{selectedIds.size} selected</summary><p>Focus and selection are independent. {hiddenSelectedCount} selected {hiddenSelectedCount === 1 ? 'ROI is' : 'ROIs are'} outside the loaded results.</p></details>{/if}
			<ObservationCollections client={workspace.client} signal={workspace.signal} observationId={selectedObservation.id} editable={mayAnnotate} onchanged={() => { if (collectionFilterId) void reload(); }} />
			{#if selectedObservation.origin_kind === 'imported_roi'}<section class="annotation-panel" aria-label="Imported ROI metadata"><h3>Imported ROI</h3><details><summary>Recorded import metadata</summary><pre>{JSON.stringify(focusedContext?.metadata ?? selectedObservation.metadata, null, 2)}</pre></details></section>{/if}
			<ControlledTagChips client={workspace.client} signal={workspace.signal} observationId={selectedObservation.id} concepts={descriptorConcepts} editable={mayAnnotate} settingsHref={vocabularyHref} onconcepts={(concepts) => descriptorChoices = concepts} onchanged={(tags) => { const current = observations.find((observation) => observation.id === selectedObservationId); if (current) current.tags = tags.map((tag) => ({ id: tag.concept_id, kind: tag.kind, name: tag.display_name || tag.name })); plotRevision++; if (tagFilterIds.length) { annotationHistoryRevision++; void reload(); } }} />
			<details class="annotation-panel"><summary id="annotation-heading" tabindex="-1">Annotation history</summary>
				{#if annotationsLoading}<p class="empty">Loading label history…</p>
				{:else if annotationError}<p class="notice error" role="alert">{annotationError}</p>
				{:else}
					{#if annotations.length}
						<ul class="annotation-history">
							{#each annotations as annotation (annotation.id)}
								<li>
									<div class="annotation-label"><strong>{historicalLabel(annotation)}</strong>{#if annotation.is_current}<span class="status preferred">Current</span>{/if}</div>
									<span>{annotation.actor_username} · <time datetime={annotation.created_at}>{new Date(annotation.created_at).toLocaleString()}</time> · {annotation.status}</span>
									{#if !annotation.label_snapshot}<p class="scope-label">Historical label spelling was not recorded; showing the current concept name.</p>{/if}
									{#if annotation.notes}<p>{annotation.notes}</p>{/if}
								</li>
							{/each}
						</ul>
					{:else}<p class="empty">No human annotation has been recorded.</p>{/if}
					{#if mayAnnotate}
						<form class="annotation-form" onsubmit={(event) => { event.preventDefault(); void assignAnnotation(); }}>
							<label>Label <select aria-label="Label" bind:value={chosenLabelId} required>{#each activeLabels as label}<option value={label.id}>{label.display_name ?? label.name}</option>{/each}</select></label>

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
			</details>
			<details class="provenance"><summary>Geometry and source</summary>
			<dl>
				{#if selectedObservation.roi_index != null}<div><dt>ROI index</dt><dd>{selectedObservation.roi_index}</dd></div>{/if}
				{#if selectedObservation.image_width && selectedObservation.image_height}<div><dt>Crop (px)</dt><dd>{selectedObservation.image_width} × {selectedObservation.image_height}</dd></div>{/if}
				<div><dt>Source</dt><dd>{selectedObservation.asset_filename}</dd></div>
				<div><dt>Method</dt><dd>{selectedObservation.refinement_method}</dd></div>
				<div><dt>{selectedObservation.origin_kind === 'imported_roi' ? 'Recorded box (px)' : 'Frame box (px)'}</dt><dd>x {selectedObservation.bbox_x}, y {selectedObservation.bbox_y}, w {selectedObservation.bbox_w}, h {selectedObservation.bbox_h}</dd></div>
				<div><dt>Area (px²)</dt><dd>{selectedObservation.area?.toLocaleString(undefined, { maximumFractionDigits: 2 }) ?? 'Not recorded'}</dd></div>
			</dl>
			<details class="provenance">
				<summary>Observation provenance</summary>
				<dl>
					<div><dt>Observation</dt><dd><code>{selectedObservation.id}</code> <button type="button" class="copy" aria-label="Copy observation UUID" onclick={() => void copyObservationId(selectedObservation!.id)}>Copy</button>{#if copied}<span role="status"> Copied</span>{/if}{#if copyError}<span role="alert"> Clipboard unavailable</span>{/if}</dd></div>
					<div><dt>Candidate</dt><dd><code>{selectedObservation.candidate_detection_id}</code></dd></div>
					<div><dt>Frame</dt><dd>{#if selectedObservation.frame_id}<code>{selectedObservation.frame_id}</code>{:else}Not recorded{/if}</dd></div>
					<div><dt>Generation</dt><dd><a href={reviewHref('generation', selectedObservation.generation_id)}>{selectedObservation.generation_id}</a></dd></div>
				</dl>
			</details>
			<p class="scope-label">Review decision: {selectedObservation.review_decision?.status?.replaceAll('_', ' ') ?? 'Unreviewed'}</p>

			</details>
		{:else if focusError}
			<p class="notice error" role="alert">{focusError}</p>
		{:else if selectedObservationId}
			<p class="empty" role="status">Loading focused observation…</p>
		{:else}
			<p class="empty">Select an observation to inspect its exact identifiers and geometry.</p>
		{/if}
	</div>
{/snippet}

<ProjectFinalization showSummary={false} projectName={workspace.project?.project_name} bind:this={finalizationControl} onstate={(state, status) => { lifecycleState = state; finalizationStatus = status; }} client={workspace.client} signal={workspace.signal} mayManage={mayVerify} onproducts={(products) => { analysisProducts = products; if (analysisProductId && !activeAnalysis) chooseAnalysis(''); }} onchanged={() => { plotRevision++; void reload(); }} />

{#if viewerObservation}
	<ScientificImageViewer observationId={viewerObservation.id} roiIndex={viewerObservation.roi_index} loadImage={loadViewerImage} onclose={() => viewerId = null}
		previous={viewerIndex > 0 ? () => stepViewer(-1) : undefined}
		next={viewerIndex >= 0 && viewerIndex < observations.length - 1 ? () => stepViewer(1) : undefined}
		inverted={workspace.invertImages} region={viewerObservation.bbox_in_crop ?? undefined} maskRendering={viewerObservation.has_mask ? 'binary' : 'none'} scientificContext={viewerObservation.origin_kind === 'imported_roi' ? 'Imported ROI image pixels; original source coordinates and calibration may be unknown.' : undefined} />
{/if}


<dialog class="collection-actions-dialog" bind:this={collectionActionsDialog} aria-labelledby="collection-actions-title" onclose={() => collectionActionsOpen = false}>
	<header><h2 id="collection-actions-title">Collection actions</h2><button type="button" aria-label="Close collection actions" onclick={() => collectionActionsDialog?.close()}>Close</button></header>
	{#if collectionActionsOpen}<CollectionManager client={workspace.client} signal={workspace.signal} selectionId={frozenSelection?.id ?? null} frozenCount={frozenSelection?.member_count ?? 0} {scope} {selectedIds} currentCollectionId={collectionFilterId || null} editable={mayAnnotate} ready={!loading && !error && querySettled} onselection={(id) => { collectionActionsDialog?.close(); void chooseCollection(id); }} onchanged={() => { plotRevision++; void reload(); }} />{/if}
</dialog>

<style>
	.filter-rail-tabs .rail-core > :is(input, select) { width: 100%; min-width: 0; min-height: var(--wb-control-compact); padding-block: .15rem; }
	.filter-rail-tabs .annotation-states { flex: 1; }
	.geometry-controls { display: grid; gap: .35rem; }
	.geometry-controls h3 { margin: 0; font-size: var(--wb-font-small); }
	.geometry-controls > span { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }
	.annotation-tray { flex: 0 0 auto; min-width: 0; max-height: 46dvh; overflow: auto; background: var(--wb-surface); border-top: 1px solid var(--wb-divider-strong); }
	.rail-heading { display:flex; align-items:center; justify-content:space-between; gap:.35rem; }.rail-heading strong { font-size:var(--wb-font-small); }.annotation-states { display: flex; gap: 0; }.annotation-states button { flex: 1; min-width: 0; padding: .3rem .2rem; min-height: var(--wb-control-compact); font-size: var(--wb-font-caption); color: var(--wb-text); background: var(--wb-surface); border-color: var(--wb-divider-strong); border-radius: 0; }.annotation-states button[aria-pressed='true'] { color: var(--wb-accent-strong); background: var(--wb-accent-soft); }.filter-rail-tabs { box-sizing: border-box; height: 100%; min-height: 0; display: flex; flex-direction: column; gap: .55rem; }.rail-core { display: grid; gap: .3rem; flex: 0 0 auto; }.page-filter-chips { display: flex; align-items: center; justify-content: center; gap: .35rem; min-height: 0; padding: .3rem .65rem; border-bottom: 1px solid var(--wb-divider); background: var(--wb-surface-subtle); }.page-filter-chips .filter-chips { justify-content: center; max-height: 3.2rem; overflow: auto; margin: 0; }.reset-filters { flex: 0 0 auto; font-size: var(--wb-font-caption); min-height: var(--wb-control-compact); }.rail-tabs { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: .2rem; }.rail-tabs button { min-width: 0; padding-inline: .2rem; font-size: var(--wb-font-caption); }.rail-tab-panel { min-height: 0; flex: 1 1 auto; display: flex; flex-direction: column; gap: .55rem; overflow: auto; padding: .1rem .05rem .5rem; }.rail-tab-panel :global(.taxonomy) { flex: 1; min-height: 0; margin: 0; border: 0; }.generation-details { padding-top: .55rem; border-top: 1px solid var(--wb-divider); }.generation-details h3 { font-size: var(--wb-font-caption); }.generation-details button { margin-top: .5rem; }
	.collection-actions-dialog { width: min(34rem, calc(100vw - 2rem)); max-height: calc(100dvh - 2rem); overflow: auto; padding: .8rem; background: var(--wb-surface); color: var(--wb-text); border: 1px solid var(--wb-divider-strong); }.collection-actions-dialog::backdrop { background: rgb(0 0 0 / .4); }.collection-actions-dialog > header { display: flex; align-items: center; justify-content: space-between; gap: .5rem; }.collection-actions-dialog h2 { margin: 0; font-size: var(--wb-font-heading); }
	section[aria-label='Imported ROI metadata'] pre { max-height: 18rem; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; font-size: var(--wb-font-caption); }
	.collection-filter { display: flex; align-items: center; gap: .4rem; justify-content: space-between; font-size: var(--wb-font-caption); }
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
	.provenance { border: 0; border-top: 1px solid var(--wb-divider); margin: .65rem 0; }
	.provenance { padding-top: .55rem; }
	summary { font-weight: 700; cursor: pointer; }
	label { display: grid; gap: .25rem; color: var(--wb-text-secondary); font-size: var(--wb-font-small); }
	label :is(input, select) { width: 100%; min-width: 0; }
	.filter-rail label + label, .filter-rail label + button { margin-top: .55rem; }
	.filter-chips { display: flex; flex-wrap: wrap; gap: .25rem; margin-top: .3rem; }
	.range-fields { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .4rem; margin-top: .4rem; }.check-filter { display: flex; align-items: center; gap: .35rem; }.check-filter input { width: auto; min-height: 0; }
	.population-scope { display: grid; gap: .35rem; margin: 0 0 .55rem; padding: 0; border: 0; }
	.population-scope legend { margin-bottom: .2rem; color: var(--wb-text-secondary); font-size: var(--wb-font-small); }
	.population-scope label { display: flex; align-items: start; gap: .4rem; }
	.population-scope input { width: auto; min-height: 0; margin-top: .15rem; }
	.scope-label, .empty { margin-top: .65rem; color: var(--wb-text-secondary); font-size: var(--wb-font-small); }
	.more { margin-top: .55rem; }
	.gallery-region { display: flex; flex-direction: column; height: 100%; min-width: 0; min-height: 0; overflow: hidden; background: var(--wb-bg); }
	.gallery-toolbar { flex-wrap: wrap; padding: .4rem .65rem; border-bottom: 1px solid var(--wb-divider); background: var(--wb-surface); font-size: var(--wb-font-small); }
	.results-summary { margin-right: auto; min-width: 9rem; overflow-wrap: anywhere; }
	.toolbar-group { display: flex; flex-wrap: wrap; align-items: center; gap: .35rem; }
	.toolbar-layout { flex: 0 1 auto; }
	.toolbar-actions { justify-content: flex-end; }
	.toolbar-error { flex-basis: 100%; color: var(--wb-bad); font-size: var(--wb-font-caption); }
	.view-toggle { display: flex; gap: .2rem; }
	.renderer { flex: 1; min-height: 0; display: grid; grid-template: minmax(0, 1fr) / minmax(0, 1fr); }
	.gallery-region > .empty { margin: .65rem; }
	.plot-strip[hidden] { display: none; }
	.plot-strip { display: contents; }
	.plot-view > .renderer { min-height: min(140px, 19vh); }
	.plot-view > .page-filter-chips { flex: 0 0 auto; }
	.plot-view > .page-filter-chips .filter-chips { max-height: 4.8rem; }
	.table-footer { flex: none; margin-top: auto; display: flex; justify-content: flex-end; padding: .15rem .4rem; border-top: 1px solid var(--wb-divider); background: var(--wb-surface); }
	.paging { display: flex; flex-wrap: wrap; align-items: center; gap: .2rem .3rem; font-size: var(--wb-font-caption); }
	.paging select { min-height: var(--wb-control-compact); padding-block: .1rem; font-size: inherit; }
	.paging button { width: var(--wb-control-compact); padding: 0; font-size: 1.15em; }
	.paging span { white-space: nowrap; }
	.inspector-actions { flex-wrap: wrap; justify-content: space-between; }
	.selection-summary { font-size: var(--wb-font-small); margin-top: .6rem; }
	.selection-summary p { margin-top: .3rem; color: var(--wb-text-secondary); }
	.copy { min-height: 1.35rem; padding: 0 .3rem; font-size: var(--wb-font-caption); }
	dl { margin: .65rem 0 0; display: grid; gap: .4rem; font-size: var(--wb-font-small); }
	dl div { display: grid; grid-template-columns: 5.6rem minmax(0, 1fr); gap: .35rem; }
	dt, .annotation-history span { color: var(--wb-text-secondary); }
	dd { margin: 0; min-width: 0; overflow-wrap: anywhere; }
	code { font-size: .9em; }
	.random-seed { display:flex; align-items:center; gap:.3rem; font-size:var(--wb-font-caption); }.random-seed input { width:6rem; min-height:var(--wb-control-compact); }
	.roi-preview { position: relative; width: 100%; aspect-ratio: 1; max-height: 21rem; margin: .55rem 0; border: 1px solid var(--wb-divider); background: var(--wb-stage); }
	.roi-preview img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; }
	.annotation-inspector .roi-preview { max-height: 14rem; }
	.annotation-panel { margin-top: .85rem; border-top: 1px solid var(--wb-divider); padding-top: .65rem; }
	.annotation-history { list-style: none; margin: .5rem 0; padding: 0; max-height: 12rem; overflow: auto; font-size: var(--wb-font-small); }
	.annotation-history li { padding: .4rem 0; border-bottom: 1px solid var(--wb-divider); }
	.annotation-label { display: flex; align-items: baseline; flex-wrap: wrap; gap: .35rem; }
	.annotation-history li .preferred { color: var(--wb-good); }
	.annotation-form { display: grid; gap: .55rem; margin-top: .65rem; }
	@media (max-width: 900px) { .gallery-toolbar { align-items: flex-start; } .results-summary { flex-basis: 100%; } .toolbar-actions { justify-content: flex-start; } }
</style>
