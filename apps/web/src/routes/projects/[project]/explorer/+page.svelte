<script lang="ts">
	import { newRequestId } from '@pelagia/desktop-ui/request-id';
	import { appPath } from '#lib/app-path';
	import { onDestroy, onMount, tick, untrack } from 'svelte';
	import { confirmAction } from '../../../../lib/confirmation';
	import { page } from '$app/state';
	import WorkbenchPanes from '../../../../lib/workbench/WorkbenchPanes.svelte';
	import WorkspaceRail from '../../../../lib/workbench/WorkspaceRail.svelte';
	import ScientificImageViewer from '../../../../lib/imaging/ScientificImageViewer.svelte';
	import CorrectionInputs from '../../../../lib/explorer/CorrectionInputs.svelte';
	import PresetSettingsEditor from '../../../../lib/presets/PresetSettingsEditor.svelte';
	import { emptyCapabilities, loadPresetCapabilities } from '../../../../lib/presets/capabilities';
	import { anyCompatibility, initialPresetSettings, migrateLegacyMaskAugmentationSettings, presetSettingsValidationError, type CapabilityBundle, type MlEvidenceSettings, type PresetSettings, type ProcessingPreset } from '../../../../lib/presets/types';
	import { loadProductionTarget, updateProductionTarget, type ProductionPresetTarget } from '../../../../lib/presets/productionTarget';
	import { getWorkspace } from '#lib/workspace.svelte';
	import type { PelagiaClient, Schema } from '@pelagia/api-client';
	import ConfigurationBar from '../../../../lib/explorer/ConfigurationBar.svelte';
	import PresetLibraryPicker from '../../../../lib/explorer/PresetLibraryPicker.svelte';
	import StageNavigator from '../../../../lib/explorer/StageNavigator.svelte';
	import SourceFilmstrip from '../../../../lib/explorer/SourceFilmstrip.svelte';
	import PreviewCanvas from '../../../../lib/explorer/PreviewCanvas.svelte';
	import SegmentationFrame from '../../../../lib/explorer/SegmentationFrame.svelte';
	import CompareWorkspace from '../../../../lib/explorer/CompareWorkspace.svelte';
	import OracleEvidencePanel from '../../../../lib/explorer/OracleEvidencePanel.svelte';
	import { availableProduct, cloneSettings, stages, isSegmentationFrame, isBinaryProduct, requestProduct, productLabels, type ExplorerCorrectionInput, type ExplorerConfiguration, type ExplorerDefinition, type ExplorerInput, type ExplorerPresentation, type ExplorerPreview, type ExplorerProduct, type ExplorerStage } from '../../../../lib/explorer/types';
	import { readExplorerRamState, saveExplorerRamState } from '../../../../lib/explorer/session';
	import { canonicalExplorerJson, explorerArtifactToken, explorerAuthorityKey, explorerSettingsThrough, sameExplorerAuthority, type ExplorerAuthorityIdentity } from '../../../../lib/explorer/identity';

	type Asset = { id: string; filename: string; kind?: string };
	type AssetPage = { assets: Asset[]; next_after_id: string | null; matching_count: number };
	type SourcePreview = Schema['SourcePreviewResponse'];
	type ApiPreview = Schema['ExplorerProcessingPreviewResponse'];
	type PreviewIdentity = { correction_input: ExplorerCorrectionInput | null; input: ExplorerInput; settings: PresetSettings; compatibility: unknown; base_preset_revision_id: string | null; stage: ExplorerStage; product: ExplorerProduct };
	type PreviewRecord = { configurationId: string; identity: PreviewIdentity; preview: ExplorerPreview; receivedAt: number };
	type RamState = { results: Record<string, PreviewRecord>; sourcePreview: SourcePreview | null; sourceKey: string };
	type RouteAuthority = ExplorerAuthorityIdentity & { client: PelagiaClient; signal: AbortSignal; scopeKey: string };

	const workspace = getWorkspace();
	const lifetime = new AbortController();
	const previewBudget = 24 * 1024 * 1024;
	let capabilities = $state<CapabilityBundle>(emptyCapabilities);
	let presets = $state<ProcessingPreset[]>([]);
	let resolvedPresetSettings = $state<Record<string, PresetSettings>>({});
	const savedPresetSettings = $derived.by(() => {
		const revisionId = activeConfiguration?.base_preset_revision_id;
		if (!revisionId) return null;
		return presets.find((preset) => preset.current_revision.id === revisionId)?.current_revision.settings
			?? resolvedPresetSettings[revisionId] ?? null;
	});
	let assets = $state<Asset[]>([]);
	let assetCount = $state(0);
	let nextAssetId = $state<string | null>(null);
	let assetsLoading = $state(false);
	let selectedAssetId = $state('');
	let frameIndex = $state(0);
	let frameJump = $state('1');
	let focusedBinding = $state<ExplorerInput | null>(null);
	// Retained only for compatibility with older unsaved browser sessions.
	let legacySample = $state<ExplorerInput[]>([]);
	let legacyNotes = $state<string | null>(null);
	let sourcePreview = $state<SourcePreview | null>(null);
	let sourceKey = $state('');
	let sourceLoading = $state(false);
	let sourceBindingError = $state('');
	let sourceChanged = $state(false);
	let bindingRefreshPending = $state(false);
	let configurations = $state<ExplorerConfiguration[]>([]);
	let activeConfigurationId = $state('');
	let comparisonIds = $state<string[]>([]);
	let presentation = $state<ExplorerPresentation>('develop');
	let selectedStage = $state<ExplorerStage>('source');
	let evidenceVisited = $state(false);
	let evidenceStatus = $state<'ready' | 'pending' | 'stale' | 'not_run' | 'unavailable'>('not_run');
	let selectedProduct = $state<ExplorerProduct>('source');
	let results = $state<Record<string, PreviewRecord>>({});
	let pending = $state<Record<string, boolean>>({});
	let blockedPreviews = $state<Record<string, { key: string; message: string; cancelled?: boolean }>>({});
	let controlsValid = $state(true);
	let filterOpen = $state(true);
	let initializing = $state(true);
	let notice = $state('');
	let noticeError = $state(false);
	let presetDialogConfigurationId = $state('');
	let presetDialogError = $state('');
	let savingNamedPreset = $state(false);
	let presetPickerOpen = $state(false);
	let pendingTargetUpdate = $state<{ target: ProductionPresetTarget; presetName: string; revisionId: string; revisionNumber: number } | null>(null);
	let targetUpdateBusy = $state(false);
	let targetPrompt = $state<HTMLDialogElement | null>(null);
	let runtimeSessionId = $state('');
	let routeAuthority: RouteAuthority | null = null;
	let assetController: AbortController | null = null;
	let assetVersion = 0;
	let sourceController: AbortController | null = null;
	let previewController: AbortController | null = null;
	let inFlightPreview: { configurationId: string; identity: PreviewIdentity } | null = null;
	let previewBatchRunning = $state(false);
	let previewBatchVersion = 0;
	let queuedConfigurationIds = $state<Set<string>>(new Set());
	let autoPreviewContextFingerprint = '';
	let autoPreviewDueAt = 0;
	let autoPreviewPriorityId: string | null = null;
	let previewVersion = 0;
	let debounceTimer: number | null = null;

	const sourceCurrent = $derived(!sourceChanged && sourceKey === inputKey(selectedInput()) ? sourcePreview : null);
	const activeConfiguration = $derived(configurations.find((item) => item.id === activeConfigurationId) ?? null);
	const activeIdentity = $derived(activeConfiguration ? identityFor(activeConfiguration) : null);
	const activeRecord = $derived(activeConfiguration ? recordFor(activeConfiguration) : null);
	const activeResultCurrent = $derived(Boolean(activeConfiguration && isCurrent(activeConfiguration)));
	const activePreview = $derived(activeResultCurrent ? activeRecord?.preview ?? null : null);
	const activeProduct = $derived(availableProduct(activePreview, selectedProduct));
	const displayRecord = $derived(sourceCurrent && activeRecord && activeIdentity && sameDisplayContext(activeRecord.identity, activeIdentity) ? activeRecord : null);
	const displayPreview = $derived(displayRecord?.preview ?? null);
	const displayProduct = $derived(availableProduct(displayPreview, selectedProduct));
	const displayingStale = $derived(Boolean(displayRecord && !activeResultCurrent));
	const overlayRegions = $derived((selectedStage === 'roi_refinement' ? displayPreview?.preview.refinements : selectedStage === 'segmentation' ? displayPreview?.preview.candidates : [])?.map((roi, index) => ({ x: roi.bbox.x, y: roi.bbox.y, width: roi.bbox.w, height: roi.bbox.h, label: String(index + 1), color: selectedStage === 'roi_refinement' ? '#60d5a2' : '#f4b942', coordinateSpace: roi.coordinate_space === 'processed_frame_pixels_with_source_origin' ? 'source' as const : 'image' as const })) ?? []);
	const coordinateOrigin = $derived(displayPreview?.preview.coordinate_system.origin_in_source_pixels);
	const sourceBindingMismatch = $derived(Boolean(focusedBinding && sourcePreview && sourceKey && inputKey(focusedBinding) !== sourceKey));
	const sourceBindingRecoveryNeeded = $derived(bindingRefreshPending || sourceBindingMismatch || sourceChanged);
	const activeSettingsError = $derived(activeConfiguration && selectedStage !== 'source' ? stageSettingsError(activeConfiguration, selectedStage) : null);
	const correctionError = $derived(activeConfiguration ? correctionInputError(activeConfiguration) : null);
	const canSave = $derived(['editor', 'manager', 'admin'].includes(workspace.project?.role ?? ''));
	const canManageTarget = $derived(['manager', 'admin'].includes(workspace.project?.role ?? ''));
	const selectedConfigs = $derived(configurations.filter((item) => comparisonIds.includes(item.id)));
	const productsForStage = $derived(stages.find((item) => item.id === selectedStage)?.products ?? []);
	const selectedAssetOutsideResults = $derived(Boolean(selectedAssetId && !assets.some((asset) => asset.id === selectedAssetId)));
	const selectedAssetLabel = $derived(sourcePreview?.source.filename ?? selectedAssetId);
	const comparablePreviews = $derived(Object.fromEntries(configurations.map((config) => [config.id, selectedStage === 'source' && sourceCurrent ? sourcePreviewBundle(sourceCurrent) : isCurrent(config) ? recordFor(config)?.preview ?? null : null])) as Record<string, ExplorerPreview | null>);
	const staleConfigurationIds = $derived(new Set(configurations.filter((config) => Boolean(recordFor(config)) && !isCurrent(config)).map((config) => config.id)));
	const errors = $derived(Object.fromEntries(configurations.map((configuration) => {
		const failure = blockedPreviews[configuration.id];
		return [configuration.id, failure?.key === previewIdentityKey(identityFor(configuration)) ? failure.message : ''];
	})));
	const previewBusy = $derived(previewBatchRunning || Object.values(pending).some(Boolean));
	const previewUnavailableReasons = $derived(Object.fromEntries(configurations.map((configuration) => [configuration.id, previewUnavailableReason(configuration.id)])) as Record<string, string | null>);
	const stageStatus: Partial<Record<ExplorerStage, 'ready' | 'pending' | 'stale' | 'not_run' | 'unavailable'>> = $derived(stageStates());
	const displayArtifactToken = $derived(displayRecord ? explorerArtifactToken({
		input: displayRecord.identity.input,
		settings: displayRecord.identity.settings,
		stage: displayRecord.identity.stage,
		product: displayRecord.identity.product,
	}, {
		source_revision: (displayPreview?.provenance as { source_revision?: unknown } | undefined)?.source_revision ?? displayRecord.identity.input.source_revision ?? null,
		source_array_hash: (displayPreview?.provenance as { source_array_hash?: unknown } | undefined)?.source_array_hash ?? displayRecord.identity.input.source_array_hash ?? null,
		settings_hash: displayPreview?.provenance.settings_hash ?? null,
		operation_keys: displayPreview?.reuse?.operation_keys ?? null,
	}) : '');
	const displayObservationId = $derived(displayRecord ? canonicalExplorerJson({ input: displayRecord.identity.input, stage: displayRecord.identity.stage, product: displayRecord.identity.product }) : '');
	const evidenceRequestBody = $derived.by(() => {
		const input = selectedInput(); const item = activeConfiguration;
		if (!input || !item) return null;
		return {
			registered_asset_id: input.registered_asset_id,
			frame_index: input.frame_index,
			...(item.base_preset_revision_id ? { preset_revision_id: item.base_preset_revision_id } : {}),
			settings_draft: plain(explorerSettingsThrough(item.settings, 'ml_evidence')),
			...(item.settings.preprocessing?.correction_mode !== 'none' && item.correction_input ? { correction_input: plain(item.correction_input) } : {}),
			compatibility: plain(item.compatibility),
			preview_session_id: runtimeSessionId || undefined,
			expected_source_revision: input.source_revision ?? undefined,
			expected_source_array_hash: input.source_array_hash ?? undefined,
		};
	});
	const evidenceIdentityKey = $derived(activeConfiguration && sourceCurrent ? previewIdentityKey(identityFor(activeConfiguration, 'ml_evidence', 'refinements')) : '');
	const evidenceDisabled = $derived(Boolean(
		!activeConfiguration?.settings.roi_refinement || previewBusy || !evidenceRequestBody || !controlsValid || activeSettingsError || correctionError || sourceBindingRecoveryNeeded,
	));

	function plain<T>(value: T): T { return JSON.parse(JSON.stringify(value)) as T; }
	function message(reason: unknown): string { return reason instanceof Error ? reason.message : 'Explorer could not complete that request.'; }
	function newId(): string { return `configuration-${newRequestId()}`; }
	function currentAuthorityIdentity(): ExplorerAuthorityIdentity | null {
		const userId = workspace.user?.id; const projectId = workspace.project?.id ?? workspace.project?.project_key;
		return userId && projectId ? { server: workspace.server, userId, projectId } : null;
	}
	function captureRouteAuthority(): RouteAuthority | null {
		const identity = currentAuthorityIdentity(); const client = workspace.client;
		return identity && client ? { ...identity, client, signal: workspace.signal, scopeKey: explorerAuthorityKey(identity) } : null;
	}
	function authorityIsCurrent(authority: RouteAuthority | null = routeAuthority): authority is RouteAuthority {
		const current = currentAuthorityIdentity();
		return Boolean(authority && current && authority.client === workspace.client && authority.signal === workspace.signal && sameExplorerAuthority(authority, current));
	}
	function inputKey(input: ExplorerInput | null): string { return input ? `${input.registered_asset_id}:${input.frame_index}:${input.source_checksum ?? ''}:${canonicalExplorerJson(input.source_revision ?? null)}:${input.source_array_hash ?? ''}` : ''; }
	function sourceBindingFromPreview(source: SourcePreview['source']): ExplorerInput {
		const provenance = source as unknown as { source_revision?: ExplorerInput['source_revision']; source_array_hash?: string | null };
		return { registered_asset_id: source.registered_asset_id, frame_index: source.frame_index, source_checksum: source.checksum, ...(provenance.source_revision ? { source_revision: provenance.source_revision } : {}), ...(provenance.source_array_hash ? { source_array_hash: provenance.source_array_hash } : {}) };
	}
	function sourcePreviewBundle(source: SourcePreview): ExplorerPreview {
		const input = sourceBindingFromPreview(source.source);
		return {
			source: { ...source.source, frame_count: source.source.frame_count ?? null },
			preview: {
				coordinate_system: { origin_in_source_pixels: { x: 0, y: 0 } },
				stages: [{ id: 'source', label: 'Source frame', image_data_url: source.data_url, available: true, coordinate_space: 'source_pixels', width_px: source.source.width_px, height_px: source.source.height_px }],
				candidates: [], refinements: [], counts: {}, timings_ms: {}, effective_preprocessing: {},
			},
			provenance: {
				settings_hash: canonicalExplorerJson(input), draft: true,
				source_input: input, source_checksum: input.source_checksum ?? null,
				source_revision: input.source_revision ?? null, source_array_hash: input.source_array_hash ?? null,
			},
			reuse: { source: true, cache_status: 'source-preview' }, warnings: [],
		};
	}
	function selectedInput(): ExplorerInput | null {
		if (!selectedAssetId) return null;
		if (focusedBinding && focusedBinding.registered_asset_id === selectedAssetId && focusedBinding.frame_index === frameIndex) return focusedBinding;
		const source = sourcePreview?.source;
		return source ? sourceBindingFromPreview(source) : { registered_asset_id: selectedAssetId, frame_index: frameIndex };
	}
	function identityFor(config: ExplorerConfiguration, stage = selectedStage, product = selectedProduct): PreviewIdentity {
		const settings = explorerSettingsThrough(config.settings, stage);
		const correctionMode = settings.preprocessing?.correction_mode;
		return {
			correction_input: correctionMode && correctionMode !== 'none' ? plain(config.correction_input ?? null) : null,
			input: selectedInput() ?? { registered_asset_id: selectedAssetId, frame_index: frameIndex },
			settings: plain(settings), compatibility: plain(config.compatibility),
			base_preset_revision_id: config.base_preset_revision_id ?? null, stage, product,
		};
	}
	function stageSettingsError(configuration: ExplorerConfiguration, stage: ExplorerStage): string | null {
		const settings = explorerSettingsThrough(configuration.settings, stage);
		if ((stage === 'roi_refinement' || stage === 'ml_evidence') && !settings.segmentation) {
			return 'Enable Segmentation before previewing ROI refinement.';
		}
		return presetSettingsValidationError(settings, capabilities);
	}
	function correctionInputError(configuration: ExplorerConfiguration): string | null {
		const mode = configuration.settings.preprocessing?.correction_mode;
		if (!mode || mode === 'none') return null;
		const binding = configuration.correction_input;
		if (binding && binding.method === mode && 'support_frames' in binding) return null;
		const window = binding && binding.method === mode && 'window_size' in binding
			? binding.window_size : configuration.settings.preprocessing?.correction_window_size ?? 1;
		return Number.isInteger(window) && Number(window) >= 1 ? null : 'Correction window must be a positive whole number.';
	}
	function sameIdentity(left: PreviewIdentity, right: PreviewIdentity): boolean { return previewIdentityKey(left) === previewIdentityKey(right); }
	function sameDisplayContext(left: PreviewIdentity, right: PreviewIdentity): boolean { return inputKey(left.input) === inputKey(right.input) && left.stage === right.stage && requestProduct(left.product) === requestProduct(right.product); }
	function previewCacheKey(configurationId: string, stage: ExplorerStage, product: ExplorerProduct): string {
		return JSON.stringify([configurationId, stage, requestProduct(product)]);
	}
	function recordFor(configuration: ExplorerConfiguration): PreviewRecord | null {
		return results[previewCacheKey(configuration.id, selectedStage, selectedProduct)] ?? null;
	}
	function isCurrent(config: ExplorerConfiguration): boolean {
		const record = recordFor(config);
		return Boolean(sourceCurrent && record && sameIdentity(record.identity, identityFor(config)));
	}
	function config(settings: PresetSettings, revision: string | null, name: string, compatibility = anyCompatibility()): ExplorerConfiguration { return { id: newId(), name, settings: cloneSettings(settings), compatibility: plain(compatibility), base_preset_revision_id: revision, locked: false, is_baseline: configurations.length === 0 }; }
	function migrateConfigurations(values: ExplorerConfiguration[], options: CapabilityBundle): ExplorerConfiguration[] {
		return values.map((item) => ({ ...item, settings: migrateLegacyMaskAugmentationSettings(item.settings, options) }));
	}
	function definition(): ExplorerDefinition {
		const input = selectedInput();
		// Preserve historical browser state although the streamlined workbench no
		// longer adds samples or experiment notes.
		return { configurations: plain(configurations), active_configuration_id: activeConfigurationId, focused_input: input, sample: plain(legacySample), notes: legacyNotes, view_state: { presentation, selected_stage_id: selectedStage, selected_product: selectedProduct, comparison_configuration_ids: comparisonIds, active_configuration_id: activeConfigurationId } };
	}
	function persist(authority: RouteAuthority | null = routeAuthority): void {
		if (!authorityIsCurrent(authority)) return;
		try { sessionStorage.setItem(authority.scopeKey, JSON.stringify({ definition: definition(), runtimeSessionId })); } catch { /* optional client state */ }
		saveExplorerRamState<RamState>(authority.client, authority.scopeKey, authority.signal, { results, sourcePreview, sourceKey });
	}
	function restore(authority: RouteAuthority): void {
		if (!authorityIsCurrent(authority)) return;
		try {
			const stored = JSON.parse(sessionStorage.getItem(authority.scopeKey) ?? 'null') as { definition?: ExplorerDefinition; runtimeSessionId?: string } | null;
			if (!stored?.definition?.configurations?.length) return;
			const state = stored.definition;
			configurations = state.configurations; activeConfigurationId = state.active_configuration_id;
			selectedAssetId = state.focused_input?.registered_asset_id ?? ''; frameIndex = state.focused_input?.frame_index ?? 0; focusedBinding = state.focused_input ?? null; frameJump = String(frameIndex + 1); legacySample = Array.isArray(state.sample) ? state.sample : []; legacyNotes = state.notes ?? null;
			presentation = state.view_state?.presentation === 'compare' ? 'compare' : 'develop'; selectedStage = state.view_state?.selected_stage_id ?? 'source'; evidenceVisited = selectedStage === 'ml_evidence'; selectedProduct = state.view_state?.selected_product ?? 'source'; comparisonIds = state.view_state?.comparison_configuration_ids ?? [activeConfigurationId];
			runtimeSessionId = stored.runtimeSessionId ?? '';
		} catch { /* invalid browser state is safely ignored */ }
		if (authorityIsCurrent(authority)) {
			const ram = readExplorerRamState<RamState>(authority.client, authority.scopeKey);
			if (ram) { results = ram.results; sourcePreview = ram.sourcePreview; sourceKey = ram.sourceKey; }
		}
	}
	function setStage(stage: ExplorerStage): void { if (stage === selectedStage) return; controlsValid = true; selectedStage = stage; if (stage === 'ml_evidence') evidenceVisited = true; selectedProduct = stages.find((item) => item.id === stage)?.products[0] ?? 'source'; persist(); }
	function stageEnabledFor(configuration: ExplorerConfiguration, stage: ExplorerStage): boolean { return stage === 'source' || (stage === 'ml_evidence' ? Boolean(configuration.settings.roi_refinement) : Boolean(configuration.settings[stage])); }
	function stageEnabled(stage: ExplorerStage): boolean { return Boolean(activeConfiguration && stageEnabledFor(activeConfiguration, stage)); }
	function enableStage(stage: ExplorerStage): void { if (!activeConfiguration || stage === 'source' || stage === 'ml_evidence') return; const defaults = plain(initialPresetSettings(capabilities)[stage] ?? {}); if (stage === 'preprocessing') delete defaults.correction_mode; updateConfig(activeConfiguration.id, { settings: { ...activeConfiguration.settings, [stage]: defaults } }); }
	async function disableStage(stage: ExplorerStage): Promise<void> {
		const configuration = activeConfiguration;
		const projectId = workspace.project?.id;
		if (!configuration || configuration.locked || stage === 'source' || stage === 'ml_evidence') return;
		if (!await confirmAction(`Disable ${stage.replaceAll('_', ' ')}? Downstream settings are preserved, but they will remain unavailable until this stage is enabled again.`)) return;
		if (workspace.project?.id !== projectId || activeConfiguration?.id !== configuration.id || activeConfiguration.locked) return;
		updateConfig(activeConfiguration.id, { settings: { ...activeConfiguration.settings, [stage]: undefined } });
	}
	function selectConfig(id: string): void { activeConfigurationId = id; controlsValid = true; if (!comparisonIds.includes(id)) comparisonIds = [...comparisonIds, id]; persist(); }
	function updateConfig(id: string, update: Partial<ExplorerConfiguration>): void { configurations = configurations.map((item) => item.id === id ? { ...item, ...update } : item); persist(); }
	function updateSettings(id: string, settings: PresetSettings): void {
		const existing = configurations.find((item) => item.id === id);
		if (!existing || existing.locked || savingNamedPreset) return;
		const correctionMode = settings.preprocessing?.correction_mode;
		// Support frames describe a particular scientific operation. A user who
		// changes that operation must choose a new population rather than carrying
		// the old one into an incompatible correction.
		const correction_input = existing?.correction_input?.method === correctionMode
			? existing?.correction_input ?? null
			: null;
		updateConfig(id, { settings: plain(settings), correction_input });
	}
	function updateMlEvidence(id: string, value: MlEvidenceSettings): void {
		const existing = configurations.find((item) => item.id === id);
		if (!existing || existing.locked || savingNamedPreset) return;
		const ml_evidence = value.enabled
			? { enabled: true, model_ref: value.model_ref ?? '', model_fingerprint_sha256: value.model_fingerprint_sha256 ?? '' }
			: { enabled: false };
		updateConfig(id, { settings: { ...existing.settings, ml_evidence } });
	}
	function removeConfig(id: string): void { if (configurations.length < 2) return; configurations = configurations.filter((item) => item.id !== id); comparisonIds = comparisonIds.filter((item) => item !== id); if (activeConfigurationId === id) activeConfigurationId = configurations[0].id; if (!configurations.some((item) => item.is_baseline)) configurations = configurations.map((item, index) => index ? item : { ...item, is_baseline: true }); persist(); }
	function chooseInput(assetId: string, nextFrame = 0, binding: ExplorerInput | null = null): void { selectedAssetId = assetId; frameIndex = Math.max(0, nextFrame); focusedBinding = binding; frameJump = String(frameIndex + 1); sourcePreview = null; sourceKey = ''; sourceBindingError = ''; sourceChanged = false; bindingRefreshPending = false; void loadSource(); persist(); }
	function refreshInputBinding(): void {
		// Rebinding is deliberately explicit: the stored workbench binding continues
		// to refer to its original source identity until this read succeeds.
		retirePreviewBatch({ abort: true }); pending = {}; blockedPreviews = {};
		// Retain the old focused binding until the unguarded read succeeds. Other
		// actions can persist while this is in flight, and must never erase it.
		sourcePreview = null; sourceKey = ''; sourceBindingError = ''; sourceChanged = false; bindingRefreshPending = true;
		noticeError = false; notice = '';
		void loadSource(true);
	}
	function stageStates(): Partial<Record<ExplorerStage, 'ready' | 'pending' | 'stale' | 'not_run' | 'unavailable'>> {
		const result: Partial<Record<ExplorerStage, 'ready' | 'pending' | 'stale' | 'not_run' | 'unavailable'>> = { source: sourceCurrent ? 'ready' : sourceLoading ? 'pending' : sourceBindingRecoveryNeeded ? 'stale' : sourceBindingError ? 'unavailable' : 'not_run' };
		const configuration = activeConfiguration;
		const records = Object.values(results).filter((record) => record.configurationId === activeConfigurationId);
		for (const stage of stages.slice(1)) {
			if (stage.id === 'ml_evidence') { result[stage.id] = stageEnabled('ml_evidence') ? evidenceStatus : 'unavailable'; continue; }
			if (!configuration || !stageEnabledFor(configuration, stage.id)) result[stage.id] = 'unavailable';
			else if (pending[activeConfigurationId] && stage.id === selectedStage) result[stage.id] = 'pending';
			else {
				const evidence = records.filter((record) => record.identity.stage === stage.id ||
					Boolean(record.preview.reuse?.operation_keys?.[stage.id]));
				const current = Boolean(sourceCurrent) && evidence.some((record) => {
					const product = stage.products[0];
					const observed = { ...record.identity, stage: stage.id, product,
						settings: explorerSettingsThrough(record.identity.settings, stage.id) };
					return sameIdentity(observed, identityFor(configuration, stage.id, product));
				});
				result[stage.id] = current ? 'ready' : evidence.length ? 'stale' : 'not_run';
			}
		}
		return result;
	}

	async function loadAssets(reset = true): Promise<void> {
		const authority = routeAuthority;
		if (!authorityIsCurrent(authority) || (!reset && !nextAssetId)) return;
		assetController?.abort(); const controller = assetController = new AbortController(); const version = ++assetVersion;
		const afterId = reset ? null : nextAssetId;
		assetsLoading = true;
		try {
			const query = new URLSearchParams({ limit: '50' }); if (afterId) query.set('after_id', afterId);
			const response = await authority.client.request<AssetPage>(`/v2/assets?${query}`, { signal: AbortSignal.any([authority.signal, lifetime.signal, controller.signal]) });
			if (!authorityIsCurrent(authority) || controller.signal.aborted || version !== assetVersion) return;
			assets = reset ? response.assets : [...assets, ...response.assets.filter((asset) => !assets.some((old) => old.id === asset.id))]; assetCount = response.matching_count; nextAssetId = response.next_after_id;
		} catch (reason) { if (authorityIsCurrent(authority) && !controller.signal.aborted && version === assetVersion) { noticeError = true; notice = message(reason); } }
		finally { if (assetController === controller && authorityIsCurrent(authority)) assetsLoading = false; }
	}
	async function resolveRequestedPreset(authority: RouteAuthority): Promise<ExplorerConfiguration | null> {
		const requested = page.url.searchParams.get('preset_revision_id');
		if (!requested || !authorityIsCurrent(authority)) return null;
		const resolved = await authority.client.request<{ preset_revision_id: string; resolved_settings: PresetSettings; preset_id: string }>(`/v2/preset-revisions/${encodeURIComponent(requested)}/resolve`, { method: 'POST', signal: authority.signal, body: JSON.stringify({}) });
		const [preset, history] = await Promise.all([
			authority.client.request<ProcessingPreset>(`/v2/presets/${encodeURIComponent(resolved.preset_id)}`, { signal: authority.signal }),
			authority.client.request<{ revisions: { id: string; compatibility?: ExplorerConfiguration['compatibility'] }[] }>(`/v2/presets/${encodeURIComponent(resolved.preset_id)}/revisions`, { signal: authority.signal }),
		]);
		if (!authorityIsCurrent(authority)) return null;
		const revision = history.revisions.find((item) => item.id === resolved.preset_revision_id);
		resolvedPresetSettings[resolved.preset_revision_id] = resolved.resolved_settings;
		return config(migrateLegacyMaskAugmentationSettings(resolved.resolved_settings, capabilities), resolved.preset_revision_id, preset.name, revision?.compatibility ?? anyCompatibility());
	}
	async function loadFoundation(): Promise<void> {
		const authority = routeAuthority; if (!authorityIsCurrent(authority)) return; initializing = true;
		try {
			const [library, options] = await Promise.all([authority.client.request<{ presets: ProcessingPreset[] }>('/v2/presets', { signal: authority.signal }), loadPresetCapabilities(authority.client, authority.signal), loadAssets()]);
			if (!authorityIsCurrent(authority)) return;
			presets = library.presets; capabilities = options;
			configurations = migrateConfigurations(configurations, options);
			const exact = await resolveRequestedPreset(authority);
			if (!authorityIsCurrent(authority)) return;
			if (exact) { const existing = configurations.find((item) => item.base_preset_revision_id === exact.base_preset_revision_id); if (existing) selectConfig(existing.id); else { configurations = [...configurations, exact]; selectConfig(exact.id); } }
			else if (!configurations.length) { const initial = config(initialPresetSettings(options), null, 'Configuration A'); configurations = [initial]; activeConfigurationId = initial.id; comparisonIds = [initial.id]; }
			const requestedAsset = page.url.searchParams.get('asset_id');
			const requestedFrame = Number(page.url.searchParams.get('frame_index') ?? '0');
			const targetFrame = Number.isInteger(requestedFrame) && requestedFrame >= 0 ? requestedFrame : 0;
			if (requestedAsset && (requestedAsset !== selectedAssetId || targetFrame !== frameIndex)) {
				chooseInput(requestedAsset, targetFrame);
			} else if (selectedAssetId) {
				void loadSource();
			}
			persist();
		} catch (reason) { if (authorityIsCurrent(authority)) { noticeError = true; notice = message(reason); } } finally { if (authorityIsCurrent(authority)) initializing = false; }
	}
	async function loadSource(refreshBinding = false): Promise<void> {
		const authority = routeAuthority; const asset = selectedAssetId; const frame = frameIndex;
		if (!authorityIsCurrent(authority) || !asset) return;
		const expectedBinding = refreshBinding ? null : focusedBinding;
		sourceController?.abort(); const controller = sourceController = new AbortController(); sourcePreview = null; sourceKey = ''; sourceBindingError = ''; sourceLoading = true;
		const deadline = AbortSignal.timeout(20_000);
		try {
			const raw = await authority.client.request<ApiPreview>('/v2/explorer/processing-preview', { method: 'POST', signal: AbortSignal.any([authority.signal, lifetime.signal, controller.signal, deadline]), body: JSON.stringify({ registered_asset_id: asset, frame_index: frame, preview_session_id: runtimeSessionId || undefined, target_stage: 'source', target_product: 'source', ...(expectedBinding?.source_revision ? { expected_source_revision: expectedBinding.source_revision } : {}), ...(expectedBinding?.source_array_hash ? { expected_source_array_hash: expectedBinding.source_array_hash } : {}) }) });
			if (!authorityIsCurrent(authority) || controller.signal.aborted || asset !== selectedAssetId || frame !== frameIndex) return;
			const image = raw.preview.stages.find((stage) => stage.id === 'source')?.image_data_url;
			if (!image) throw new Error('The source preview did not provide source pixels.');
			const response = { data_url: image, source: { ...raw.source, source_revision: raw.provenance.source_revision, source_array_hash: raw.provenance.source_array_hash }, preview_capabilities: { raw: true, advanced: true } } as SourcePreview;
			const reusedSession = (raw.reuse as Record<string, unknown> | null | undefined)?.preview_session_id;
			if (typeof reusedSession === 'string') runtimeSessionId = reusedSession;
			sourcePreview = response; const observed = sourceBindingFromPreview(response.source); if (refreshBinding || !focusedBinding) focusedBinding = observed; sourceKey = inputKey(observed); bindingRefreshPending = false; sourceChanged = false; persist(authority);
		} catch (reason) {
			if (authorityIsCurrent(authority) && !controller.signal.aborted) {
				sourceBindingError = deadline.aborted ? 'Source preview timed out.' : message(reason);
				sourceChanged = /explicitly refresh the input binding/i.test(sourceBindingError);
			}
		} finally { if (sourceController === controller && authorityIsCurrent(authority)) sourceLoading = false; }
	}
	function cacheResult(record: PreviewRecord): void {
		const key = previewCacheKey(record.configurationId, record.identity.stage, record.identity.product);
		const next = { ...results, [key]: record };
		let bytes = 0;
		const entries = Object.entries(next).map(([id, item]) => {
			const size = JSON.stringify(item).length * 2;
			bytes += size;
			return { id, size, receivedAt: item.receivedAt };
		});
		// The displayed comparison is bounded to three results. Keep those
		// entries until the view changes so evicting one cannot cause the
		// automatic preview queue to alternate between configurations.
		const displayed = new Set(desiredConfigurationIds().map((id) =>
			previewCacheKey(id, selectedStage, selectedProduct)));
		displayed.add(key);
		for (const entry of entries.sort((left, right) => left.receivedAt - right.receivedAt)) {
			if (bytes <= previewBudget) break;
			if (displayed.has(entry.id)) continue;
			delete next[entry.id];
			bytes -= entry.size;
		}
		results = next;
	}
	function previewReadinessReason(configurationId: string): string | null {
		const configuration = configurations.find((item) => item.id === configurationId);
		if (initializing) return 'Explorer is still loading its scientific capabilities.';
		if (!configuration) return 'This configuration is no longer available.';
		if (selectedStage === 'source') return sourceCurrent ? null : sourceBindingRecoveryNeeded ? 'Refresh the saved source binding before viewing it.' : 'Load an exact source frame before viewing it.';
		if (!sourceCurrent) return sourceBindingRecoveryNeeded ? 'Refresh the saved source binding before previewing.' : 'Load an exact source frame before previewing.';
		if (!stageEnabledFor(configuration, selectedStage)) return `${selectedStage.replaceAll('_', ' ')} is not configured for this configuration.`;
		if (configurationId === activeConfigurationId && !controlsValid) return 'Complete the active numeric field before previewing.';
		const correction = correctionInputError(configuration);
		if (correction) return correction;
		return stageSettingsError(configuration, selectedStage);
	}
	function previewUnavailableReason(configurationId: string): string | null {
		return previewReadinessReason(configurationId);
	}
	function previewIdentityKey(identity: PreviewIdentity): string {
		return canonicalExplorerJson({ ...identity, product: requestProduct(identity.product) });
	}
	function desiredConfigurationIds(): string[] {
		const requested = presentation === 'compare' ? comparisonIds : [activeConfigurationId];
		const requestedIds = new Set(requested);
		return configurations.filter((item) => requestedIds.has(item.id)).slice(0, 3).map((item) => item.id);
	}
	function automaticPreviewContext(): string {
		const desiredIds = desiredConfigurationIds();
		return canonicalExplorerJson({
			authority: currentAuthorityIdentity(), initializing, controlsValid,
			source_key: sourceKey, source_current: Boolean(sourceCurrent),
			source_binding_recovery_needed: sourceBindingRecoveryNeeded,
			mode: presentation === 'compare' ? 'compare' : 'active',
			input: selectedInput(), stage: selectedStage, product: requestProduct(selectedProduct),
			configurations: desiredIds.map((id) => {
				const item = configurations.find((configuration) => configuration.id === id)!;
				return { id, identity: previewIdentityKey(identityFor(item)), unavailable: previewReadinessReason(id) };
			}),
		});
	}
	function desiredPreviewQueue(): string[] {
		// A source comparison uses the already-loaded source frame and must never
		// enqueue a processing request merely to render identical pixels per preset.
		if (selectedStage === 'source' || selectedStage === 'ml_evidence') return [];
		const ids = desiredConfigurationIds();
		const ordered = autoPreviewPriorityId && ids.includes(autoPreviewPriorityId)
			? [autoPreviewPriorityId, ...ids.filter((id) => id !== autoPreviewPriorityId)]
			: ids;
		const needed: string[] = [];
		for (const id of ordered) {
			const item = configurations.find((configuration) => configuration.id === id);
			if (!item || previewReadinessReason(id)) continue;
			const key = previewIdentityKey(identityFor(item));
			if (isCurrent(item) || blockedPreviews[id]?.key === key || pending[id]) continue;
			needed.push(id);
		}
		return needed;
	}
	function abortPreviewRequest(): void {
		const runningId = inFlightPreview?.configurationId ?? null;
		previewController?.abort(); previewController = null; inFlightPreview = null; previewVersion += 1;
		if (runningId) {
			pending = { ...pending, [runningId]: false };
		}
	}
	function retirePreviewBatch({ abort = true }: { abort?: boolean } = {}): void {
		if (debounceTimer) clearTimeout(debounceTimer); debounceTimer = null;
		previewBatchVersion += 1; previewBatchRunning = false; queuedConfigurationIds = new Set(); autoPreviewPriorityId = null;
		if (abort) abortPreviewRequest();
	}
	function scheduleAutomaticPreviews(delay = 350): void {
		if (debounceTimer) clearTimeout(debounceTimer);
		debounceTimer = null;
		const needed = untrack(() => desiredPreviewQueue());
		queuedConfigurationIds = new Set(needed.filter((id) => id !== inFlightPreview?.configurationId));
		if (!needed.length || previewBatchRunning) return;
		const wait = Math.max(0, autoPreviewDueAt - Date.now(), delay);
		debounceTimer = window.setTimeout(() => { debounceTimer = null; void drainAutomaticPreviews(); }, wait);
	}
	type PreviewRunOutcome = 'completed' | 'failed' | 'retired' | 'unavailable';
	async function executePreview(configId: string, batchVersion: number | null): Promise<PreviewRunOutcome> {
		// ML evidence uses its explicit remote Run action, never classical auto-preview.
		if (selectedStage === 'ml_evidence') return 'unavailable';
		if (debounceTimer) clearTimeout(debounceTimer);
		debounceTimer = null;
		const authority = routeAuthority; const item = configurations.find((config) => config.id === configId); const input = selectedInput();
		const unavailable = previewReadinessReason(configId);
		if (!authorityIsCurrent(authority) || !item || !input || unavailable) {
			return 'unavailable';
		}
		if (batchVersion !== null && (batchVersion !== previewBatchVersion || !previewBatchRunning)) return 'retired';
		previewController?.abort(); const controller = previewController = new AbortController(); const version = ++previewVersion; const identity = identityFor(item); inFlightPreview = { configurationId: configId, identity }; pending = { ...pending, [configId]: true };
		const deadline = AbortSignal.timeout(20_000);
		try {
			const response = await authority.client.request<ApiPreview>('/v2/explorer/processing-preview', { method: 'POST', signal: AbortSignal.any([authority.signal, lifetime.signal, controller.signal, deadline]), body: JSON.stringify({ registered_asset_id: input.registered_asset_id, frame_index: input.frame_index, ...(item.base_preset_revision_id ? { preset_revision_id: item.base_preset_revision_id } : {}), settings_draft: identity.settings, ...(identity.correction_input ? { correction_input: identity.correction_input } : {}), compatibility: identity.compatibility, preview_session_id: runtimeSessionId, target_stage: identity.stage, target_product: requestProduct(identity.product), expected_source_revision: input.source_revision ?? undefined, expected_source_array_hash: input.source_array_hash ?? undefined }) });
			const current = configurations.find((configuration) => configuration.id === configId);
			if (!authorityIsCurrent(authority) || controller.signal.aborted || version !== previewVersion || !current || !sameIdentity(identity, identityFor(current)) || (batchVersion !== null && batchVersion !== previewBatchVersion)) return 'retired';
			const result = response as unknown as ExplorerPreview;
			cacheResult({ configurationId: configId, identity, preview: result, receivedAt: Date.now() }); const previewSession = (response.reuse as Record<string, unknown> | null | undefined)?.preview_session_id; runtimeSessionId = typeof previewSession === 'string' ? previewSession : runtimeSessionId; persist();
			autoPreviewPriorityId = autoPreviewPriorityId === configId ? null : autoPreviewPriorityId;
			return 'completed';
		} catch (reason) {
			if (authorityIsCurrent(authority) && !controller.signal.aborted && version === previewVersion) {
				const detail = deadline.aborted ? 'The preview timed out. Retry to continue.' : message(reason);
				if (/explicitly refresh the input binding/i.test(detail)) {
					sourceChanged = true;
					sourceBindingError = detail;
				}
				blockedPreviews = { ...blockedPreviews, [configId]: { key: previewIdentityKey(identity), message: detail } };
				autoPreviewPriorityId = autoPreviewPriorityId === configId ? null : autoPreviewPriorityId;
				return 'failed';
			}
			return 'retired';
		} finally {
			if (version === previewVersion) { previewController = null; inFlightPreview = null; if (authorityIsCurrent(authority)) pending = { ...pending, [configId]: false }; }
		}
	}
	async function drainAutomaticPreviews(): Promise<void> {
		if (previewBatchRunning) return;
		const generation = previewBatchVersion;
		previewBatchRunning = true;
		try {
			while (generation === previewBatchVersion) {
				const remainingDelay = autoPreviewDueAt - Date.now();
				if (remainingDelay > 0) { scheduleAutomaticPreviews(remainingDelay); break; }
				const queue = untrack(() => desiredPreviewQueue());
				const configId = queue[0];
				queuedConfigurationIds = new Set(queue.slice(1));
				if (!configId) break;
				await executePreview(configId, generation);
			}
		} finally {
			if (generation === previewBatchVersion) {
				previewBatchRunning = false;
				const needed = untrack(() => desiredPreviewQueue());
				queuedConfigurationIds = new Set(needed);
				if (needed.length) scheduleAutomaticPreviews(0);
			}
		}
	}
	async function runPreview(configId = activeConfigurationId): Promise<void> {
		const item = configurations.find((configuration) => configuration.id === configId);
		if (!item || previewBusy) return;
		const retryingCancelledBatch = blockedPreviews[configId]?.cancelled === true;
		const retryIds = retryingCancelledBatch ? desiredConfigurationIds() : [configId];
		const next = { ...blockedPreviews };
		for (const retryId of retryIds) {
			if (!retryingCancelledBatch || next[retryId]?.cancelled) delete next[retryId];
		}
		blockedPreviews = next;
		autoPreviewPriorityId = configId;
		autoPreviewDueAt = 0;
		scheduleAutomaticPreviews(0);
	}
	function cancelPreview(): void {
		if (!inFlightPreview && !previewBatchRunning && !queuedConfigurationIds.size) return;
		const next = { ...blockedPreviews };
		for (const configuration of configurations) {
			if (!desiredConfigurationIds().includes(configuration.id) || previewReadinessReason(configuration.id) || isCurrent(configuration)) continue;
			next[configuration.id] = {
				key: previewIdentityKey(identityFor(configuration)),
				message: 'Preview cancelled. Last valid evidence is retained as stale.',
				cancelled: true,
			};
		}
		blockedPreviews = next;
		retirePreviewBatch({ abort: true });
	}
	function viewerBlob(kind: 'roi' | 'mask', signal: AbortSignal): Promise<Blob> { if (kind === 'mask') return Promise.reject(new Error('Mask unavailable for this primary image.')); const image = displayProduct?.image_data_url ?? sourceCurrent?.data_url; if (!image) return Promise.reject(new Error('This exact preview has no image.')); return fetch(image, { signal }).then((response) => response.ok ? response.blob() : Promise.reject(new Error('Preview image unavailable.'))); }
	async function saveNamedPreset(name: string, lock: boolean): Promise<void> {
		const authority = routeAuthority;
		const item = configurations.find((configuration) => configuration.id === presetDialogConfigurationId);
		if (!authorityIsCurrent(authority) || !item || !canSave || savingNamedPreset) return;
		const validationError = presetSettingsValidationError(item.settings, capabilities);
		if (validationError) { presetDialogError = validationError; return; }
		const settings = plain(item.settings), compatibility = plain(item.compatibility);
		savingNamedPreset = true; presetDialogError = '';
		try {
			let saved: ProcessingPreset;
			let savedRevision: ProcessingPreset['current_revision'];
			const sourcePreset = item.base_preset_revision_id
				? await authority.client.request<{ preset_id: string; pipeline_version: string }>(`/v2/preset-revisions/${encodeURIComponent(item.base_preset_revision_id)}/resolve`, { method: 'POST', signal: AbortSignal.any([authority.signal, lifetime.signal]), body: JSON.stringify({}) })
				: null;
			const container = sourcePreset
				? await authority.client.request<ProcessingPreset>(`/v2/presets/${encodeURIComponent(sourcePreset.preset_id)}`, { signal: AbortSignal.any([authority.signal, lifetime.signal]) })
				: null;
			if (sourcePreset && container?.name === name) {
				savedRevision = await authority.client.request<ProcessingPreset['current_revision']>(`/v2/presets/${encodeURIComponent(sourcePreset.preset_id)}/revisions`, { method: 'POST', signal: AbortSignal.any([authority.signal, lifetime.signal]), body: JSON.stringify({ pipeline_version: sourcePreset.pipeline_version, settings, compatibility, expected_current_revision_id: item.base_preset_revision_id }) });
				// The successful POST is the authoritative immutable record. A later
				// library refresh must not turn a committed save into an apparent failure.
				saved = { ...container, current_revision: savedRevision };
			} else {
				saved = await authority.client.request<ProcessingPreset>('/v2/presets', { method: 'POST', signal: AbortSignal.any([authority.signal, lifetime.signal]), body: JSON.stringify({ name, settings, compatibility }) });
				savedRevision = saved.current_revision;
			}
			if (!authorityIsCurrent(authority)) return;
			presets = [...presets.filter((preset) => preset.id !== saved.id), saved];
			const current = configurations.find((configuration) => configuration.id === item.id);
			const unchanged = current && canonicalExplorerJson(current.settings) === canonicalExplorerJson(settings) && canonicalExplorerJson(current.compatibility) === canonicalExplorerJson(compatibility);
			if (unchanged) updateConfig(item.id, { name: saved.name, locked: lock, base_preset_revision_id: savedRevision.id, settings: plain(savedRevision.settings), compatibility: savedRevision.compatibility ?? compatibility });
			presetDialogConfigurationId = ''; noticeError = false;
			notice = unchanged ? `Saved preset “${saved.name}”.${lock ? ' Configuration locked.' : ''}` : `Saved preset “${saved.name}”. The current draft changed during saving and remains unchanged.`;
			try {
				const target = await loadProductionTarget(authority.client, AbortSignal.any([authority.signal, lifetime.signal]));
				if (!authorityIsCurrent(authority)) return;
				pendingTargetUpdate = target.preset_id === saved.id && target.preset_revision_id !== savedRevision.id
					? { target, presetName: saved.name, revisionId: savedRevision.id, revisionNumber: savedRevision.revision_number }
					: null;
				if (pendingTargetUpdate) { await tick(); if (targetPrompt && !targetPrompt.open) targetPrompt.showModal(); }
			} catch (reason) {
				if (authorityIsCurrent(authority)) notice += ` Production target status is unavailable: ${message(reason)}`;
			}
		} catch (reason) { if (authorityIsCurrent(authority)) presetDialogError = `Preset was not confirmed saved. Your configuration is unchanged. ${message(reason)}`; }
		finally { savingNamedPreset = false; }
	}
	async function updateSavedProductionTarget(): Promise<void> {
		const authority = routeAuthority, pendingTarget = pendingTargetUpdate;
		if (!authorityIsCurrent(authority) || !pendingTarget || !canManageTarget || targetUpdateBusy) return;
		targetUpdateBusy = true;
		try {
			const updated = await updateProductionTarget(
				authority.client,
				AbortSignal.any([authority.signal, lifetime.signal]),
				pendingTarget.revisionId,
				pendingTarget.target.revision,
			);
			if (!authorityIsCurrent(authority)) return;
			targetPrompt?.close(); pendingTargetUpdate = null; noticeError = false;
			notice = `Production target updated to “${updated.preset_name}” revision ${updated.preset_revision_number}. Existing outputs and queued work were not changed.`;
		} catch (reason) {
			if (!authorityIsCurrent(authority)) return;
			noticeError = true;
			notice = `Production target was not changed. ${message(reason)}`;
			try {
				const current = await loadProductionTarget(authority.client, AbortSignal.any([authority.signal, lifetime.signal]));
				if (authorityIsCurrent(authority) && pendingTargetUpdate) {
					if (current.preset_revision_id === pendingTargetUpdate.revisionId) {
						targetPrompt?.close(); pendingTargetUpdate = null; noticeError = false;
						notice = `Production target already uses the saved revision.`;
					} else pendingTargetUpdate = { ...pendingTargetUpdate, target: current };
				}
			} catch { /* The actionable CAS error remains visible. */ }
		} finally { targetUpdateBusy = false; }
	}
	function keepSavedProductionTarget(): void {
		const pending = pendingTargetUpdate;
		if (!pending || targetUpdateBusy) return;
		targetPrompt?.close(); pendingTargetUpdate = null; noticeError = false;
		notice = `Production remains pinned to “${pending.presetName}” revision ${pending.target.preset_revision_number}.`;
	}
	function saveConfigurationPreset(id: string): void {
		const item = configurations.find((configuration) => configuration.id === id);
		if (!item || savingNamedPreset || !canSave) return;
		presetDialogConfigurationId = id;
		void saveNamedPreset(item.name, true);
	}
	function addPresetToWorkbench(preset: ProcessingPreset): void {
		const next = config(migrateLegacyMaskAugmentationSettings(preset.current_revision.settings, capabilities), preset.current_revision.id, preset.name, preset.current_revision.compatibility ?? anyCompatibility());
		configurations = [...configurations, next];
		presetPickerOpen = false;
		selectConfig(next.id);
	}
	onMount(() => { const authority = captureRouteAuthority(); if (!authority) return; routeAuthority = authority; restore(authority); if (!runtimeSessionId) runtimeSessionId = newRequestId(); void loadFoundation(); });
	onDestroy(() => { persist(routeAuthority); lifetime.abort(); assetController?.abort(); sourceController?.abort(); previewController?.abort(); if (debounceTimer) clearTimeout(debounceTimer); });
	$effect(() => {
		const context = automaticPreviewContext();
		if (context === autoPreviewContextFingerprint) return;
		autoPreviewContextFingerprint = context; autoPreviewDueAt = Date.now() + 350;
		const desiredIds = desiredConfigurationIds();

		const running = untrack(() => inFlightPreview);
		if (running) {
			const current = configurations.find((configuration) => configuration.id === running.configurationId);
			if (!current || !desiredIds.includes(running.configurationId) || previewReadinessReason(running.configurationId) || !sameIdentity(running.identity, identityFor(current))) abortPreviewRequest();
		}
		untrack(() => scheduleAutomaticPreviews(350));
	});
