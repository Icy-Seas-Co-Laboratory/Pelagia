<script module lang="ts">
	import { appPath } from '#lib/app-path';
 const importViews = new WeakMap<object, 'assets' | 'sources'>();
 const registeredSelections = new WeakMap<object, string[]>();
</script>
<script lang="ts">
	import type { Schema } from '@pelagia/api-client';
	import { onDestroy, tick, untrack } from 'svelte';
	import { page } from '$app/state';
	import { goto } from '$app/navigation';
	import { newRequestId } from '@pelagia/desktop-ui/request-id';
	import { getWorkspace } from '#lib/workspace.svelte';
	import WorkbenchPanes from '../../../../lib/workbench/WorkbenchPanes.svelte';
	import WorkspaceRail from '../../../../lib/workbench/WorkspaceRail.svelte';
	import TableControls from '../../../../lib/workbench/TableControls.svelte';
	import TableSortButton from '../../../../lib/workbench/TableSortButton.svelte';
	import type { TableColumn, TableSettings } from '../../../../lib/workbench/tablePreferences';
	import ImportSelectionBasket from '../../../../lib/import/ImportSelectionBasket.svelte';
	import RegisteredAssetTable from '../../../../lib/import/RegisteredAssetTable.svelte';
	import AssetSourceThumbnail from '../../../../lib/process/AssetSourceThumbnail.svelte';
	import SourceAssetFilmstrip from '../../../../lib/process/SourceAssetFilmstrip.svelte';
	import SourceContextFields from '../../../../lib/import/SourceContextFields.svelte';
	import { completeSourceContext, emptySourceContext, importImageDefaults, importQueueLimit, importState, restoreImportQueue, saveImportImageDefaults, saveImportState, type ImportPath, type QueuedImportPath, type SourceContext } from '../../../../lib/import/selection';
	import { formatSourcePolarity } from '../../../../lib/source-polarity';
	import FinalizedProcessingGuard from '../../../../lib/projects/FinalizedProcessingGuard.svelte';
	import HelpChip from '../../../../lib/help/HelpChip.svelte';

	type SourceBrowsePage = Schema['SourceBrowsePage'];
	type AssetSummary = Schema['AssetSummary'];
	type AssetQueryPage = { assets: AssetSummary[]; next_after_id: string | null; matching_count: number; facets: { kinds: { kind: string; count: number }[] } };
	type RegisteredAsset = AssetSummary & { path: string; checksum: string; media_count: number; scan_mode: SourceContext['scan_mode']; line_scan_axis: SourceContext['line_scan_axis']; source_foreground_polarity: SourceContext['source_foreground_polarity']; frame_count: number; archived: boolean; archived_at: string | null; restorable?: boolean; superseded_by_asset_id?: string | null; supersedes_asset_id?: string | null; source_context_editable: boolean; removable: boolean; removal_action: 'delete' | 'archive' | null; blocking_reason: string | null };

	const workspace = getWorkspace();
	let pathContext = $state<SourceContext>(emptySourceContext());
	let pendingPath = $state<ImportPath | null>(null);
	let includeSubfolders = $state(true);
	let addPathDialog = $state<HTMLDialogElement>();
	let browser = $state<SourceBrowsePage | null>(null);
	// Keep expanded folders in the current authorized browser context.  This is
	// intentionally an in-memory view cache: source discovery remains the
	// authoritative recursive operation and no directory contents are persisted.
	let expandedDirectories = $state(new Map<string, SourceBrowsePage>());
	let expandingDirectories = $state(new Set<string>());
	let browserLoading = $state(false);
	let browserError = $state<string | null>(null);
	let scopeVersion = 0;
	let browserVersion = 0;
	let inspectorOpen = $state(true);
	let filtersOpen = $state(true);
	let selectionOpen = $state(false);
	let registrationPreviewOpen = $state(false);
	let selectedPaths = $state<QueuedImportPath[]>([]);
	let batchBusy = $state(false);
	let focusedPath = $state<string | null>(null);
	let importView = $state<'assets' | 'sources'>('assets');
	let importLifecycleState = $state('');
	const assetsMutable = $derived(importLifecycleState === 'open');
	let assetBrowseMode = $state<'list' | 'gallery' | 'filmstrip'>('list');
	let assetFrameIndex = $state(0);
	let viewClient: object | null = null;
	$effect(() => { const client = workspace.client; const view = importView; const selected = registeredSelectedIds; if (client && client === viewClient) { importViews.set(client, view); registeredSelections.set(client, selected); } });
	// A source selection opens the center registration preview.  The lower pane
	// stays deliberately small and only reports the captured path selection.
	$effect(() => { if (importView !== 'sources') { selectionOpen = false; registrationPreviewOpen = false; } });
	let registeredAssets = $state<AssetSummary[]>([]);
	let registeredNextAfter = $state<string | null>(null);
	let registeredMatchingCount = $state(0);
	let registeredSearch = $state('');
	let showArchivedAssets = $state(false);
	let registeredLoading = $state(false);
	let registeredLoadingMore = $state(false);
	let registeredError = $state<string | null>(null);
	let registeredRequest: AbortController | null = null;
	let registeredVersion = 0;
	let registeredSettings = $state<TableSettings>({ columns: ['filename', 'kind', 'size', 'collections', 'preferred'], sort: 'filename', direction: 'asc' });
	let registeredSelectedIds = $state<string[]>([]);
	let registeredSelectionAnchor = $state<string | null>(null);
	let focusedAsset = $state<RegisteredAsset | null>(null);
	let assetDetailLoading = $state(false);
	let assetMutationPending = $state(false);
	let assetMutationError = $state<string | null>(null);
	let editContext = $state<SourceContext>(emptySourceContext());
	let correctingAcquisitionFacts = $state(false);
	let correctionReason = $state('');
	let correctionRequestId = $state<string | null>(null);
	let correctionRequestBodySignature = $state<string | null>(null);
	let correctionExpected = $state<{ checksum: string; scan_mode: SourceContext['scan_mode']; line_scan_axis: SourceContext['line_scan_axis']; source_foreground_polarity: SourceContext['source_foreground_polarity'] } | null>(null);
	let correctionReplacementAssetId = $state<string | null>(null);
	let editDialog = $state<HTMLDialogElement>();
	let removeDialog = $state<HTMLDialogElement>();
	let removeName = $state('');
	const lifetime = new AbortController();
	const columns: TableColumn[] = [
		{ id: 'name', label: 'Name', required: true }, { id: 'type', label: 'Type' },
		{ id: 'size', label: 'Size' }, { id: 'modified', label: 'Modified' }, { id: 'path', label: 'Path' },
	];
	let table = $state<TableSettings>({ columns: ['name', 'type', 'size', 'modified'], sort: 'name', direction: 'asc' });
	const sortOptions = [{ id: 'name', label: 'Name' }, { id: 'type', label: 'Type' }, { id: 'size', label: 'Size' }, { id: 'modified', label: 'Modified' }];
	const selectedIds = $derived(new Set(selectedPaths.map((entry) => entry.path)));
	type TreeEntry = SourceBrowsePage['entries'][number] & { depth: number; expanded: boolean };
	const visibleEntries = $derived.by<TreeEntry[]>(() => {
		const rows: TreeEntry[] = [];
		const append = (entries: ImportPath[], depth: number) => {
			for (const entry of entries) {
				const child = expandedDirectories.get(entry.path);
				rows.push({ ...entry, depth, expanded: Boolean(child) });
				if (child) append(child.entries, depth + 1);
			}
		};
		append(browser?.entries ?? [], 0);
		return rows;
	});
	const hiddenSelected = $derived(browser?.directory ? selectedPaths.filter((entry) => !visibleEntries.some((row) => row.path === entry.path)).length : 0);
	const mayRegister = $derived(['editor', 'manager', 'admin'].includes(workspace.project?.role ?? ''));
	function errorMessage(error: unknown): string {
		return error instanceof Error ? error.message : 'The server source could not be inspected.';
	}

	function formatBytes(bytes: number): string {
		if (bytes < 1024) return `${bytes} B`;
		if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
		return `${(bytes / 1024 / 1024).toFixed(1)} MiB`;
	}
	function folderBreadcrumbs(): Array<{ label: string; path: string }> {
		const directory = browser?.directory;
		if (!directory) return [];
		const root = [...(browser?.roots ?? [])].sort((a, b) => b.path.length - a.path.length)
			.find((item) => directory === item.path || directory.startsWith(`${item.path.replace(/\/$/, '')}/`));
		const base = root?.path.replace(/\/$/, '') ?? directory;
		const crumbs = [{ label: root?.label ?? shortPath(directory), path: base || '/' }];
		let path = base;
		for (const segment of directory.slice(base.length).split('/').filter(Boolean)) {
			path += `/${segment}`;
			crumbs.push({ label: segment, path });
		}
		return crumbs;
	}
	function shortPath(path: string): string {
		const parts = path.split(/[\\/]+/).filter(Boolean);
		return parts.length > 2 ? `…/${parts.slice(-2).join('/')}` : path;
	}

	async function loadRegisteredAssets(reset: boolean): Promise<void> {
		const client = workspace.client;
		if (!client || (!reset && (!registeredNextAfter || registeredLoadingMore))) return;
		registeredRequest?.abort();
		registeredRequest = new AbortController();
		const version = ++registeredVersion;
		const signal = AbortSignal.any([workspace.signal, lifetime.signal, registeredRequest.signal]);
		if (reset) { registeredLoading = true; registeredError = null; registeredAssets = []; registeredNextAfter = null; registeredMatchingCount = 0; }
		else registeredLoadingMore = true;
		try {
			const query = new URLSearchParams({ limit: '50' });
			query.set('sort', registeredSettings.sort);
			query.set('direction', registeredSettings.direction);
			if (!reset && registeredNextAfter) query.set('after_id', registeredNextAfter);
			if (registeredSearch.trim()) query.set('search', registeredSearch.trim());
			if (showArchivedAssets) query.set('archived', 'true');
			const page = await client.request<AssetQueryPage>(`/v2/assets?${query}` as `/${string}`, { signal });
			if (signal.aborted || version !== registeredVersion) return;
			registeredAssets = reset ? page.assets : [...registeredAssets, ...page.assets.filter((asset) => !registeredAssets.some((known) => known.id === asset.id))];
			registeredNextAfter = page.next_after_id;
			registeredMatchingCount = page.matching_count;
		} catch (caught) {
			if (!signal.aborted && version === registeredVersion) registeredError = errorMessage(caught);
		} finally { if (version === registeredVersion) { registeredLoading = false; registeredLoadingMore = false; } }
	}

	async function focusRegisteredAsset(summary: AssetSummary, revealInspector = true): Promise<void> {
		const client = workspace.client;
		if (!client) return;
		const version = ++scopeVersion;
		focusedAsset = null; assetDetailLoading = true; assetMutationError = null; if (revealInspector) inspectorOpen = true;
		try {
			const result = await client.request<{ asset: RegisteredAsset }>(`/v2/assets/${encodeURIComponent(summary.id)}/registration`, { signal: AbortSignal.any([workspace.signal, lifetime.signal]) });
			if (version !== scopeVersion || workspace.signal.aborted || lifetime.signal.aborted || workspace.client !== client) return;
			focusedAsset = result.asset;
		} catch (caught) { if (version === scopeVersion && !workspace.signal.aborted && !lifetime.signal.aborted && workspace.client === client) assetMutationError = errorMessage(caught); }
		finally { if (version === scopeVersion && workspace.client === client) assetDetailLoading = false; }
	}

	function openEdit(asset: AssetSummary): void {
		if (!assetsMutable) return;
		void focusRegisteredAsset(asset).then(() => {
			if (!focusedAsset) return;
			editContext = { collections: [...focusedAsset.collections], scan_mode: focusedAsset.scan_mode, line_scan_axis: focusedAsset.line_scan_axis, source_foreground_polarity: focusedAsset.source_foreground_polarity };
			correctingAcquisitionFacts = false; correctionReason = ''; correctionRequestId = null; correctionRequestBodySignature = null;
			correctionExpected = { checksum: focusedAsset.checksum, scan_mode: focusedAsset.scan_mode, line_scan_axis: focusedAsset.line_scan_axis, source_foreground_polarity: focusedAsset.source_foreground_polarity };
			editDialog?.showModal();
		});
	}
	function beginAcquisitionCorrection(): void {
		if (!assetsMutable || !focusedAsset || focusedAsset.source_context_editable || assetMutationPending) return;
		correctingAcquisitionFacts = true;
		correctionReason = '';
		correctionRequestId = newRequestId();
		correctionRequestBodySignature = null;
		assetMutationError = null;
	}
	function closeEdit(): void { if (!assetMutationPending) editDialog?.close(); }
	function preventEditDismiss(event: Event): void { if (assetMutationPending) event.preventDefault(); }
	function openRemove(asset: AssetSummary): void {
		if (!assetsMutable) return;
		void focusRegisteredAsset(asset).then(() => { removeName = ''; if (focusedAsset) removeDialog?.showModal(); });
	}
	async function saveRegisteredAsset(): Promise<void> {
		const client = workspace.client; const asset = focusedAsset;
		if (!assetsMutable) return;
		if (correctingAcquisitionFacts) { await correctAcquisitionFacts(); return; }
		if (!client || !asset || (asset.source_context_editable && (!editContext.scan_mode || !editContext.source_foreground_polarity))) return;
		const version = ++scopeVersion;
		const signal = AbortSignal.any([workspace.signal, lifetime.signal]);
		assetMutationPending = true; assetMutationError = null;
		try {
			const body: { collections: string[]; scan_mode?: NonNullable<SourceContext['scan_mode']>; line_scan_axis?: SourceContext['line_scan_axis']; source_foreground_polarity?: NonNullable<SourceContext['source_foreground_polarity']> } = { collections: editContext.collections ?? [] };
			if (asset.source_context_editable && editContext.scan_mode && editContext.source_foreground_polarity) {
				body.scan_mode = editContext.scan_mode;
				body.line_scan_axis = editContext.scan_mode === 'line_scan' ? editContext.line_scan_axis : null;
				body.source_foreground_polarity = editContext.source_foreground_polarity;
			}
			const result = await client.request<{ asset: RegisteredAsset }>(`/v2/assets/${encodeURIComponent(asset.id)}/registration`, { method: 'PATCH', signal, body: JSON.stringify(body) });
			if (version !== scopeVersion || signal.aborted || workspace.client !== client) return;
			focusedAsset = result.asset; editDialog?.close(); await loadRegisteredAssets(true);
		} catch (caught) { if (version === scopeVersion && !signal.aborted && workspace.client === client) assetMutationError = errorMessage(caught); }
		finally { if (version === scopeVersion && workspace.client === client) assetMutationPending = false; }
	}
	async function correctAcquisitionFacts(): Promise<void> {
		const client = workspace.client; const asset = focusedAsset; const expected = correctionExpected;
		if (!assetsMutable) return;
		const reason = correctionReason.trim();
		if (!client || !asset || !expected || asset.source_context_editable || !editContext.scan_mode || !editContext.source_foreground_polarity || (editContext.scan_mode === 'line_scan' && !editContext.line_scan_axis) || !reason || reason.length > 500) return;
		const body = {
			request_id: correctionRequestId ?? newRequestId(), expected_checksum: expected.checksum,
			expected_scan_mode: expected.scan_mode, expected_line_scan_axis: expected.line_scan_axis,
			expected_source_foreground_polarity: expected.source_foreground_polarity,
			corrected_scan_mode: editContext.scan_mode,
			corrected_line_scan_axis: editContext.scan_mode === 'line_scan' ? editContext.line_scan_axis : null,
			corrected_source_foreground_polarity: editContext.source_foreground_polarity,
			reason,
		};
		const bodySignature = JSON.stringify(body);
		if (correctionRequestBodySignature && correctionRequestBodySignature !== bodySignature) body.request_id = newRequestId();
		correctionRequestId = body.request_id;
		correctionRequestBodySignature = JSON.stringify(body);
		const version = ++scopeVersion;
		const signal = AbortSignal.any([workspace.signal, lifetime.signal]);
		assetMutationPending = true; assetMutationError = null;
		try {
			const result = await client.request<{ replacement_asset_id: string; archived_asset_id: string; status: 'superseded' }>(`/v2/assets/${encodeURIComponent(asset.id)}/registration/context-correction`, {
				method: 'POST', signal,
				body: JSON.stringify(body),
			});
			if (version !== scopeVersion || signal.aborted || workspace.client !== client) return;
			const retired = new Set([asset.id]);
			registeredSelectedIds = [...new Set([...registeredSelectedIds.filter((id) => !retired.has(id)), result.replacement_asset_id])];
			registeredSelectionAnchor = result.replacement_asset_id;
			correctionReplacementAssetId = result.replacement_asset_id;
			editDialog?.close();
			// The follow-up focus deliberately supersedes this request's scope version.
			// Release the dialog state first so a successful correction never leaves it busy.
			assetMutationPending = false;
			await loadRegisteredAssets(true);
			await focusRegisteredAsset({ id: result.replacement_asset_id } as AssetSummary);
		} catch (caught) { if (version === scopeVersion && !signal.aborted && workspace.client === client) assetMutationError = errorMessage(caught); }
		finally { if (version === scopeVersion && workspace.client === client) assetMutationPending = false; }
	}
	async function removeRegisteredAsset(): Promise<void> {
		const client = workspace.client; const asset = focusedAsset;
		if (!assetsMutable) return;
		if (!client || !asset || removeName !== asset.filename) return;
		const version = ++scopeVersion;
		const signal = AbortSignal.any([workspace.signal, lifetime.signal]);
		assetMutationPending = true; assetMutationError = null;
		try {
			await client.request(`/v2/assets/${encodeURIComponent(asset.id)}/registration`, { method: 'DELETE', signal });
			if (version !== scopeVersion || signal.aborted || workspace.client !== client) return;
			focusedAsset = null; removeDialog?.close(); await loadRegisteredAssets(true);
		} catch (caught) { if (version === scopeVersion && !signal.aborted && workspace.client === client) assetMutationError = errorMessage(caught); }
		finally { if (version === scopeVersion && workspace.client === client) assetMutationPending = false; }
	}
	async function restoreRegisteredAsset(asset: AssetSummary | RegisteredAsset | null = focusedAsset): Promise<void> {
		const client = workspace.client;
		if (!assetsMutable) return;
		if (!client || !asset) return;
		const version = ++scopeVersion;
		const signal = AbortSignal.any([workspace.signal, lifetime.signal]);
		assetMutationPending = true; assetMutationError = null;
		try {
			const result = await client.request<{ asset: RegisteredAsset }>(`/v2/assets/${encodeURIComponent(asset.id)}/registration/restore`, { method: 'POST', signal });
			if (version !== scopeVersion || signal.aborted || workspace.client !== client) return;
			focusedAsset = showArchivedAssets ? null : result.asset; await loadRegisteredAssets(true);
		} catch (caught) { if (version === scopeVersion && !signal.aborted && workspace.client === client) assetMutationError = errorMessage(caught); }
		finally { if (version === scopeVersion && workspace.client === client) assetMutationPending = false; }
	}

	async function browse(directory?: string): Promise<void> {
		const client = workspace.client;
		const signal = AbortSignal.any([workspace.signal, lifetime.signal]);
		if (!client || !mayRegister || batchBusy) return;
		registrationPreviewOpen = false;
		const version = ++browserVersion;
		browserLoading = true;
		browserError = null;
		try {
			const parameters = new URLSearchParams({ sort: table.sort, direction: table.direction });
			if (directory) parameters.set('directory', directory);
			const query = `?${parameters}`;
			const page = await client.request<SourceBrowsePage>(`/v2/imports/browse${query}`, { signal });
			if (version !== browserVersion || signal.aborted) return;
			browser = page;
			expandedDirectories = new Map();
			expandingDirectories = new Set();
		} catch (caught) {
			if (version === browserVersion && !signal.aborted) browserError = errorMessage(caught);
		} finally {
			if (version === browserVersion) browserLoading = false;
		}
	}
	async function toggleDirectory(entry: ImportPath): Promise<void> {
		if (!entry.is_directory || browserLoading) return;
		if (expandedDirectories.has(entry.path)) {
			const next = new Map(expandedDirectories); next.delete(entry.path); expandedDirectories = next;
			return;
		}
		const client = workspace.client;
		if (!client || expandingDirectories.has(entry.path)) return;
		const pending = new Set(expandingDirectories); pending.add(entry.path); expandingDirectories = pending;
		try {
			const parameters = new URLSearchParams({ directory: entry.path, sort: table.sort, direction: table.direction });
			const page = await client.request<SourceBrowsePage>(`/v2/imports/browse?${parameters}`, { signal: AbortSignal.any([workspace.signal, lifetime.signal]) });
			if (workspace.client !== client) return;
			const next = new Map(expandedDirectories); next.set(entry.path, page); expandedDirectories = next;
		} catch (caught) { if (workspace.client === client) browserError = errorMessage(caught); }
		finally { const next = new Set(expandingDirectories); next.delete(entry.path); expandingDirectories = next; }
	}

	function chooseSource(path: string): void {
		focusedPath = path;
	}
	function storeSelection(next: QueuedImportPath[]): void {
		selectedPaths = next;
		selectionOpen = true;
		if (!next.length) registrationPreviewOpen = false;
		const client = workspace.client;
		if (client) {
			const state = importState(client);
			// Clearing the selection explicitly ends the import batch. Retaining
			// completed results here would make a later re-selection look like the
			// old batch, including dismissed duplicate warnings.
			saveImportState(client, next.length
				? { ...state, paths: next, discovery: null }
				: { ...state, paths: [], items: [], signature: '', warnings: [], discovery: null, ledger: new Map() });
		}
	}
	async function openAddPath(entry: ImportPath): Promise<void> {
		const queued = selectedPaths.find((item) => item.path === entry.path);
		if (batchBusy || (!queued && selectedPaths.length >= importQueueLimit)) return;
		pendingPath = entry;
		pathContext = queued ? { ...queued.context } : importImageDefaults(workspace.server, workspace.user?.id ?? '');
		includeSubfolders = queued?.recursive ?? true;
		await tick();
		if (pendingPath?.path === entry.path && !addPathDialog?.open) addPathDialog?.showModal();
	}
	function addPath(): void {
		if (!pendingPath || !completeSourceContext(pathContext) || !workspace.client) return;
		const entry = { ...pendingPath, context: $state.snapshot(pathContext), recursive: pendingPath.is_directory && includeSubfolders };
		storeSelection(selectedIds.has(entry.path)
			? selectedPaths.map((item) => item.path === entry.path ? entry : item)
			: [...selectedPaths, entry]);
		if (workspace.user) saveImportImageDefaults(workspace.server, workspace.user.id, entry.context);
		addPathDialog?.close();
	}
	function entryKey(event: KeyboardEvent, entry: ImportPath): void {
		if (event.key === 'Enter' && entry.is_directory) {
			event.preventDefault();
			void toggleDirectory(entry);
		} else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
			event.preventDefault();
			const rows = visibleEntries;
			const index = rows.findIndex((row) => row.path === entry.path);
			const next = rows[Math.max(0, Math.min(rows.length - 1, index + (event.key === 'ArrowDown' ? 1 : -1)))];
			if (next) {
				chooseSource(next.path);
				document.getElementById(entryId(next.path))?.focus();
			}
		}
	}
	function entryId(path: string): string { return `import-path-${encodeURIComponent(path)}`; }
	function entryType(entry: { name: string; is_directory: boolean }): string {
		if (entry.is_directory) return 'Folder';
		return entry.name.includes('.') ? `${entry.name.split('.').at(-1)?.toUpperCase()} file` : 'File';
	}
	function sortColumn(id: string): void {
		if (!sortOptions.some((option) => option.id === id)) return;
		table = { ...table, sort: id, direction: table.sort === id && table.direction === 'asc' ? 'desc' : 'asc' };
	}
	const focusedAssetSummary = $derived(registeredAssets.find((asset) => asset.id === focusedAsset?.id) ?? registeredAssets[0] ?? null);
	const filmstripAssets = $derived(registeredAssets.map((asset) => ({ assetId: asset.id, assetFilename: asset.filename, frameCount: asset.media?.frame_count ?? null })));
	function focusAssetCard(asset: AssetSummary): void { assetFrameIndex = 0; void focusRegisteredAsset(asset); }

	$effect(() => {
		const client = workspace.client;
		viewClient = client;
		const nextView = client ? (page.url.searchParams.get('view') === 'sources' ? 'sources' : importViews.get(client) ?? 'assets') : 'assets';
		importView = nextView;
		registeredSelectedIds = client ? registeredSelections.get(client) ?? [] : [];
		registeredSelectionAnchor = null;
		scopeVersion++;
		addPathDialog?.close();
		pendingPath = null;
		if (client) untrack(() => {
			if (workspace.user && workspace.project) restoreImportQueue(client, workspace.server, workspace.user.id, workspace.project.id);
		});
		browserVersion++;
		browser = null;
		browserLoading = false;
		browserError = null;
		const paths = client ? untrack(() => importState(client).paths) : [];
		selectedPaths = paths;
		focusedPath = null; batchBusy = false;
		selectionOpen = nextView === 'sources' && paths.length > 0;
		if (client) untrack(() => { void loadRegisteredAssets(true); if (mayRegister) void browse(); });
	});
	$effect(() => { table.sort; table.direction; untrack(() => { if (workspace.client && browser?.directory) void browse(browser.directory); }); });
	$effect(() => { registeredSearch; showArchivedAssets; registeredSettings.sort; registeredSettings.direction; untrack(() => { if (workspace.client && importView === 'assets') void loadRegisteredAssets(true); }); });
	const implicitFilmstripFocus = new WeakMap<object, string>();
	$effect(() => {
		const client = workspace.client, first = registeredAssets[0];
		if (!client || !first || importView !== 'assets' || assetBrowseMode !== 'filmstrip' || focusedAsset || assetDetailLoading) return;
		if (implicitFilmstripFocus.get(client) === first.id) return;
		implicitFilmstripFocus.set(client, first.id);
		untrack(() => void focusRegisteredAsset(first, false));
	});
	onDestroy(() => lifetime.abort());
