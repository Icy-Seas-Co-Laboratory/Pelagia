<script module lang="ts">
	type ProcessQueryState = { search: string; kind: string; scope: 'project' | 'production' };
	const processQueryState = new WeakMap<object, ProcessQueryState>();
	type MatchingSelection = { query: { search?: string; kind?: string; preferred_only?: boolean }; count: number; exclude_ids: string[] };
	const matchingSelections = new Map<string, MatchingSelection>();
</script>

<script lang="ts">
	import { selectionRange, addSelection } from '#lib/workbench/selection';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { onDestroy, tick, untrack } from 'svelte';
	import { PelagiaApiError, type PelagiaClient, type Schema } from '@pelagia/api-client';
	import { getWorkspace } from '#lib/workspace.svelte';
	import { clearBasket, clearRequestId, loadBasket, requestIdFor, saveBasket } from '#lib/process/state';
	import WorkbenchPanes from '../../../../lib/workbench/WorkbenchPanes.svelte';
	import TableControls from '../../../../lib/workbench/TableControls.svelte';
	import WorkspaceRail from '../../../../lib/workbench/WorkspaceRail.svelte';
	import SelectionActions from '../../../../lib/workbench/SelectionActions.svelte';
	import PresetRunSetup from '../../../../lib/process/PresetRunSetup.svelte';
	import RecipeProducts from '../../../../lib/process/RecipeProducts.svelte';
	import type { PopulationSelection } from '../../../../lib/process/ProcessingPopulation.svelte';
	import AssetSourceThumbnail, { acquireSourcePreview, type SourcePreviewInfo } from '../../../../lib/process/AssetSourceThumbnail.svelte';
	import type { ProcessingPreset } from '../../../../lib/presets/types';
	import type { TableColumn, TableSettings } from '../../../../lib/workbench/tablePreferences';

	type Asset = Schema['AssetSummary'];
	type Run = Schema['ProcessingRun'];
	type Policy = NonNullable<Schema['SubmitRun']['policy']>;
	type Generation = Schema['Generation'];
	type Promotion = { generation: Generation; preference: Schema['ProfilePreference'] };
	type PreviewDraft = { input: { asset_ids: string[]; policy: Policy }; plan: Schema['RunPreview'] };
	type AssetQueryPage = {
		assets: Asset[];
		next_after_id: string | null;
		matching_count: number;
		facets: { kinds: { kind: string; count: number }[] };
	};

	const workspace = getWorkspace();
	const lifetime = new AbortController();
	const terminalJobStates = new Set(['succeeded', 'failed', 'cancelled', 'canceled', 'dead_lettered']);
	let assets = $state<Asset[]>([]);
	let nextAfterId = $state<string | null>(null);
	let matchingCount = $state(0);
	let kindFacets = $state<{ kind: string; count: number }[]>([]);
	let assetCache = $state<Record<string, Asset>>({});
	let basket = $state<string[]>([]);
	let matchingSelection = $state<MatchingSelection | null>(null);
	let basketDisplayLimit = $state(100);
	let assetSelectionAnchor: string | null = null;
	let selectionNotice = $state('');
	let loading = $state(false);
	let loadingMore = $state(false);
	let assetError = $state<string | null>(null);
	let assetRequest: AbortController | null = null;
	let assetQueryVersion = 0;
	let policy = $state<Policy>('complete');
	let confirming = $state(false);
	let previewing = $state(false);
	let previewDraft = $state<PreviewDraft | null>(null);
	let previewRequest: AbortController | null = null;
	let submitting = $state(false);
	let submitError = $state<string | null>(null);
	let activeRun = $state<Run | null>(null);
	let runError = $state<string | null>(null);
	let pollTimer: ReturnType<typeof setInterval> | null = null;
	let scopeVersion = 0;
	let runVersion = 0;
	let runInFlight = false;
	let controlPending = $state<string | null>(null);
	let confirmDialog = $state<HTMLDialogElement>();
	let promotionDialog = $state<HTMLDialogElement>();
	let promotion = $state<Promotion | null>(null);
	let promotionPending = $state(false);
	let promotionError = $state<string | null>(null);
	let promotionNotice = $state<string | null>(null);
	let activeScope: string | null = null;
	let filtersOpen = $state(true);
	let inspectorOpen = $state(true);
	let lowerOpen = $state(true);
	let focusedAssetId = $state<string | null>(null);
	let browserMode = $state<'assets' | 'presets'>('assets');
	let assetView = $state<'list' | 'thumbnail' | 'filmstrip'>('list');
	let presetView = $state<'list' | 'thumbnail' | 'filmstrip'>('thumbnail');
	let presets = $state<ProcessingPreset[]>([]);
	let presetsLoading = $state(false);
	let presetRequest: AbortController | null = null;
	let presetQueryVersion = 0;
	let presetsError = $state<string | null>(null);
	let focusedPresetId = $state<string | null>(null);
	let focusedSourceGeometry = $state<SourcePreviewInfo['source'] | null>(null);
	let focusedSourceMetadataStatus = $state<'idle' | 'loading' | 'unavailable'>('idle');
	let assetSearch = $state('');
	let assetKind = $state('all');
	let assetScope = $state<'project' | 'production'>('project');
	let assetTableSettings = $state<TableSettings>({ columns: ['filename', 'kind', 'size', 'preferred'], sort: 'filename', direction: 'asc' });
	let presetTableSettings = $state<TableSettings>({ columns: ['name', 'revision', 'pipeline', 'stages'], sort: 'name', direction: 'asc' });
	const assetTableColumns: TableColumn[] = [
		{ id: 'filename', label: 'Filename', required: true },
		{ id: 'kind', label: 'Kind' },
		{ id: 'size', label: 'Size' },
		{ id: 'preferred', label: 'Preferred refinement' },
		{ id: 'acquisition', label: 'Acquisition ID' },
		{ id: 'collections', label: 'Collections' },
		{ id: 'dimensions', label: 'Dimensions' }, { id: 'frames', label: 'Frames' },
		{ id: 'frame_rate', label: 'Frame rate' }, { id: 'scan_rate', label: 'Scan rate' },
		{ id: 'duration', label: 'Duration' }, { id: 'color', label: 'Color mode' },
		{ id: 'scan_mode', label: 'Scan mode' }, { id: 'polarity', label: 'Foreground polarity' },
		{ id: 'sha256', label: 'SHA-256' },
	];
	const assetSortOptions = [
		{ id: 'filename', label: 'Filename' }, { id: 'kind', label: 'Kind' }, { id: 'size', label: 'Size' },
		{ id: 'preferred', label: 'Preferred refinement' }, { id: 'acquisition', label: 'Acquisition ID' }, { id: 'collections', label: 'Collections' },
		{ id: 'dimensions', label: 'Dimensions' }, { id: 'frames', label: 'Frames' }, { id: 'frame_rate', label: 'Frame rate' }, { id: 'scan_rate', label: 'Scan rate' }, { id: 'duration', label: 'Duration' }, { id: 'color', label: 'Color mode' }, { id: 'scan_mode', label: 'Scan mode' }, { id: 'polarity', label: 'Foreground polarity' }, { id: 'sha256', label: 'SHA-256' },
	];
	const presetTableColumns: TableColumn[] = [
		{ id: 'name', label: 'Name', required: true }, { id: 'revision', label: 'Revision' },
		{ id: 'pipeline', label: 'Pipeline' }, { id: 'stages', label: 'Stages' },
		{ id: 'compatibility', label: 'Compatibility' }, { id: 'created', label: 'Created' },
	];
	const presetSortOptions = presetTableColumns.map(({ id, label }) => ({ id, label }));

	const project = $derived(workspace.project);
	const basketAssets = $derived(basket.map((id) => ({ id, name: assetCache[id]?.filename ?? id })));
	const focusedAsset = $derived(focusedAssetId ? assetCache[focusedAssetId] ?? null : null);
	const focusedPreset = $derived(focusedPresetId ? presets.find((preset) => preset.id === focusedPresetId) ?? null : null);
	const populationSelection = $derived<PopulationSelection>(matchingSelection
		? { mode: 'matching', query: matchingSelection.query, exclude_ids: matchingSelection.exclude_ids, include_ids: basket }
		: { mode: 'explicit', asset_ids: basket });
	const mayWrite = $derived(['editor', 'manager', 'admin'].includes(project?.role ?? ''));
	const mayPromote = $derived(['manager', 'admin'].includes(project?.role ?? ''));
	const runId = $derived(page.url.searchParams.get('run'));
	const recipeJobId = $derived(page.url.searchParams.get('recipe_job'));
	const runComplete = $derived(Boolean(activeRun) && activeRun!.generations.length > 0 && activeRun!.generations.every(
		(generation) => generation.completed_at !== null && generation.job_status === 'succeeded'
	));
	const runTerminal = $derived(Boolean(activeRun) && activeRun!.generations.length > 0 && activeRun!.generations.every(
		(generation) => terminalJobStates.has(generation.job_status ?? '')
	));
	const paused = $derived(Boolean(activeRun) && activeRun!.generations.some((generation) => generation.job_status === 'paused'));
	const retryable = $derived(Boolean(activeRun) && activeRun!.generations.some((generation) =>
		['failed', 'cancelled', 'canceled', 'dead_lettered'].includes(generation.job_status ?? '')
	));
	const scope = $derived(project ? `${workspace.server}:${project.id}` : null);
	const sortedAssets = $derived.by(() => {
		const factor = assetTableSettings.direction === 'asc' ? 1 : -1;
		const value = (asset: Asset): string | number | null => {
			switch (assetTableSettings.sort) {
				case 'size': return asset.size_bytes;
				case 'kind': return asset.kind;
				case 'preferred': return asset.preferred_generation_id;
				case 'acquisition': return asset.acquisition_run_id;
				case 'collections': return asset.collections.join(', ');
				case 'dimensions': return asset.media?.width_px == null || asset.media?.height_px == null ? null : asset.media.width_px * asset.media.height_px;
				case 'frames': return asset.media?.frame_count ?? null;
				case 'frame_rate': return asset.media?.frame_rate_hz ?? null;
				case 'scan_rate': return asset.media?.scan_rate_hz ?? null;
				case 'duration': return asset.media?.duration_seconds ?? null;
				case 'color': return asset.media?.color_mode ?? null;
				case 'scan_mode': return asset.media?.scan_mode ?? null;
				case 'polarity': return asset.media?.source_foreground_polarity ?? null;
				case 'sha256': return asset.media?.sha256 ?? null;
				default: return asset.filename;
			}
		};
		return [...assets].sort((left, right) => {
			const a = value(left);
			const b = value(right);
			if (a === null) return b === null ? left.id.localeCompare(right.id) : 1;
			if (b === null) return -1;
			const compared = typeof a === 'number' && typeof b === 'number' ? a - b : String(a).localeCompare(String(b));
			return compared ? compared * factor : left.id.localeCompare(right.id) * factor;
		});
	});
	const hiddenBasketCount = $derived(basket.filter((id) => !assets.some((asset) => asset.id === id)).length);
	const sortedPresets = $derived.by(() => {
		const factor = presetTableSettings.direction === 'asc' ? 1 : -1;
		const value = (preset: ProcessingPreset): string | number => {
			switch (presetTableSettings.sort) {
				case 'revision': return preset.current_revision.revision_number;
				case 'pipeline': return preset.current_revision.pipeline_version;
				case 'stages': return presetSchematic(preset).join(', ');
				case 'compatibility': return presetCompatibility(preset);
				case 'created': return new Date(preset.current_revision.created_at).getTime();
				default: return preset.name;
			}
		};
		return [...presets].sort((left, right) => {
			const a = value(left), b = value(right);
			const compared = typeof a === 'number' && typeof b === 'number' ? a - b : String(a).localeCompare(String(b));
			return compared ? compared * factor : left.id.localeCompare(right.id) * factor;
		});
	});
	const previewCounts = $derived(previewDraft?.plan.targets.reduce((counts, target) => {
		counts[target.decision]++;
		return counts;
	}, { queue: 0, reuse: 0, blocked: 0 }));
	const decisionLabel = { queue: 'Queue refinement', reuse: 'Reuse generation', blocked: 'Blocked' };
	const blockedAssetIds = $derived(previewDraft?.plan.targets.filter((target) => target.decision === 'blocked' && target.reason?.includes('has no candidate inputs and no completed legacy segmentation record')).map((target) => target.asset_id) ?? []);

	async function loadPresets(): Promise<void> {
		const client = workspace.client;
		if (!client || presetsLoading) return;
		presetRequest?.abort();
		const controller = presetRequest = new AbortController();
		const signal = AbortSignal.any([workspace.signal, lifetime.signal, controller.signal]);
		const version = ++presetQueryVersion;
		presetsLoading = true; presetsError = null;
		try {
			const response = await client.request<{ presets: ProcessingPreset[] }>('/v2/presets', { signal });
			if (!signal.aborted && version === presetQueryVersion && client === workspace.client) presets = response.presets;
		} catch (error) { if (!signal.aborted && version === presetQueryVersion) presetsError = errorMessage(error); }
		finally { if (version === presetQueryVersion) presetsLoading = false; }
	}
	function chooseBrowser(mode: 'assets' | 'presets'): void { browserMode = mode; if (mode === 'presets') void loadPresets(); }
	function presetSchematic(preset: ProcessingPreset): string[] {
		const settings = preset.current_revision.settings as Record<string, Record<string, unknown>>;
		const steps: string[] = [];
		if (settings.preprocessing) {
			const pre = settings.preprocessing;
			steps.push(`Preprocess: ${String(pre.correction_mode ?? 'none').replaceAll('_', ' ')}${pre.correction_mode !== 'none' ? ` · ${pre.correction_window_size ?? 1} frames` : ''}`);
		}
		if (settings.segmentation) {
			const seg = settings.segmentation;
			steps.push(seg.threshold_method === 'manual' ? `Threshold: ${seg.manual_threshold}` : `Segment: ${String(seg.threshold_method ?? '').replaceAll('_', ' ')}`);
		}
		if (settings.roi_refinement) steps.push(`Refine: ${String(settings.roi_refinement.method ?? '').replaceAll('_', ' ')}`);
		return steps;
	}
	function presetCompatibility(preset: ProcessingPreset): string {
		const compatibility = preset.current_revision.compatibility;
		if (!compatibility || (!compatibility.scan_modes.length && !compatibility.foreground_polarities.length)) return 'Any registered acquisition';
		return [
			compatibility.scan_modes.length ? compatibility.scan_modes.map((value) => value.replace('_', ' ')).join(', ') : '',
			compatibility.foreground_polarities.length ? compatibility.foreground_polarities.join(', ') : '',
		].filter(Boolean).join(' · ');
	}

	$effect(() => {
		if (!mayWrite) lowerOpen = false;
	});
	$effect(() => {
		const requested = page.url.searchParams.get('browse') ?? page.url.searchParams.get('view');
		const client = workspace.client;
		let current = true;
		// Apply the route view after project reset effects; request lifecycle
		// flags must never become dependencies of this navigation effect.
		if (client && requested === 'presets') queueMicrotask(() => { if (current && client === workspace.client) chooseBrowser('presets'); });
		return () => { current = false; };
	});

	function errorMessage(error: unknown): string {
		return error instanceof Error ? error.message : 'The request could not be completed.';
	}

	function stopPolling(): void {
		if (pollTimer) clearInterval(pollTimer);
		pollTimer = null;
	}

	async function loadAssets(reset: boolean): Promise<void> {
		const client = workspace.client;
		const currentScope = scope;
		if (!client || !currentScope || (!reset && (loading || loadingMore || !nextAfterId))) return;
		if (reset) {
			assetRequest?.abort();
			assetQueryVersion += 1;
		} else if (assetRequest) {
			assetRequest.abort();
		}
		assetRequest = new AbortController();
		const queryVersion = assetQueryVersion;
		const projectVersion = scopeVersion;
		const signal = AbortSignal.any([workspace.signal, lifetime.signal, assetRequest.signal]);
		if (reset) {
			loading = true;
			assetError = null;
			assets = [];
			nextAfterId = null;
			matchingCount = 0;
			kindFacets = [];
		} else {
			loadingMore = true;
		}
		try {
			const query = new URLSearchParams({ limit: '50' });
			if (!reset && nextAfterId) query.set('after_id', nextAfterId);
			if (assetSearch.trim()) query.set('search', assetSearch.trim());
			if (assetKind !== 'all') query.set('kind', assetKind);
			if (assetScope === 'production') query.set('preferred_only', 'true');
			const result = await client.request<AssetQueryPage>(`/v2/assets?${query}` as `/${string}`, { signal });
			if (signal.aborted || queryVersion !== assetQueryVersion || projectVersion !== scopeVersion) return;
			if (!Number.isSafeInteger(result.matching_count) || result.matching_count < 0 || !Array.isArray(result.facets?.kinds)) {
				throw new Error('This server does not support complete-population asset queries. Update the API before filtering assets.');
			}
			assetCache = {
				...assetCache,
				...Object.fromEntries(result.assets.map((asset) => [asset.id, asset])),
			};
			assets = reset ? result.assets : [...assets, ...result.assets.filter((asset) => !assets.some((known) => known.id === asset.id))];
			nextAfterId = result.next_after_id;
			matchingCount = result.matching_count;
			kindFacets = result.facets.kinds;
		} catch (error) {
			if (!signal.aborted && queryVersion === assetQueryVersion && projectVersion === scopeVersion) assetError = errorMessage(error);
		} finally {
			if (queryVersion === assetQueryVersion && projectVersion === scopeVersion) {
				loading = false;
				loadingMore = false;
			}
		}
	}

	$effect(() => { const selected = matchingSelection; if (scope && activeScope === scope) { if (selected) matchingSelections.set(scope, selected); else matchingSelections.delete(scope); } });

	function matchesSelection(assetId: string): boolean {
		if (!matchingSelection) return false;
		const asset = assetCache[assetId]; if (!asset) return false;
		const query = matchingSelection.query;
		const text = [asset.filename, asset.id, asset.acquisition_run_id ?? '', ...asset.collections].join(' ').toLowerCase();
		return (!query.kind || asset.kind === query.kind) && (!query.preferred_only || Boolean(asset.preferred_generation_id)) && (!query.search || text.includes(query.search.toLowerCase()));
	}
	function assetSelected(assetId: string): boolean {
		return matchingSelection ? !matchingSelection.exclude_ids.includes(assetId) && (basket.includes(assetId) || matchesSelection(assetId)) : basket.includes(assetId);
	}
	function toggleAsset(assetId: string): void {
		if (!scope || !mayWrite) return;
		if (matchingSelection) {
			// Explicit additions outside the captured query are not exclusions. Remove
			// them from `include_ids`, otherwise the server-side union would retain
			// the asset after the user had visibly deselected it.
			if (basket.includes(assetId) && !matchesSelection(assetId)) {
				basket = basket.filter((id) => id !== assetId);
				saveBasket(scope, basket);
				return;
			}
			if (assetSelected(assetId)) matchingSelection = { ...matchingSelection, exclude_ids: [...matchingSelection.exclude_ids, assetId] };
			else { matchingSelection = { ...matchingSelection, exclude_ids: matchingSelection.exclude_ids.filter((id) => id !== assetId) }; if (!matchesSelection(assetId)) basket = addSelection(basket, [assetId]); }
			saveBasket(scope, basket); return;
		}
		if (basket.includes(assetId)) basket = basket.filter((id) => id !== assetId);
		else basket = [...basket, assetId];
		saveBasket(scope, basket);
	}

	function selectAssetRange(assetId: string): void {
		if (!scope || !mayWrite) return;
		const start = sortedAssets.findIndex((asset) => asset.id === assetSelectionAnchor);
		const range = selectionRange(sortedAssets, (asset) => asset.id, assetSelectionAnchor, assetId).map((asset) => asset.id);
		if (matchingSelection) matchingSelection = { ...matchingSelection, exclude_ids: matchingSelection.exclude_ids.filter((id) => !range.includes(id)) };
		const next = addSelection(basket, range);
		if (start < 0) assetSelectionAnchor = assetId;
		selectionNotice = '';
		basket = next;
		saveBasket(scope, basket);
	}

	function assetRowAction(event: MouseEvent, assetId: string): void {
		if (event.target instanceof Element && event.target.closest('a')) return;
		const wasFocused = focusedAssetId === assetId;
		focusedAssetId = assetId;
		if (event.shiftKey) { if (event.type === 'click' && event.detail <= 1) selectAssetRange(assetId); return; }
		assetSelectionAnchor = assetId;
		selectionNotice = '';
		// A second click is the shared sticky-selection gesture.  A browser's
		// second click in a double-click carries detail=2, so do not also bind a
		// dblclick handler or it would toggle twice.
		if (wasFocused || event.detail >= 2) toggleAsset(assetId);
	}

	function assetKey(event: KeyboardEvent, assetId: string): void {
		if (event.key !== ' ' || !mayWrite) return;
		event.preventDefault();
		if (event.repeat) return;
		focusedAssetId = assetId;
		if (event.shiftKey) selectAssetRange(assetId);
		else { assetSelectionAnchor = assetId; selectionNotice = ''; toggleAsset(assetId); }
	}

	function emptyBasket(): void {
		if (!scope) return;
		basket = [];
		matchingSelection = null;
		assetSelectionAnchor = null;
		selectionNotice = '';
		clearBasket(scope);
	}

	function formatBytes(bytes: number): string {
		if (bytes < 1024) return `${bytes} B`;
		if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
		return `${(bytes / (1024 * 1024)).toFixed(1)} MiB`;
	}
	function formatHertz(value: number | null | undefined): string { return value == null ? '—' : `${value.toLocaleString(undefined, { maximumFractionDigits: 3 })} Hz`; }
	function formatSeconds(value: number | null | undefined): string { return value == null ? '—' : `${value.toLocaleString(undefined, { maximumFractionDigits: 3 })} s`; }

	function setAssetSort(sort: string): void {
		assetTableSettings = {
			...assetTableSettings,
			sort,
			direction: assetTableSettings.sort === sort && assetTableSettings.direction === 'asc' ? 'desc' : 'asc',
		};
	}

	async function loadPreview(): Promise<void> {
		const client = workspace.client;
		if (!client || !mayWrite || basket.length === 0) return;
		previewRequest?.abort();
		previewRequest = new AbortController();
		const signal = AbortSignal.any([workspace.signal, lifetime.signal, previewRequest.signal]);
		const input = { asset_ids: [...basket], policy };
		previewDraft = null;
		previewing = true;
		submitError = null;
		try {
			const plan = await client.previewRun(input, signal);
			if (!signal.aborted) previewDraft = { input, plan };
		} catch (error) {
			if (signal.aborted) return;
			submitError = error instanceof PelagiaApiError && error.status === 404
				? 'Update this Pelagia backend to enable run previews.' : errorMessage(error);
		} finally {
			if (!signal.aborted) previewing = false;
		}
	}

	async function submitRun(): Promise<void> {
		const client = workspace.client;
		const submittedScope = scope;
		const signal = AbortSignal.any([workspace.signal, lifetime.signal]);
		const draft = previewDraft;
		const digest = draft?.plan.plan_digest;
		if (!client || !submittedScope || !mayWrite || !draft || !digest || submitting) return;
		const { asset_ids: submittedAssets, policy: submittedPolicy } = draft.input;
		submitting = true;
		submitError = null;
		try {
			const accepted = await client.submit({
				...draft.input,
				request_id: requestIdFor(submittedScope, submittedPolicy, submittedAssets, digest),
				expected_plan_digest: digest,
			}, signal);
			clearRequestId(submittedScope, submittedPolicy, submittedAssets, digest);
			if (signal.aborted) return;
			confirming = false;
			await goto(`?run=${encodeURIComponent(accepted.id)}`);
		} catch (error) {
			if (!signal.aborted) {
				submitError = errorMessage(error);
				if (error instanceof PelagiaApiError && error.status === 409) previewDraft = null;
			}
		} finally {
			if (!signal.aborted) submitting = false;
		}
	}

	async function refreshRun(
		client = workspace.client,
		signal = workspace.signal,
		id = runId,
		version = runVersion,
	): Promise<void> {
		if (!client || !id || runInFlight) return;
		runInFlight = true;
		try {
			const result = await client.run(id, signal);
			if (signal.aborted || version !== runVersion) return;
			activeRun = result;
			runError = null;
		} catch (error) {
			if (!signal.aborted && version === runVersion) runError = errorMessage(error);
		} finally {
			if (version === runVersion) runInFlight = false;
		}
	}

	async function controlRun(action: 'pause' | 'resume' | 'cancel' | 'retry'): Promise<void> {
		const client = workspace.client;
		const id = runId;
		const version = runVersion;
		const signal = AbortSignal.any([workspace.signal, lifetime.signal]);
		if (!client || !id || !mayWrite || controlPending) return;
		controlPending = action;
		runError = null;
		try {
			await client.controlRun(id, action, signal);
			if (!signal.aborted && version === runVersion) await refreshRun(client, signal, id, version);
		} catch (error) {
			if (!signal.aborted && version === runVersion) runError = errorMessage(error);
		} finally {
			if (version === runVersion) controlPending = null;
		}
	}

	async function preparePromotion(generation: Generation): Promise<void> {
		const client = workspace.client;
		const signal = AbortSignal.any([workspace.signal, lifetime.signal]);
		const version = runVersion;
		if (!client || !mayPromote || promotionPending || !generation.completed_at || generation.job_status !== 'succeeded') return;
		promotionPending = true;
		promotionError = null;
		promotionNotice = null;
		try {
			const preference = await client.productionPreference(generation.asset_id, signal);
			if (signal.aborted || version !== runVersion) return;
			if (preference.generation_id === generation.id) {
				promotionNotice = 'This generation is already preferred in Production.';
				return;
			}
			promotion = { generation, preference };
			await tick();
			if (!signal.aborted && version === runVersion) promotionDialog?.showModal();
		} catch (error) {
			if (!signal.aborted && version === runVersion) promotionError = errorMessage(error);
		} finally {
			if (version === runVersion) promotionPending = false;
		}
	}

	async function confirmPromotion(): Promise<void> {
		const client = workspace.client;
		const signal = AbortSignal.any([workspace.signal, lifetime.signal]);
		const version = runVersion;
		const proposed = promotion;
		if (!client || !proposed || !mayPromote || promotionPending) return;
		promotionPending = true;
		promotionError = null;
		try {
			const { generation, preference } = proposed;
			await client.promoteGeneration(generation.asset_id, {
				generation_id: generation.id, expected_revision: preference.revision,
			}, signal);
			if (signal.aborted || version !== runVersion) return;
			assets = assets.map((asset) => asset.id === generation.asset_id
				? { ...asset, preferred_generation_id: generation.id } : asset);
			if (assetCache[generation.asset_id]) assetCache = {
				...assetCache,
				[generation.asset_id]: { ...assetCache[generation.asset_id], preferred_generation_id: generation.id },
			};
			promotionNotice = 'Production now prefers this generation.';
			promotionDialog?.close();
		} catch (error) {
			if (signal.aborted || version !== runVersion) return;
			if (error instanceof PelagiaApiError && error.status === 409) {
				promotionDialog?.close();
				promotionError = `${error.message} Open the preference again to review the current revision.`;
			} else {
				promotionError = errorMessage(error);
			}
		} finally {
			if (version === runVersion) promotionPending = false;
		}
	}

	function openConfirm(): void {
		confirming = true;
		queueMicrotask(() => confirmDialog?.showModal());
		void loadPreview();
	}

	function closeConfirm(): void {
		confirming = false;
		previewRequest?.abort();
		previewDraft = null;
		previewing = false;
	}

	$effect(() => {
		const projectId = project?.id;
		const client = workspace.client;
		const newScope = projectId ? `${workspace.server}:${projectId}` : null;
		scopeVersion += 1;
		presetRequest?.abort(); presetQueryVersion += 1;
		presets = []; presetsLoading = false; presetsError = null; focusedPresetId = null; browserMode = 'assets';
		stopPolling();
		assets = [];
		assetCache = {};
		focusedAssetId = null;
		const savedQuery = client ? processQueryState.get(client) : undefined;
		assetSearch = savedQuery?.search ?? '';
		assetKind = savedQuery?.kind ?? 'all';
		assetScope = savedQuery?.scope ?? 'project';
		loading = false;
		loadingMore = false;
		nextAfterId = null;
		matchingCount = 0;
		kindFacets = [];
		assetError = null;
		assetRequest?.abort();
		confirming = false;
		previewRequest?.abort();
		previewing = false;
		previewDraft = null;
		submitting = false;
		if (!newScope && activeScope) { clearBasket(activeScope); matchingSelections.delete(activeScope); }
		activeScope = newScope;
		matchingSelection = newScope ? matchingSelections.get(newScope) ?? null : null;
		assetSelectionAnchor = null;
		selectionNotice = '';
		basket = newScope ? loadBasket(newScope) : [];
	});

	$effect(() => {
		const client = workspace.client;
		const assetId = focusedAssetId;
		focusedSourceGeometry = null;
		focusedSourceMetadataStatus = assetId ? 'loading' : 'idle';
		if (!client || !assetId) return;
		let alive = true;
		const request = acquireSourcePreview(client, assetId, 512);
		void request.promise.then((result) => { if (alive && !workspace.signal.aborted && focusedAssetId === assetId) focusedSourceGeometry = result.source; })
			.catch(() => { if (alive && !workspace.signal.aborted && focusedAssetId === assetId) focusedSourceMetadataStatus = 'unavailable'; });
		return () => { alive = false; request.release(); };
	});

	$effect(() => {
		const client = workspace.client;
		const currentScope = scope;
		const search = assetSearch;
		const kind = assetKind;
		const selectedScope = assetScope;
		if (!client || !currentScope) return;
		processQueryState.set(client, { search, kind, scope: selectedScope });
		const timer = setTimeout(() => untrack(() => void loadAssets(true)), search.trim() ? 250 : 0);
		return () => clearTimeout(timer);
	});

	$effect(() => {
		const id = runId;
		const client = workspace.client;
		const signal = workspace.signal;
		runVersion += 1;
		const version = runVersion;
		stopPolling();
		runInFlight = false;
		controlPending = null;
		activeRun = null;
		runError = null;
		untrack(() => promotionDialog?.close());
		promotion = null;
		promotionPending = false;
		promotionError = null;
		promotionNotice = null;
		if (!id || !client) return;
		untrack(() => void refreshRun(client, signal, id, version));
		pollTimer = setInterval(() => void refreshRun(client, signal, id, version), 3000);
	});

	$effect(() => {
		if (runTerminal) stopPolling();
	});

	onDestroy(() => { stopPolling(); lifetime.abort(); });
