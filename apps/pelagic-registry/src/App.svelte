<script lang="ts">
  import { SvelteMap } from 'svelte/reactivity';
  import scientificMetadataExample from '../../../docs/metadata.example.toml?raw';
  import { tick, untrack } from 'svelte';
  import { invoke } from '@tauri-apps/api/core';
  import { dialogFocus } from './dialogFocus';
  import RoiViewer from './RoiViewer.svelte';
  import MaskEditor from './MaskEditor.svelte';
  import RailResize from './RailResize.svelte';
  import WorkspaceTabs from './WorkspaceTabs.svelte';
  import RasterScaleBar from './RasterScaleBar.svelte';
  import ShortcutSettings from './ShortcutSettings.svelte';
  import ClassHierarchy from './ClassHierarchy.svelte';
  import LabelDistribution, { type Distribution } from './LabelDistribution.svelte';
  import { classHierarchy } from './classHierarchy';
  import { importSettings, loadProfiles, normalizeSettings, shortcutKey, type Preferences } from './profilePreferences';

  type JsonRecord = Record<string, unknown>;
  type Item = {
    item_id: string;
    label?: string | null;
    label_status?: string | null;
    review?: string | null;
    flagged?: boolean;
    evidence?: JsonRecord;
    annotation_id?: string | null;
    source?: string | null;
    image_url?: string | null;
    width?: number | null;
    height?: number | null;
    target_descriptors?: string[];
    image_descriptors?: string[];
  };

  type ViewTab = { id: string; name: string; state: JsonRecord };
  const orderChoices = [
    ['dataset_order', 'Dataset order'], ['updated_desc', 'Recently edited'], ['created_desc', 'Newest first'],
    ['source_key_asc', 'Source name'], ['item_id_asc', 'ROI ID'], ['area_desc', 'ROI size · largest'],
    ['area_asc', 'ROI size · smallest'], ['confidence_desc', 'Confidence · highest'],
    ['confidence_asc', 'Confidence · lowest'], ['prototype_desc', 'Prototype similarity · highest'],
    ['random', 'Random'], ['mean_gray_desc', 'Mean grayscale · brightest'], ['mean_gray_asc', 'Mean grayscale · darkest'],
    ['bytes_desc', 'Byte size · largest'], ['bytes_asc', 'Byte size · smallest'],
  ];
  type EditScope = 'focused' | 'batch';
  type ClassificationChange = { item_id: string; before: string | null; after: string };
  type RailSide = 'left' | 'right';
  const navigationTabs = ['Collections', 'Filters'] as const;
  const inspectorTabs = ['Summary', 'Evidence', 'History'] as const;
  let navigationTab = $state<string>('Collections');
  let inspectorTab = $state<string>('Summary');
  let viewport = $state(window.innerWidth);
  const railDefaults = { standard: { left: 210, right: 280 }, wide: { left: 224, right: 310 } };
  let profiles = $state(loadProfiles());
  let activeProfileId = $state('');
  let chosenProfileId = $state(localStorage.getItem('pelagic-registry.last-profile') ?? '');
  let profileOpen = $state(true);
  let profileName = $state('');
  let profileError = $state('');
  let settingsOpen = $state<'display' | 'shortcuts' | null>(null);
  let settingsError = $state('');
  let settingsNotice = $state('');
  let preferences = $state<Preferences>(normalizeSettings({}));
  const activeProfile = $derived(profiles.find((profile) => profile.id === activeProfileId));
  const rails = $derived({
    standard: { left: preferences.standard_left, right: preferences.standard_right },
    wide: { left: preferences.wide_left, right: preferences.wide_right },
  });
  const railProfile = $derived(viewport >= 1440 ? 'wide' : 'standard');
  const leftMaximum = $derived(Math.max(196, Math.min(360, viewport - (viewport <= 1100 ? 348 : 416 + Math.min(rails[railProfile].right, 440)))));
  const leftWidth = $derived(Math.min(rails[railProfile].left, leftMaximum));
  const rightMaximum = $derived(Math.max(252, Math.min(440, viewport - (viewport <= 1100 ? 32 : 416 + leftWidth))));
  const rightWidth = $derived(Math.min(rails[railProfile].right, rightMaximum));
  let descriptorScope = $state<'target' | 'image' | null>(null);
  let descriptorValue = $state('');
  let batchAnnotation = $state<string | null>(null);
  let undoEdits = $state<ClassificationChange[][]>([]);
  let redoEdits = $state<ClassificationChange[][]>([]);
  let historyFingerprint = $state('');
  let collectionEditId = $state<string | null>(null);
  let navigation: HTMLElement | undefined = $state();
  let inspector: HTMLElement | undefined = $state();
  let narrowPanel = $state<'navigation' | 'inspector' | null>(null);
  let selectionAnchor: string | null = null;
  let browseRequest = 0;
  let browsing = $state(false);
  let appliedSort = 'dataset_order';
  let appliedFilters: JsonRecord = $state({});
  let datasetTotal = $state(0);

  const pixelTiles = $derived(preferences.pixel_tiles);
  const tileScale = $derived(preferences.tile_scale);
  let displayRatio = $state(window.devicePixelRatio || 1);
  const intrinsicTiles = new SvelteMap<string, { url: string | null; proxy: boolean }>();
  const intrinsicQueue: (() => Promise<void>)[] = [];
  let intrinsicPending = 0;

  let mode = $state<'gallery' | 'table'>('gallery');
  const availableColumns = ['Human label', 'Review', 'Model evidence', 'Source', 'Descriptors'];
  let tableColumns = $state([...availableColumns]);
  const theme = $derived(preferences.theme);
  let dataset = $state<JsonRecord | null>(null);
  let datasetPath = $state<string | null>(null);
  let project = $state<JsonRecord | null>(null);
  let projectPath = $state<string | null>(null);
  let labels = $state<JsonRecord[]>([]);
  let coreVocabulary = $state<JsonRecord | null>(null);
  let items = $state<Item[]>([]);
  let selected = $state(new Set<string>());
  let focusedId = $state<string | null>(null);
  let detail = $state<JsonRecord | null>(null);
  let search = $state('');
  let taxonomySearch = $state('');
  const density = $derived(preferences.density);
  let reviewFilter = $state('');
  let evidenceFilter = $state('');
  let evidenceRuns = $state<JsonRecord[]>([]);
  let modelRun = $state('');
  let labelPath = $state<string | null>(null);
  let filterTimer: ReturnType<typeof setTimeout> | undefined;
  let descriptors = $state<JsonRecord[]>([]);
  let flaggedFilter = $state('');
  let descriptorFilter = $state('');
  let minWidth = $state(''); let maxWidth = $state(''); let minHeight = $state(''); let maxHeight = $state('');
  let sort = $state('dataset_order');
  let randomSeed = $state('');
  let savedViews = $state<JsonRecord[]>([]);
  let savedViewName = $state('');
  let saveViewOpen = $state(false);
  let openViews = $state<ViewTab[]>([]);
  let activeView = $state('dataset');
  let datasetView = $state<JsonRecord | null>(null);
  let frozenSelection = $state<JsonRecord | null>(null);
  let viewerOpen = $state(false);
  let intrinsicImage = $state<string | null>(null);
  let maskWorkspace = $state<JsonRecord | null>(null);
  let revisionError = $state<string | null>(null);
  let deletion = $state<(ReturnType<typeof editTarget> & { path: string; fingerprint: string }) | null>(null);
  let deletionError = $state('');
  let error = $state<string | null>(null);
  let notice = $state('Open an Oracle Builder SQLite dataset to begin curation.');
  let busy = $state(false);
  let metadataOpen = $state(false);
  let historyOpen = $state(false);
  const historySession = globalThis.crypto.randomUUID();
  let datasetHistoryOpen = $state(false);
  let datasetHistory = $state<JsonRecord | null>(null);
  let checkpointName = $state('');
  let checkpointError = $state('');
  const checkpoints = $derived(historyEntries(datasetHistory?.checkpoints));
  const sessionCheckpoint = $derived(checkpoints.find((entry) => entry.checkpoint_id === historySession));
  let annotation = $state('');
  const annotator = $derived(activeProfile?.name ?? '');
  let metadataDocumentsText = $state('');
  let metadataToml = $state('');
  let metadataBase = $state<JsonRecord>({});
  let metadataPreview = $state<JsonRecord | null>(null);
  let metadataError = $state('');
  let metadataPending = $state(false);
  const metadataTabs = ['Metadata', 'Label distribution'] as const;
  let metadataTab = $state<string>('Metadata');
  let distributionScope = $state('');
  let distribution = $state<Distribution | null>(null);
  let distributionError = $state('');
  let distributionRequest = 0;
  let displayNameDraft = $state('');
  let displayNameError = $state('');
  const displayNameKey = 'pelagic-registry.dataset-display-names';
  let displayNames = $state<Record<string, unknown>>(readDisplayNames());
  let metadataRequest = 0;
  let metadataTimer: ReturnType<typeof setTimeout> | undefined;
  const metadataFields = ['name', 'title', 'description', 'version'];
  const metadataHasValues = $derived(!!metadataPreview && Object.values(metadataPreview).some((value) => value && typeof value === 'object' && Object.keys(value).length > 0));
  let newLabel = $state('');
  let newLabelConcept = $state('');
  let addLabelOpen = $state(false);
  let newLabelError = $state('');
  let projectOpen = $state(false);
  let projectMode = $state<'create' | 'open'>('create');
  let projectName = $state('');
  let projectShortname = $state('');
  let projectDescription = $state('');
  let focusRequest = 0;
  let itemOffset = $state(0);
  let itemTotal = $state(0);
  let labelFilter = $state<string | null>(null);
  let folderImport = $state<JsonRecord | null>(null);
  let folderImportOpen = $state(false);
  let folderImportName = $state('');
  let folderImportMode = $state('auto');
  let folderDuplicatePolicy = $state<'error' | 'allow' | 'skip'>('error');
  let imageImport = $state<JsonRecord | null>(null);
  let imageImportOpen = $state(false);
  let imageImportName = $state('');
  let collections = $state<JsonRecord[]>([]);
  let collectionId = $state<string | null>(null);
  let collectionOpen = $state(false);
  let collectionInCurrentFile = $state(false);
  let collectionName = $state('');
  let collectionMetadata = $state('');
  let transferOpen = $state(false);
  let transferDestinationId = $state('');
  let transferMode = $state<'copy' | 'move'>('copy');
  let collectionEventId = $state('');
  let compareOpen = $state(false);
  let comparePath = $state('');
  let compareFilter = $state('all');
  let compareCollectionId = $state('');
  let compareCollections = $state<JsonRecord[]>([]);
  let destinationCollections = $state<JsonRecord[]>([]);
  let transferSide = $state<'a' | 'b'>('b');
  let transferDraft = $state<JsonRecord | null>(null);
  let pendingMoves = $state<JsonRecord[]>([]);
  const transferSourceCollection = $derived(transferSide === 'a' ? collectionId : compareCollectionId);
  let compareRows = $state<JsonRecord[]>([]);
  let compareTotal = $state(0);
  let compareOffset = $state(0);
  let compareSelection = $state(new Set<string>());
  let comparisonDetail = $state<JsonRecord | null>(null);
  let comparisonDetailOpen = $state(false);
  let transferPreview = $state<JsonRecord | null>(null);
  let transferDestinationPath = $state('');
  let transferDestinationCollectionId = $state('');
  let lifecycleAction = $state<'fork' | 'release' | null>(null);
  let lifecycleReason = $state('');
  const thumbnailLoading = new Set<string>();

  const focused = $derived(items.find((item) => item.item_id === focusedId) ?? null);
  const editFingerprint = $derived(String(dataset?.edit_fingerprint ?? dataset?.fingerprint ?? ''));
  const displayedItems = $derived(items);
  const batchCount = $derived(frozenSelection ? Number(frozenSelection.item_count ?? 0) : selected.size);
  const visibleSelection = $derived(batchCount ? items.filter((item) => selected.has(item.item_id)) : []);
  const hiddenSelected = $derived(batchCount - visibleSelection.length);
  const activeEditScope = $derived<EditScope>(batchCount ? 'batch' : 'focused');
  const activeEditCount = $derived(batchCount || Number(!!focused));
  const sharedLabel = $derived(!hiddenSelected && visibleSelection.every((item) => item.label === visibleSelection[0]?.label)
    ? visibleSelection[0]?.label ?? '' : '');
  const activeLabel = $derived(batchCount ? batchAnnotation ?? sharedLabel : annotation);
  const editHasCandidate = $derived(batchCount ? visibleSelection.some((item) => item.label_status === 'candidate') : focused?.label_status === 'candidate');
  const allTargetsFlagged = $derived(batchCount ? !hiddenSelected && visibleSelection.every((item) => item.flagged) : !!focused?.flagged);
  const canUndoLabel = $derived((undoEdits.length > 0 && historyFingerprint === editFingerprint) || (!batchCount && !!focused?.annotation_id));

  const filterKeys = { text: 'Search', label: 'Class', label_path: 'Taxonomy', model_run: 'Model run', review: 'Review', evidence: 'Evidence', flagged: 'Flag', descriptor: 'Descriptor',
    min_width: 'Min width', max_width: 'Max width', min_height: 'Min height', max_height: 'Max height' } as const;
  type FilterKey = keyof typeof filterKeys;
  const filterChips = $derived(Object.entries(appliedFilters).flatMap(([key, value]) =>
    value === null || value === '' || !(key in filterKeys) ? [] : [{ key: key as FilterKey, label: filterKeys[key as FilterKey],
      text: key === 'flagged' ? (value ? 'Flagged' : 'Unflagged') : key === 'model_run'
        ? String(evidenceRuns.find((run) => run.inference_run_id === value)?.name ?? value) : String(value).replaceAll('_', ' ') }]));

  const scientificDatasetName = $derived(String(dataset?.name ?? dataset?.title ?? dataset?.dataset_id ?? 'No dataset open'));
  const datasetName = $derived(localDatasetName(datasetPath, dataset?.dataset_id) || scientificDatasetName);
  const writeBlocked = $derived(dataset?.editable === false);
  const canFork = $derived(dataset?.can_fork === true);
  const canRelease = $derived(dataset?.can_release === true);
  const projectDatasets = $derived(Array.isArray(project?.datasets) ? (project.datasets as JsonRecord[]).map((entry): JsonRecord => {
    const path = String(entry.path ?? '');
    const absolute = /^(?:[/\\\\]|[A-Za-z]:)/.test(path);
    const fullPath = !absolute && projectPath && path ? `${projectPath}/${path}` : path;
    const displayName = localDatasetName(fullPath, entry.dataset_id) || String(entry.name ?? entry.dataset_id ?? 'Dataset');
    return { ...entry, path: fullPath, external: absolute, displayName };
  }) : []);
  const authorizedDatasetPaths = new Map<string, string>();
  const coreNodes = $derived(Array.isArray((coreVocabulary?.taxonomy as JsonRecord | undefined)?.nodes) ? ((coreVocabulary?.taxonomy as JsonRecord).nodes as JsonRecord[]) : []);
  const taxonomyOptions = $derived.by(() => {
    const byId = new Map(coreNodes.map((node) => [String(node.id), node]));
    const query = taxonomySearch.trim().toLowerCase();
    return coreNodes.flatMap((node) => {
      if (node.selectable === false) return [];
      const id = String(node.id);
      const lineage = [String(node.display_name ?? node.name ?? id)];
      const seen = new Set([id]);
      let parent = String(node.parent_id ?? '');
      while (parent && !seen.has(parent)) {
        const entry = byId.get(parent);
        if (!entry) break;
        lineage.unshift(String(entry.display_name ?? entry.name ?? parent));
        seen.add(parent);
        parent = String(entry.parent_id ?? '');
      }
      const caption = lineage.join(' › ');
      return [caption.toLowerCase().includes(query) ? { id, caption } : null].filter((entry) => entry !== null);
    });
  });
  const selectedCollection = $derived(collectionId ? String(collections.find((entry) => String(entry.collection_id) === collectionId)?.name ?? 'Collection') : 'All items');
  const sourceCollections = $derived(collections.filter((entry) => !entry.archived));
  const roiHistory = $derived([...historyEntries(detail?.history), ...historyEntries(detail?.review_history), ...historyEntries(detail?.flag_history), ...historyEntries(detail?.geometry_history)]
    .sort((a, b) => String(b.created_at ?? '').localeCompare(String(a.created_at ?? ''))));
  const hierarchy = $derived(classHierarchy(labels.map((label) => String(label.name))));
  const visibleColumns = $derived(availableColumns.filter((column) => tableColumns.includes(column) && (column !== 'Model evidence' || preferences.show_evidence)));
  const modelEvidence = $derived((Array.isArray(detail?.model_evidence) ? detail.model_evidence as JsonRecord[] : [])
    .filter((entry) => !appliedFilters.model_run || entry.inference_run_id === appliedFilters.model_run));
  const evidenceConflict = $derived(new Set(modelEvidence.filter((entry) => entry.run_status === 'complete' && entry.prediction_name)
    .map((entry) => String(entry.prediction_name).toLowerCase())).size > 1);
  const activeFilters = $derived({
    text: search.trim() || null,
    label: labelFilter,
    label_path: labelPath,
    model_run: modelRun || null,
    random_seed: sort === 'random' ? randomSeed || null : null,
    review: reviewFilter || null,
    evidence: evidenceFilter || null,
    flagged: flaggedFilter ? flaggedFilter === 'flagged' : null,
    descriptor: descriptorFilter.trim() || null,
    min_width: minWidth === '' ? null : Number(minWidth),
    max_width: maxWidth === '' ? null : Number(maxWidth),
    min_height: minHeight === '' ? null : Number(minHeight),
    max_height: maxHeight === '' ? null : Number(maxHeight),
  });

  $effect(() => {
    document.documentElement.dataset.theme = theme;
    document.documentElement.dataset.invert = String(preferences.invert);
    document.documentElement.style.setProperty('--text-scale', String(preferences.text_scale));
    document.documentElement.style.setProperty('--padding-scale', String(preferences.padding_scale));
  });
  $effect(() => {
    const id = activeProfileId;
    const settings = $state.snapshot(preferences);
    if (!id) return;
    untrack(() => {
      profiles = profiles.map((profile) => profile.id === id ? { ...profile, settings } : profile);
      localStorage.setItem('pelagic-registry.profiles', JSON.stringify(profiles));
      localStorage.setItem('pelagic-registry.last-profile', id);
    });
  });

  function selectProfile(id: string): void {
    const profile = profiles.find((entry) => entry.id === id);
    if (!profile) return;
    preferences = normalizeSettings(profile.settings);
    activeProfileId = id;
    chosenProfileId = id;
    profileOpen = false;
    profileError = '';
    if (datasetPath) void loadItems(true, false).catch((reason) => error = errorMessage(reason));
  }

  function createProfile(): void {
    const name = profileName.trim();
    if (!name) return;
    if (profiles.some((entry) => entry.name.toLowerCase() === name.toLowerCase())) {
      profileError = 'A profile with that name already exists.';
      return;
    }
    const id = crypto.randomUUID?.() ?? Array.from(crypto.getRandomValues(new Uint8Array(16)), (value) => value.toString(16).padStart(2, '0')).join('');
    profiles = [...profiles, { id, name, settings: normalizeSettings({}) }];
    profileName = '';
    selectProfile(id);
  }

  function openSettings(tab: 'display' | 'shortcuts'): void {
    settingsError = ''; settingsNotice = ''; settingsOpen = tab;
  }

  async function portablePreferences(mode: 'import' | 'export'): Promise<void> {
    settingsError = ''; settingsNotice = '';
    try {
      if (mode === 'import') {
        const file = await invoke<JsonRecord>('pick_metadata_file');
        if (!file?.path) return;
        preferences = importSettings(await call('import_preferences', { path: file.path }));
        if (datasetPath) await loadItems(true, false);
        settingsNotice = 'Imported the current profile’s preferences.';
      } else {
        const file = await invoke<JsonRecord>('save_export_file', { suggestedName: 'pelagic-registry-preferences.toml', preferences: true });
        if (!file?.path) return;
        await call('export_preferences', { destination: file.path, settings: $state.snapshot(preferences) });
        settingsNotice = 'Exported the current profile’s preferences.';
      }
    } catch (reason) { settingsError = errorMessage(reason); }
  }

  $effect(() => {
    const path = datasetPath;
    const item = focusedId;
    intrinsicImage = null;
    if (!viewerOpen || !path || !item) return;
    let active = true;
    call('item_preview', { path, item_id: item, intrinsic: true }).then((result) => {
      if (active) intrinsicImage = stringAt(result, 'preview_data_url');
    }).catch(() => { if (active) intrinsicImage = null; });
    return () => { active = false; };
  });

  async function call(method: string, params: JsonRecord = {}): Promise<JsonRecord> {
    return invoke<JsonRecord>('registry_call', { request: { method, params: { ...params, history_session: historySession } } });
  }

  function stringAt(value: unknown, ...keys: string[]): string | null {
    if (!value || typeof value !== 'object') return null;
    const record = value as JsonRecord;
    for (const key of keys) if (typeof record[key] === 'string') return record[key] as string;
    return null;
  }

  function asItems(value: unknown): Item[] {
    const rows = Array.isArray(value) ? value : (value as JsonRecord)?.items;
    if (!Array.isArray(rows)) return [];
    return rows.map((row): Item => {
      const record = row as JsonRecord;
      const shape = Array.isArray(record.shape_json) ? record.shape_json : [];
      return {
        item_id: String(record.item_id ?? record.id ?? ''),
        label: stringAt(record, 'label', 'label_name', 'current_label'),
        label_status: stringAt(record, 'label_status', 'annotation_status'),
        review: stringAt(record, 'review', 'review_decision'),
        flagged: record.flagged === true,
        evidence: record.evidence_summary as JsonRecord | undefined,
        source: stringAt(record, 'source', 'source_key', 'original_filename'),
        annotation_id: stringAt(record, 'annotation_id'),
        image_url: stringAt(record, 'image_url', 'thumbnail_url', 'preview_url', 'preview_data_url'),
        width: Number.isSafeInteger(shape[1]) && shape[1] > 0 ? Number(shape[1]) : null,
        height: Number.isSafeInteger(shape[0]) && shape[0] > 0 ? Number(shape[0]) : null,
        target_descriptors: Array.isArray(record.target_descriptors) ? record.target_descriptors.map(String) : [],
        image_descriptors: Array.isArray(record.image_descriptors) ? record.image_descriptors.map(String) : [],
      };
    }).filter((item) => item.item_id);
  }

  async function openDataset(): Promise<void> {
    busy = true; error = null;
    try {
      const selectionResult = await invoke<JsonRecord>('pick_dataset_file');
      const path = String(selectionResult?.path ?? '');
      if (!path) return;
      await loadDataset(path);
    } catch (reason) { error = errorMessage(reason); }
    finally { busy = false; }
  }

  async function loadDataset(path: string, prepare = true): Promise<void> {
    const opened = await call(prepare ? 'prepare_dataset' : 'inspect_dataset', { path, actor: annotator });
    authorizedDatasetPaths.set(path, path);
    if (datasetPath !== path) {
      clearTimeout(filterTimer); collectionId = null; clearFilterDraft(); sort = 'dataset_order'; randomSeed = '';
      activeView = 'dataset'; openViews = []; datasetView = null;
      navigation?.scrollTo(0, 0); inspector?.scrollTo(0, 0);
    }
    datasetPath = path;
    dataset = (opened.dataset as JsonRecord | undefined) ?? opened;
    focusedId = null; clearBatchSelection(); detail = null;
    collectionEventId = ''; inspectorTab = 'Summary';
    undoEdits = []; redoEdits = []; historyFingerprint = '';
    narrowPanel = null; annotation = ''; datasetTotal = Number(dataset.item_count ?? 0);
    items = []; itemOffset = 0; itemTotal = 0;
    const labelResult = await call('list_labels', { path });
    labels = Array.isArray(labelResult.labels) ? labelResult.labels as JsonRecord[] : [];
    try { coreVocabulary = await call('list_core_vocabulary'); } catch { coreVocabulary = null; }
    await loadCollections();
    await loadDescriptors();
    await loadEvidenceRuns();
    await loadSavedViews();
    await loadItems(true);
    notice = `${itemTotal.toLocaleString()} ROI${itemTotal === 1 ? '' : 's'} ready for review.`;
    if (!focusedId && items[0]) await focus(items[0].item_id);
  }

  async function manageProject(mode: 'create' | 'open'): Promise<void> {
    busy = true; error = null;
    try {
      const selectedDirectory = await invoke<JsonRecord>('pick_directory');
      const path = String(selectedDirectory?.path ?? '');
      if (!path) return;
      const result = mode === 'create'
        ? await call('create_project', { path, name: projectName.trim(), shortname: projectShortname.trim(), description: projectDescription.trim() || null })
        : await call('open_project', { path });
      const openedProject = (result.project as JsonRecord | undefined) ?? result;
      project = openedProject;
      const nextProject = String(openedProject.path ?? path);
      if (projectPath !== nextProject) {
        openViews = []; activeView = 'dataset'; datasetView = null;
      }
      projectPath = nextProject;
      projectOpen = false;
      await loadSavedViews();
      notice = `Opened project ${String(openedProject.name ?? openedProject.shortname ?? '')}.`;
    } catch (reason) { error = errorMessage(reason); } finally { busy = false; }
  }

  async function importDataset(): Promise<void> {
    if (!projectPath) { projectMode = 'create'; projectOpen = true; return; }
    busy = true; error = null;
    try {
      const selectionResult = await invoke<JsonRecord>('pick_dataset_file');
      const sourcePath = String(selectionResult?.path ?? '');
      if (!sourcePath) return;
      const sourceName = sourcePath.split(/[/\\\\]/).at(-1)?.replace(/\.(?:sqlite3?|db)$/i, '') ?? 'Imported dataset';
      const destination = await chooseDatasetDestination(`${sourceName} copy`, 'Save imported SQLite collection');
      if (!destination) return;
      const result = await call('import_dataset', { project_path: projectPath, source_path: sourcePath, destination, managed: true, actor: annotator });
      project = result.project as JsonRecord;
      const imported = result.dataset as JsonRecord;
      const path = String(imported.path ?? '');
      if (!path) throw new Error('The imported dataset did not return a managed path.');
      await loadDataset(path);
      notice = `Imported a managed SQLite working copy with ${items.length.toLocaleString()} ROI${items.length === 1 ? '' : 's'}.`;
    } catch (reason) { error = errorMessage(reason); } finally { busy = false; }
  }

  async function previewFolderImport(): Promise<void> {
    if (!projectPath) { projectMode = 'create'; projectOpen = true; return; }
    busy = true; error = null;
    try {
      const selectedDirectory = await invoke<JsonRecord>('pick_directory');
      const sourcePath = String(selectedDirectory?.path ?? '');
      if (!sourcePath) return;
      const preview = await call('preview_folder_import', { source_path: sourcePath, mode: folderImportMode });
      folderImport = preview;
      folderImportName = String(preview.name ?? 'Imported folder');
      folderImportOpen = true;
    } catch (reason) { error = errorMessage(reason); } finally { busy = false; }
  }

  async function importFolder(): Promise<void> {
    if (!folderImport || !projectPath) return;
    busy = true; error = null;
    try {
      const destination = await chooseDatasetDestination(folderImportName, 'Save folder collection');
      if (!destination) return;
      const result = await call('import_folder', { project_path: projectPath, destination, source_path: folderImport.source_path, mode: folderImport.mode, preview_token: folderImport.preview_token, name: folderImportName.trim() || undefined, duplicate_policy: folderDuplicatePolicy, actor: annotator });
      folderImportOpen = false;
      project = result.project as JsonRecord;
      const imported = result.dataset as JsonRecord;
      const path = String(imported.path ?? '');
      if (!path) throw new Error('The imported folder did not return a managed dataset path.');
      await loadDataset(path);
      notice = `Imported ${Number(folderImport.image_count ?? 0).toLocaleString()} images into a managed working copy.`;
    } catch (reason) { error = errorMessage(reason); } finally { busy = false; }
  }

  async function previewImageImport(): Promise<void> {
    if (!projectPath) { projectMode = 'create'; projectOpen = true; return; }
    busy = true; error = null;
    try {
      const picked = await invoke<JsonRecord>('pick_image_files');
      const paths = Array.isArray(picked?.paths) ? picked.paths.map(String) : [];
      if (!paths.length) return;
      const preview = await call('preview_images_import', { source_paths: paths });
      imageImport = preview; imageImportName = 'Imported images'; imageImportOpen = true;
    } catch (reason) { error = errorMessage(reason); } finally { busy = false; }
  }

  async function importImages(): Promise<void> {
    if (!imageImport || !projectPath) return;
    busy = true; error = null;
    try {
      const destination = await chooseDatasetDestination(imageImportName, 'Save image collection');
      if (!destination) return;
      const result = await call('import_images', { project_path: projectPath, destination, source_paths: imageImport.source_paths, preview_token: imageImport.preview_token, name: imageImportName.trim() || undefined, duplicate_policy: folderDuplicatePolicy, actor: annotator });
      imageImportOpen = false; project = result.project as JsonRecord;
      const path = String((result.dataset as JsonRecord).path ?? '');
      if (!path) throw new Error('The image import did not return a managed dataset path.');
      await loadDataset(path);
      notice = `Imported ${Number(imageImport.image_count ?? 0).toLocaleString()} images into a managed working copy.`;
    } catch (reason) { error = errorMessage(reason); } finally { busy = false; }
  }

  async function focus(itemId: string): Promise<void> {
    if (focusedId !== itemId) {
      detail = null;
      annotation = items.find((item) => item.item_id === itemId)?.label ?? '';
    }
    focusedId = itemId;
    const requestedPath = datasetPath;
    const request = ++focusRequest;
    if (!requestedPath) return;
    try {
      const result = await call('item_detail', { path: requestedPath, item_id: itemId });
      if (request !== focusRequest || requestedPath !== datasetPath || focusedId !== itemId) return;
      detail = (result.item as JsonRecord | undefined) ?? result;
      const preview = stringAt(detail, 'preview_data_url');
      const annotationId = stringAt(detail, 'annotation_id');
      if (preview || annotationId) items = items.map((item) => item.item_id === itemId ? { ...item, image_url: preview ?? item.image_url, annotation_id: annotationId ?? item.annotation_id } : item);
    } catch (reason) { if (request === focusRequest && requestedPath === datasetPath) error = errorMessage(reason); }
  }

  async function loadItems(reset: boolean, applyDraft = reset): Promise<void> {
    if (!datasetPath) return;
    const path = datasetPath;
    const collection = collectionId;
    const filters = applyDraft ? $state.snapshot(activeFilters) : $state.snapshot(appliedFilters);
    const order = applyDraft ? sort : appliedSort;
    const request = ++browseRequest;
    const offset = reset ? 0 : itemOffset;
    browsing = true;
    try {
      const result = await call('browse_items', { path, collection_id: collection, filters, sort: order, include_evidence: preferences.show_evidence, limit: reset ? 150 : 500, offset });
      if (request !== browseRequest || path !== datasetPath) return;
      if (reset) { appliedFilters = filters; appliedSort = order; }
      const previous = new Map(items.map((item) => [item.item_id, item]));
      const next = asItems(result).map((item) => ({ ...item, image_url: item.image_url ?? previous.get(item.item_id)?.image_url }));
      items = reset ? next : [...items, ...next.filter((item) => !previous.has(item.item_id))];
      itemOffset = offset + next.length;
      itemTotal = typeof result.total === 'number' ? result.total : items.length;
      if (!collection && Object.entries(filters).every(([key, value]) => key === 'random_seed' || value === null || value === '')) datasetTotal = itemTotal;
    } finally {
      if (request === browseRequest) browsing = false;
    }
  }

  async function loadCollections(): Promise<void> {
    if (!datasetPath) return;
    const result = await call('list_collections', { path: datasetPath });
    collections = Array.isArray(result.collections) ? result.collections as JsonRecord[] : [];
  }

  async function loadEvidenceRuns(): Promise<void> {
    if (!datasetPath) return;
    const result = await call('list_evidence_runs', { path: datasetPath });
    evidenceRuns = Array.isArray(result.runs) ? result.runs as JsonRecord[] : [];
  }

  async function loadSavedViews(): Promise<void> {
    savedViews = [];
    if (!projectPath || !datasetPath) return;
    const result = await call('list_saved_views', { project_path: projectPath, path: datasetPath });
    savedViews = Array.isArray(result.views) ? result.views as JsonRecord[] : [];
  }

  function captureView(): JsonRecord {
    return { query: $state.snapshot(appliedFilters), sort: appliedSort, layout: { mode },
      columns: [...tableColumns], collection_id: collectionId };
  }

  async function saveView(): Promise<void> {
    if (!projectPath || !datasetPath || browsing || !savedViewName.trim()) return;
    busy = true; error = null;
    try {
      const result = await call('save_view', { project_path: projectPath, path: datasetPath,
        name: savedViewName.trim(), ...captureView() });
      await loadSavedViews();
      const saved = savedViews.find((view) => view.view_id === result.view_id);
      if (saved) openSavedView(saved);
      saveViewOpen = false; savedViewName = '';
    } catch (reason) { error = errorMessage(reason); } finally { busy = false; }
  }

  function openSavedView(view: JsonRecord): void {
    const id = String(view.view_id);
    if (!openViews.some((tab) => tab.id === id)) openViews = [...openViews, { id, name: String(view.name), state: view }];
    switchView(id);
  }

  function switchView(id: string): void {
    if (id === activeView) return;
    clearTimeout(filterTimer);
    if (activeView === 'dataset') datasetView = captureView();
    else openViews = openViews.map((tab) => tab.id === activeView ? { ...tab, state: captureView() } : tab);
    const view = id === 'dataset' ? datasetView : openViews.find((tab) => tab.id === id)?.state;
    if (!view) return;
    activeView = id;
    applySavedView(view);
  }

  function closeView(id: string): void {
    const index = openViews.findIndex((tab) => tab.id === id);
    if (activeView === id) switchView(openViews[index - 1]?.id ?? 'dataset');
    openViews = openViews.filter((tab) => tab.id !== id);
  }

  function navigateViews(event: KeyboardEvent, id: string): void {
    const ids = ['dataset', ...openViews.map((tab) => tab.id)];
    const index = ids.indexOf(id);
    const target = event.key === 'Home' ? 0 : event.key === 'End' ? ids.length - 1
      : event.key === 'ArrowLeft' ? (index + ids.length - 1) % ids.length
      : event.key === 'ArrowRight' ? (index + 1) % ids.length : -1;
    if (target < 0) return;
    event.preventDefault();
    switchView(ids[target]);
    document.getElementById(`view-tab-${ids[target]}`)?.focus();
  }

  async function freezeCurrentSelection(): Promise<void> {
    if (!datasetPath || !itemTotal || busy || browsing) return;
    busy = true; error = null;
    try {
      frozenSelection = await call('freeze_selection', { path: datasetPath, filters: appliedFilters,
        collection_id: collectionId, sort: appliedSort, expected_fingerprint: editFingerprint, include_item_ids: true });
      selected = new Set((frozenSelection.item_ids as string[]) ?? []);
      batchAnnotation = null;
    } catch (reason) { error = errorMessage(reason); } finally { busy = false; }
  }

  async function selectAllMatching(): Promise<void> {
    if (!datasetPath || !itemTotal || busy || browsing) return;
    busy = true; error = null;
    try {
      const result = await call('select_matching_items', { path: datasetPath, filters: appliedFilters,
        collection_id: collectionId, sort: appliedSort, expected_fingerprint: editFingerprint });
      clearBatchSelection();
      selected = new Set(Array.isArray(result.item_ids) ? result.item_ids.map(String) : []);
    } catch (reason) { error = errorMessage(reason); } finally { busy = false; }
  }
  function applySavedView(view: JsonRecord): void {
    const query = (view.query ?? {}) as JsonRecord;
    search = String(query.text ?? '');
    labelFilter = typeof query.label === 'string' ? query.label : null;
    labelPath = typeof query.label_path === 'string' ? query.label_path : null; modelRun = String(query.model_run ?? '');
    reviewFilter = String(query.review ?? '');
    evidenceFilter = String(query.evidence ?? '');
    flaggedFilter = typeof query.flagged === 'boolean' ? (query.flagged ? 'flagged' : 'unflagged') : '';
    descriptorFilter = String(query.descriptor ?? '');
    minWidth = String(query.min_width ?? ''); maxWidth = String(query.max_width ?? '');
    minHeight = String(query.min_height ?? ''); maxHeight = String(query.max_height ?? '');
    sort = String(view.sort ?? 'dataset_order');
    randomSeed = String(query.random_seed ?? '');
    const layout = view.layout as JsonRecord | undefined;
    if (layout?.mode === 'table' || layout?.mode === 'gallery') mode = layout.mode;
    if (Array.isArray(view.columns)) tableColumns = view.columns.map(String).filter((column) => availableColumns.includes(column));
    collectionId = typeof view.collection_id === 'string' ? view.collection_id : null;
    loadItems(true).catch((reason) => error = errorMessage(reason));
  }
  function clearFilterDraft(): void {
    search = ''; reviewFilter = ''; evidenceFilter = ''; flaggedFilter = ''; labelFilter = null; labelPath = null; modelRun = ''; descriptorFilter = '';
    minWidth = ''; maxWidth = ''; minHeight = ''; maxHeight = '';
  }
  function applyFilters(): void {
    clearTimeout(filterTimer);
    if (!datasetPath) return;
    if ([minWidth, maxWidth, minHeight, maxHeight].some((value) => value.trim() && !(Number.isFinite(Number(value)) && Number(value) >= 0))) {
      error = 'Width and height filters need non-negative numbers.';
      return;
    }
    error = null;
    void loadItems(true).catch((reason) => error = errorMessage(reason));
  }

  function changeOrder(): void {
    if (sort === 'random' && !randomSeed) randomSeed = String(Math.random());
    applyFilters();
  }

  function reshuffle(): void {
    randomSeed = String(Math.random());
    changeOrder();
  }

  function queueFilters(delay = 180): void {
    clearTimeout(filterTimer);
    filterTimer = setTimeout(applyFilters, delay);
  }

  function setColumn(column: string, shown: boolean): void {
    tableColumns = shown ? [...tableColumns, column] : tableColumns.filter((entry) => entry !== column);
  }
  function clearBatchSelection(): void {
    frozenSelection = null;
    selected = new Set();
    batchAnnotation = null;
    selectionAnchor = null;
  }

  function editTarget(scope: EditScope) {
    const token = scope === 'batch' ? frozenSelection?.selection_token ?? null : null;
    return {
      ids: scope === 'batch' ? (token ? [] : [...selected]) : focused ? [focused.item_id] : [],
      token,
      count: scope === 'batch' ? batchCount : focused ? 1 : 0,
    };
  }

  function confirmDeletion(): void {
    if (!datasetPath || dataset?.can_delete_rois !== true || busy) return;
    const target = editTarget(activeEditScope);
    if (!target.count) return;
    deletionError = '';
    deletion = { ...target, path: datasetPath, fingerprint: editFingerprint };
  }

  async function deleteRois(): Promise<void> {
    if (!deletion || deletion.path !== datasetPath || busy) return;
    const target = $state.snapshot(deletion);
    busy = true;
    deletionError = '';
    error = null;
    try {
      const result = await call('delete_rois', { path: target.path, item_ids: target.ids, selection_token: target.token,
        actor: annotator, expected_fingerprint: target.fingerprint, expected_count: target.count });
      deletion = null;
      clearBatchSelection();
      focusedId = null; detail = null; annotation = ''; focusRequest++;
      collectionEventId = ''; undoEdits = []; redoEdits = []; historyFingerprint = '';
      datasetTotal = Number(result.remaining_count);
      notice = `Deleted ${target.count.toLocaleString()} ${target.count === 1 ? 'ROI' : 'ROIs'}. A recovery checkpoint is in Edit History.`;
      await refresh();
      await loadCollections();
      await loadEvidenceRuns();
      if (items[0]) await focus(items[0].item_id);
    } catch (reason) {
      if (deletion) deletionError = errorMessage(reason);
      else error = errorMessage(reason);
    } finally { busy = false; }
  }

  function constrainRail(side: RailSide, width: number, available: number): number {
    const minimum = side === 'left' ? 196 : 252;
    return Math.round(Math.max(minimum, Math.min(side === 'left' ? 360 : 440, available, width)));
  }

  function resizeRail(side: RailSide, width: number): void {
    const currentViewport = window.innerWidth;
    if (currentViewport <= 680) return;
    viewport = currentViewport;
    const profile = currentViewport >= 1440 ? 'wide' : 'standard';
    const next = constrainRail(side, width, side === 'left' ? leftMaximum : rightMaximum);
    preferences[`${profile}_${side}`] = next;
  }

  function removeFilter(key: FilterKey): void {
    const filters = { ...appliedFilters, [key]: null };
    search = String(filters.text ?? '');
    labelFilter = typeof filters.label === 'string' ? filters.label : null;
    labelPath = typeof filters.label_path === 'string' ? filters.label_path : null; modelRun = String(filters.model_run ?? '');
    reviewFilter = String(filters.review ?? ''); evidenceFilter = String(filters.evidence ?? '');
    flaggedFilter = typeof filters.flagged === 'boolean' ? (filters.flagged ? 'flagged' : 'unflagged') : '';
    descriptorFilter = String(filters.descriptor ?? '');
    minWidth = String(filters.min_width ?? ''); maxWidth = String(filters.max_width ?? '');
    minHeight = String(filters.min_height ?? ''); maxHeight = String(filters.max_height ?? '');
    applyFilters();
  }

  function openDescriptor(scope: 'target' | 'image'): void {
    descriptorValue = '';
    descriptorScope = scope;
  }

  async function viewerStep(offset: number): Promise<void> {
    const index = displayedItems.findIndex((item) => item.item_id === focusedId);
    const nextIndex = index + offset;
    if (nextIndex >= displayedItems.length && itemOffset < itemTotal && !busy) await loadMore();
    const next = displayedItems[nextIndex];
    if (next) await focus(next.item_id);
  }

  async function selectCollection(id: string | null): Promise<void> {
    collectionId = id;
    busy = true; error = null;
    try { await loadItems(true); } catch (reason) { error = errorMessage(reason); } finally { busy = false; }
  }

  async function chooseDatasetDestination(name: string, title: string): Promise<string> {
    const basename = name.trim().replace(/[<>:"/\\\\|?*\x00-\x1f]/g, '-').replace(/[. ]+$/, '') || 'Collection';
    const picked = await invoke<JsonRecord>('save_export_file', {
      suggestedName: `${basename}.sqlite`, title, startingDirectory: projectPath,
    });
    return String(picked?.path ?? '');
  }

  function newCollection(inCurrentFile = false): void {
    collectionEditId = null;
    collectionInCurrentFile = inCurrentFile;
    error = null;
    collectionName = '';
    collectionMetadata = '';
    collectionOpen = true;
  }

  async function saveCollection(): Promise<void> {
    const name = collectionName.trim();
    if (!name || ((collectionEditId || collectionInCurrentFile) && !datasetPath)) return;
    busy = true; error = null;
    try {
      let metadata: JsonRecord = {};
      if (collectionMetadata.trim()) metadata = JSON.parse(collectionMetadata) as JsonRecord;
      if (!metadata || typeof metadata !== 'object' || Array.isArray(metadata)) throw new Error('Collection metadata must be a JSON object.');
      if (collectionEditId || collectionInCurrentFile) {
        const args = { path: datasetPath, name, metadata, actor: annotator, expected_fingerprint: editFingerprint };
        if (collectionEditId) await call('update_collection', { ...args, collection_id: collectionEditId });
        else await call('create_collection', args);
        await refresh();
        await loadCollections();
      } else {
        const destination = await chooseDatasetDestination(name, 'Save new SQLite collection');
        if (!destination) return;
        const result = await call('create_collection_file', { destination, name, metadata, actor: annotator,
          ...(projectPath ? { project_path: projectPath } : {}) });
        if (result.project) project = result.project as JsonRecord;
        await loadDataset(String((result.dataset as JsonRecord).path));
      }
      collectionOpen = false; notice = 'Saved collection.';
    } catch (reason) { error = errorMessage(reason); } finally { busy = false; }
  }

  async function archiveActiveCollection(): Promise<void> {
    if (!datasetPath || !collectionId) return;
    busy = true; error = null;
    try { await call('archive_collection', { path: datasetPath, collection_id: collectionId, actor: annotator, expected_fingerprint: editFingerprint }); collectionId = null; await loadCollections(); await loadItems(true); notice = 'Archived collection.'; }
    catch (reason) { error = errorMessage(reason); } finally { busy = false; }
  }

  async function transferMembers(): Promise<void> {
    const { ids, token, count } = editTarget('batch');
    if (!datasetPath || !transferDestinationId || !count || busy) return;
    busy = true; error = null;
    try {
      const target = { path: datasetPath, item_ids: ids, selection_token: token,
        actor: annotator, expected_fingerprint: editFingerprint };
      const result = collectionId
        ? await call('transfer_collection_members', { ...target, source_collection_id: collectionId,
            destination_collection_id: transferDestinationId, mode: transferMode })
        : await call('add_collection_members', { ...target, collection_id: transferDestinationId });
      collectionEventId = String(result.event_id ?? '');
      frozenSelection = null; transferOpen = false;
      await loadCollections(); await refresh();
      notice = `${transferMode === 'move' ? 'Moved' : 'Copied'} membership for ${count.toLocaleString()} ROIs.`;
    } catch (reason) { error = errorMessage(reason); } finally { busy = false; }
  }

  async function undoCollectionOperation(): Promise<void> {
    if (!datasetPath || !collectionEventId) return;
    busy = true; error = null;
    try { await call('undo_collection_operation', { path: datasetPath, event_id: collectionEventId, actor: annotator, expected_fingerprint: editFingerprint }); collectionEventId = ''; await loadCollections(); await loadItems(true); notice = 'Undid the most recent collection operation.'; }
    catch (reason) { error = errorMessage(reason); } finally { busy = false; }
  }

  async function loadMore(): Promise<void> {
    busy = true; error = null;
    try { await loadItems(false); } catch (reason) { error = errorMessage(reason); } finally { busy = false; }
  }

  async function authorizeCatalogPath(entry: JsonRecord): Promise<string> {
    const path = String(entry.path ?? '');
    if (!path || !entry.external) return path;
    const authorized = authorizedDatasetPaths.get(path);
    if (authorized) return authorized;
    const picked = await invoke<JsonRecord>('pick_dataset_file', { initialPath: path });
    const selectedPath = String(picked?.path ?? '');
    if (!selectedPath) return '';
    const info = await call('inspect_dataset', { path: selectedPath });
    if (info.dataset_id !== entry.dataset_id) throw new Error('Choose the SQLite file for this project dataset.');
    authorizedDatasetPaths.set(path, selectedPath);
    authorizedDatasetPaths.set(selectedPath, selectedPath);
    return selectedPath;
  }

  async function openCatalogDataset(entry: JsonRecord): Promise<void> {
    busy = true; error = null;
    try {
      const path = await authorizeCatalogPath(entry);
      if (path) await loadDataset(path);
    } catch (reason) { error = errorMessage(reason); } finally { busy = false; }
  }

  async function pickComparisonDataset(): Promise<void> {
    busy = true; error = null;
    try { const picked = await invoke<JsonRecord>('pick_dataset_file'); const path = String(picked?.path ?? ''); if (!path) return; await selectComparisonPath(path); }
    catch (reason) { error = errorMessage(reason); } finally { busy = false; }
  }

  async function compareCatalogDataset(entry: JsonRecord): Promise<void> {
    busy = true; error = null;
    try {
      const path = await authorizeCatalogPath(entry);
      if (path) await selectComparisonPath(path);
    } catch (reason) { error = errorMessage(reason); } finally { busy = false; }
  }

  async function selectComparisonPath(path: string): Promise<void> {
    comparePath = path;
    compareCollectionId = '';
    try {
      const result = await call('list_collections', { path });
      if (comparePath !== path) return;
      compareCollections = Array.isArray(result.collections) ? result.collections as JsonRecord[] : [];
      await loadComparison(true);
    } catch (reason) { error = errorMessage(reason); }
  }

  async function loadComparison(reset: boolean): Promise<void> {
    if (!projectPath || !datasetPath || !comparePath) return;
    const offset = reset ? 0 : compareOffset;
    try {
      const result = await call('compare', { project_path: projectPath, path: datasetPath, source_path: comparePath, filter: compareFilter, limit: 200, offset, a_collection_id: collectionId, b_collection_id: compareCollectionId || null });
      const rows = Array.isArray(result.items) ? result.items as JsonRecord[] : [];
      compareRows = reset ? rows : [...compareRows, ...rows];
      compareOffset = offset + rows.length;
      compareTotal = typeof result.total === 'number' ? result.total : compareRows.length;
      if (reset) { compareSelection = new Set(); transferPreview = null; transferDraft = null; }
    } catch (reason) { error = errorMessage(reason); }
  }

  function comparisonItemId(row: JsonRecord, side: 'a' | 'b'): string {
    if (side === 'a') return String(row.a_item_id ?? '');
    if (row.b_item_id) return String(row.b_item_id);
    return Array.isArray(row.b_item_ids) && row.b_item_ids.length === 1 ? String(row.b_item_ids[0]) : '';
  }

  async function showComparisonDetail(row: JsonRecord): Promise<void> {
    if (!projectPath || !datasetPath || !comparePath) return;
    const aItemId = comparisonItemId(row, 'a');
    const bItemId = comparisonItemId(row, 'b');
    if (!aItemId || !bItemId) { comparisonDetail = row; comparisonDetailOpen = true; return; }
    busy = true; error = null;
    try { comparisonDetail = await call('comparison_detail', { project_path: projectPath, path: datasetPath, source_path: comparePath, a_item_id: aItemId, b_item_id: bItemId, a_collection_id: collectionId, b_collection_id: compareCollectionId || null }); comparisonDetailOpen = true; }
    catch (reason) { error = errorMessage(reason); } finally { busy = false; }
  }

  function comparisonRowId(row: JsonRecord): string {
    return `${String(row.a_item_id ?? '')}:${String(row.b_item_id ?? '')}`;
  }

  function resetTransferPreview(): void { transferPreview = null; transferDraft = null; }

  function toggleComparison(row: JsonRecord): void {
    const id = comparisonRowId(row);
    const next = new Set(compareSelection);
    if (next.has(id)) next.delete(id); else next.add(id);
    compareSelection = next;
    resetTransferPreview();
  }

  async function chooseTransferDestination(): Promise<void> {
    resetTransferPreview();
    transferDestinationCollectionId = '';
    destinationCollections = [];
    pendingMoves = [];
    if (!transferDestinationPath) return;
    try {
      const entry = projectDatasets.find((dataset) => dataset.path === transferDestinationPath);
      if (entry) transferDestinationPath = await authorizeCatalogPath(entry);
      if (!transferDestinationPath) return;
      const result = await call('list_collections', { path: transferDestinationPath });
      destinationCollections = Array.isArray(result.collections) ? result.collections as JsonRecord[] : [];
      const pending = await call('pending_transfers', { path: transferDestinationPath });
      pendingMoves = Array.isArray(pending.transfers) ? pending.transfers as JsonRecord[] : [];
    } catch (reason) { error = errorMessage(reason); }
  }

  async function previewComparisonTransfer(): Promise<void> {
    const items = [...new Set(compareRows.filter((row) => compareSelection.has(comparisonRowId(row))).map((row) => comparisonItemId(row, transferSide)).filter(Boolean))];
    const source = transferSide === 'a' ? datasetPath : comparePath;
    if (!source || !transferDestinationPath || !items.length) return;
    const mode = transferMode === 'move' && transferSourceCollection ? 'move' : 'copy';
    const draft = { source_path: source, destination_path: transferDestinationPath, item_ids: items, mode, source_collection_id: transferSourceCollection || null, destination_collection_id: transferDestinationCollectionId || null, actor: annotator };
    busy = true; error = null;
    try {
      transferPreview = await call('preview_transfer', draft);
      transferDraft = { ...draft, transfer_id: transferPreview.transfer_id, expected_source_fingerprint: transferPreview.source_fingerprint, expected_destination_fingerprint: transferPreview.destination_fingerprint };
    } catch (reason) { error = errorMessage(reason); } finally { busy = false; }
  }

  async function executeComparisonTransfer(): Promise<void> {
    if (!transferDraft || transferPreview?.safe !== true) return;
    busy = true; error = null;
    try {
      const result = await call('transfer_items', transferDraft);
      const count = result.item_id_map && typeof result.item_id_map === 'object' ? Object.keys(result.item_id_map).length : 0;
      notice = `Transferred ${count} ROI${count === 1 ? '' : 's'}.`;
      resetTransferPreview();
      await loadComparison(true);
      await refresh();
    } catch (reason) { error = errorMessage(reason); } finally { busy = false; }
  }

  async function resumeCollectionMove(move: JsonRecord): Promise<void> {
    busy = true; error = null;
    try {
      await call('transfer_items', { ...move, actor: annotator });
      notice = 'Completed the pending collection move.';
      await chooseTransferDestination();
      await loadComparison(true);
      await refresh();
    } catch (reason) { error = errorMessage(reason); } finally { busy = false; }
  }

  function thumbnail(node: HTMLElement, itemId: string): { destroy(): void } {
    const observer = new IntersectionObserver(async ([entry]) => {
      if (!entry?.isIntersecting || !datasetPath || thumbnailLoading.has(itemId) || items.find((item) => item.item_id === itemId)?.image_url) return;
      thumbnailLoading.add(itemId);
      const requestedPath = datasetPath;
      try {
        const result = await call('item_preview', { path: requestedPath, item_id: itemId, max_edge: 240 });
        const preview = stringAt(result, 'preview_data_url');
        if (preview && requestedPath === datasetPath) items = items.map((item) => item.item_id === itemId ? { ...item, image_url: preview } : item);
      } catch { /* A single unavailable preview must not affect the gallery. */ }
      finally { thumbnailLoading.delete(itemId); observer.disconnect(); }
    }, { rootMargin: '240px' });
    observer.observe(node);
    return { destroy: () => observer.disconnect() };
  }

  function pumpIntrinsicQueue(): void {
    while (intrinsicPending < 3 && intrinsicQueue.length) {
      const load = intrinsicQueue.shift();
      if (!load) return;
      intrinsicPending++;
      void load().finally(() => { intrinsicPending--; pumpIntrinsicQueue(); });
    }
  }

  function intrinsicTile(node: HTMLElement, itemId: string): { destroy(): void } {
    const path = datasetPath;
    let wanted = false;
    let pending = false;
    let disposed = false;
    const observer = new IntersectionObserver(([entry]) => {
      wanted = !!entry?.isIntersecting;
      if (!wanted) { intrinsicTiles.delete(itemId); return; }
      if (!path || pending || intrinsicTiles.has(itemId)) return;
      pending = true;
      intrinsicQueue.push(async () => {
        try {
          if (!wanted || disposed || path !== datasetPath) return;
          const response = await call('item_preview', { path, item_id: itemId, intrinsic: true });
          if (!wanted || disposed || path !== datasetPath) return;
          const url = stringAt(response, 'preview_data_url');
          if (url) intrinsicTiles.set(itemId, { url, proxy: false });
          else {
            const fallback = await call('item_preview', { path, item_id: itemId, max_edge: 240 });
            if (wanted && !disposed && path === datasetPath) {
              intrinsicTiles.set(itemId, { url: stringAt(fallback, 'preview_data_url'), proxy: true });
            }
          }
        } catch {
          if (wanted && !disposed && path === datasetPath) intrinsicTiles.set(itemId, { url: null, proxy: true });
        } finally { pending = false; }
      });
      pumpIntrinsicQueue();
    }, { rootMargin: '90px' });
    observer.observe(node);
    return { destroy() {
      disposed = true;
      observer.disconnect();
      intrinsicTiles.delete(itemId);
    } };
  }

  function toggle(itemId: string, range = false): void {
    if (frozenSelection) return;
    const next = new Set(selected);
    const start = range ? displayedItems.findIndex((item) => item.item_id === selectionAnchor) : -1;
    const end = displayedItems.findIndex((item) => item.item_id === itemId);
    if (start >= 0 && end >= 0) {
      for (const item of displayedItems.slice(Math.min(start, end), Math.max(start, end) + 1)) next.add(item.item_id);
    } else {
      if (range) next.add(itemId);
      else if (next.has(itemId)) next.delete(itemId);
      else next.add(itemId);
      selectionAnchor = itemId;
    }
    selected = next;
    batchAnnotation = null;
  }

  function activateItem(itemId: string, event: MouseEvent): void {
    if (event.shiftKey) toggle(itemId, true);
    else if (event.ctrlKey || event.metaKey || event.detail === 2) toggle(itemId);
    else selectionAnchor = itemId;
    void focus(itemId);
  }

  async function moveFocus(direction: string, extend: boolean): Promise<void> {
    const nodes = Array.from(document.querySelectorAll<HTMLElement>('.result-pane [data-roi-id]'));
    const active = document.activeElement?.closest<HTMLElement>('[data-roi-id]');
    const current = active ?? nodes.find((node) => node.dataset.roiId === focusedId);
    const index = current ? nodes.indexOf(current) : -1;
    let next: HTMLElement | undefined;
    if (!current) next = nodes[0];
    else if (mode === 'table' || direction === 'ArrowLeft' || direction === 'ArrowRight') {
      const reverse = direction === 'ArrowLeft' || direction === 'ArrowUp';
      next = nodes[index + (reverse ? -1 : 1)];
    } else {
      const origin = current.getBoundingClientRect();
      const center = origin.left + origin.width / 2;
      const directionSign = direction === 'ArrowUp' ? -1 : 1;
      let rowDistance = Infinity;
      let horizontalDistance = Infinity;
      for (const node of nodes) {
        const bounds = node.getBoundingClientRect();
        const distance = directionSign * (bounds.top - origin.top);
        const horizontal = Math.abs(bounds.left + bounds.width / 2 - center);
        if (distance < 1 || distance > rowDistance || (distance === rowDistance && horizontal >= horizontalDistance)) continue;
        next = node;
        rowDistance = distance;
        horizontalDistance = horizontal;
      }
    }
    if (!next && (direction === 'ArrowDown' || direction === 'ArrowRight') && itemOffset < itemTotal) {
      const previousCount = nodes.length;
      await loadMore();
      await tick();
      next = document.querySelectorAll<HTMLElement>('.result-pane [data-roi-id]')[previousCount];
    }
    const id = next?.dataset.roiId;
    if (!id) return;
    if (extend) {
      selectionAnchor ??= current?.dataset.roiId ?? focusedId;
      toggle(id, true);
    } else selectionAnchor = id;
    next?.focus();
    void focus(id);
  }

  async function stepClassificationHistory(direction: 'undo' | 'redo'): Promise<void> {
    const from = direction === 'undo' ? undoEdits : redoEdits;
    const to = direction === 'undo' ? redoEdits : undoEdits;
    const changes = from.at(-1);
    if (busy || writeBlocked || !datasetPath || !changes || historyFingerprint !== editFingerprint) return;
    busy = true; error = null;
    try {
      const result = await call('restore_classifications', { path: datasetPath, direction, actor: annotator,
        expected_fingerprint: editFingerprint, targets: changes.map((change) => ({
          item_id: change.item_id, annotation_id: direction === 'undo' ? change.before : change.after,
        })) });
      from.pop(); to.push(changes);
      frozenSelection = null;
      await refresh();
      historyFingerprint = String(result.edit_fingerprint ?? '');
      annotation = focused?.label ?? '';
      batchAnnotation = null;
      notice = direction === 'undo' ? 'Undid classification edit.' : 'Redid classification edit.';
    } catch (reason) { error = errorMessage(reason); } finally { busy = false; }
  }

  async function saveAnnotation(labelName = activeLabel, scope: EditScope = activeEditScope): Promise<void> {
    const { ids, token, count } = editTarget(scope);
    if (busy || writeBlocked || !labelName.trim() || !count) return;
    busy = true; error = null;
    try {
      const selectedLabel = labels.find((label) => String(label.name) === labelName.trim());
      if (!selectedLabel?.label_id || !datasetPath) throw new Error('Choose a dataset classification from the loaded vocabulary.');
      const result = await call('assign_classification', { path: datasetPath, item_ids: ids, selection_token: token, label_id: selectedLabel.label_id, actor: annotator, expected_fingerprint: editFingerprint });
      if (historyFingerprint !== editFingerprint) undoEdits = [];
      redoEdits = [];
      if (Array.isArray(result.changes)) undoEdits.push(result.changes as ClassificationChange[]);
      frozenSelection = null;
      notice = `Saved label for ${count.toLocaleString()} ROI${count === 1 ? '' : 's'}.`;
      await refresh();
      historyFingerprint = String(result.edit_fingerprint ?? '');
      annotation = focused?.label ?? '';
      batchAnnotation = null;
    } catch (reason) { error = errorMessage(reason); }
    finally { busy = false; }
  }

  async function review(decision: string, scope: EditScope = activeEditScope): Promise<void> {
    if (busy || writeBlocked) return;
    const { ids, token, count } = editTarget(scope);
    if (!count) return;
    if (!token && decision === 'verified' && ids.some((id) => items.find((item) => item.item_id === id)?.label_status === 'candidate')) {
      error = 'Accept or assign a candidate folder label before verification.';
      return;
    }
    busy = true; error = null;
    try {
      if (!datasetPath) throw new Error('Open a dataset first.');
      await call('review_classification', { path: datasetPath, item_ids: ids, selection_token: token, decision, reviewer: annotator, expected_fingerprint: editFingerprint }); frozenSelection = null;
      notice = `Marked ${count.toLocaleString()} ROI${count === 1 ? '' : 's'} ${decision.replace('_', ' ')}.`; await refresh();
    }
    catch (reason) { error = errorMessage(reason); } finally { busy = false; }
  }

  async function undoAnnotation(): Promise<void> {
    if (undoEdits.length && historyFingerprint === editFingerprint) {
      await stepClassificationHistory('undo');
      return;
    }
    const ids = !batchCount && focused?.annotation_id ? [focused.annotation_id] : [];
    if (busy || writeBlocked || !ids.length || !datasetPath) return;
    busy = true; error = null;
    try {
      await call('undo_classification', { path: datasetPath, annotation_ids: ids, actor: annotator, expected_fingerprint: editFingerprint });
      frozenSelection = null;
      notice = 'Restored the prior classification.';
      await refresh();
      annotation = focused?.label ?? '';
    } catch (reason) { error = errorMessage(reason); } finally { busy = false; }
  }

  function openAddLabel(): void {
    newLabel = '';
    newLabelConcept = '';
    newLabelError = '';
    addLabelOpen = true;
  }

  function closeAddLabel(): void {
    if (!busy) addLabelOpen = false;
  }

  async function createLabel(): Promise<void> {
    if (!datasetPath || writeBlocked || busy || !newLabel.trim()) return;
    busy = true; error = null;
    newLabelError = '';
    try {
      await call('create_label', { path: datasetPath, name: newLabel.trim(), actor: annotator, concept_node_id: newLabelConcept || undefined, relationship: newLabelConcept ? 'exact' : undefined, expected_fingerprint: editFingerprint });
      addLabelOpen = false;
      const [inspected, result] = await Promise.all([call('inspect_dataset', { path: datasetPath }), call('list_labels', { path: datasetPath })]);
      dataset = (inspected.dataset as JsonRecord | undefined) ?? inspected;
      labels = Array.isArray(result.labels) ? result.labels as JsonRecord[] : [];
      notice = 'Created a dataset label.';
    } catch (reason) {
      if (addLabelOpen) newLabelError = errorMessage(reason);
      else error = errorMessage(reason);
    } finally { busy = false; }
  }

  async function loadDescriptors(): Promise<void> {
    descriptors = [];
    if (!datasetPath || dataset?.dataset_type !== 'classification') return;
    const result = await call('list_descriptors', { path: datasetPath });
    descriptors = Array.isArray(result.descriptors) ? result.descriptors as JsonRecord[] : [];
  }

  function descriptorSuggestions(scope: 'target' | 'image'): string[] {
    const vocabulary = coreVocabulary?.[`${scope}_tags`] as JsonRecord | undefined;
    const nodes = Array.isArray(vocabulary?.nodes) ? vocabulary.nodes as JsonRecord[] : [];
    const datasetNames = new Set(descriptors.filter((entry) => entry.scope === scope).map((entry) => String(entry.name)));
    const allowed = descriptors.filter((entry) => entry.scope === scope && !entry.deprecated_at && entry.selectable !== 0 && entry.selectable !== false);
    return [...new Set([
      ...allowed.map((entry) => String(entry.name)),
      ...nodes.filter((node) => node.selectable !== false && node.name && !datasetNames.has(String(node.name))).map((node) => String(node.name)),
    ])].sort((left, right) => left.localeCompare(right));
  }

  async function assignDescriptor(scope: 'target' | 'image'): Promise<void> {
    const name = descriptorValue.trim();
    const { ids, token, count } = editTarget(activeEditScope);
    if (busy || writeBlocked || !name || !count || !datasetPath) return;
    busy = true; error = null;
    try {
      await call('assign_descriptor', { path: datasetPath, item_ids: ids, selection_token: token, scope, name, assigned: true, actor: annotator, expected_fingerprint: editFingerprint }); frozenSelection = null;
      descriptorScope = null;
      notice = `Assigned ${scope} descriptor to ${count.toLocaleString()} ROI${count === 1 ? '' : 's'}.`;
      await refresh();
      await loadDescriptors();
    } catch (reason) { error = errorMessage(reason); } finally { busy = false; }
  }

  async function refresh(): Promise<void> {
    if (!datasetPath) return;
    const inspected = await call('inspect_dataset', { path: datasetPath });
    dataset = (inspected.dataset as JsonRecord | undefined) ?? inspected;
    await loadItems(true, false);
    if (focusedId) await focus(focusedId);
  }

  async function openMaskWorkspace(): Promise<void> {
    if (!datasetPath || !focusedId) return;
    busy = true; error = null; revisionError = null;
    try {
      const workspace = await call('mask_workspace', { path: datasetPath, item_id: focusedId });
      if (!workspace.image_data_url) throw new Error('A pixel-aligned ROI image is unavailable for this workspace.');
      maskWorkspace = workspace;
    } catch (reason) { error = errorMessage(reason); } finally { busy = false; }
  }

  async function saveTruthMask(png: string, notes: string): Promise<void> {
    if (!datasetPath || !maskWorkspace) return;
    busy = true; revisionError = null;
    try {
      await call('save_truth_mask', {
        path: datasetPath, item_id: maskWorkspace.item_id, truth_png_base64: png,
        coordinate_grid: maskWorkspace.coordinate_grid, actor: annotator,
        notes, expected_fingerprint: maskWorkspace.edit_fingerprint,
      });
      maskWorkspace = null;
      notice = 'Saved an accepted truth-mask revision.';
      await refresh();
    } catch (reason) { revisionError = errorMessage(reason); } finally { busy = false; }
  }

  function previewMetadata(): void {
    clearTimeout(metadataTimer);
    const request = ++metadataRequest;
    const text = metadataToml;
    metadataPending = true; metadataError = '';
    metadataTimer = setTimeout(async () => {
      try {
        const preview = await call('preview_metadata', { metadata_toml: text });
        if (request === metadataRequest) metadataPreview = preview;
      } catch (reason) {
        if (request === metadataRequest) { metadataPreview = null; metadataError = errorMessage(reason); }
      } finally {
        if (request === metadataRequest) metadataPending = false;
      }
    }, 180);
  }

  function closeMetadata(): void {
    clearTimeout(metadataTimer);
    metadataRequest++;
    metadataPending = false;
    distributionRequest++;
    metadataOpen = false;
  }

  function readDisplayNames(): Record<string, unknown> {
    try {
      const saved = JSON.parse(localStorage.getItem(displayNameKey) ?? '{}');
      if (saved && typeof saved === 'object' && !Array.isArray(saved)) return saved;
    } catch { /* The scientific dataset name is always available as a fallback. */ }
    return {};
  }

  function localDatasetName(path: string | null, id: unknown): string {
    if (!path || typeof id !== 'string') return '';
    const name = displayNames[JSON.stringify([path, id])];
    return typeof name === 'string' ? name : '';
  }

  function saveDisplayName(): void {
    if (!datasetPath || typeof dataset?.dataset_id !== 'string') return;
    const key = JSON.stringify([datasetPath, dataset.dataset_id]);
    const name = displayNameDraft.trim();
    const updated = readDisplayNames();
    if (name) updated[key] = name;
    else delete updated[key];
    try {
      localStorage.setItem(displayNameKey, JSON.stringify(updated));
      displayNames = updated;
      displayNameDraft = name;
      displayNameError = '';
    } catch (reason) { displayNameError = errorMessage(reason); }
  }

  async function loadLabelDistribution(): Promise<void> {
    if (!datasetPath) return;
    const request = ++distributionRequest;
    distribution = null;
    distributionError = '';
    try {
      const result = await call('label_distribution', { path: datasetPath, collection_id: distributionScope || null });
      if (request === distributionRequest) distribution = result as Distribution;
    } catch (reason) {
      if (request === distributionRequest) distributionError = errorMessage(reason);
    }
  }

  function selectMetadataTab(tab: string): void {
    metadataTab = tab;
    if (tab === 'Label distribution' && !distribution) void loadLabelDistribution();
  }

  async function showMetadata(): Promise<void> {
    if (!datasetPath) return;
    busy = true; error = null;
    try {
      const result = await call('metadata_history', { path: datasetPath });
      metadataBase = (result.dataset ?? {}) as JsonRecord;
      metadataToml = String(result.editor_toml ?? '');
      metadataDocumentsText = JSON.stringify({ documents: result.documents ?? [], events: result.events ?? [] }, null, 2);
      metadataPreview = null;
      if (!metadataOpen) {
        metadataTab = 'Metadata';
        distributionScope = collectionId ?? '';
        distribution = null;
        distributionError = '';
        displayNameDraft = localDatasetName(datasetPath, dataset?.dataset_id);
        displayNameError = '';
      }
      metadataOpen = true;
      previewMetadata();
    } catch (reason) { error = errorMessage(reason); } finally { busy = false; }
  }

  function metadataField(key: string): string {
    const fields = metadataPreview?.dataset as JsonRecord | undefined;
    return metadataPreview ? String(fields?.[key] ?? metadataBase[key] ?? '') : '';
  }

  async function saveMetadata(): Promise<void> {
    if (!datasetPath || !metadataPreview || metadataPending || busy) return;
    busy = true; metadataError = '';
    try {
      await call('update_metadata', { path: datasetPath, metadata_toml: metadataToml, actor: annotator,
        expected_fingerprint: editFingerprint });
      closeMetadata();
      notice = 'Saved dataset metadata with a provenance event.';
      await refresh();
    } catch (reason) { metadataError = errorMessage(reason); } finally { busy = false; }
  }

  async function attachMetadataDocument(): Promise<void> {
    if (!datasetPath) return;
    busy = true; error = null;
    try {
      const picked = await invoke<JsonRecord>('pick_metadata_file');
      const documentPath = String(picked?.path ?? '');
      if (!documentPath) return;
      await call('attach_metadata_document', { path: datasetPath, document_path: documentPath, actor: annotator, expected_fingerprint: editFingerprint });
      const draft = metadataToml;
      await refresh(); await showMetadata();
      metadataToml = draft; previewMetadata();
      notice = 'Attached metadata document.';
    } catch (reason) { metadataError = errorMessage(reason); } finally { busy = false; }
  }

  async function exportDataset(scope: 'collection' | 'batch' | 'database' = 'collection'): Promise<void> {
    if (!datasetPath || busy || (scope === 'batch' && !batchCount)) return;
    busy = true; error = null;
    try {
      const target = editTarget('batch');
      const destination = await chooseDatasetDestination(`${datasetName}-copy`, scope === 'database' ? 'Save a Copy' : 'Export a Copy');
      if (!destination) return;
      const selection = scope === 'database' ? {} : scope === 'collection' ? { collection_id: collectionId }
        : target.token ? { selection_token: target.token } : { item_ids: target.ids };
      const result = await call('export_preservation', { path: datasetPath, destination, ...selection,
        expected_fingerprint: editFingerprint });
      notice = `Saved a copy to ${String(result.path ?? destination)}. The current database is still open.`;
    } catch (reason) { error = errorMessage(reason); } finally { busy = false; }
  }

  async function performLifecycleAction(): Promise<void> {
    if (!datasetPath || !lifecycleAction) return;
    busy = true; error = null;
    try {
      const suggestedName = lifecycleAction === 'fork' ? `${String(dataset?.name ?? 'dataset')}-working.sqlite` : `${String(dataset?.name ?? 'dataset')}-training-release.sqlite`;
      const selectedDestination = await invoke<JsonRecord>('save_export_file', { suggestedName });
      const destination = String(selectedDestination?.path ?? '');
      if (!destination) return;
      const method = lifecycleAction === 'fork' ? 'fork_working_copy' : 'create_training_release';
      const result = await call(method, { path: datasetPath, destination, actor: annotator, reason: lifecycleReason.trim() || null, expected_fingerprint: editFingerprint });
      if (lifecycleAction === 'fork') {
        const path = String(result.path ?? destination);
        await loadDataset(path);
        notice = 'Opened the new working copy.';
      } else notice = `Created training release ${String(result.path ?? destination)}.`;
      lifecycleAction = null; lifecycleReason = '';
    } catch (reason) { error = errorMessage(reason); } finally { busy = false; }
  }

  async function setFlagged(flagged: boolean, scope: EditScope = activeEditScope): Promise<void> {
    const { ids, token, count } = editTarget(scope);
    if (busy || writeBlocked || !datasetPath || !count) return;
    busy = true; error = null;
    try {
      await call('set_roi_flag', { path: datasetPath, item_ids: ids, selection_token: token, flagged, actor: annotator, expected_fingerprint: editFingerprint }); frozenSelection = null;
      notice = flagged ? `Flagged ${count.toLocaleString()} ROI${count === 1 ? '' : 's'}.` : `Cleared the flag from ${count.toLocaleString()} ROI${count === 1 ? '' : 's'}.`;
      await refresh();
    } catch (reason) { error = errorMessage(reason); } finally { busy = false; }
  }

  async function showHistory(): Promise<void> {
    if (!focusedId || !datasetPath) return;
    busy = true; error = null;
    try { const result = await call('item_detail', { path: datasetPath, item_id: focusedId }); detail = { ...(detail ?? {}), ...result }; historyOpen = true; }
    catch (reason) { error = errorMessage(reason); } finally { busy = false; }
  }

  async function showDatasetHistory(append = false): Promise<void> {
    if (!datasetPath || busy) return;
    busy = true;
    checkpointError = '';
    if (!append) {
      datasetHistory = null;
      checkpointName = '';
    }
    datasetHistoryOpen = true;
    try {
      const prior = append ? historyEntries(datasetHistory?.events) : [];
      const result = await call('dataset_history', { path: datasetPath, offset: prior.length });
      datasetHistory = append
        ? { ...datasetHistory, events: [...prior, ...historyEntries(result.events)], has_more: result.has_more }
        : result;
    } catch (reason) { checkpointError = errorMessage(reason); }
    finally { busy = false; }
  }

  async function saveCheckpoint(): Promise<void> {
    if (!datasetPath || busy || !checkpointName.trim()) return;
    busy = true; checkpointError = '';
    try {
      const point = await call('create_dataset_checkpoint', {
        path: datasetPath, name: checkpointName.trim(), actor: annotator, expected_fingerprint: editFingerprint,
      });
      datasetHistory = { ...datasetHistory, checkpoints: [point, ...checkpoints] };
      checkpointName = '';
      notice = 'Saved a dataset checkpoint.';
    } catch (reason) { checkpointError = errorMessage(reason); }
    finally { busy = false; }
  }

  async function restoreCheckpoint(point: JsonRecord): Promise<void> {
    if (!datasetPath || busy) return;
    busy = true; checkpointError = '';
    try {
      const destination = await chooseDatasetDestination(`${datasetName}-restored`, 'Save restored database');
      if (!destination) return;
      await call('restore_dataset_checkpoint', { path: datasetPath, destination, checkpoint_id: point.checkpoint_id, actor: annotator });
      await loadDataset(destination, false);
      datasetHistoryOpen = false;
      notice = 'Opened the restored copy. The previous database is available at its original location.';
    } catch (reason) { checkpointError = errorMessage(reason); }
    finally { busy = false; }
  }

  async function restoreFocusedClassification(annotationId: string): Promise<void> {
    if (!datasetPath || !focused || busy || writeBlocked) return;
    const itemId = focused.item_id;
    const before = focused.annotation_id ?? null;
    busy = true; error = null;
    try {
      const result = await call('restore_classifications', {
        path: datasetPath, direction: 'restore', actor: annotator, expected_fingerprint: editFingerprint,
        targets: [{ item_id: itemId, annotation_id: annotationId }],
      });
      if (historyFingerprint !== editFingerprint) undoEdits = [];
      undoEdits.push([{ item_id: itemId, before, after: annotationId }]);
      redoEdits = [];
      frozenSelection = null;
      await refresh();
      historyFingerprint = String(result.edit_fingerprint ?? '');
      annotation = focused?.label ?? '';
      batchAnnotation = null;
      notice = 'Restored the selected ROI classification revision.';
    } catch (reason) { error = errorMessage(reason); }
    finally { busy = false; }
  }

  function errorMessage(reason: unknown): string { return reason instanceof Error ? reason.message : String(reason); }
  function historyEntries(value: unknown): JsonRecord[] { return Array.isArray(value) ? value.filter((entry): entry is JsonRecord => !!entry && typeof entry === 'object') : []; }
  function evidenceCaption(summary: JsonRecord | undefined): string {
    if (!summary || !Number(summary.count)) return '';
    const prediction = typeof summary.prediction === 'string' ? summary.prediction : 'Model evidence';
    const confidence = typeof summary.prediction_confidence === 'number' ? ` ${Math.round(summary.prediction_confidence * 100)}%` : '';
    return summary.conflict ? `⚠ ${prediction}${confidence} · conflict` : `${prediction}${confidence}`;
  }
  function historyKind(entry: JsonRecord): string { return String(entry.kind ?? entry.event_type ?? entry.decision ?? entry.status ?? entry.action ?? 'Recorded event'); }
  function historyActor(entry: JsonRecord): string { return String(entry.actor ?? entry.annotator ?? entry.reviewer ?? entry.username ?? 'Unknown actor'); }
  function historyTime(entry: JsonRecord): string { return String(entry.created_at ?? entry.recorded_at ?? entry.timestamp ?? 'Unknown time'); }
</script>

<svelte:head><meta name="theme-color" content={theme === 'dark' ? '#11191d' : '#eff5f5'} /></svelte:head>
<svelte:window onresize={() => { displayRatio = window.devicePixelRatio || 1; viewport = window.innerWidth; }} onkeydown={(event) => {
  if (event.defaultPrevented || event.altKey || event.isComposing) return;
  if (profileOpen || viewerOpen || document.querySelector('.modal-backdrop')) return;
  const target = event.target as HTMLElement;
  const editingText = ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName) || target.isContentEditable;
  if (event.key === 'Escape') {
    const menu = document.querySelector<HTMLDetailsElement>('.command-menu[open]');
    if (menu) { menu.open = false; menu.querySelector('summary')?.focus(); }
    else if (narrowPanel) narrowPanel = null;
    else if (!busy && !editingText && batchCount) { event.preventDefault(); clearBatchSelection(); }
    return;
  }
  if (busy || editingText) return;
  if (event.metaKey || event.ctrlKey) {
    const key = event.key.toLowerCase();
    if (!dataset || !['a', 'z', 'y'].includes(key)) return;
    event.preventDefault();
    if (event.repeat) return;
    if (key === 'a' && event.shiftKey) clearBatchSelection();
    else if (key === 'a') void selectAllMatching();
    else if (key === 'z' && !event.shiftKey) void stepClassificationHistory('undo');
    else if (key === 'y' || (key === 'z' && event.shiftKey)) void stepClassificationHistory('redo');
    return;
  }
  if (!browsing && event.key.startsWith('Arrow') && (target === document.body || target.closest('[data-roi-id]'))) {
    event.preventDefault(); void moveFocus(event.key, event.shiftKey); return;
  }
  if (event.key === ' ' && !target.closest('button, summary, a, [role=button]')) { if (focusedId) { event.preventDefault(); toggle(focusedId); } }
  const key = shortcutKey(event.key);
  if (!key) return;
  if (key === preferences.shortcuts.viewer && focused) { event.preventDefault(); viewerOpen = true; return; }
  if (writeBlocked || !activeEditCount) return;
  const action = preferences.shortcuts;
  if (key === action.verify) { event.preventDefault(); review('verified'); }
  else if (key === action.review) { event.preventDefault(); review('needs_review'); }
  else if (key === action.flag) { event.preventDefault(); setFlagged(!allTargetsFlagged); }
  else {
    const label = preferences.label_shortcuts[key];
    if (label && labels.some((entry) => entry.name === label)) {
      event.preventDefault(); saveAnnotation(label);
    }
  }
}}
onclick={(event) => {
  const target = event.target;
  if (!(target instanceof Element)) return;
  const keep = target.closest('.command-menu') && !target.closest('button') ? target.closest('.command-menu') : null;
  for (const menu of document.querySelectorAll<HTMLDetailsElement>('.command-menu[open]')) {
    if (menu !== keep) menu.open = false;
  }
}} />

<main class="app-shell" aria-busy={busy} inert={profileOpen || settingsOpen !== null}>
  <header class="topbar">
    <div class="document-title">
      <div class="brand"><span aria-hidden="true">◒</span><strong>Pelagic Registry</strong></div>
      <div class="dataset-name" title={datasetName}>{datasetName}</div>
    </div>
    <div class="top-actions">
      <details class="command-menu"><summary>Open</summary><div class="command-list">
        <button onclick={() => { projectMode = 'open'; projectOpen = true; }} disabled={busy}>Open project</button>
        <button onclick={() => { projectMode = 'create'; projectOpen = true; }} disabled={busy}>New project</button>
        <button onclick={openDataset} disabled={busy}>Open dataset</button>
        <button onclick={() => newCollection()} disabled={busy}>New collection</button>
      </div></details>
      <details class="command-menu"><summary>Import</summary><div class="command-list">
        <button onclick={importDataset} disabled={busy}>Import as collection</button>
        <button onclick={previewImageImport} disabled={busy}>Import images</button>
        <label>Folder interpretation<select aria-label="Folder import interpretation" bind:value={folderImportMode} disabled={busy}><option value="auto">Auto folders</option><option value="class_folders">Class folders</option><option value="unlabeled">Unlabeled folder</option><option value="collections">Collections</option><option value="source_groups">Source groups</option></select></label>
        <button onclick={previewFolderImport} disabled={busy}>Import folder</button>
      </div></details>
      <details class="command-menu"><summary>Dataset</summary><div class="command-list">
        <button onclick={showMetadata} disabled={busy || !dataset}>Metadata and provenance</button>
        <button onclick={() => { compareOpen = true; compareRows = []; comparePath = ''; }} disabled={busy || !dataset || !projectPath}>Compare datasets</button>
        {#if canFork}<button onclick={() => lifecycleAction = 'fork'} disabled={busy}>Fork working copy</button>{/if}
        {#if canRelease}<button onclick={() => lifecycleAction = 'release'} disabled={busy}>Create training release</button>{/if}
        <button onclick={() => showDatasetHistory()} disabled={busy || !dataset}>Edit History</button>
        <button onclick={() => exportDataset('database')} disabled={busy || !dataset}
          title="Save the entire database to a separate file">Save a Copy</button>
        <button onclick={() => exportDataset()} disabled={busy || !dataset}
          title="Export the current collection or dataset to a separate file">Export a Copy</button>
      </div></details>
      <details class="command-menu views-menu"><summary>Views</summary><div class="command-list">
        <button disabled={busy || !projectPath || !dataset} onclick={() => { savedViewName = ''; saveViewOpen = true; }}>Save current view</button>
        {#each savedViews as view (String(view.view_id))}<button onclick={() => openSavedView(view)}>{String(view.name)}</button>{/each}
        <details><summary>Table columns</summary>{#each availableColumns as column}<label class="view-column"><input type="checkbox" checked={tableColumns.includes(column)} onchange={(event) => setColumn(column, event.currentTarget.checked)} />{column}</label>{/each}</details>
      </div></details>
      <button onclick={() => openSettings('shortcuts')} aria-label="Keyboard shortcuts" title="Keyboard shortcuts">Keys</button>
      <button onclick={() => openSettings('display')} aria-label="Preferences" title={activeProfile?.name ?? 'Preferences'}>Settings</button>
    </div>
  </header>

  {#if error || writeBlocked}<div class="messages">{#if error}<div class="message error" role="alert">{error}<button onclick={() => error = null} aria-label="Dismiss">×</button></div>{/if}{#if writeBlocked}<div class="message warning">{String(dataset?.read_only_reason ?? 'Inspection and export are available for this dataset.')}</div>{/if}</div>{/if}

  <section class="workspace" style:--navigation-width={`${leftWidth}px`} style:--inspector-width={`${rightWidth}px`} class:show-navigation={narrowPanel === 'navigation'} class:show-inspector={narrowPanel === 'inspector'}>
    <aside class="left-rail" bind:this={navigation} aria-label="Dataset navigation">
      <button class="panel-close" onclick={() => narrowPanel = null}>Close navigation</button>
      <WorkspaceTabs id="navigation" label="Dataset navigation tabs" tabs={navigationTabs} active={navigationTab}
        onselect={(tab) => { navigationTab = tab; navigation?.scrollTo(0, 0); }} />
      <div class="rail-tab-content" role="tabpanel" id="navigation-panel-collections" aria-labelledby="navigation-tab-collections" hidden={navigationTab !== 'Collections'}>
        <section><button class:active={!collectionId} aria-pressed={!collectionId} onclick={() => selectCollection(null)}>All items <span>{datasetTotal.toLocaleString()}</span></button>{#each sourceCollections as entry (String(entry.collection_id))}<button class:active={collectionId === String(entry.collection_id)} onclick={() => selectCollection(String(entry.collection_id))}>{String(entry.name)}<small>{Number(entry.member_count ?? 0)}</small></button>{/each}<button onclick={() => newCollection()} disabled={busy}>＋ New collection</button>{#if dataset && !writeBlocked}<button onclick={() => newCollection(true)} disabled={busy}>Add group in current SQLite file</button>{/if}{#if project}<h2>Project datasets</h2><p>{String(project.name ?? project.shortname ?? 'Project')}</p>{#each projectDatasets as entry (String(entry.dataset_id ?? entry.path))}<button class:active={String(entry.path) === datasetPath} onclick={() => openCatalogDataset(entry)}>{String(entry.displayName)}<small>{entry.managed === true ? 'managed' : 'reference'}</small></button>{/each}{/if}</section>
        <section class="rail-bottom"><h2>Dataset</h2><button onclick={showMetadata} disabled={!dataset}>Metadata and provenance</button><button onclick={() => showDatasetHistory()} disabled={busy || !dataset}>Edit History</button></section>
      </div>
      <div class="rail-tab-content" role="tabpanel" id="navigation-panel-filters" aria-labelledby="navigation-tab-filters" hidden={navigationTab !== 'Filters'}>
        <form class="filter-fields" aria-label="ROI filters" onsubmit={(event) => { event.preventDefault(); applyFilters(); }} oninput={() => queueFilters()} onchange={() => queueFilters(0)}><input aria-label="Search items" bind:value={search} placeholder="Text search" /><select aria-label="Review filter" bind:value={reviewFilter}><option value="">All reviews</option><option value="verified">Verified</option><option value="needs_review">Needs review</option><option value="unreviewed">Unreviewed</option></select><select bind:value={evidenceFilter} aria-label="Model evidence filter"><option value="">Any model evidence</option><option value="present">Has model evidence</option><option value="absent">No model evidence</option><option value="conflict">Prediction conflicts</option></select>{#if evidenceRuns.length}<select aria-label="Model run" bind:value={modelRun}><option value="">All models</option>{#each evidenceRuns as run (String(run.inference_run_id))}<option value={String(run.inference_run_id)}>{String(run.name ?? run.model_artifact_id ?? 'Model')} · {String(run.created_at ?? '').slice(0, 10)}</option>{/each}</select>{/if}<select aria-label="Flag filter" bind:value={flaggedFilter}><option value="">Any flag</option><option value="flagged">Flagged</option><option value="unflagged">Unflagged</option></select><input aria-label="Descriptor filter" bind:value={descriptorFilter} placeholder="Descriptor" /><div class="range-inputs"><input bind:value={minWidth} inputmode="decimal" placeholder="Min width" aria-label="Min width" /><input bind:value={maxWidth} inputmode="decimal" placeholder="Max width" aria-label="Max width" /><input bind:value={minHeight} inputmode="decimal" placeholder="Min height" aria-label="Min height" /><input bind:value={maxHeight} inputmode="decimal" placeholder="Max height" aria-label="Max height" /></div><button type="submit" disabled={busy || !dataset}>Apply filters</button></form>
        <section class="taxonomy-section"><h2>Taxonomy</h2><input aria-label="Search taxonomy" bind:value={taxonomySearch} placeholder="Find a taxonomy label" /><button class:active={!labelFilter && !labelPath} onclick={() => { labelFilter = null; labelPath = null; applyFilters(); }}>All classifications <span>{displayedItems.length}</span></button><div class="taxonomy-list"><ClassHierarchy nodes={hierarchy} query={taxonomySearch} selected={labelPath}
          onselect={(path) => { labelFilter = null; labelPath = labelPath === path ? null : path; applyFilters(); }} /></div>
          {#if dataset && !writeBlocked}
            <div class="taxonomy-tools"><button onclick={openAddLabel} disabled={busy}>Add dataset label…</button></div>
          {/if}
        </section>
      </div>
    </aside>
    <RailResize side="left" label="Resize navigation" width={leftWidth} min={196} max={leftMaximum}
      onresize={(width) => resizeRail('left', width)} onreset={() => resizeRail('left', railDefaults[railProfile].left)} />

    <section class="result-pane" aria-label="ROI browser">
      {#if openViews.length}
        <div class="saved-view-tabs" role="tablist" aria-label="Open saved views">
          <button id="view-tab-dataset" role="tab" aria-selected={activeView === 'dataset'}
            tabindex={activeView === 'dataset' ? 0 : -1}
            onclick={() => switchView('dataset')} onkeydown={(event) => navigateViews(event, 'dataset')}>Dataset</button>
          {#each openViews as tab (tab.id)}
            <div class="saved-view-tab"><button id={`view-tab-${tab.id}`} role="tab" aria-selected={activeView === tab.id}
              tabindex={activeView === tab.id ? 0 : -1} title={tab.name}
              onclick={() => switchView(tab.id)} onkeydown={(event) => navigateViews(event, tab.id)}>{tab.name}</button>
              <button class="close-view" aria-label={`Close ${tab.name} tab`} onclick={() => closeView(tab.id)}>×</button></div>
          {/each}
        </div>
      {/if}
      <header class="result-tools">
        <div class="result-summary">
          <button class="panel-toggle" onclick={() => narrowPanel = narrowPanel === 'navigation' ? null : 'navigation'} aria-expanded={narrowPanel === 'navigation'}>Browse</button>
          <strong>{(dataset ? itemTotal : 0).toLocaleString()} ROI{itemTotal === 1 ? '' : 's'}</strong>
          {#if dataset}<button onclick={clearBatchSelection} disabled={busy || !batchCount} title="Esc or Ctrl/Command+Shift+A">Deselect all</button>{/if}
          {#if collectionId}<span class="muted">{selectedCollection}</span>{/if}
          {#if dataset && itemTotal && !batchCount}
            <button class="freeze-matches" onclick={freezeCurrentSelection} disabled={busy || browsing || writeBlocked}>Freeze matching selection</button>
          {/if}
        </div>
        <div class="view-switch" aria-label="View">
          <button class="panel-toggle" disabled={!focused} onclick={() => narrowPanel = narrowPanel === 'inspector' ? null : 'inspector'} aria-expanded={narrowPanel === 'inspector'}>Inspect</button>
          {#if collectionId}
            <details class="command-menu"><summary>Collection</summary><div class="command-list">
              <button onclick={() => { const current = collections.find((entry) => String(entry.collection_id) === collectionId); collectionEditId = collectionId; collectionName = String(current?.name ?? ''); collectionMetadata = JSON.stringify(current?.metadata ?? {}, null, 2); collectionOpen = true; }} disabled={busy || writeBlocked}>Edit collection</button>
              <button onclick={archiveActiveCollection} disabled={busy || writeBlocked}>Archive collection</button>
            </div></details>
          {/if}
          {#if dataset}
            <label class="order-control">Order <select aria-label="Sort ROIs" value={sort}
              onchange={(event) => { sort = event.currentTarget.value; changeOrder(); }}>
              {#each orderChoices as [key, title] (key)}<option value={key}>{title}</option>{/each}
            </select></label>
            {#if sort === 'random'}<button onclick={reshuffle}>Reshuffle</button>{/if}
          {/if}
          <button class:active={mode === 'gallery'} aria-pressed={mode === 'gallery'} onclick={() => mode = 'gallery'}>Gallery</button>
          <button class:active={mode === 'table'} aria-pressed={mode === 'table'} onclick={() => mode = 'table'}>Table</button>
        </div>
      </header>
      {#if filterChips.length}
        <div class="applied-filters" role="group" aria-label="Active filters">
          {#each filterChips as chip (chip.key)}
            <button class="filter-chip" aria-label={`Remove ${chip.label} filter`} disabled={busy}
              onclick={() => removeFilter(chip.key)}>{chip.label}: {chip.text} <span aria-hidden="true">×</span></button>
          {/each}
          <button onclick={() => { clearFilterDraft(); applyFilters(); }} disabled={busy}>Clear filters</button>
        </div>
      {/if}
      {#if !dataset}<div class="empty-state"><h1>Ready to curate</h1><p>{notice}</p><button class="primary" onclick={openDataset} disabled={busy}>Choose a SQLite dataset</button></div>
      {:else if !items.length}<div class="empty-state"><h1>{busy || browsing ? 'Loading ROIs…' : 'No matching ROIs'}</h1>{#if !busy && !browsing}<p>Adjust the filters or choose a different collection.</p>{/if}</div>
      {:else if mode === 'gallery'}<div class="gallery" class:compact={density === 'compact'} class:dense={density === 'dense'} class:pixel-gallery={pixelTiles} style:--tile-scale={tileScale}>{#each displayedItems as item (item.item_id)}
        {@const width = item.width ? item.width * tileScale / displayRatio : 124}
        {@const height = item.height ? item.height * tileScale / displayRatio : 96}
        {@const raster = intrinsicTiles.get(item.item_id)}
        <button class:focused={item.item_id === focusedId} class:selected={selected.has(item.item_id)} class:tiny-tile={pixelTiles && width < 100} class="roi-tile"
          style:--pixel-width={pixelTiles ? `${width}px` : null} style:--pixel-height={pixelTiles ? `${height}px` : null}
          data-roi-id={item.item_id} aria-label={`${item.label ?? 'Unlabeled'} · ${item.source ?? item.item_id}`}
          aria-pressed={selected.has(item.item_id)} title={`${item.label ?? 'Unlabeled'} · ${item.source ?? item.item_id}`}
          onclick={(event) => activateItem(item.item_id, event)}
          onkeydown={(event) => { if (event.key === ' ') { event.preventDefault(); focus(item.item_id); toggle(item.item_id, event.shiftKey); } if (event.key === 'Enter') { focus(item.item_id); viewerOpen = true; } }}>
          {#if pixelTiles}
            <div class="thumbnail" use:intrinsicTile={item.item_id} data-raster={raster ? (raster.proxy ? 'proxy' : 'intrinsic') : 'loading'}>
              {#if raster?.url}<img class="roi-intensity" src={raster.url} alt="" decoding="async" /><RasterScaleBar width={item.width} height={item.height} pixelScale={tileScale / displayRatio} />{:else if raster}<span>Unavailable</span>{/if}
              {#if raster?.proxy && raster.url}<span class="proxy-label">Proxy</span>{/if}
            </div>
          {:else}
            <div class="thumbnail" use:thumbnail={item.item_id}>{#if item.image_url}<img class="roi-intensity" src={item.image_url} alt="" decoding="async" /><RasterScaleBar width={item.width} height={item.height} />{:else}<span>ROI</span>{/if}</div>
          {/if}
          <div class="tile-meta">
            <div class="tile-label">
              <strong>{item.label ?? 'Unlabeled'}</strong>
              {#if item.flagged}<span class="badge flagged">Flagged</span>{/if}
              {#if item.label_status === 'candidate'}<span class="badge candidate">Candidate label</span>{/if}
              {#if item.review}<span class="badge">{item.review}</span>{/if}
            </div>
            <small>{item.source ?? item.item_id}</small>
            <div class="tile-evidence-line">
              {#if preferences.show_evidence && Number(item.evidence?.count) > 0}<small class="tile-evidence" title={evidenceCaption(item.evidence)}>{evidenceCaption(item.evidence)}</small>{/if}
              {#each item.target_descriptors ?? [] as descriptor}<span class="tag">{descriptor}</span>{/each}
            </div>
          </div>
        </button>{/each}</div>
      {:else}
        <div class="table-wrap">
          <table>
            <thead><tr><th>ROI</th>{#each visibleColumns as column}<th>{column}</th>{/each}</tr></thead>
            <tbody>
              {#each displayedItems as item (item.item_id)}
                <tr class:focused={item.item_id === focusedId} class:selected={selected.has(item.item_id)}
                  data-roi-id={item.item_id} tabindex="0" onclick={(event) => activateItem(item.item_id, event)}
                  onkeydown={(event) => {
                    if (event.target !== event.currentTarget) return;
                    if (event.key === ' ') { event.preventDefault(); focus(item.item_id); toggle(item.item_id, event.shiftKey); }
                    if (event.key === 'Enter') { focus(item.item_id); viewerOpen = true; }
                  }}>
                  <td class="table-preview-cell">
                    <button class="table-thumbnail" style:--thumbnail-size={`${48 * preferences.table_thumbnail_scale}px`}
                      use:thumbnail={item.item_id} aria-pressed={selected.has(item.item_id)}
                      aria-label={`Select ROI · ${item.source ?? item.item_id}`}
                      onclick={(event) => { event.stopPropagation(); toggle(item.item_id, event.shiftKey); void focus(item.item_id); }}>
                      {#if item.image_url}<img class="roi-intensity" src={item.image_url} alt="" decoding="async" />
                      {:else}<span class="muted">ROI</span>{/if}
                      {#if selected.has(item.item_id)}<span class="thumbnail-check" aria-hidden="true">✓</span>{/if}
                    </button>
                  </td>
                  {#each visibleColumns as column}
                    <td>
                      {#if column === 'Human label'}
                        {item.label ?? 'Unlabeled'}{#if item.label_status === 'candidate'} <span class="badge candidate">Candidate</span>{/if}
                      {:else if column === 'Review'}{item.review ?? 'Unreviewed'}
                      {:else if column === 'Model evidence'}{evidenceCaption(item.evidence) || '—'}
                      {:else if column === 'Source'}{item.source ?? item.item_id}
                      {:else if column === 'Descriptors'}{[...(item.target_descriptors ?? []), ...(item.image_descriptors ?? [])].join(', ') || '—'}
                      {/if}
                    </td>
                  {/each}
                </tr>
              {/each}
            </tbody>
          </table>
        </div>
      {/if}
      {#if dataset && mode === 'gallery' && items.length}
        <div class="gallery-display" aria-label="Gallery display">
          <button aria-pressed={!pixelTiles} class:active={!pixelTiles} onclick={() => preferences.pixel_tiles = false}>Fit tiles</button>
          <button aria-pressed={pixelTiles} class:active={pixelTiles} onclick={() => { preferences.tile_scale = 1; preferences.pixel_tiles = true; }}>Original pixels</button>
          <label>Scale <input type="range" min="0.1" max="10" step="0.1" bind:value={preferences.tile_scale} aria-valuetext={`${tileScale.toFixed(1)} times`} /></label>
          <span class="scale-value" aria-hidden="true">{tileScale.toFixed(1)}×</span>
        </div>
      {/if}
      {#if dataset && mode === 'table' && items.length}
        <div class="gallery-display" aria-label="Table display">
          <label>Thumbnail scale <input type="range" min="0.5" max="3" step="0.1"
            bind:value={preferences.table_thumbnail_scale} aria-valuetext={`${preferences.table_thumbnail_scale.toFixed(1)} times`} /></label>
          <output>{preferences.table_thumbnail_scale.toFixed(1)}×</output>
        </div>
      {/if}
      {#if itemOffset < itemTotal}<div class="load-more"><button onclick={loadMore} disabled={busy}>Load more ROIs</button><small>{itemOffset.toLocaleString()} of {itemTotal.toLocaleString()} loaded</small></div>{/if}
      {#if dataset && (activeEditCount || collectionEventId)}
        <div class="curation-bar" role="region" aria-label="Curation actions">
          <div class="curation-controls">
            <span class="selection-count" aria-live="polite">
              {#if batchCount}{batchCount.toLocaleString()} {frozenSelection ? (batchCount === 1 ? 'frozen match' : 'frozen matches') : 'selected'}{hiddenSelected ? ` · ${hiddenSelected.toLocaleString()} outside loaded results` : ''}
              {:else if focused}Focused ROI{/if}
            </span>
            {#if activeEditCount && dataset.dataset_type === 'classification'}
              <form class="classification-control" onsubmit={(event) => { event.preventDefault(); void saveAnnotation(); }}>
                <input aria-label="Classification" list="dataset-labels" placeholder={batchCount ? 'Label for selection' : 'Choose a dataset label'}
                  value={activeLabel} disabled={busy || writeBlocked}
                  oninput={(event) => { if (batchCount) batchAnnotation = event.currentTarget.value; else annotation = event.currentTarget.value; }} />
                <datalist id="dataset-labels">{#each labels as label}<option value={String(label.name)}></option>{/each}</datalist>
                <button class="primary" disabled={busy || writeBlocked || !activeLabel.trim()}>Accept / assign label</button>
              </form>
              <button onclick={() => review('verified')} disabled={busy || writeBlocked || editHasCandidate}
                title={editHasCandidate ? 'Accept or assign the candidate labels before verification.' : undefined}>
                Verify {#if preferences.shortcuts.verify}<kbd>{preferences.shortcuts.verify.toUpperCase()}</kbd>{/if}
              </button>
              <button onclick={() => review('needs_review')} disabled={busy || writeBlocked}>
                Needs review {#if preferences.shortcuts.review}<kbd>{preferences.shortcuts.review.toUpperCase()}</kbd>{/if}
              </button>
            {/if}
            {#if (activeEditCount && (dataset.dataset_type === 'classification' || dataset.can_delete_rois)) || batchCount || collectionEventId}
            <details class="command-menu curation-menu"><summary>Actions</summary><div class="command-list batch-menu">
              {#if activeEditCount && dataset.dataset_type === 'classification'}
                <button disabled={busy || writeBlocked} onclick={() => setFlagged(true)}>Flag ROIs</button>
                <button disabled={busy || writeBlocked} onclick={() => setFlagged(false)}>Clear flags</button>
                <button disabled={busy || writeBlocked} onclick={() => openDescriptor('target')}>Add target descriptor</button>
                <button disabled={busy || writeBlocked} onclick={() => openDescriptor('image')}>Add image descriptor</button>
                <button disabled={busy || writeBlocked || !canUndoLabel} onclick={undoAnnotation}>Undo last label edit</button>
              {/if}
              {#if batchCount}
                <button disabled={busy || writeBlocked || !sourceCollections.some((entry) => entry.collection_id !== collectionId)}
                  onclick={() => { transferDestinationId = ''; transferMode = 'copy'; transferOpen = true; }}>Copy or move membership</button>
                <button disabled={busy || writeBlocked} onclick={() => exportDataset('batch')} title="Export the selected ROIs to a separate file">Export Selection as a Copy</button>
                {#if !frozenSelection}<button onclick={freezeCurrentSelection} disabled={busy || browsing || writeBlocked || !itemTotal}>Freeze matching selection</button>{/if}
              {/if}
              {#if collectionEventId}<button onclick={undoCollectionOperation} disabled={busy || writeBlocked}>Undo membership change</button>{/if}
              {#if activeEditCount && dataset.can_delete_rois}
                <button class="destructive" onclick={confirmDeletion} disabled={busy || browsing}>Delete {batchCount > 1 ? 'ROIs' : 'ROI'} from dataset…</button>
              {/if}
            </div></details>
            {/if}
          </div>
        </div>
      {/if}
    </section>

    <RailResize side="right" label="Resize inspector" width={rightWidth} min={252} max={rightMaximum}
      onresize={(width) => resizeRail('right', width)} onreset={() => resizeRail('right', railDefaults[railProfile].right)} />
    <aside class="inspector" bind:this={inspector} aria-label="Focused ROI inspector">
      <div class="inspector-heading">
        <div><small>Focused ROI</small>{#if focused}<h1>{focused.label ?? 'Unlabeled'}</h1>{/if}</div>
        <div class="button-row">
          <button class="icon-button viewer-launch" onclick={() => viewerOpen = true} disabled={!focused}
            aria-label="Open ROI viewer" title="Open ROI viewer">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" aria-hidden="true">
              <path d="M8 4H4v4m12-4h4v4M4 16v4h4m12-4v4h-4"/><circle cx="12" cy="12" r="4"/>
            </svg>
          </button>
          <button class="panel-close" onclick={() => narrowPanel = null}>Close inspector</button>
        </div>
      </div>
      {#if focused}
        <div class="focus-preview">{#if detail?.preview_data_url || focused.image_url}
          <img class="roi-intensity" src={stringAt(detail, 'preview_data_url') ?? focused.image_url ?? ''} alt={`Focused ROI ${focused.item_id}`} />
          <RasterScaleBar width={focused.width} height={focused.height} />
        {:else}<span>Preview unavailable</span>{/if}</div>
        {#if preferences.show_evidence && modelEvidence.length}
          <button class="evidence-peek" onclick={() => inspectorTab = 'Evidence'}>
            {evidenceConflict ? '⚠ Prediction conflict' : 'Model evidence'} · {modelEvidence.length} {modelEvidence.length === 1 ? 'run' : 'runs'}
          </button>
        {/if}
        <WorkspaceTabs id="inspector"  label="ROI inspector tabs" tabs={inspectorTabs} active={inspectorTab}
          onselect={(tab) => inspectorTab = tab} />
        <div role="tabpanel" class="inspector-tab-content" id="inspector-panel-summary" aria-labelledby="inspector-tab-summary" hidden={inspectorTab !== 'Summary'}>
          <section>
            <h2>ROI details</h2>
            <dl>
              <dt>Source</dt><dd>{focused.source ?? focused.item_id}</dd>
              {#if focused.width && focused.height}<dt>Dimensions</dt><dd>{focused.width} × {focused.height} px</dd>{/if}
              {#if dataset?.dataset_type === 'classification'}
                <dt>Classification</dt><dd>{focused.label ?? 'Unlabeled'}{#if focused.label_status === 'candidate'} <span class="badge candidate">Candidate</span>{/if}</dd>
                <dt>Review</dt><dd>{focused.review?.replaceAll('_', ' ') ?? 'Unreviewed'}</dd>
                <dt>Flag</dt><dd>{focused.flagged ? 'Flagged' : 'Unflagged'}</dd>
              {/if}
            </dl>
            {#if dataset?.dataset_type === 'mask_refinement'}
              <button onclick={openMaskWorkspace} disabled={busy}>{dataset.can_edit_mask ? 'Edit truth mask' : 'View masks'}</button>
            {/if}
          </section>
          {#if dataset?.dataset_type === 'classification'}
            <section><h2>Descriptors</h2>
              <dl>
                <dt>Target</dt><dd>{#each focused.target_descriptors ?? [] as tag}<span class="tag">{tag}</span>{:else}None{/each}</dd>
                <dt>Image</dt><dd>{#each focused.image_descriptors ?? [] as tag}<span class="tag">{tag}</span>{:else}None{/each}</dd>
              </dl>
            </section>
          {/if}
        </div>
        <div role="tabpanel" class="inspector-tab-content" id="inspector-panel-evidence" aria-labelledby="inspector-tab-evidence" hidden={inspectorTab !== 'Evidence'}>
          <section><h2>Model evidence</h2>
            {#if !preferences.show_evidence}<p class="muted">Evidence display is off in Preferences.</p>
            {:else}
              {#if evidenceConflict}<p class="evidence-conflict">Completed runs predict different labels.</p>{/if}
              {#each modelEvidence as evidence (String(evidence.evidence_id))}
                <div class="evidence-row">
                  <strong>{String(evidence.prediction_name ?? 'No prediction')}</strong>
                  <span>{typeof evidence.prediction_confidence === 'number' ? `${Math.round(evidence.prediction_confidence * 100)}%` : '—'}</span>
                  <small>{String(evidence.model_name ?? evidence.model_artifact_id ?? 'Unknown model')} · {String(evidence.run_status ?? 'Unknown status')}</small>
                  {#if typeof evidence.prototype_similarity === 'number'}<small>Prototype similarity {evidence.prototype_similarity.toFixed(3)}</small>{/if}
                  {#if typeof evidence.nearest_neighbor_similarity === 'number'}<small>Nearest-neighbor similarity {evidence.nearest_neighbor_similarity.toFixed(3)}</small>{/if}
                  <details><summary>Run provenance</summary><dl><dt>Artifact</dt><dd>{String(evidence.model_artifact_id ?? 'Unknown')}</dd><dt>Recorded</dt><dd>{String(evidence.created_at ?? 'Unknown')}</dd></dl></details>
                </div>
              {:else}<p class="muted">No model evidence for this ROI and model scope.</p>{/each}
            {/if}
          </section>
          <section><h2>Provenance</h2><dl><dt>Source</dt><dd>{focused.source ?? 'Unknown'}</dd><dt>Label</dt><dd>{focused.label_status ?? 'None'}</dd><dt>Review</dt><dd>{focused.review ?? 'Unreviewed'}</dd></dl></section>
        </div>
        <div role="tabpanel" class="inspector-tab-content" id="inspector-panel-history" aria-labelledby="inspector-tab-history" hidden={inspectorTab !== 'History'}>
          <section>
            <h2>ROI history</h2><code>{focused.item_id}</code>
            <ol class="history-list">
              {#each roiHistory as entry}<li><strong>{historyKind(entry)}</strong><small>{historyActor(entry)} · {historyTime(entry)}</small></li>
              {:else}<li class="muted">No recorded history.</li>{/each}
            </ol>
            <div class="button-row"><button onclick={showHistory}>View full ROI history</button><button onclick={() => showDatasetHistory()}>Dataset history</button></div>
          </section>
        </div>
      {:else}<div class="empty-inspector">Select an ROI to inspect its imagery, curation state, provenance, and history.</div>{/if}
    </aside>
  </section>

  <footer><span role="status">{busy ? 'Working…' : browsing ? 'Updating results…' : notice}</span><span>{dataset ? (dataset.lifecycle === 'frozen' ? 'Frozen SQLite dataset' : 'SQLite working copy') : 'No file open'}</span></footer>
</main>

<RoiViewer width={focused?.width} height={focused?.height} open={viewerOpen} imageUrl={intrinsicImage ?? focused?.image_url ?? null} intrinsic={!!intrinsicImage} title={focused?.label ?? focused?.item_id ?? 'ROI'} position={Math.max(1, displayedItems.findIndex((item) => item.item_id === focusedId) + 1)} total={itemTotal} onclose={() => viewerOpen = false} onprevious={() => viewerStep(-1)} onnext={() => viewerStep(1)} />

{#if projectOpen}<div class="modal-backdrop"><div class="modal project-modal" role="dialog" aria-modal="true" aria-labelledby="project-title" use:dialogFocus={() => projectOpen = false}><header><h1 id="project-title">{projectMode === 'create' ? 'Create project' : 'Open project'}</h1><button onclick={() => projectOpen = false} aria-label="Dismiss dialog">×</button></header>{#if projectMode === 'create'}<div class="form-fields"><label>Name<input bind:value={projectName} placeholder="Gulf of Alaska 2026" /></label><label>Shortname<input bind:value={projectShortname} placeholder="goa-2026" /></label><label>Description<textarea bind:value={projectDescription} placeholder="Self-contained curation workspace"></textarea></label></div><p>Select an empty directory for the project workspace.</p>{:else}<p>Select an existing Pelagic Registry project directory.</p>{/if}<footer><button onclick={() => projectOpen = false}>Cancel</button><button class="primary" onclick={() => manageProject(projectMode)} disabled={busy || (projectMode === 'create' && (!projectName.trim() || !projectShortname.trim()))}>{projectMode === 'create' ? 'Choose workspace' : 'Choose project'}</button></footer></div></div>{/if}
{#if lifecycleAction}<div class="modal-backdrop"><div class="modal" role="dialog" aria-modal="true" aria-labelledby="lifecycle-title" use:dialogFocus={() => lifecycleAction = null}><header><h1 id="lifecycle-title">{lifecycleAction === 'fork' ? 'Fork working copy' : 'Create training release'}</h1><button onclick={() => lifecycleAction = null} aria-label="Dismiss dialog">×</button></header><p>{lifecycleAction === 'fork' ? 'Create a new editable revision from this frozen dataset. The source remains unchanged.' : 'Create a separate frozen training artifact from the current dataset. The working dataset remains open and unchanged.'}</p><label class="lifecycle-reason">Reason<input bind:value={lifecycleReason} placeholder={lifecycleAction === 'fork' ? 'Correct labels after review' : 'Training set release note'} /></label><footer><button onclick={() => lifecycleAction = null}>Cancel</button><button class="primary" onclick={performLifecycleAction} disabled={busy}>Choose destination</button></footer></div></div>{/if}
{#if collectionOpen}<div class="modal-backdrop"><div class="modal" role="dialog" aria-modal="true" aria-labelledby="collection-title" use:dialogFocus={() => collectionOpen = false}><header><h1 id="collection-title">{collectionEditId ? 'Edit collection' : collectionInCurrentFile ? 'Add group in current SQLite file' : 'New collection'}</h1><button onclick={() => collectionOpen = false} aria-label="Dismiss dialog">×</button></header><div class="form-fields"><label>Name<input bind:value={collectionName} /></label><label>Collection metadata JSON<textarea bind:value={collectionMetadata} placeholder="Optional JSON metadata"></textarea></label>{#if error}<p class="warning-text" role="alert">{error}</p>{/if}</div><footer><button onclick={() => collectionOpen = false}>Cancel</button><button class="primary" onclick={saveCollection} disabled={busy || !collectionName.trim()}>{collectionEditId || collectionInCurrentFile ? 'Save collection' : 'Choose SQLite location'}</button></footer></div></div>{/if}
{#if addLabelOpen}
  <div class="modal-backdrop">
    <div class="modal" role="dialog" aria-modal="true" aria-labelledby="add-label-title" use:dialogFocus={closeAddLabel}>
      <header><h1 id="add-label-title">Add dataset label</h1>
        <button onclick={closeAddLabel} aria-label="Dismiss dialog" disabled={busy}>×</button>
      </header>
      <form onsubmit={(event) => { event.preventDefault(); void createLabel(); }}>
        <div class="form-fields">
          <label>Name<input bind:value={newLabel} placeholder="e.g. copepod" disabled={busy} /></label>
          {#if coreNodes.length}
            <label>Pelagia Core concept<select bind:value={newLabelConcept} disabled={busy}>
              <option value="">No standard mapping</option>
              {#each taxonomyOptions as option (option.id)}<option value={option.id}>{option.caption}</option>{/each}
            </select></label>
          {/if}
          {#if newLabelError}<p class="warning-text" role="alert">{newLabelError}</p>{/if}
        </div>
        <footer>
          <button type="button" onclick={closeAddLabel} disabled={busy}>Cancel</button>
          <button class="primary" disabled={busy || !newLabel.trim()}>Create label</button>
        </footer>
      </form>
    </div>
  </div>
{/if}
{#if descriptorScope}
  <div class="modal-backdrop">
    <div class="modal" role="dialog" aria-modal="true" aria-labelledby="descriptor-title" use:dialogFocus={() => descriptorScope = null}>
      <header><h1 id="descriptor-title">Add {descriptorScope} descriptor</h1>
        <button onclick={() => descriptorScope = null} aria-label="Dismiss dialog">×</button></header>
      <p>{batchCount ? `${batchCount.toLocaleString()} selected ROIs` : 'Focused ROI'}.</p>
      {#if error}<p class="warning-text" role="alert">{error}</p>{/if}
      <form onsubmit={(event) => { event.preventDefault(); if (descriptorScope) void assignDescriptor(descriptorScope); }}>
        <label>Descriptor<input bind:value={descriptorValue} list="descriptor-values" /></label>
        <datalist id="descriptor-values">{#each descriptorSuggestions(descriptorScope) as value}<option value={value}></option>{/each}</datalist>
        <footer><button type="button" onclick={() => descriptorScope = null}>Cancel</button>
          <button class="primary" disabled={busy || !descriptorValue.trim() || !activeEditCount}>Apply</button></footer>
      </form>
    </div>
  </div>
{/if}
{#if deletion}
  <div class="modal-backdrop">
    <div class="modal delete-modal" role="dialog" aria-modal="true" aria-labelledby="delete-title" aria-describedby="delete-impact"
      use:dialogFocus={() => { if (!busy) deletion = null; }}>
      <header><h1 id="delete-title">Delete {deletion.count.toLocaleString()} {deletion.count === 1 ? 'ROI' : 'ROIs'}</h1></header>
      <p id="delete-impact">This deletes the selected records from <strong>{datasetName}</strong> and all of its collections, along with their annotations, reviews, and model evidence.</p>
      <p class="muted">Registry saves a recovery checkpoint before deleting. Open Edit History to restore it as a separate SQLite copy.</p>
      {#if deletionError}<p class="warning-text" role="alert">{deletionError}</p>{/if}
      <footer>
        <button data-initial-focus onclick={() => deletion = null} disabled={busy}>Cancel</button>
        <button class="destructive destructive-confirm" onclick={deleteRois} disabled={busy}>{busy ? 'Deleting…' : 'Delete from dataset'}</button>
      </footer>
    </div>
  </div>
{/if}
{#if transferOpen}<div class="modal-backdrop"><div class="modal" role="dialog" aria-modal="true" aria-labelledby="transfer-title" use:dialogFocus={() => transferOpen = false}><header><h1 id="transfer-title">Transfer collection members</h1><button onclick={() => transferOpen = false} aria-label="Dismiss dialog">×</button></header><p>{batchCount.toLocaleString()} ROIs from {selectedCollection}.</p><div class="form-fields"><label>Destination collection<select bind:value={transferDestinationId}><option value="">Choose a collection</option>{#each collections.filter((entry) => String(entry.collection_id) !== collectionId && !entry.archived) as entry}<option value={String(entry.collection_id)}>{String(entry.name)}</option>{/each}</select></label><label>Operation<select bind:value={transferMode}><option value="copy">Copy membership</option>{#if collectionId}<option value="move">Move membership</option>{/if}</select></label></div><footer><button onclick={() => transferOpen = false}>Cancel</button><button class="primary" onclick={transferMembers} disabled={busy || !transferDestinationId}>Transfer selected</button></footer></div></div>{/if}
{#if compareOpen}<div class="modal-backdrop"><div class="modal comparison-modal" role="dialog" aria-modal="true" aria-labelledby="compare-title" use:dialogFocus={() => compareOpen = false}><header><h1 id="compare-title">Compare datasets</h1><button onclick={() => compareOpen = false} aria-label="Dismiss dialog">×</button></header><div class="form-fields"><div class="button-row"><button onclick={pickComparisonDataset}>Choose comparison dataset</button>{#each projectDatasets.filter((entry) => String(entry.path) !== datasetPath) as entry}<button onclick={() => compareCatalogDataset(entry)}>{String(entry.displayName)}</button>{/each}</div>{#if comparePath}<label>Scope<select aria-label="Comparison scope" bind:value={compareFilter} onchange={() => loadComparison(true)}><option value="all">All records</option><option value="a_only">Only in current dataset</option><option value="b_only">Only in comparison dataset</option><option value="shared">Shared records</option><option value="conflicts">Conflicts</option></select></label><label>Comparison collection<select bind:value={compareCollectionId} onchange={() => loadComparison(true)}><option value="">All ROIs</option>{#each compareCollections.filter((entry) => !entry.archived) as entry}<option value={String(entry.collection_id)}>{String(entry.name)}</option>{/each}</select></label><p class="muted">Matching basis and field differences are shown per row. No comparison result changes either dataset.</p><div class="comparison-list">{#each compareRows as row (comparisonRowId(row))}<div class="comparison-row"><input type="checkbox" aria-label="Select comparison record" disabled={!comparisonItemId(row, transferSide)} checked={compareSelection.has(comparisonRowId(row))} onchange={() => toggleComparison(row)} /><button onclick={() => showComparisonDetail(row)}><strong>{String(row.match_reason ?? 'Unmatched').replaceAll('_', ' ')}</strong><span>{String(row.summary ?? row.status ?? row.a_item_id ?? '')}</span></button><small>{row.differences && typeof row.differences === 'object' ? Object.keys(row.differences).join(', ') : ''}</small></div>{:else}<p class="muted">No records in this comparison scope.</p>{/each}</div>{#if compareOffset < compareTotal}<button onclick={() => loadComparison(false)} disabled={busy}>Load more comparisons</button>{/if}<details open={compareSelection.size > 0}><summary>Transfer selected comparison records</summary><label>Source side<select bind:value={transferSide} onchange={() => { compareSelection = new Set(); resetTransferPreview(); }}><option value="a">Current dataset</option><option value="b">Comparison dataset</option></select></label><label>Destination dataset<select bind:value={transferDestinationPath} onchange={chooseTransferDestination}><option value="">Choose destination</option><option value={datasetPath ?? ''}>Current dataset</option>{#each projectDatasets as entry}<option value={String(entry.path)}>{String(entry.displayName)}</option>{/each}</select></label>{#each pendingMoves as move (String(move.transfer_id))}<button onclick={() => resumeCollectionMove(move)} disabled={busy}>Resume pending move ({Array.isArray(move.item_ids) ? move.item_ids.length : 0} ROIs)</button>{/each}<label>Mode<select bind:value={transferMode} onchange={resetTransferPreview}><option value="copy">Copy</option>{#if transferSourceCollection}<option value="move">Move collection membership across files</option>{/if}</select></label><label>Destination collection<select bind:value={transferDestinationCollectionId} onchange={resetTransferPreview}><option value="">All ROIs</option>{#each destinationCollections.filter((entry) => !entry.archived) as entry}<option value={String(entry.collection_id)}>{String(entry.name)}</option>{/each}</select></label><button onclick={previewComparisonTransfer} disabled={busy || !transferDestinationPath}>Preview transfer</button>{#if transferPreview}<p class:warning-text={!transferPreview.safe}>{transferPreview.safe ? 'Transfer preview is safe.' : 'Transfer preview has conflicts.'}</p><pre>{JSON.stringify(transferPreview.conflicts ?? transferPreview, null, 2)}</pre><button class="primary" onclick={executeComparisonTransfer} disabled={busy || !transferPreview.safe}>Execute previewed transfer</button>{/if}</details>{/if}</div><footer><button onclick={() => compareOpen = false}>Close</button></footer></div></div>{/if}
{#if comparisonDetailOpen && comparisonDetail}<div class="modal-backdrop"><div class="modal history" role="dialog" aria-modal="true" aria-labelledby="comparison-detail-title" use:dialogFocus={() => comparisonDetailOpen = false}><header><h1 id="comparison-detail-title">Comparison detail</h1><button onclick={() => comparisonDetailOpen = false} aria-label="Dismiss dialog">×</button></header><pre>{JSON.stringify(comparisonDetail, null, 2)}</pre><footer><button onclick={() => comparisonDetailOpen = false}>Close</button></footer></div></div>{/if}
{#if folderImportOpen && folderImport}<div class="modal-backdrop"><div class="modal" role="dialog" aria-modal="true" aria-labelledby="folder-import-title" use:dialogFocus={() => folderImportOpen = false}><header><h1 id="folder-import-title">Import folder preview</h1><button onclick={() => folderImportOpen = false} aria-label="Dismiss dialog">×</button></header><div class="form-fields"><label>Dataset name<input bind:value={folderImportName} /></label><p>{Number(folderImport.image_count ?? 0).toLocaleString()} images found. Mode {String(folderImport.mode ?? 'auto')}.</p><label>Duplicate policy<select bind:value={folderDuplicatePolicy}><option value="error">Stop on duplicates</option><option value="skip">Skip duplicates</option><option value="allow">Allow duplicates</option></select></label>{#if Array.isArray(folderImport.classes) && folderImport.classes.length}<p>Classes {folderImport.classes.map(String).join(', ')}</p>{/if}{#if Array.isArray(folderImport.duplicate_groups) && folderImport.duplicate_groups.length}<p class="warning-text">{folderImport.duplicate_groups.length} duplicate image groups were detected.</p>{/if}{#if Array.isArray(folderImport.errors) && folderImport.errors.length}<pre>{folderImport.errors.map(String).join('\n')}</pre>{/if}</div><footer><button onclick={() => folderImportOpen = false}>Cancel</button><button class="primary" onclick={importFolder} disabled={busy || (Array.isArray(folderImport.errors) && folderImport.errors.length > 0) || (folderDuplicatePolicy === 'error' && Array.isArray(folderImport.duplicate_groups) && folderImport.duplicate_groups.length > 0)}>Choose SQLite location</button></footer></div></div>{/if}
{#if imageImportOpen && imageImport}<div class="modal-backdrop"><div class="modal" role="dialog" aria-modal="true" aria-labelledby="image-import-title" use:dialogFocus={() => imageImportOpen = false}><header><h1 id="image-import-title">Import images preview</h1><button onclick={() => imageImportOpen = false} aria-label="Dismiss dialog">×</button></header><div class="form-fields"><label>Dataset name<input bind:value={imageImportName} /></label><p>{Number(imageImport.image_count ?? 0).toLocaleString()} images found.</p>{#if Array.isArray(imageImport.duplicate_groups) && imageImport.duplicate_groups.length}<p class="warning-text">{imageImport.duplicate_groups.length} duplicate image groups were detected.</p>{/if}<label>Duplicate policy<select bind:value={folderDuplicatePolicy}><option value="error">Stop on duplicates</option><option value="skip">Skip duplicates</option><option value="allow">Allow duplicates</option></select></label></div><footer><button onclick={() => imageImportOpen = false}>Cancel</button><button class="primary" onclick={importImages} disabled={busy}>Choose SQLite location</button></footer></div></div>{/if}
{#if metadataOpen}
  <div class="modal-backdrop">
    <div class="modal metadata-modal" role="dialog" aria-modal="true" aria-labelledby="metadata-title" use:dialogFocus={closeMetadata}>
      <header><h1 id="metadata-title">Dataset metadata</h1><button onclick={closeMetadata} aria-label="Dismiss dialog">×</button></header>
      <WorkspaceTabs id="dataset-metadata" label="Dataset details" tabs={metadataTabs} active={metadataTab} onselect={selectMetadataTab} />
      <div role="tabpanel" id="dataset-metadata-panel-metadata" aria-labelledby="dataset-metadata-tab-metadata" hidden={metadataTab !== 'Metadata'}>
        <form class="display-name-form" onsubmit={(event) => { event.preventDefault(); saveDisplayName(); }}>
          <label>Display name<input bind:value={displayNameDraft} maxlength="160" placeholder={scientificDatasetName} aria-describedby="display-name-help" /></label>
          <button type="submit" disabled={displayNameDraft.trim() === localDatasetName(datasetPath, dataset?.dataset_id)}>Save display name</button>
        </form>
        <p id="display-name-help" class="muted distribution-note">Used by Registry on this computer. Clear it to use the dataset name.</p>
        {#if displayNameError}<p class="warning-text" role="alert">{displayNameError}</p>{/if}
        <div class="metadata-columns">
          <div class="metadata-column">
            <label for="metadata-toml">TOML metadata</label>
            <textarea id="metadata-toml" data-initial-focus bind:value={metadataToml} oninput={previewMetadata} readonly={writeBlocked} spellcheck="false"></textarea>
            <details><summary>Scientific metadata template and examples</summary>
              <p>Use tables such as [dataset] and [collection]. Existing fields omitted from the editor are retained.</p>
              <pre>{scientificMetadataExample}</pre>
            </details>
          </div>
          <div class="metadata-column">
            <h2>Read-only preview</h2>
            <p role="status" class:warning-text={!!metadataError}>{metadataPending ? 'Checking TOML…' : metadataError || 'Valid TOML'}</p>
            {#each metadataFields as key (key)}
              <label class="metadata-field">{key[0]?.toUpperCase() + key.slice(1)} preview
                {#if key === 'description'}<textarea readonly value={metadataField(key)}></textarea>
                {:else}<input readonly value={metadataField(key)} />{/if}
              </label>
            {/each}
            <label class="metadata-field">Structured metadata preview<textarea readonly
              value={metadataPreview ? JSON.stringify(metadataPreview.details, null, 2) : ''}></textarea></label>
            <details><summary>Source documents and event history</summary><pre>{metadataDocumentsText}</pre></details>
          </div>
        </div>
      </div>
      <div role="tabpanel" id="dataset-metadata-panel-label-distribution" aria-labelledby="dataset-metadata-tab-label-distribution" hidden={metadataTab !== 'Label distribution'}>
        <div class="distribution-scope">
          <label for="distribution-scope">Collection scope</label>
          <select id="distribution-scope" value={distributionScope}
            onchange={(event) => { distributionScope = event.currentTarget.value; void loadLabelDistribution(); }}>
            <option value="">All items in {datasetName}</option>
            {#each sourceCollections as entry (String(entry.collection_id))}<option value={String(entry.collection_id)}>{String(entry.name)}</option>{/each}
          </select>
        </div>
        {#if distributionError}<p class="warning-text" role="alert">{distributionError}</p>
        {:else if distribution?.supported}<LabelDistribution {distribution} />
        {:else if distribution}<p class="muted">Label distribution is available for classification datasets.</p>
        {:else}<p role="status" class="muted">Counting labels…</p>{/if}
      </div>
      {#if metadataTab === 'Metadata'}<footer><button onclick={attachMetadataDocument} disabled={busy || writeBlocked}>Attach document</button>
        <div class="button-row"><button onclick={closeMetadata}>Cancel</button>
          <button class="primary" onclick={saveMetadata} disabled={busy || writeBlocked || metadataPending || !metadataHasValues}>Save metadata</button></div></footer>
      {:else}<footer><button onclick={closeMetadata}>Close</button></footer>{/if}
    </div>
  </div>
{/if}

{#if saveViewOpen}
  <div class="modal-backdrop"><div class="modal" role="dialog" aria-modal="true" aria-labelledby="save-view-title" use:dialogFocus={() => saveViewOpen = false}>
    <header><h1 id="save-view-title">Save current view</h1></header>
    <form class="form-fields" onsubmit={(event) => { event.preventDefault(); saveView(); }}>
      <label>View name<input bind:value={savedViewName} /></label>
      {#if error}<p class="warning-text" role="alert">{error}</p>{/if}
      <footer><button type="button" onclick={() => saveViewOpen = false}>Cancel</button>
        <button class="primary" type="submit" disabled={busy || !savedViewName.trim()}>Save view</button></footer>
    </form>
  </div></div>
{/if}

{#if historyOpen}
  <div class="modal-backdrop">
    <div class="modal history" role="dialog" aria-modal="true" aria-labelledby="history-title" use:dialogFocus={() => { if (!busy) historyOpen = false; }}>
      <header><h1 id="history-title">ROI history</h1><button onclick={() => historyOpen = false} disabled={busy} aria-label="Dismiss dialog">×</button></header>
      {#if error}<p class="warning-text" role="alert">{error}</p>{/if}
      <div class="history-rows">
        {#each roiHistory as entry}
          <article>
            <div>
              <strong>{String(entry.label_name ?? historyKind(entry))}</strong>
              <small>{historyActor(entry)} · {historyTime(entry)}</small>
              {#if entry.review_decision}<small>{String(entry.review_decision).replaceAll('_', ' ')}</small>{/if}
            </div>
            {#if entry.label_name && typeof entry.annotation_id === 'string'}
              {@const annotationId = entry.annotation_id}
              <button disabled={busy || writeBlocked || annotationId === focused?.annotation_id}
                onclick={() => restoreFocusedClassification(annotationId)}>
                {annotationId === focused?.annotation_id ? 'Current classification' : 'Restore classification'}
              </button>
            {/if}
          </article>
        {:else}<p class="muted">No recorded history.</p>{/each}
      </div>
      <footer><button onclick={() => historyOpen = false} disabled={busy}>Close</button></footer>
    </div>
  </div>
{/if}
{#if datasetHistoryOpen}
  <div class="modal-backdrop">
    <div class="modal dataset-history" role="dialog" aria-modal="true" aria-labelledby="dataset-history-title"
      use:dialogFocus={() => { if (!busy) datasetHistoryOpen = false; }}>
      <header><h1 id="dataset-history-title">Dataset edit history</h1>
        <button onclick={() => datasetHistoryOpen = false} disabled={busy} aria-label="Dismiss dialog">×</button></header>
      {#if checkpointError}<p class="warning-text" role="alert">{checkpointError}</p>{/if}
      {#if datasetHistory}
        <section>
          <h2>Checkpoints</h2>
          <p class="muted">Restore opens a new SQLite copy. The current file keeps its edits and history.</p>
          {#if sessionCheckpoint}
            <button disabled={busy} onclick={() => sessionCheckpoint && restoreCheckpoint(sessionCheckpoint)}>Revert this session…</button>
          {/if}
          {#if datasetHistory.checkpoint_available}
            <form class="checkpoint-form" onsubmit={(event) => { event.preventDefault(); void saveCheckpoint(); }}>
              <input aria-label="Checkpoint name" placeholder="Checkpoint name" maxlength="120" bind:value={checkpointName} disabled={busy} />
              <button disabled={busy || !checkpointName.trim()}>Save checkpoint</button>
            </form>
          {/if}
          <div class="history-rows">
            {#each checkpoints as point (String(point.checkpoint_id))}
              <article>
                <div><strong>{String(point.name)}{point === sessionCheckpoint ? ' · this session' : ''}</strong>
                  <small>{historyActor(point)} · {historyTime(point)}</small></div>
                <button onclick={() => restoreCheckpoint(point)} disabled={busy}>Restore as a copy…</button>
              </article>
            {:else}<p class="muted">
              {datasetHistory.checkpoint_available ? 'Registry records a session checkpoint before the first edit.' : 'No checkpoints recorded.'}
            </p>{/each}
          </div>
        </section>
        <section>
          <h2>Recorded edits</h2>
          <ol class="history-list">
            {#each historyEntries(datasetHistory.events) as entry (String(entry.event_id))}
              {@const deletionCheckpoint = entry.event_type === 'pelagic_registry.rois_deleted' ? (entry.details_json as JsonRecord | undefined)?.checkpoint_id : undefined}
              {@const point = deletionCheckpoint
                ? checkpoints.find((checkpoint) => checkpoint.checkpoint_id === deletionCheckpoint)
                : checkpoints.find((checkpoint) => checkpoint.event_id === entry.event_id)}
              <li><strong>{historyKind(entry).replace(/^pelagic_registry\./, '').replaceAll('_', ' ')}</strong>
                <small>{historyActor(entry)} · {historyTime(entry)}</small>
                {#if point}<button onclick={() => restoreCheckpoint(point)} disabled={busy}>{deletionCheckpoint ? 'Restore before deletion as a copy…' : 'Restore checkpoint as a copy…'}</button>{/if}
                {#if entry.details_json}<details><summary>Details</summary><pre>{JSON.stringify(entry.details_json, null, 2)}</pre></details>{/if}
              </li>
            {:else}<li class="muted">No edits recorded.</li>{/each}
          </ol>
          {#if datasetHistory.has_more}<button onclick={() => showDatasetHistory(true)} disabled={busy}>Load older edits</button>{/if}
        </section>
      {:else if busy}<p role="status">Loading history…</p>{/if}
      <footer><button onclick={() => datasetHistoryOpen = false} disabled={busy}>Close</button></footer>
    </div>
  </div>
{/if}
{#if maskWorkspace}
  <div class="modal-backdrop"><div class="modal mask-modal" role="dialog" aria-modal="true" aria-label="Mask editor" use:dialogFocus={() => maskWorkspace = null}>
    {#if revisionError}<p class="message error" role="alert">{revisionError}</p>{/if}
    <MaskEditor workspace={maskWorkspace} saving={busy} onclose={() => maskWorkspace = null} onsave={saveTruthMask} />
  </div></div>
{/if}
{#if profileOpen}
  <div class="modal-backdrop">
    <div class="modal profile-modal" role="dialog" aria-modal="true" aria-labelledby="profile-title" use:dialogFocus={() => { if (activeProfileId) profileOpen = false; }}>
      <header><h1 id="profile-title">Choose a curator profile</h1>{#if activeProfileId}<button onclick={() => profileOpen = false} aria-label="Close profile chooser">×</button>{/if}</header>
      {#if profiles.length}
        <form class="settings-grid" onsubmit={(event) => { event.preventDefault(); selectProfile(chosenProfileId); }}>
          <label>Existing profile<select bind:value={chosenProfileId}><option value="">Choose profile</option>{#each profiles as profile (profile.id)}<option value={profile.id}>{profile.name}</option>{/each}</select></label>
          <button class="primary" type="submit" disabled={!chosenProfileId}>Continue</button>
        </form>
      {/if}
      <form class="settings-grid" onsubmit={(event) => { event.preventDefault(); createProfile(); }}>
        <label>New profile name<input bind:value={profileName} maxlength="80" autocomplete="off" /></label>
        <button type="submit" disabled={!profileName.trim()}>Create profile</button>
      </form>
      {#if profileError}<p class="warning-text" role="alert">{profileError}</p>{/if}
    </div>
  </div>
{/if}

{#if settingsOpen && !profileOpen}
  <div class="modal-backdrop">
    <div class="modal settings-modal" role="dialog" aria-modal="true" aria-labelledby="settings-title" use:dialogFocus={() => settingsOpen = null}>
      <header><h1 id="settings-title">{settingsOpen === 'display' ? 'Preferences' : 'Keyboard shortcuts'}</h1><button onclick={() => settingsOpen = null} aria-label="Close preferences">×</button></header>
      <WorkspaceTabs id="settings" label="Preferences tabs" tabs={['Display', 'Shortcuts']} active={settingsOpen === 'display' ? 'Display' : 'Shortcuts'}
        onselect={(tab) => settingsOpen = tab === 'Display' ? 'display' : 'shortcuts'} />
      {#if settingsOpen === 'display'}
        <div id="settings-panel-display" role="tabpanel" aria-labelledby="settings-tab-display">
          <div class="settings-profile"><strong>{activeProfile?.name}</strong><button onclick={() => { settingsOpen = null; profileOpen = true; }}>Switch profile</button></div>
          <div class="settings-grid">
            <label>Theme<select aria-label="Theme" bind:value={preferences.theme}><option value="dark">Dark</option><option value="light">Light</option></select></label>
            <label>Gallery density<select aria-label="Gallery density" bind:value={preferences.density}><option value="comfortable">Comfortable</option><option value="compact">Compact</option><option value="dense">Dense</option></select></label>
            <label>Text size<select aria-label="Text size" bind:value={preferences.text_scale}><option value={0.9}>Small</option><option value={1}>Standard</option><option value={1.15}>Large</option><option value={1.3}>Extra large</option></select></label>
            <label>Padding scale<select aria-label="Padding scale" bind:value={preferences.padding_scale}><option value={0.75}>Compact</option><option value={1}>Standard</option><option value={1.25}>Roomy</option></select></label>
          </div>
          <div class="settings-checks">
            <label><input type="checkbox" bind:checked={preferences.invert} /> Invert ROI imagery</label>
            <label><input type="checkbox" bind:checked={preferences.show_evidence} onchange={() => { if (datasetPath) void loadItems(true, false).catch((reason) => settingsError = errorMessage(reason)); }} /> Show model evidence</label>
          </div>
          <div class="button-row">
            <button onclick={() => portablePreferences('import')}>Import preferences</button>
            <button onclick={() => portablePreferences('export')}>Export preferences</button>
          </div>
        </div>
      {:else}
        <div id="settings-panel-shortcuts" role="tabpanel" aria-labelledby="settings-tab-shortcuts">
          <ShortcutSettings settings={preferences} labels={labels.map((label) => String(label.name))}
            onchange={(settings) => preferences = settings} />
        </div>
      {/if}
      {#if settingsError}<p class="warning-text" role="alert">{settingsError}</p>{/if}
      {#if settingsNotice}<p role="status">{settingsNotice}</p>{/if}
    </div>
  </div>
{/if}