</script>

<section class="explorer" aria-label="Explorer processing workspace">
	<h1 class="visually-hidden">Explorer</h1>
	{#if notice}<p class="notice" class:error={noticeError} role={noticeError ? 'alert' : 'status'}>{notice}</p>{/if}
	{#if pendingTargetUpdate}<dialog class="target-update-prompt" role="alertdialog" aria-labelledby="target-update-heading" aria-describedby="target-update-description" bind:this={targetPrompt} oncancel={(event) => { event.preventDefault(); keepSavedProductionTarget(); }}><div><h2 id="target-update-heading">Update Production target?</h2><p id="target-update-description">“{pendingTargetUpdate.presetName}” is still pinned to revision {pendingTargetUpdate.target.preset_revision_number}. You saved revision {pendingTargetUpdate.revisionNumber}. Existing outputs and queued work will not change.</p></div><div class="prompt-actions">{#if canManageTarget}<button type="button" disabled={targetUpdateBusy} onclick={() => void updateSavedProductionTarget()}>{targetUpdateBusy ? 'Updating…' : 'Update Production target'}</button>{:else}<span title="Manager permission is required">A project manager can update the target.</span>{/if}<button type="button" disabled={targetUpdateBusy} onclick={keepSavedProductionTarget}>Keep revision {pendingTargetUpdate.target.preset_revision_number}</button></div></dialog>{/if}
	{#if sourceBindingRecoveryNeeded || sourceBindingError}
		<section class="source-binding-recovery" aria-label="Source preview requires attention" role="alert">
			<p>{sourceBindingError || (sourceLoading ? 'Reading the current registered source…' : 'The registered source has changed since this preview was bound.')}</p>
			{#if sourceBindingRecoveryNeeded}
				<button type="button" disabled={sourceLoading} onclick={refreshInputBinding}>Refresh input binding</button>
				<p>Refreshing checks the current source before replacing the saved binding.</p>
			{:else}
				<button type="button" disabled={sourceLoading} onclick={() => void loadSource()}>Retry source preview</button>
			{/if}
		</section>
	{/if}
	<WorkbenchPanes mode="explorer" bind:filtersOpen={filterOpen} {filters} lower={selectedStage === 'source' ? lower : undefined} initialLowerHeight={158} minimumLowerHeight={118}>
		<div class="explorer-center"><div class="canvas-tools"><StageNavigator active={selectedStage} onselect={setStage} status={stageStatus} /><div class="toolbar">{#if selectedStage !== 'ml_evidence'}<div class="presentation" aria-label="Explorer view">{#each ['develop', 'compare'] as mode}<button type="button" aria-pressed={presentation === mode} onclick={() => { presentation = mode as ExplorerPresentation; persist(); }}>{mode}</button>{/each}</div><label>Preview product<select aria-label="Preview product" bind:value={selectedProduct}>{#each productsForStage as product}<option value={product}>{productLabels[product] ?? product.replaceAll('_', ' ')}</option>{/each}</select></label><span class="automatic-status" aria-live="polite">{previewBatchRunning ? 'Updating selected configurations…' : previewBusy ? 'Updating preview…' : selectedStage === 'source' ? 'Source frame' : presentation === 'compare' ? 'Compared configurations update automatically' : 'Updates automatically'}</span>{:else}<strong class="evidence-title" title={activeConfiguration?.name}>ML evidence · {activeConfiguration?.name ?? 'Choose a preset'}</strong>{/if}{#if previewBusy}<button type="button" onclick={cancelPreview}>Cancel preview</button>{/if}<button type="button" onclick={() => filterOpen = !filterOpen}>{filterOpen ? 'Hide controls' : 'Controls'}</button></div></div><div class="explorer-view">{#if evidenceVisited && workspace.client && activeConfiguration}{#key workspace.client}<div class="evidence-step" hidden={selectedStage !== 'ml_evidence'}><OracleEvidencePanel client={workspace.client} signal={workspace.signal} requestBody={evidenceRequestBody} identityKey={evidenceIdentityKey} mlEvidence={activeConfiguration.settings.ml_evidence} {savedPresetSettings} selectionDisabled={activeConfiguration.locked || savingNamedPreset} disabled={evidenceDisabled} inverted={workspace.invertImages} onchange={(value) => updateMlEvidence(activeConfiguration!.id, value)} onstatuschange={(status) => evidenceStatus = status} /></div>{/key}{/if}{#if selectedStage !== 'ml_evidence'}{#if presentation === 'develop'}
			<div class="develop">
				{#if errors[activeConfigurationId]}<p class="error stale-banner" role="alert">{errors[activeConfigurationId].startsWith('Preview cancelled.') ? errors[activeConfigurationId] : `Preview failed: ${errors[activeConfigurationId]}`}</p><button class="retry-preview" type="button" disabled={previewBusy || Boolean(previewUnavailableReason(activeConfigurationId))} onclick={() => void runPreview()}>Retry preview</button>{/if}
				{#if selectedStage !== 'source' && !selectedAssetId}
					<p class="notice">Choose a registered asset and frame in Source. <button type="button" onclick={() => { setStage('source'); filterOpen = true; }}>Open Source</button></p>
				{/if}
				{#if displayPreview?.warnings?.length}<aside class="preview-warnings image-warnings" aria-label="Preview warnings" role="status"><strong>Exploration warnings</strong>{#each displayPreview.warnings as warning}<span>{warning.message}</span>{/each}</aside>{/if}
				{#if selectedStage === 'source' && sourceCurrent?.data_url}<ScientificImageViewer embedded title="Source frame" showInspector={false} observationId={`${selectedAssetId}:${frameIndex}:source`} updateToken={sourceCurrent.data_url} loadImage={viewerBlob} inverted={false} />
					{:else if selectedStage === 'segmentation' && isSegmentationFrame(selectedProduct) && displayPreview}{#if displayingStale}<p class="stale-banner" role="status">Stale segmentation snapshot. These pixels and overlays remain tied to the recorded input and settings.</p>{/if}<SegmentationFrame preview={displayPreview} product={selectedProduct} inverted={workspace.invertImages} token={displayArtifactToken} stale={displayingStale} />
					{:else if displayPreview && displayProduct?.image_data_url && selectedProduct !== 'candidates' && selectedProduct !== 'refinements'}{#if displayingStale}<p class="stale-banner" role="status">Stale result from settings {displayPreview.provenance.settings_hash.slice(0, 12)}. A replacement is pending or failed; these pixels remain tied to the recorded snapshot.</p>{/if}<ScientificImageViewer embedded title={`${displayProduct.label}${displayingStale ? ' · stale snapshot' : ''}`} showInspector={false} observationId={displayObservationId} updateToken={displayArtifactToken} loadImage={viewerBlob} inverted={workspace.invertImages && !isBinaryProduct(selectedProduct)} {overlayRegions} {coordinateOrigin} />
				{:else}<PreviewCanvas preview={displayPreview} product={selectedProduct} inverted={workspace.invertImages} title={activeRecord && !activeResultCurrent && !displayRecord ? 'Stale preview belongs to another input or product' : displayingStale ? 'Stale scientific snapshot' : 'Live scientific preview'} />{/if}
			</div>
		{:else}<CompareWorkspace configurations={selectedConfigs} previews={comparablePreviews} staleConfigurationIds={staleConfigurationIds} product={selectedProduct} inverted={workspace.invertImages} {pending} {errors} queuedIds={queuedConfigurationIds} unavailableReasons={previewUnavailableReasons} busy={previewBusy} onretry={(id) => void runPreview(id)} oncancel={cancelPreview} />{/if}{/if}</div></div>
	</WorkbenchPanes>
</section>

{#snippet correctionTools()}{#if activeConfiguration && selectedStage === 'preprocessing' && activeConfiguration.settings.preprocessing?.correction_mode && activeConfiguration.settings.preprocessing.correction_mode !== 'none'}{#key activeConfiguration.id}<CorrectionInputs mode={String(activeConfiguration.settings.preprocessing.correction_mode)} binding={activeConfiguration.correction_input ?? null} windowSize={Number(activeConfiguration.settings.preprocessing.correction_window_size ?? 1)} disabled={activeConfiguration.locked || savingNamedPreset} onvaliditychange={(valid) => controlsValid = valid} onchange={(correction_input) => { if (!activeConfiguration) return; const window = correction_input && 'window_size' in correction_input ? correction_input.window_size : undefined; updateConfig(activeConfiguration.id, { correction_input, ...(window === undefined ? {} : { settings: { ...activeConfiguration.settings, preprocessing: { ...activeConfiguration.settings.preprocessing, correction_window_size: window } } }) }); }} />{/key}{#if correctionError}<p class="notice">{correctionError}</p>{/if}{/if}{/snippet}

{#snippet filters()}<WorkspaceRail title="Explorer controls" onclose={() => filterOpen = false}>
		<a class="return-link" href={appPath(`/projects/${encodeURIComponent(page.params.project ?? '')}/process`)}>← Back to Process</a>
		{#if selectedStage === 'source'}
		<section class="rail-section source-controls">
			<div class="rail-heading"><h3>Source asset</h3><small>{assetCount.toLocaleString()}</small></div>
			<label>Asset<select value={selectedAssetId} onchange={(event) => chooseInput((event.currentTarget as HTMLSelectElement).value)}><option value="">Choose a registered source</option>{#if selectedAssetOutsideResults}<option value={selectedAssetId}>{selectedAssetLabel} · selected outside current results</option>{/if}{#each assets as asset}<option value={asset.id}>{asset.filename}</option>{/each}</select></label>
			{#if nextAssetId}<button type="button" onclick={() => void loadAssets(false)} disabled={assetsLoading}>{assetsLoading ? 'Loading…' : 'Load more assets'}</button>{/if}
			<form class="frame-picker" onsubmit={(event) => { event.preventDefault(); const value = Number(frameJump); if (Number.isInteger(value) && value > 0 && (sourcePreview?.source.frame_count == null || value <= sourcePreview.source.frame_count)) chooseInput(selectedAssetId, value - 1); }}><label>Source frame<input aria-label="Source frame" type="number" min="1" bind:value={frameJump} disabled={!selectedAssetId} /></label><button type="submit" disabled={!selectedAssetId}>Load frame</button></form>
			{#if focusedBinding}<button class="quiet-action" type="button" onclick={refreshInputBinding}>Refresh input binding</button>{/if}{#if sourceLoading}<p>Loading exact source frame…</p>{/if}
		</section>
		{/if}
		<section class="rail-section configuration-controls"><ConfigurationBar compact disabled={savingNamedPreset} {canSave} {configurations} activeId={activeConfigurationId} comparisonIds={comparisonIds} onchange={selectConfig} ontogglecompare={(id) => { comparisonIds = comparisonIds.includes(id) ? comparisonIds.filter((value) => value !== id) : [...comparisonIds, id]; persist(); }} oncreate={() => { const next = config(initialPresetSettings(capabilities), null, `Configuration ${String.fromCharCode(65 + configurations.length)}`); configurations = [...configurations, next]; selectConfig(next.id); }} onclone={(id) => { const source = configurations.find((item) => item.id === id); if (source) { const next = { ...plain(source), id: newId(), name: `${source.name} copy`, locked: false, is_baseline: false }; configurations = [...configurations, next]; selectConfig(next.id); } }} onremove={removeConfig} onrename={(id, name) => { if (name.trim()) updateConfig(id, { name: name.trim() }); }} onsave={saveConfigurationPreset} ontogglelock={(id) => { const item = configurations.find((entry) => entry.id === id); if (item) updateConfig(item.id, { locked: !item.locked }); }} onloadpreset={() => presetPickerOpen = true} />{#if presetPickerOpen}<PresetLibraryPicker {presets} onselect={addPresetToWorkbench} oncancel={() => presetPickerOpen = false} />{/if}{#if presetDialogError}<p class="error" role="alert">{presetDialogError}</p>{/if}</section>
		<section class="rail-section">{#if activeConfiguration?.locked}<p class="notice">Locked reference. Clone it to change settings.</p>{/if}{#if selectedStage === 'ml_evidence'}<h3>Evidence workflow</h3><p>Choose a sealed model in the results pane, then run it explicitly.</p>{#if !activeConfiguration?.settings.roi_refinement}<p class="notice">Configure ROI refinement before running ML evidence.</p>{/if}<button type="button" onclick={() => setStage('roi_refinement')}>View ROI refinement</button>{:else if activeConfiguration && selectedStage !== 'source'}{#if stageEnabled(selectedStage)}{#key `${activeConfiguration.id}:${selectedStage}`}<PresetSettingsEditor {capabilities} sourceForegroundPolarity={sourceCurrent?.source.source_foreground_polarity} settings={activeConfiguration.settings} stages={[selectedStage]} disabled={activeConfiguration.locked || savingNamedPreset} onchange={(settings) => updateSettings(activeConfiguration!.id, settings)} onvaliditychange={(valid) => controlsValid = valid} {correctionTools} />{/key}{#if !activeConfiguration.locked}<button type="button" onclick={() => disableStage(selectedStage)}>Disable stage</button>{/if}{:else}<p class="notice">This stage is disabled for this configuration.</p>{#if !activeConfiguration.locked}<button type="button" onclick={() => enableStage(selectedStage)}>Enable stage</button>{/if}{/if}{:else}<p>Choose a processing stage to edit its parameters.</p>{/if}{#if !controlsValid}<p class="notice">Complete the current numeric field before previewing.</p>{/if}{#if activeSettingsError && selectedStage !== 'source'}<p class="error" role="alert">{activeSettingsError}</p>{/if}</section>
</WorkspaceRail>{/snippet}
{#snippet lower()}<SourceFilmstrip {assets} activeId={selectedAssetId} {frameIndex} frameCount={sourceCurrent?.source.frame_count ?? null} onselect={chooseInput} onprevious={() => { if (frameIndex > 0) chooseInput(selectedAssetId, frameIndex - 1); }} onnext={() => { if (sourceCurrent?.source.frame_count == null || frameIndex + 1 < (sourceCurrent?.source.frame_count ?? 0)) chooseInput(selectedAssetId, frameIndex + 1); }} />{/snippet}

<style>
	.evidence-title { min-width: 0; max-width: calc(100% - 8rem); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
	.evidence-step { min-width: 0; min-height: 0; height: 100%; overflow: hidden; }
	.evidence-step[hidden] { display: none; }
	.retry-preview { align-self: flex-start; margin: .3rem .65rem; min-height: var(--wb-control-compact); font-size: var(--wb-font-caption); }
	.visually-hidden { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
	.explorer > :global(.workbench-panes) { flex: 1 1 0; height: auto; }
	.explorer-center { min-width: 0; grid-template-columns: minmax(0, 1fr); }
	.canvas-tools, .explorer-view { min-width: 0; }
	.toolbar label { max-width: 100%; }
	.toolbar select { min-width: 0; }
	.toolbar, .explorer > .notice { flex-shrink: 0; }
	.target-update-prompt { align-items: center; justify-content: space-between; gap: .75rem; width: min(42rem, calc(100vw - 2rem)); box-sizing: border-box; padding: .8rem; border: 1px solid var(--wb-accent-strong); background: var(--wb-surface-raised); color: var(--wb-text); }.target-update-prompt[open] { display: flex; }.target-update-prompt::backdrop { background: color-mix(in srgb, var(--wb-text) 35%, transparent); }.target-update-prompt h2, .target-update-prompt p { margin: 0; }.target-update-prompt h2 { font-size: var(--wb-font-body); }.target-update-prompt p, .target-update-prompt span { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }.prompt-actions { display: flex; align-items: center; gap: .4rem; flex-wrap: wrap; }
	.toolbar label { display: flex; align-items: center; gap: .35rem; }
	.toolbar button { min-height: var(--wb-control-compact); padding: .25rem .5rem; }
	.presentation button { background: var(--wb-surface); color: var(--wb-text-secondary); border-color: var(--wb-divider-strong); text-transform: capitalize; }
	@media (max-width: 800px) {
		.explorer .toolbar { gap: .3rem; padding: .3rem .45rem; }
		.target-update-prompt { align-items: stretch; flex-direction: column; }
	}
	.explorer { height: 100%; min-height: 0; display: flex; flex-direction: column; }.explorer-center { height: 100%; min-height: 0; display: grid; grid-template-rows: auto minmax(0, 1fr); }.canvas-tools { border-bottom: 1px solid var(--wb-divider); background: var(--wb-surface); }.toolbar { display: flex; flex-wrap: wrap; gap: .4rem; align-items: center; padding: .3rem .65rem; }.toolbar .automatic-status { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }.presentation { display: flex; gap: .2rem; }.presentation button[aria-pressed='true'] { color: var(--wb-accent-strong); background: var(--wb-accent-soft); border-color: var(--wb-accent-strong); }.explorer-view { min-height: 0; overflow: hidden; }.develop { height: 100%; min-height: 0; display: flex; flex-direction: column; }.develop :global(.scientific-viewer), .develop :global(.preview-canvas) { flex: 1 1 0; min-height: 0; }.stale-banner { flex: 0 0 auto; margin: 0; padding: .35rem .65rem; color: var(--wb-warn); background: var(--wb-surface); font-size: var(--wb-font-caption); }.notice { margin: .35rem .65rem; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }.source-binding-recovery { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: .35rem .75rem; align-items: center; margin: .35rem .65rem; padding: .5rem .65rem; border-left: 3px solid var(--wb-warn); background: var(--wb-surface); color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }.source-binding-recovery p { margin: 0; }.source-binding-recovery p:last-child { grid-column: 1 / -1; }.error { color: var(--wb-bad); }.rail-section { display: grid; gap: .45rem; padding-bottom: .75rem; margin-bottom: .75rem; border-bottom: 1px solid var(--wb-divider); }.configuration-controls { padding-bottom: .45rem; }.return-link { display: block; margin-bottom: .65rem; color: var(--wb-accent-strong); font-size: var(--wb-font-caption); }.rail-section h3, .rail-section p { margin: 0; font-size: var(--wb-font-small); }.rail-section label { display: grid; gap: .2rem; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }.rail-section select, .rail-section input { min-width: 0; width: 100%; box-sizing: border-box; }.rail-section form { display: grid; gap: .35rem; }.frame-picker { grid-template-columns: minmax(0, 1fr) auto; align-items: end; }.quiet-action { justify-self: start; background: transparent; color: var(--wb-accent-strong); border-color: transparent; padding-inline: 0; }.preview-warnings { flex: 0 0 auto; display: grid; gap: .2rem; padding: .45rem .55rem; border-left: 3px solid var(--wb-warn); background: var(--wb-surface); color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }.image-warnings { grid-template-columns: auto; }
	.rail-heading { display: flex; align-items: center; justify-content: space-between; gap: .4rem; }.rail-heading small { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); font-variant-numeric: tabular-nums; }
</style>