</script>

<svelte:head><title>Process assets · Pelagia</title></svelte:head>

<main>
	<h1 class="screen-reader-title">Process assets</h1>

	{#if !workspace.client || !project}
		<p class="state">Sign in and select a project to load its assets.</p>
	{:else}
		{#snippet filters()}
			<WorkspaceRail title="Process workspace" onclose={() => filtersOpen = false}>
				<h3 class="rail-label">Browse</h3>
				<nav class="rail-nav" aria-label="Process entities">
					<button type="button" class:active={browserMode === 'assets'} onclick={() => chooseBrowser('assets')}>Assets <span>{matchingCount}</span></button>
					<button type="button" class:active={browserMode === 'presets'} onclick={() => chooseBrowser('presets')}>Presets <span>{presets.length || ''}</span></button>
					{#if runId}<a href="#processing-run">Run inspection</a>{/if}
				</nav>
				<h3 class="rail-label">Tools</h3><nav class="rail-nav" aria-label="Processing tools"><a href={`/projects/${encodeURIComponent(project.project_key)}/explorer${focusedAssetId ? `?asset_id=${encodeURIComponent(focusedAssetId)}` : ''}`}>Explorer</a></nav>
				{#if browserMode === 'assets'}
				<h3 class="rail-label">Scope</h3>
				<div class="rail-scope" aria-label="Asset population">
					<label><input type="radio" name="asset-scope" value="project" bind:group={assetScope} /> Project population</label>
					<label><input type="radio" name="asset-scope" value="production" bind:group={assetScope} /> Production-preferred subset</label>
				</div>
				<div class="rail-filters">
					<h3 class="rail-label">Filters</h3>
					<label>Search <input type="search" bind:value={assetSearch} placeholder="Filename, collection, or UUID" /></label>
					<label>Kind <select bind:value={assetKind}><option value="all">All kinds</option>{#if assetKind !== 'all' && !kindFacets.some((facet) => facet.kind === assetKind)}<option value={assetKind}>{assetKind} (0)</option>{/if}{#each kindFacets as facet (facet.kind)}<option value={facet.kind}>{facet.kind} ({facet.count})</option>{/each}</select></label>
					<p class="state">{matchingCount} matching across the complete {assetScope === 'project' ? 'project population' : 'production-preferred subset'} · {assets.length} loaded</p>
					{#if hiddenBasketCount}<p class="state">{hiddenBasketCount} selected {hiddenBasketCount === 1 ? 'asset is' : 'assets are'} outside the visible loaded results. The run basket remains complete.</p>{/if}
					{#if assetSearch || assetKind !== 'all'}<button class="secondary" type="button" onclick={() => { assetSearch = ''; assetKind = 'all'; }}>Clear asset filters</button>{/if}
				</div>
				{:else}<p class="state">Choose a preset to inspect its settings, or open it in Explorer to develop a revision.</p>{/if}
			</WorkspaceRail>
		{/snippet}
		{#snippet inspector()}
			<div class="pane-heading"><h2>Processing inspector</h2><button class="secondary" type="button" aria-label="Close inspector" onclick={() => inspectorOpen = false}>×</button></div>
			{#if browserMode === 'assets' && focusedAsset}
				<div class="inspector-image"><AssetSourceThumbnail assetId={focusedAsset.id} client={workspace.client} signal={lifetime.signal} alt={`First frame of ${focusedAsset.filename}`} size={250} maxEdge={512} /></div>
				<dl class="asset-details"><div><dt>Source asset</dt><dd>{focusedAsset.filename}</dd></div><div><dt>Kind</dt><dd>{focusedAsset.kind}</dd></div><div><dt>Size</dt><dd>{formatBytes(focusedAsset.size_bytes)}</dd></div><div><dt>Collections</dt><dd>{focusedAsset.collections.length ? focusedAsset.collections.join(', ') : '—'}</dd></div><div><dt>Acquisition</dt><dd><code>{focusedAsset.acquisition_run_id ?? '—'}</code></dd></div><div><dt>Preferred refinement</dt><dd>{focusedAsset.preferred_generation_id ? 'Available' : 'None'}</dd></div><div><dt>Frame rate</dt><dd>{formatHertz(focusedAsset.media?.frame_rate_hz)}</dd></div><div><dt>Scan rate</dt><dd>{formatHertz(focusedAsset.media?.scan_rate_hz)}</dd></div><div><dt>Duration</dt><dd>{formatSeconds(focusedAsset.media?.duration_seconds)}</dd></div><div><dt>Color mode</dt><dd>{focusedAsset.media?.color_mode ?? '—'}</dd></div>{#if focusedSourceGeometry}<div><dt>Frame dimensions</dt><dd>{focusedSourceGeometry.width_px} × {focusedSourceGeometry.height_px} px · {focusedSourceGeometry.channels} channel{focusedSourceGeometry.channels === 1 ? '' : 's'} · {focusedSourceGeometry.dtype}</dd></div><div><dt>Frames</dt><dd>{focusedSourceGeometry.frame_count ?? focusedAsset.media?.frame_count ?? 'Unavailable'}</dd></div><div><dt>Scan mode</dt><dd>{focusedSourceGeometry.scan_mode ? `${focusedSourceGeometry.scan_mode.replace('_', ' ')}${focusedSourceGeometry.line_scan_axis ? ` (${focusedSourceGeometry.line_scan_axis}-axis)` : ''}` : focusedAsset.media?.scan_mode?.replace('_', ' ') ?? 'Unavailable'}</dd></div><div><dt>Foreground polarity</dt><dd>{focusedSourceGeometry.source_foreground_polarity ?? focusedAsset.media?.source_foreground_polarity ?? 'Unavailable'}</dd></div><div><dt>Registered checksum (SHA-256)</dt><dd><code>{focusedSourceGeometry.checksum}</code></dd></div>{:else}<div><dt>Frame metadata</dt><dd>{focusedSourceMetadataStatus === 'unavailable' ? 'Unavailable: the registered source could not be decoded.' : 'Loading from registered source…'}</dd></div>{/if}</dl>
			{:else if browserMode === 'presets' && focusedPreset}<dl class="asset-details"><div><dt>Preset</dt><dd>{focusedPreset.name}</dd></div><div><dt>Revision</dt><dd>v{focusedPreset.current_revision.revision_number}</dd></div><div><dt>Pipeline</dt><dd>{focusedPreset.current_revision.pipeline_version}</dd></div><div><dt>Stages</dt><dd>{presetSchematic(focusedPreset).join(', ') || 'None'}</dd></div><div><dt>Created</dt><dd>{new Date(focusedPreset.current_revision.created_at).toLocaleString()}</dd></div></dl><p class="inspector-action"><a class="secondary" href={`/projects/${encodeURIComponent(project.project_key)}/explorer?preset_revision_id=${encodeURIComponent(focusedPreset.current_revision.id)}`}>Open in Explorer</a></p>
			{:else}<p class="state">Choose a {browserMode === 'assets' ? 'source asset' : 'preset'} to inspect it.</p>{/if}
			{#if runId}<section class="compact-run-status" aria-live="polite"><h3>Current run</h3><code>{runId}</code>{#if runError}<p class="error-text">{runError}</p>{:else if !activeRun}<p class="state">Loading status…</p>{:else}<p class:success={runComplete} class:warning={!runComplete}>{runComplete ? 'Complete' : runTerminal ? 'Finished with issues' : 'In progress'}</p><p class="state">{activeRun.generations.length} generation{activeRun.generations.length === 1 ? '' : 's'}</p>{/if}<a href={`/projects/${encodeURIComponent(project?.project_key ?? '')}/review?run=${encodeURIComponent(runId)}`}>Review run results</a></section>{/if}
		{/snippet}
		{#snippet lower()}
			<section class="basket" aria-label="Run basket">
				<div class="section-heading"><h2>Run basket <span class="count">{matchingSelection ? `${matchingSelection.count} matching · ${matchingSelection.exclude_ids.length} excluded` : `${basket.length} selected`}</span></h2><div><button class="secondary" type="button" aria-label="Collapse run basket" onclick={() => lowerOpen = false}>×</button><button class="secondary" disabled={!matchingSelection && basket.length === 0} onclick={emptyBasket}>Clear basket</button></div></div>
				{#if matchingSelection}<p class="state">All assets matching the captured query, plus {basket.length} explicitly selected assets, will be frozen server-side. Exclusions are retained; changing filters does not change this selection.</p>{:else if basketAssets.length}<ul>{#each basketAssets.slice(0, basketDisplayLimit) as asset (asset.id)}<li><span>{asset.name}</span><button class="secondary" aria-label={`Remove ${asset.name} from basket`} onclick={() => toggleAsset(asset.id)}>Remove</button></li>{/each}</ul>{#if basketAssets.length > basketDisplayLimit}<button type="button" onclick={() => basketDisplayLimit += 100}>Show more selected assets ({basketDisplayLimit} of {basketAssets.length} shown)</button>{/if}{/if}
					<PresetRunSetup {focusedAssetId} selection={populationSelection} preferredPresetId={focusedPreset?.id ?? ''} hasSelection={Boolean(matchingSelection || basket.length)} />
			</section>
		{/snippet}
		<WorkbenchPanes mode="process" bind:filtersOpen bind:inspectorOpen bind:lowerOpen {filters} {inspector} {lower}>
			{#if recipeJobId}
				<RecipeProducts jobId={recipeJobId} />
			{:else}
			<section id="process-assets" class="assets" aria-label={browserMode === 'assets' ? 'Asset selection' : 'Preset selection'}>
				<div class="section-heading"><div><h2>{browserMode === 'assets' ? 'Assets' : 'Presets'}</h2><span>{browserMode === 'assets' ? `${assets.length} loaded · ${matchingCount} matching` : `${presets.length} saved processing presets`}</span></div><div class="pane-actions">{#if !filtersOpen}<button class="secondary" type="button" onclick={() => filtersOpen = true}>Open sidebar</button>{/if}{#if browserMode === 'assets'}<label class="view-mode">View <select aria-label="Asset view" bind:value={assetView}><option value="list">List</option><option value="thumbnail">Thumbnails</option><option value="filmstrip">Filmstrip</option></select></label><TableControls columns={assetTableColumns} preferenceKey="process.asset-table" bind:settings={assetTableSettings} sortOptions={assetSortOptions} scopeLabel="Sort loaded result page" />{:else}<label class="view-mode">View <select aria-label="Preset view" bind:value={presetView}><option value="list">List</option><option value="thumbnail">Thumbnails</option><option value="filmstrip">Filmstrip</option></select></label><TableControls columns={presetTableColumns} preferenceKey="process.preset-table" bind:settings={presetTableSettings} sortOptions={presetSortOptions} scopeLabel="Sort saved presets" /><button class="secondary" onclick={() => void loadPresets()} disabled={presetsLoading}>Refresh</button>{/if}{#if !inspectorOpen}<button class="secondary" type="button" onclick={() => inspectorOpen = true}>Open inspector</button>{/if}{#if mayWrite && !lowerOpen}<button class="secondary" type="button" onclick={() => lowerOpen = true}>Open run basket</button>{/if}</div></div>
				{#if browserMode === 'presets'}
					{#if presetsLoading}<p class="state">Loading saved presets…</p>{:else if presetsError}<p class="error" role="alert">{presetsError}</p>{:else if !presets.length}<p class="state">No saved presets. Create one in Explorer.</p>{:else if presetView === 'list'}<div class="asset-table"><table aria-label="Processing presets"><thead><tr>{#each presetTableSettings.columns as column (column)}<th scope="col">{presetTableColumns.find((item) => item.id === column)?.label ?? column}</th>{/each}</tr></thead><tbody>{#each sortedPresets as preset (preset.id)}<tr class:focused={focusedPresetId === preset.id} onclick={() => focusedPresetId = preset.id}>{#each presetTableSettings.columns as column (column)}{#if column === 'name'}<td><button class="asset-name" type="button">{preset.name}</button></td>{:else if column === 'revision'}<td>v{preset.current_revision.revision_number}</td>{:else if column === 'pipeline'}<td>{preset.current_revision.pipeline_version}</td>{:else if column === 'stages'}<td>{presetSchematic(preset).join(', ') || '—'}</td>{:else if column === 'compatibility'}<td>{presetCompatibility(preset)}</td>{:else if column === 'created'}<td>{new Date(preset.current_revision.created_at).toLocaleString()}</td>{/if}{/each}</tr>{/each}</tbody></table></div>{:else}<div class:filmstrip={presetView === 'filmstrip'} class="card-browser" aria-label="Preset cards">{#each sortedPresets as preset (preset.id)}<button class:focused={focusedPresetId === preset.id} class="preset-card" type="button" onclick={() => focusedPresetId = preset.id}><div class="preset-schematic" class:name-thumbnail={presetView === 'thumbnail'}><strong>{preset.name}</strong>{#if presetView === 'filmstrip'}{#each presetSchematic(preset) as stage}<span>{stage}</span>{/each}{/if}</div><small>Revision {preset.current_revision.revision_number} · {preset.current_revision.pipeline_version}</small></button>{/each}</div>{/if}
				{:else}
				{#if selectionNotice}<p class="state" role="status">{selectionNotice}</p>{/if}
				<SelectionActions {matchingCount} disabled={!mayWrite || loading} onselectall={() => { matchingSelection = { query: { search: assetSearch.trim() || undefined, kind: assetKind === 'all' ? undefined : assetKind, preferred_only: assetScope === 'production' }, count: matchingCount, exclude_ids: [] }; lowerOpen = true; }} onclear={emptyBasket} />
				{#if loading}<p class="state">Loading project assets…</p>
				{:else if assetError}<div class="error" role="alert"><p>{assetError}</p><button onclick={() => void loadAssets(true)}>Retry</button></div>
				{:else if assets.length === 0}<p class="state">{assetScope === 'project' && !assetSearch.trim() && assetKind === 'all' ? 'This project has no available assets yet.' : 'No assets match this server-side scope and filter query. Selected assets remain in the run basket.'}</p>
				{:else if assetView === 'list'}
					<div class="asset-table">
						<table aria-label="Project assets">
							<thead><tr>{#each assetTableSettings.columns as column (column)}
								{#if column === 'filename'}<th scope="col" aria-sort={assetTableSettings.sort === 'filename' ? (assetTableSettings.direction === 'asc' ? 'ascending' : 'descending') : 'none'}><button class="sort-header" type="button" onclick={() => setAssetSort('filename')}>Filename</button></th>
								{:else if column === 'kind'}<th scope="col" aria-sort={assetTableSettings.sort === 'kind' ? (assetTableSettings.direction === 'asc' ? 'ascending' : 'descending') : 'none'}><button class="sort-header" type="button" onclick={() => setAssetSort('kind')}>Kind</button></th>
								{:else if column === 'size'}<th scope="col" aria-sort={assetTableSettings.sort === 'size' ? (assetTableSettings.direction === 'asc' ? 'ascending' : 'descending') : 'none'}><button class="sort-header" type="button" onclick={() => setAssetSort('size')}>Size</button></th>
								{:else if column === 'preferred'}<th scope="col" aria-sort={assetTableSettings.sort === 'preferred' ? (assetTableSettings.direction === 'asc' ? 'ascending' : 'descending') : 'none'}><button class="sort-header" type="button" onclick={() => setAssetSort('preferred')}>Preferred refinement</button></th>
								{:else if column === 'acquisition'}<th scope="col" aria-sort={assetTableSettings.sort === 'acquisition' ? (assetTableSettings.direction === 'asc' ? 'ascending' : 'descending') : 'none'}><button class="sort-header" type="button" onclick={() => setAssetSort('acquisition')}>Acquisition ID</button></th>
								{:else if column === 'collections'}<th scope="col" aria-sort={assetTableSettings.sort === 'collections' ? (assetTableSettings.direction === 'asc' ? 'ascending' : 'descending') : 'none'}><button class="sort-header" type="button" onclick={() => setAssetSort('collections')}>Collections</button></th>
								{:else if ['dimensions', 'frames', 'frame_rate', 'scan_rate', 'duration', 'color', 'scan_mode', 'polarity', 'sha256'].includes(column)}<th scope="col" aria-sort={assetTableSettings.sort === column ? (assetTableSettings.direction === 'asc' ? 'ascending' : 'descending') : 'none'}><button class="sort-header" type="button" onclick={() => setAssetSort(column)}>{assetTableColumns.find((item) => item.id === column)?.label}</button></th>{/if}
							{/each}</tr></thead>
							<tbody>
								{#each sortedAssets as asset (asset.id)}
									<!-- svelte-ignore a11y_click_events_have_key_events a11y_no_noninteractive_element_interactions (the filename button provides keyboard access) -->
									<tr class:chosen={assetSelected(asset.id)} class:focused={focusedAssetId === asset.id}
										onclick={(event) => assetRowAction(event, asset.id)}>
										{#each assetTableSettings.columns as column (column)}
											{#if column === 'filename'}<td><button class="asset-name" type="button" title={asset.id} aria-pressed={mayWrite ? assetSelected(asset.id) : undefined} onkeydown={(event) => assetKey(event, asset.id)}>{asset.filename}</button></td>
											{:else if column === 'kind'}<td>{asset.kind}</td>
											{:else if column === 'size'}<td class="size">{formatBytes(asset.size_bytes)}</td>
											{:else if column === 'preferred'}<td>{#if asset.preferred_generation_id}<a href={`/projects/${encodeURIComponent(project.project_key)}/review?generation=${encodeURIComponent(asset.preferred_generation_id)}`}>View preferred</a>{:else}<span class="state">None</span>{/if}</td>
											{:else if column === 'acquisition'}<td class="identifier"><code>{asset.acquisition_run_id ?? '—'}</code></td>
											{:else if column === 'collections'}<td>{asset.collections.length ? asset.collections.join(', ') : '—'}</td>
											{:else if column === 'dimensions'}<td>{asset.media?.width_px != null && asset.media?.height_px != null ? `${asset.media.width_px} × ${asset.media.height_px}` : '—'}</td>
											{:else if column === 'frames'}<td>{asset.media?.frame_count ?? '—'}</td>
											{:else if column === 'frame_rate'}<td>{formatHertz(asset.media?.frame_rate_hz)}</td>
											{:else if column === 'scan_rate'}<td>{formatHertz(asset.media?.scan_rate_hz)}</td>
											{:else if column === 'duration'}<td>{formatSeconds(asset.media?.duration_seconds)}</td>
											{:else if column === 'color'}<td>{asset.media?.color_mode ?? '—'}</td>
											{:else if column === 'scan_mode'}<td>{asset.media?.scan_mode?.replace('_', ' ') ?? '—'}</td>
											{:else if column === 'polarity'}<td>{asset.media?.source_foreground_polarity ?? '—'}</td>
											{:else if column === 'sha256'}<td class="identifier"><code>{asset.media?.sha256 ?? '—'}</code></td>{/if}
										{/each}
									</tr>
								{/each}
							</tbody>
						</table>
					</div>
					{:else}<div class:filmstrip={assetView === 'filmstrip'} class="card-browser" aria-label="Asset cards">{#each sortedAssets as asset (asset.id)}<button class:focused={focusedAssetId === asset.id} class:chosen={assetSelected(asset.id)} class="asset-card" type="button" onclick={(event) => assetRowAction(event, asset.id)} onkeydown={(event) => assetKey(event, asset.id)}><AssetSourceThumbnail assetId={asset.id} client={workspace.client} signal={lifetime.signal} alt={`First frame of ${asset.filename}`} size={assetView === 'filmstrip' ? 116 : 172} /><strong>{asset.filename}</strong><small>{asset.kind} · {formatBytes(asset.size_bytes)}</small></button>{/each}</div>{/if}
					{#if nextAfterId}<button class="secondary" disabled={loadingMore} onclick={() => void loadAssets(false)}>{loadingMore ? 'Loading…' : 'Load more assets'}</button>{/if}
					{/if}
			</section>
			{/if}
		</WorkbenchPanes>
	{/if}

	{#if confirming}
		<dialog bind:this={confirmDialog} onclose={closeConfirm} oncancel={(event) => { if (submitting) event.preventDefault(); }} aria-labelledby="confirm-title">
			<h2 id="confirm-title">Preview refinement run</h2>
			{#if previewing}<p role="status">Checking refinement inputs…</p>{/if}
			{#if submitError}<p class="error-text" role="alert">{submitError}</p>{/if}
			{#if previewDraft && previewCounts}
				<p class="state">New jobs {previewCounts.queue} · Reused {previewCounts.reuse} · Blocked {previewCounts.blocked}</p>
				<ul class="preview-targets">
					{#each previewDraft.plan.targets as target (target.asset_id)}
						<li>
							<strong>{basketAssets.find((asset) => asset.id === target.asset_id)?.name ?? target.asset_id}</strong>
							<span class:error-text={target.decision === 'blocked'}>{decisionLabel[target.decision]}{#if target.candidate_count !== null} · {target.candidate_count} candidate input{target.candidate_count === 1 ? '' : 's'}{/if}</span>
							{#if target.reason}<span class="state">{target.reason}</span>{/if}
						</li>
					{/each}
				</ul>
				{#if previewCounts.blocked}<p class="state">This historical refinement request has blocked inputs. Configure processing through an explicit preset revision.</p>{/if}
			{/if}
			<div class="actions">
				<button class="secondary" disabled={submitting} onclick={() => confirmDialog?.close()}>Cancel</button>
				<button class="secondary" disabled={previewing || submitting} onclick={() => void loadPreview()}>Refresh preview</button>
				<button class="primary" disabled={!previewDraft?.plan.plan_digest || previewing || submitting} onclick={() => void submitRun()}>{submitting ? 'Submitting…' : 'Confirm build'}</button>
			</div>
		</dialog>
	{/if}

	{#if runId}
		<section id="processing-run" class="run-status" aria-live="polite">
			<div class="section-heading">
				<div><h2>Processing run</h2><code>{runId}</code></div>
				<div class="run-actions">
					<a class="secondary" href={`/projects/${encodeURIComponent(project?.project_key ?? '')}/review?run=${encodeURIComponent(runId)}`}>Review run results</a>
					<button class="secondary" onclick={() => void refreshRun()}>Refresh status</button>
					{#if mayWrite && activeRun && !runTerminal}
						{#if paused}<button class="secondary" disabled={controlPending !== null} onclick={() => void controlRun('resume')}>{controlPending === 'resume' ? 'Resuming…' : 'Resume'}</button>
						{:else}<button class="secondary" disabled={controlPending !== null} onclick={() => void controlRun('pause')}>{controlPending === 'pause' ? 'Pausing…' : 'Pause'}</button>{/if}
						<button class="secondary" disabled={controlPending !== null} onclick={() => void controlRun('cancel')}>{controlPending === 'cancel' ? 'Cancelling…' : 'Cancel'}</button>
					{:else if mayWrite && retryable}
						<button class="secondary" disabled={controlPending !== null} onclick={() => void controlRun('retry')}>{controlPending === 'retry' ? 'Retrying…' : 'Retry failed work'}</button>
					{/if}
				</div>
			</div>
			{#if promotionNotice}<p class="success" role="status">{promotionNotice}</p>{/if}
			{#if promotionError && !promotion}<p class="error-text" role="alert">{promotionError}</p>{/if}
			{#if runError}<p class="error-text">{runError}</p>
			{:else if !activeRun}<p class="state">Loading run status…</p>
			{:else if activeRun.generations.length === 0}<p class="state">Run accepted; generation planning is still in progress.</p>
			{:else}
				<p class:success={runComplete} class:warning={!runComplete}>{runComplete ? 'All generation metadata is complete and every job succeeded.' : runTerminal ? 'The run finished with incomplete or unsuccessful generations.' : 'Work is still in progress.'}</p>
				<div class="generation-list">
					{#each activeRun.generations as generation (generation.id)}
						<article>
							<div><a href={`/projects/${encodeURIComponent(project?.project_key ?? '')}/review?generation=${encodeURIComponent(generation.id)}`}>Generation {generation.id}</a><p>Fingerprint {generation.fingerprint}</p></div>
							<dl><div><dt>Metadata</dt><dd>{generation.completed_at ? new Date(generation.completed_at).toLocaleString() : 'Pending'}</dd></div><div><dt>Job</dt><dd>{generation.job_status ?? 'Not queued'}</dd></div></dl>
							{#if mayPromote && generation.completed_at && generation.job_status === 'succeeded'}
								{#if assets.some((asset) => asset.id === generation.asset_id && asset.preferred_generation_id === generation.id)}
									<span class="success">Preferred in Production</span>
								{:else}
									<button class="secondary" disabled={promotionPending} onclick={() => void preparePromotion(generation)}>Make preferred</button>
								{/if}
							{/if}
						</article>
					{/each}
				</div>
			{/if}
		</section>
	{/if}

	<dialog bind:this={promotionDialog} onclose={() => promotion = null} oncancel={(event) => { if (promotionPending) event.preventDefault(); }} aria-labelledby="promotion-title">
		{#if promotion}
			<h2 id="promotion-title">Set Production preference?</h2>
			<p>Production will use generation <code>{promotion.generation.id}</code> for this asset. Earlier generations remain available in Review.</p>
			{#if promotion.preference.generation_id}<p>Currently preferred <code>{promotion.preference.generation_id}</code></p>{/if}
			{#if promotionError}<p class="error-text" role="alert">{promotionError}</p>{/if}
			<div class="actions"><button class="secondary" disabled={promotionPending} onclick={() => promotionDialog?.close()}>Cancel</button><button class="primary" disabled={promotionPending} onclick={() => void confirmPromotion()}>{promotionPending ? 'Saving…' : 'Set preference'}</button></div>
		{/if}
	</dialog>
</main>

<style>
	main { min-width: 0; min-height: 0; height: 100%; display: flex; flex-direction: column; color: var(--wb-text, #1d2b30); }
	.section-heading, .actions, article { display: flex; align-items: center; justify-content: space-between; gap: .75rem; }
	h1, h2, p { margin-top: 0; }
	h1 { margin-bottom: .25rem; font-size: 1.2rem; }
	h2 { margin-bottom: .25rem; font-size: 1rem; }
	.state, .section-heading span { color: var(--wb-text-secondary, #52666d); }
	:global(.workbench-panes) { flex: 1; }
	.assets, .basket, .run-status { border: 1px solid var(--wb-divider, #d9e3e6); padding: .75rem; background: var(--wb-surface, #fff); }
	.assets { height: 100%; box-sizing: border-box; overflow: auto; border: 0; }
	.assets > .section-heading { margin-bottom: .55rem; }
	.basket { height: 100%; min-height: 0; box-sizing: border-box; overflow: auto; }
	.run-status { margin-top: .65rem; }
	.basket .state { margin: .55rem 0; }
	.run-actions { display: flex; align-items: end; flex-wrap: wrap; gap: .5rem; }
	.pane-actions { display: flex; flex-wrap: wrap; gap: .4rem; }
	.rail-label { margin: 0 0 .35rem; color: var(--wb-text-secondary); font-size: .7rem; letter-spacing: .08em; text-transform: uppercase; }
	.rail-nav { display: grid; gap: .25rem; margin-bottom: .9rem; }
	.rail-nav a, .rail-nav button { display: flex; width: 100%; justify-content: space-between; gap: .5rem; padding: .4rem .5rem; border: 0; border-radius: .3rem; color: inherit; background: transparent; font: inherit; text-align: left; text-decoration: none; }
	.rail-nav a:hover, .rail-nav button:hover, .rail-nav button.active { background: var(--wb-accent-soft, #e4f2f5); color: var(--wb-accent-strong, #176d7d); }
	.rail-scope { display: grid; gap: .35rem; margin-bottom: .9rem; }
	.rail-scope label { display: flex; align-items: center; gap: .4rem; }
	.rail-scope input { min-height: auto; width: 1rem; height: 1rem; margin: 0; accent-color: var(--wb-accent-strong); }
	.rail-filters { display: grid; gap: .65rem; }
	.rail-filters label { min-width: 0; }
	.rail-filters :is(input, select) { width: 100%; min-width: 0; }
	.rail-filters p { margin: 0; font-size: .8rem; }
	.basket ul { list-style: none; padding: 0; margin: .5rem 0; max-height: 8rem; overflow: auto; }
	.basket li { display: flex; align-items: center; justify-content: space-between; gap: .5rem; border-bottom: 1px solid var(--wb-divider, #d9e3e6); padding-block: .2rem; }
	.basket li span { overflow-wrap: anywhere; }
	.pane-heading { display: flex; align-items: center; justify-content: space-between; gap: .5rem; padding: .65rem .75rem; border-bottom: 1px solid var(--wb-divider, #d9e3e6); }
	.asset-details { display: grid; gap: .55rem; margin: .75rem; }
	.inspector-action { margin: .75rem; }
	.compact-run-status { margin: .75rem; padding-top: .75rem; border-top: 1px solid var(--wb-divider, #d9e3e6); }
	.compact-run-status h3 { margin: 0 0 .35rem; font-size: .85rem; }
	.compact-run-status p { margin: .45rem 0; }
	.asset-name { min-height: auto; padding: 0; border: 0; color: var(--wb-accent-strong, #176d7d); background: transparent; font: inherit; text-align: left; }
	.count { margin-left: .3rem; color: var(--wb-text-secondary, #52666d); font-size: .8em; }
	.asset-table { overflow: auto; }
	.view-mode { display: flex; align-items: center; gap: .3rem; font-size: var(--wb-font-caption); }.view-mode select { min-height: var(--wb-control-compact); }
	.card-browser { display: grid; grid-template-columns: repeat(auto-fill, minmax(12rem, 1fr)); gap: .65rem; padding: .2rem; }.card-browser.filmstrip { display: flex; overflow-x: auto; grid-template-columns: none; }.card-browser.filmstrip > button { flex: 0 0 13rem; }
	.asset-card, .preset-card { display: grid; justify-items: center; gap: .35rem; min-width: 0; padding: .45rem; border: 1px solid var(--wb-divider-strong); background: var(--wb-surface); color: var(--wb-text); text-align: left; }.asset-card strong, .preset-card strong { width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }.asset-card small, .preset-card small { width: 100%; color: var(--wb-text-secondary); }.asset-card.focused, .preset-card.focused { background: var(--wb-accent-soft); }.asset-card.chosen { outline: 3px solid var(--wb-accent-strong); outline-offset: -3px; }
	.preset-schematic { display: grid; align-content: center; gap: .3rem; min-height: 8rem; padding: .55rem; background: linear-gradient(145deg, var(--wb-surface-subtle), var(--wb-accent-soft)); }.preset-schematic.name-thumbnail { place-content: center; text-align: center; }.preset-schematic.name-thumbnail strong { font-size: var(--wb-font-heading); white-space: normal; }.preset-schematic span { display: inline-flex; width: fit-content; padding: .12rem .3rem; border: 1px solid var(--wb-divider-strong); border-radius: 999px; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }
	.inspector-image { display: grid; justify-content: center; padding: .75rem .75rem 0; }.inspector-image :global(.asset-thumb) { max-width: 100%; height: auto; aspect-ratio: 1; }
	table { width: 100%; min-width: 34rem; border-collapse: collapse; font-size: .86rem; }
	th, td { border-block: 1px solid var(--wb-divider, #d9e3e6); padding: .45rem .55rem; text-align: left; vertical-align: middle; }
	tbody tr { cursor: pointer; touch-action: manipulation; }
	.focused > td:first-child { box-shadow: inset 3px 0 0 var(--wb-accent); }
	th { position: sticky; top: 0; z-index: 1; background: var(--wb-surface-subtle, #f7fafb); }
	.sort-header { min-height: 0; padding: 0; border: 0; color: inherit; background: transparent; font: inherit; font-weight: 700; text-align: inherit; }
	.sort-header:hover { color: var(--wb-accent-strong, #176d7d); }
	.size { text-align: right; font-variant-numeric: tabular-nums; }
	.identifier { max-width: 15rem; font-size: .82em; overflow-wrap: anywhere; }
	.chosen { outline: 2px solid var(--wb-accent-strong); outline-offset: -2px; }
	.assets > button, .run-status > p { margin-top: .55rem; }
	button.secondary, a.secondary { background: var(--wb-surface-raised, #fff); color: var(--wb-text, #1d2b30); border-color: var(--wb-divider-strong, #bdcdd1); }
	dialog { max-width: min(32rem, calc(100vw - 2rem)); padding: 1.25rem; border: 1px solid var(--wb-divider, #d9e3e6); border-radius: .5rem; background: var(--wb-surface, #fff); color: inherit; }
	dialog::backdrop { background: rgb(15 30 34 / .5); }
	.preview-targets { list-style: none; padding: 0; margin: .55rem 0; max-height: 14rem; overflow: auto; }
	.preview-targets li { display: grid; gap: .2rem; padding: .5rem 0; border-top: 1px solid var(--wb-divider); overflow-wrap: anywhere; }
	article { padding: .65rem; border: 1px solid var(--wb-divider, #d9e3e6); }
	article > div { min-width: 0; }
	article p { margin-bottom: 0; color: var(--wb-text-secondary, #52666d); font-size: .8rem; overflow-wrap: anywhere; }
	article a, code { overflow-wrap: anywhere; }
	.generation-list { display: grid; gap: .45rem; }
	dl { display: flex; gap: .75rem; margin: 0; }
	dt { font-size: .75rem; color: var(--wb-text-secondary, #52666d); }
	dd { margin: .2rem 0 0; font-weight: 600; font-size: .82rem; }
	.success { color: var(--wb-good, #267a5c); }
	.warning { color: var(--wb-warn, #9a681c); }
	.error, .error-text { color: var(--wb-bad, #a4433b); overflow-wrap: anywhere; }
	@media (max-width: 700px) {
		article { align-items: start; flex-direction: column; }
		table { min-width: 28rem; }
	}

 .screen-reader-title { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
</style>