</script>

<svelte:head><title>Import source · Pelagia</title></svelte:head>

<section class="import-workbench" aria-label="Import">
	{#if !workspace.client || !workspace.project}
		<p class="state">Sign in and select a project to register a source.</p>
	{:else}
		<FinalizedProcessingGuard client={workspace.client} signal={workspace.signal} mayManage={['manager', 'admin'].includes(workspace.project.role)} projectName={workspace.project.project_name} allowReadOnly={importView === 'assets'} onstate={(state) => importLifecycleState = state}>
		<WorkbenchPanes mode="import" bind:filtersOpen bind:inspectorOpen bind:lowerOpen={selectionOpen} initialLowerHeight={88} minimumLowerHeight={64} maximumLowerHeight={112}>
			{#snippet filters()}
				<WorkspaceRail title="Import workspace" onclose={() => filtersOpen = false}>
					<section class="rail-section"><h3>Browser</h3><div class="rail-roots"><button class:chosen={importView === 'assets'} type="button" onclick={() => { importView = 'assets'; void goto(appPath(`/projects/${encodeURIComponent(workspace.project?.project_key ?? '')}/import`)); }}>Assets</button><a href={appPath(`/projects/${encodeURIComponent(workspace.project?.project_key ?? '')}/import/collections`)}>Collections</a></div></section>
					{#if mayRegister}<section class="rail-section"><h3>Add</h3><div class="rail-roots"><button class:chosen={importView === 'sources'} type="button" disabled={batchBusy} onclick={() => { importView = 'sources'; registrationPreviewOpen = false; void goto(appPath(`/projects/${encodeURIComponent(workspace.project?.project_key ?? '')}/import?view=sources`)); }}>Add raw sources</button><a href={appPath(`/projects/${encodeURIComponent(workspace.project?.project_key ?? '')}/import/archive`)}>Import Image Archive</a></div></section>{/if}
					{#if importView === 'assets'}<section class="rail-section"><h3>Scope</h3><label>Search registered assets <input aria-label="Search registered assets" bind:value={registeredSearch} placeholder="Filename, collection, or UUID" /></label><label class="archive-toggle"><input type="checkbox" bind:checked={showArchivedAssets} /> Show archived assets</label></section>
					{:else}{#if browser?.roots.length}<section class="rail-section"><h3>Locations</h3><div class="rail-roots">{#each browser.roots as root}<button class:chosen={browser.directory === root.path} type="button" onclick={() => void browse(root.path)}>{root.label}</button>{/each}</div></section>{/if}<section class="rail-section"><h3>Folder</h3>{#if browser?.directory}<code class="rail-path" title={browser.directory}>{shortPath(browser.directory)}</code>{#if browser.parent_directory}<button class="quiet rail-action" type="button" onclick={() => void browse(browser?.parent_directory ?? undefined)}>Up one folder</button>{/if}{:else}<p>Choose a location to browse.</p>{/if}</section>{/if}
				</WorkspaceRail>
			{/snippet}
			{#snippet lower()}
		<section class="selection-summary" aria-label="Import queue summary">
					<div><strong>{selectedPaths.length} {selectedPaths.length === 1 ? 'path' : 'paths'} queued</strong></div>
					<div><button type="button" disabled={!selectedPaths.length} onclick={() => { registrationPreviewOpen = !registrationPreviewOpen; if (registrationPreviewOpen) inspectorOpen = false; else batchBusy = false; }}>{registrationPreviewOpen ? 'Back to sources' : 'Review import queue'}</button><button class="quiet" type="button" disabled={!selectedPaths.length || batchBusy} onclick={() => { storeSelection([]); }}>Clear</button></div>
				</section>
			{/snippet}
			{#snippet inspector()}
				<section class="inspector" aria-label={importView === 'assets' ? 'Registered asset details' : 'Source registration'}>
					<div class="section-heading"><h2>{importView === 'assets' ? 'Registered asset' : 'Registration'}</h2><button class="quiet" type="button" aria-label="Close inspector" onclick={() => inspectorOpen = false}>×</button></div>
					{#if importView === 'assets'}
						{#if assetDetailLoading}<p class="state">Loading registered asset…</p>{:else if focusedAsset}<dl><div><dt>Filename</dt><dd>{focusedAsset.filename}</dd></div><div><dt>Type</dt><dd>{focusedAsset.kind}</dd></div><div><dt>Source</dt><dd><code>{focusedAsset.path}</code></dd></div><div title="Source media count reported during registration; decoding may yield a different count."><dt>Source frames</dt><dd>{focusedAsset.media_count.toLocaleString()}</dd></div><div title="Frames extracted into the project during processing."><dt>Stored frames</dt><dd>{focusedAsset.frame_count.toLocaleString()}</dd></div><div><dt>Collections</dt><dd>{focusedAsset.collections.join(', ') || 'None'}</dd></div><div><dt>Scan source</dt><dd>{focusedAsset.scan_mode ?? 'Unspecified'}{focusedAsset.line_scan_axis ? ` (${focusedAsset.line_scan_axis})` : ''} · {formatSourcePolarity(focusedAsset.source_foreground_polarity)}</dd></div></dl>{#if correctionReplacementAssetId === focusedAsset.id || focusedAsset.supersedes_asset_id}<p class="state">This registration corrects acquisition facts while preserving the prior scientific history.</p><a class="quiet" href={appPath(`/projects/${encodeURIComponent(workspace.project?.project_key ?? '')}/explorer?asset_id=${encodeURIComponent(focusedAsset.id)}`)}>Open in Explorer</a>{/if}{#if focusedAsset.archived && !focusedAsset.restorable}<p class="state">This registration was superseded to preserve history and cannot be restored.</p>{#if focusedAsset.superseded_by_asset_id}<a class="quiet" href={appPath(`/projects/${encodeURIComponent(workspace.project?.project_key ?? '')}/explorer?asset_id=${encodeURIComponent(focusedAsset.superseded_by_asset_id)}`)}>Open corrected source in Explorer</a>{/if}{/if}{#if assetMutationError}<p class="error" role="alert">{assetMutationError}</p>{/if}{#if mayRegister}<div class="inspector-actions">{#if focusedAsset.archived}{#if focusedAsset.restorable !== false}<button class="quiet" type="button" disabled={assetMutationPending} onclick={() => void restoreRegisteredAsset()}>Restore asset</button>{/if}{:else}<button class="quiet" type="button" onclick={() => openEdit(focusedAsset!)}>Edit registration</button><button class="danger" type="button" disabled={!focusedAsset.removable} title={focusedAsset.blocking_reason ?? undefined} onclick={() => openRemove(focusedAsset!)}>{focusedAsset.removal_action === 'archive' ? 'Archive asset' : 'Remove registration'}</button>{/if}</div>{#if !focusedAsset.removable && !focusedAsset.archived}<p class="state">{focusedAsset.blocking_reason ?? 'This registered asset cannot be removed.'}</p>{/if}{/if}{:else}<p class="state">Choose a registered asset to inspect, edit, remove, or restore its registration.</p>{/if}
					{:else}
					<p class="state">Use Add to configure a file or folder, then review the import queue before registering.</p>
					{#if selectedPaths.length}<button class="quiet" type="button" onclick={() => { registrationPreviewOpen = true; inspectorOpen = false; }}>Review import queue</button>{/if}
					{/if}
				</section>
			{/snippet}
			<section class="source-browser" aria-labelledby="source-title">
				<header class="section-heading">
					<div class="title-row"><h1 id="source-title">{importView === 'assets' ? 'Registered assets' : 'Import sources'}</h1>{#if importView === 'sources'}<HelpChip topic="imports-and-collections" label="Help with importing sources" />{/if}</div>
					<div class="pane-actions">
						{#if !registrationPreviewOpen || importView === 'assets'}
						{#if importView === 'sources'}<span>{selectedPaths.length} queued{hiddenSelected ? ` · ${hiddenSelected} outside this folder` : ''}</span>{:else}<span>{registeredAssets.length} loaded · {registeredMatchingCount} matching</span>{/if}
						{#if !filtersOpen}<button class="quiet" type="button" onclick={() => filtersOpen = true}>Open sidebar</button>{/if}
						{#if importView === 'sources' && !selectionOpen && selectedPaths.length}<button class="quiet" type="button" onclick={() => selectionOpen = true}>Open import queue</button>{/if}
						{#if importView === 'assets'}<label class="view-mode">View <select aria-label="Asset view" bind:value={assetBrowseMode}><option value="list">List</option><option value="gallery">Gallery</option><option value="filmstrip">Filmstrip</option></select></label>{/if}
						<button class="quiet" type="button" disabled={importView === 'sources' ? browserLoading : registeredLoading} onclick={() => importView === 'sources' ? void browse(browser?.directory ?? undefined) : void loadRegisteredAssets(true)}>Refresh</button>
						{#if !inspectorOpen && importView === 'assets'}<button class="quiet" type="button" onclick={() => inspectorOpen = true}>Open inspector</button>{/if}
						{/if}
					</div>
				</header>
				{#if importView === 'assets' && (registeredSearch.trim() || showArchivedAssets)}<div class="active-filter-chips" aria-label="Active import filters">{#if registeredSearch.trim()}<button type="button" onclick={() => registeredSearch = ''}>Search: {registeredSearch.trim()} ×</button>{/if}{#if showArchivedAssets}<button type="button" onclick={() => showArchivedAssets = false}>Archived assets ×</button>{/if}</div>{/if}
				{#if importView === 'sources' && browser?.directory}<div class="active-filter-chips" aria-label="Active import filters"><button type="button" onclick={() => void browse(undefined)}>Folder: {shortPath(browser.directory)} ×</button></div>{/if}
				{#if importView === 'assets'}
					{#if registeredError}<p class="error" role="alert">{registeredError}</p>{/if}
					{#if assetBrowseMode === 'list'}<RegisteredAssetTable assets={registeredAssets} matchingCount={registeredMatchingCount} nextAfterId={registeredNextAfter} loading={registeredLoading} loadingMore={registeredLoadingMore} mayWrite={mayRegister && assetsMutable} archived={showArchivedAssets} serverSorted bind:settings={registeredSettings} bind:selectedIds={registeredSelectedIds} bind:selectionAnchor={registeredSelectionAnchor} onfocus={focusRegisteredAsset} onedit={openEdit} onremove={openRemove} onloadmore={() => void loadRegisteredAssets(false)} />
					{:else if registeredLoading}<p class="state">Loading registered assets…</p>
					{:else if !registeredAssets.length}<p class="state">No registered assets match this scope.</p>
					{:else if assetBrowseMode === 'filmstrip' && focusedAssetSummary}<div class="asset-filmstrip"><SourceAssetFilmstrip assetId={focusedAssetSummary.id} assetFilename={focusedAssetSummary.filename} frameCount={focusedAssetSummary.media?.frame_count ?? null} bind:frameIndex={assetFrameIndex} assets={filmstripAssets} selectedAssetIds={registeredSelectedIds} client={workspace.client} signal={workspace.signal} label="Registered asset filmstrip" onassetfocus={(id) => { const asset = registeredAssets.find((item) => item.id === id); if (asset) focusAssetCard(asset); }} onassettoggle={(id) => { registeredSelectedIds = registeredSelectedIds.includes(id) ? registeredSelectedIds.filter((value) => value !== id) : [...registeredSelectedIds, id]; }} /></div>
					{:else}<div class="asset-gallery" aria-label="Registered asset gallery">{#each registeredAssets as asset (asset.id)}<button type="button" class:focused={asset.id === focusedAsset?.id} class:selected={registeredSelectedIds.includes(asset.id)} onclick={() => focusAssetCard(asset)}><AssetSourceThumbnail assetId={asset.id} client={workspace.client} signal={workspace.signal} maxEdge={256} size={150} alt={asset.filename} /><span>{asset.filename}</span><small>{asset.media?.frame_count?.toLocaleString() ?? '—'} frames</small></button>{/each}</div>{/if}
				{:else if registrationPreviewOpen}
					<ImportSelectionBasket paths={selectedPaths} bind:busy={batchBusy}
						onremove={(path) => storeSelection(selectedPaths.filter((entry) => entry.path !== path))}
						onclear={() => storeSelection([])} onedit={openAddPath} onclose={() => { registrationPreviewOpen = false; batchBusy = false; }} />
				{:else}
				<div class="table-settings">
					<TableControls {columns} bind:settings={table} preferenceKey="import.source-table" {sortOptions} showSort={false} />
				</div>
				{#if browserLoading}<p class="state">Reading configured import locations…</p>{/if}
				{#if browserError}<p class="error" role="alert">{browserError}</p>{/if}
				{#if browser?.directory}
					<div class="browser-path"><nav class="folder-breadcrumbs" aria-label="Source folder" title={browser.directory}>{#each folderBreadcrumbs() as crumb (crumb.path)}<button class="quiet" type="button" aria-label={`Open folder ${crumb.label}`} aria-current={crumb.path === browser.directory ? 'location' : undefined} disabled={crumb.path === browser.directory || browserLoading} onclick={() => void browse(crumb.path)}>{crumb.label}</button><span aria-hidden="true">/</span>{/each}</nav>{#if browser.parent_directory}<button class="quiet" type="button" onclick={() => void browse(browser?.parent_directory ?? undefined)}>Up one folder</button>{/if}<button class="quiet" type="button" disabled={batchBusy || (selectedPaths.length >= importQueueLimit && !selectedIds.has(browser.directory))} onclick={() => openAddPath({ path: browser?.directory ?? '', name: browser?.directory?.split('/').filter(Boolean).at(-1) ?? 'folder', is_directory: true })}>Add this folder</button></div>
					{#if !browser.entries.length && !browserLoading}<p class="state">No visible sources or folders are available here.</p>{/if}
				{/if}
				{#if browser?.entries.length}
					<p class="selection-help">Expand folders to browse. Use Add to configure a path for import.</p>
					<div class="source-table-wrap">
					<table class="source-table" aria-label="Import source table">
						<thead><tr>{#each table.columns as id (id)}<th scope="col" aria-sort={sortOptions.some((option) => option.id === id) ? (table.sort === id ? (table.direction === 'asc' ? 'ascending' : 'descending') : 'none') : undefined}>{#if sortOptions.some((option) => option.id === id)}<TableSortButton label={columns.find((column) => column.id === id)?.label ?? id} column={id} sort={table.sort} direction={table.direction} onsort={sortColumn} />{:else}{columns.find((column) => column.id === id)?.label}{/if}</th>{/each}<th scope="col">Actions</th></tr></thead>
						<tbody>
						{#each visibleEntries as entry (entry.path)}
							<!-- svelte-ignore a11y_click_events_have_key_events a11y_no_noninteractive_element_interactions (the source button provides keyboard access) -->
							<tr data-focusable-row class:selected={selectedIds.has(entry.path)} class:focused={focusedPath === entry.path} onclick={() => chooseSource(entry.path)}>
								{#each table.columns as id (id)}<td class:numeric={id === 'size'}>
									{#if id === 'name'}<div class="tree-name" style={`--tree-depth:${entry.depth}`}><button class="disclosure" type="button" aria-label={`${entry.expanded ? 'Collapse' : 'Expand'} ${entry.name}`} aria-expanded={entry.is_directory ? entry.expanded : undefined} disabled={!entry.is_directory || expandingDirectories.has(entry.path)} onclick={(event) => { event.stopPropagation(); void toggleDirectory(entry); }}>{entry.is_directory ? (entry.expanded ? '⌄' : '›') : '·'}</button><button class="entry-name" type="button" id={entryId(entry.path)} aria-label={`Source ${entry.name}`} title={entry.path} onkeydown={(event) => entryKey(event, entry)}>{entry.name}</button></div>
									{:else if id === 'type'}{entryType(entry)}
									{:else if id === 'size'}{entry.size_bytes == null ? '—' : formatBytes(entry.size_bytes)}
									{:else if id === 'modified'}{entry.modified_at ? new Date(entry.modified_at).toLocaleString() : '—'}
									{:else if id === 'path'}<code>{entry.path}</code>{/if}
								</td>{/each}
								<td class="entry-actions"><button class="quiet" type="button" aria-label={`${selectedIds.has(entry.path) ? 'Edit' : 'Add'} ${entry.name}`} disabled={batchBusy || (!selectedIds.has(entry.path) && selectedPaths.length >= importQueueLimit)} onclick={(event) => { event.stopPropagation(); openAddPath(entry); }}>{selectedIds.has(entry.path) ? 'Edit' : 'Add'}</button></td>
							</tr>
						{/each}
						</tbody>
					</table></div>
				{/if}
				{#if selectedPaths.length >= importQueueLimit}<p class="state">The import queue holds up to {importQueueLimit} paths. Review or remove queued paths to add more.</p>{/if}
				{#if browser?.truncated}<p class="state">Showing a limited folder listing. Add the folder itself to discover all its supported sources.</p>{/if}
				{/if}
			</section>
		</WorkbenchPanes>
		<dialog bind:this={addPathDialog} aria-labelledby="add-source-title" onclose={() => pendingPath = null}>
			{#if pendingPath}
				<form class="asset-dialog" onsubmit={(event) => { event.preventDefault(); addPath(); }}>
					<header><h2 id="add-source-title">{selectedIds.has(pendingPath.path) ? 'Edit queued path' : 'Add import path'}</h2></header>
					<p><code>{pendingPath.path}</code></p>
					<SourceContextFields bind:value={pathContext} requireExplicitAxis />
					{#if pendingPath.is_directory}<label class="recursive-option"><input type="checkbox" bind:checked={includeSubfolders} /> Include subfolders</label>{/if}
					<div class="dialog-actions">
						<button class="quiet" type="button" onclick={() => addPathDialog?.close()}>Cancel</button>
						<button class="primary" type="submit" disabled={!completeSourceContext(pathContext)}>{selectedIds.has(pendingPath.path) ? 'Save settings' : 'Add to import queue'}</button>
					</div>
				</form>
			{/if}
		</dialog>
		<dialog bind:this={editDialog} aria-labelledby="edit-registered-asset-title" oncancel={preventEditDismiss}>
			<section class="asset-dialog">
				<header><h2 id="edit-registered-asset-title">{correctingAcquisitionFacts ? 'Correct acquisition facts' : 'Edit registration'}</h2><button class="quiet" type="button" disabled={assetMutationPending} onclick={closeEdit}>Close</button></header>
				{#if focusedAsset}
					<p>{focusedAsset.filename}</p>
					{#if correctingAcquisitionFacts}
						<p class="state">This creates a corrected registration, archives the prior registration while preserving its scientific history, and leaves the original source file untouched.</p>
						<SourceContextFields bind:value={editContext} disabled={assetMutationPending} sourceFactsEditable={true} collectionsEditable={false} />
						<label>Correction reason <textarea aria-label="Acquisition correction reason" bind:value={correctionReason} disabled={assetMutationPending} minlength="1" maxlength="500" required></textarea></label>
						<p class="state">{correctionReason.trim().length}/500 characters</p>
					{:else}
						<SourceContextFields bind:value={editContext} disabled={assetMutationPending} sourceFactsEditable={focusedAsset.source_context_editable} collectionsEditable={true} />
						{#if !focusedAsset.source_context_editable}
							<p class="state">Source acquisition facts are frozen because processing records exist. Collections remain editable.</p>
							<button class="quiet" type="button" disabled={assetMutationPending} onclick={beginAcquisitionCorrection}>Correct acquisition facts</button>
						{/if}
					{/if}
					{#if assetMutationError}<p class="error" role="alert">{assetMutationError}</p>{/if}
					<div class="dialog-actions">
						<button class="quiet" type="button" disabled={assetMutationPending} onclick={closeEdit}>Cancel</button>
						<button class="primary" type="button" disabled={assetMutationPending || (correctingAcquisitionFacts ? (!editContext.scan_mode || !editContext.source_foreground_polarity || (editContext.scan_mode === 'line_scan' && !editContext.line_scan_axis) || !correctionReason.trim() || correctionReason.trim().length > 500) : (focusedAsset.source_context_editable && (!editContext.scan_mode || !editContext.source_foreground_polarity)))} onclick={() => void saveRegisteredAsset()}>{assetMutationPending ? 'Saving…' : (correctingAcquisitionFacts ? 'Create corrected registration' : 'Save registration')}</button>
					</div>
				{/if}
			</section>
		</dialog>
		<dialog bind:this={removeDialog} aria-labelledby="remove-registered-asset-title"><section class="asset-dialog"><header><h2 id="remove-registered-asset-title">{focusedAsset?.removal_action === 'archive' ? 'Archive asset' : 'Remove registration'}</h2><button class="quiet" type="button" onclick={() => removeDialog?.close()}>Close</button></header>{#if focusedAsset}<p>{focusedAsset.removal_action === 'archive' ? 'Archiving removes this asset from active workspace lists while preserving processing and scientific history. It can be restored later. The original source file is never deleted.' : 'Removing this unprocessed registration deletes only its Pelagia registration record. The original source file is never deleted.'}</p><label>Type <strong>{focusedAsset.filename}</strong> to confirm <input aria-label="Confirm registered asset filename" bind:value={removeName} /></label>{#if assetMutationError}<p class="error" role="alert">{assetMutationError}</p>{/if}<div class="dialog-actions"><button class="quiet" type="button" onclick={() => removeDialog?.close()}>Cancel</button><button class="danger" type="button" disabled={assetMutationPending || removeName !== focusedAsset.filename} onclick={() => void removeRegisteredAsset()}>{assetMutationPending ? (focusedAsset.removal_action === 'archive' ? 'Archiving…' : 'Removing…') : (focusedAsset.removal_action === 'archive' ? 'Archive asset' : 'Remove registration')}</button></div>{/if}</section></dialog>
		</FinalizedProcessingGuard>
	{/if}
</section>

<style>
	.import-workbench { height: 100%; min-height: 0; }
	.source-browser { height: 100%; min-height: 0; overflow: auto; display: flex; flex-direction: column; }
	.section-heading, .pane-actions { display: flex; align-items: center; gap: .5rem; }
	.section-heading { justify-content: space-between; }
	.pane-actions { flex-wrap: wrap; justify-content: flex-end; min-width: 0; }
	@media (max-width: 600px) {
		.source-browser > .section-heading { flex-wrap: wrap; row-gap: .4rem; }
		.pane-actions { justify-content: flex-start; }
	}
	header { padding: .5rem .75rem; border-bottom: 1px solid var(--wb-divider); background: var(--wb-surface); }
	h1, h2 { margin: 0; font-size: var(--wb-font-heading); }
	.inspector { padding: .65rem .8rem; }
	.state, .error { margin: .75rem; }
	.inspector .error { margin-inline: 0; }
	.error { color: var(--wb-bad); }
	.quiet { color: var(--wb-accent-strong); background: transparent; border-color: var(--wb-divider-strong); }
	.browser-path { display: flex; align-items: center; flex-wrap: wrap; gap: .45rem; padding: .55rem .75rem; }.title-row { display:flex; align-items:center; gap:.35rem; }
	.active-filter-chips { display: flex; flex-wrap: wrap; gap: .35rem; padding: .35rem .75rem; border-bottom: 1px solid var(--wb-divider); background: var(--wb-surface-subtle); }.active-filter-chips button { max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-height: var(--wb-control-compact); }
	.browser-path { border-bottom: 1px solid var(--wb-divider); }
	.folder-breadcrumbs { flex: 1 1 12rem; min-width: 0; display: flex; align-items: center; gap: .15rem; overflow-x: auto; }.folder-breadcrumbs button { flex: 0 0 auto; white-space: nowrap; }.folder-breadcrumbs button[aria-current] { color: var(--wb-text); font-weight: 700; opacity: 1; }.folder-breadcrumbs span:last-child { display: none; }
	.rail-section { margin-bottom: 1rem; }.rail-section h3 { margin: 0 0 .35rem; font-size: var(--wb-font-caption); text-transform: uppercase; letter-spacing: .05em; color: var(--wb-text-secondary); }.rail-path { display: block; overflow-wrap: anywhere; font-size: var(--wb-font-caption); }.rail-roots { display: grid; gap: .35rem; }.rail-roots :is(button, a) { color: var(--wb-text); border: 1px solid var(--wb-divider-strong); background: var(--wb-surface); text-align: left; text-decoration: none; padding: .35rem .5rem; }.rail-roots button.chosen { color: var(--wb-accent-strong); border-color: var(--wb-accent); background: var(--wb-accent-soft); }.rail-action { margin-top: .45rem; }.archive-toggle { display: flex; align-items: center; gap: .45rem; margin-top: .7rem; }
	.table-settings { display: flex; align-items: center; flex-wrap: wrap; gap: .5rem; padding: .35rem .75rem; border-bottom: 1px solid var(--wb-divider); background: var(--wb-surface); }
	.view-mode { display: inline-flex; align-items: center; gap: .3rem; font-size: var(--wb-font-caption); }.view-mode select { min-height: var(--wb-control-compact); }
	.asset-gallery { display: grid; grid-template-columns: repeat(auto-fill, minmax(10rem, 1fr)); gap: .65rem; padding: .75rem; overflow: auto; }.asset-gallery button { display: grid; gap: .25rem; min-width: 0; padding: .35rem; text-align: left; color: var(--wb-text); background: var(--wb-surface); border: 1px solid var(--wb-divider-strong); }.asset-gallery button.focused { border-color: var(--wb-accent); background: var(--wb-focused-bg); }.asset-gallery button.selected { background: var(--wb-selection-bg); }.asset-gallery :global(.asset-thumb) { width: 100% !important; height: auto !important; aspect-ratio: 1; }.asset-gallery :global(.asset-thumb img) { width: 100%; height: 100%; }.asset-gallery span, .asset-gallery small { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }.asset-gallery small { color: var(--wb-text-secondary); }.asset-filmstrip { min-height: 0; flex: 1; padding: .65rem; }
	.selection-help { margin: .4rem .75rem; font-size: var(--wb-font-caption); color: var(--wb-text-secondary); }
	.source-table-wrap { min-height: 0; flex: 1; overflow: auto; }
	.source-table { width: 100%; border-collapse: collapse; font-size: var(--wb-font-small); }
	th { position: sticky; top: 0; z-index: 1; background: var(--wb-surface-raised); text-align: left; color: var(--wb-text-secondary); }
	th, td { padding: .35rem .6rem; border-bottom: 1px solid var(--wb-divider); white-space: nowrap; }
	td code { display: block; max-width: 28rem; overflow: hidden; text-overflow: ellipsis; }
	.numeric { text-align: right; font-variant-numeric: tabular-nums; }
	.entry-name { color: inherit; border: 0; background: transparent; text-align: left; padding: .2rem 0; min-height: var(--wb-control-compact); }
	.entry-name { display: flex; align-items: center; gap: .5rem; }
	.tree-name { display: flex; align-items: center; gap: .2rem; padding-left: calc(var(--tree-depth) * 1.2rem); }.disclosure { width: 1.2rem; min-width: 1.2rem; min-height: var(--wb-control-compact); padding: 0; border: 0; background: transparent; color: var(--wb-accent-strong); }.disclosure:disabled { color: var(--wb-text-muted); opacity: 1; }
	.entry-actions button { min-height: var(--wb-control-compact); padding: .2rem .4rem; margin-right: .3rem; }
	tbody tr { cursor: pointer; } tbody tr:hover { background: var(--wb-surface-subtle); }
	tbody tr.focused { background: var(--wb-focused-bg); } tbody tr.selected { background: var(--wb-selection-bg); }
	.selection-summary { height: 100%; box-sizing: border-box; display: flex; align-items: center; justify-content: space-between; gap: .75rem; padding: .5rem .75rem; }.selection-summary > div { display: flex; align-items: center; flex-wrap: wrap; gap: .5rem; }.selection-summary button { min-height: var(--wb-control-compact); }
	dl { display: grid; gap: .45rem; }
	dl div { display: grid; grid-template-columns: 4.75rem minmax(0, 1fr); gap: .5rem; }
	dt { color: var(--wb-text-secondary); }
	dd { margin: 0; overflow-wrap: anywhere; }
	code { font-size: .82em; }
	.inspector-actions, .dialog-actions { display: flex; flex-wrap: wrap; gap: .5rem; margin-top: 1rem; }.danger { color: var(--wb-bad); background: transparent; border-color: var(--wb-divider-strong); }.asset-dialog { width: min(34rem, calc(100vw - 2rem)); padding: 0; border: 1px solid var(--wb-divider-strong); background: var(--wb-surface-raised); color: var(--wb-text); }.asset-dialog > :not(header) { margin-inline: 1rem; }.asset-dialog label { display: grid; gap: .35rem; }.asset-dialog input { width: 100%; }.asset-dialog .dialog-actions { margin-bottom: 1rem; justify-content: flex-end; }

 dialog { padding: 0; width: min(34rem, calc(100vw - 2rem)); max-height: calc(100dvh - 2rem); overflow: auto; border: 1px solid var(--wb-divider); border-radius: var(--wb-radius-overlay); background: var(--wb-surface); color: var(--wb-text); }
 dialog::backdrop { background: rgb(12 25 29 / .45); }
 .asset-dialog { width: 100%; box-sizing: border-box; border: 0; overflow-wrap: anywhere; background: var(--wb-surface); }
 .asset-dialog header { display: flex; align-items: center; justify-content: space-between; gap: .5rem; padding: .75rem; }
 .asset-dialog h2 { margin: 0; }
 .asset-dialog .recursive-option { display: flex; align-items: center; }
 .asset-dialog .recursive-option input { width: auto; }
 .asset-dialog :global(fieldset) { min-inline-size: 0; max-width: 100%; box-sizing: border-box; }
 .asset-dialog :global(input), .asset-dialog :global(select) { max-width: 100%; box-sizing: border-box; }
</style>
