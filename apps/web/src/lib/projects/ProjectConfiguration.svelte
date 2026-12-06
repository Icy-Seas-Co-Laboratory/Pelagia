<script lang="ts">
	import { onDestroy, tick, untrack } from 'svelte';
	import { getWorkspace } from '#lib/workspace.svelte';
	import VocabularyManager from '../review/VocabularyManager.svelte';
	import HelpChip from '../help/HelpChip.svelte';

	type Section = 'vocabulary' | 'collections' | 'storage' | 'postprocessing';
	type Collection = { id: string; name: string; asset_count?: number; source_frame_count?: number; roi_count?: number };
	type StorageSettings = { configured?: Record<string, unknown>; effective?: Record<string, unknown> };
	type CodecCapabilities = { supported?: { image_encodings?: unknown; image_storage_policy?: { allowed_encodings?: unknown }; image_codec_availability?: unknown } };
	type Draft = { frame_encoding: string; frame_quality: string; small_roi_encoding: string; large_roi_encoding: string; large_roi_min_pixels: string; roi_quality: string; mask_encoding: string };
	type PostprocessingSettings = { project_id: string; configured: { pca_sample_count?: number; neighbors?: number; seed?: number }; effective: { dimensions: number; pca_sample_count: number; neighbors: number; seed: number } };
	type PostprocessingDraft = { pca_sample_count: string; neighbors: string; seed: string };

	let { open = false, section = 'vocabulary', onclose }: { open?: boolean; section?: Section; onclose?: () => void } = $props();
	const workspace = getWorkspace();
	let dialog = $state<HTMLDialogElement>();
	let active = $state<Section>('vocabulary');
	let scopeKey = $state('');
	let request: AbortController | null = null;
	let collectionOperation: AbortController | null = null;
	let storageOperation: AbortController | null = null;
	let postprocessingOperation: AbortController | null = null;
	let dirtyProjectId = $state<string | null>(null);
	let collections = $state<Collection[]>([]);
	let nextAfterName = $state<string | null>(null);
	let nextAfterId = $state<string | null>(null);
	let collectionsLoading = $state(false);
	let collectionName = $state('');
	let collectionBusy = $state(false);
	let collectionError = $state('');
	let storage = $state<StorageSettings | null>(null);
	let storageLoading = $state(false);
	let storageBusy = $state(false);
	let storageError = $state('');
	let storageStatus = $state('');
	let encodings = $state<string[]>([]);
	let draft = $state<Draft>({ frame_encoding: '', frame_quality: '', small_roi_encoding: '', large_roi_encoding: '', large_roi_min_pixels: '', roi_quality: '', mask_encoding: '' });
	let postprocessing = $state<PostprocessingSettings | null>(null);
	let postprocessingLoading = $state(false), postprocessingBusy = $state(false), postprocessingError = $state(''), postprocessingStatus = $state('');
	let postprocessingDraft = $state<PostprocessingDraft>({ pca_sample_count: '10000', neighbors: '15', seed: '42' });
	const project = $derived(workspace.project);
	const mayManage = $derived(workspace.canManageProject || workspace.canAdminSystem);
	const mayEditCollections = $derived(['editor', 'manager', 'admin'].includes(project?.role ?? '') || workspace.canAdminSystem);
	const maskEncodings = $derived(encodings.filter((item) => ['zstd', 'png', 'raw'].includes(item)));

	function record(value: unknown): Record<string, unknown> { return value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : {}; }
	function str(value: unknown): string { return typeof value === 'string' ? value : ''; }
	function num(value: unknown): string { return typeof value === 'number' ? String(value) : ''; }
	function effectiveDraft(value: StorageSettings | null): Draft {
		const effective = record(value?.effective), frame = record(effective.frame), roi = record(effective.roi);
		return { frame_encoding: str(frame.encoding), frame_quality: num(frame.quality), small_roi_encoding: str(roi.small_encoding), large_roi_encoding: str(roi.large_encoding), large_roi_min_pixels: num(roi.large_min_pixels), roi_quality: num(roi.quality), mask_encoding: str(roi.mask_encoding) };
	}
	function effectivePostprocessingDraft(value: PostprocessingSettings | null): PostprocessingDraft {
		const effective = value?.effective;
		return { pca_sample_count: String(effective?.pca_sample_count ?? 10000), neighbors: String(effective?.neighbors ?? 15), seed: String(effective?.seed ?? 42) };
	}
	function codecOptions(current: string, masks = false): string[] {
		const permitted = masks ? maskEncodings : encodings;
		return current && !permitted.includes(current) ? [current, ...permitted] : permitted;
	}
	function unavailable(codec: string): boolean { return !encodings.includes(codec); }
	function codecDisabled(codec: string, masks = false): boolean { return unavailable(codec) || (masks && !['zstd', 'png', 'raw'].includes(codec)); }
	function source(field: keyof Draft): string {
		const origin = str(record(record(storage?.effective).sources)[field]); return origin === 'project' ? 'Project override' : origin === 'legacy-project' ? 'Project override (legacy)' : 'System default';
	}
	function cancelLoad(): void { request?.abort(); request = null; collectionsLoading = false; storageLoading = false; postprocessingLoading = false; }
	function stop(): void { cancelLoad(); collectionOperation?.abort(); collectionOperation = null; storageOperation?.abort(); storageOperation = null; postprocessingOperation?.abort(); postprocessingOperation = null; collectionBusy = false; storageBusy = false; postprocessingBusy = false; }
	onDestroy(stop);
	function markDirty(): void { if (project) dirtyProjectId = project.id; }
	function close(): void { if (dialog?.open) dialog.close(); }
	function selectSection(next: Section): void {
		if (next !== active) cancelLoad();
		active = next;
		if (next === 'collections') void loadCollections();
		if (next === 'storage') void loadStorage();
		if (next === 'postprocessing') void loadPostprocessing();
	}
	function finished(): void {
		const changedProjectId = dirtyProjectId;
		stop(); collectionName = ''; dirtyProjectId = null; onclose?.();
		if (changedProjectId) window.dispatchEvent(new CustomEvent('pelagia:project-configuration-changed', { detail: { projectId: changedProjectId } }));
	}

	async function loadCollections(reset = true): Promise<void> {
		const client = workspace.client;
		if (!client || !project || collectionsLoading) return;
		cancelLoad(); request = new AbortController(); const signal = AbortSignal.any([workspace.signal, request.signal]);
		collectionsLoading = true; collectionError = '';
		try {
			const params = new URLSearchParams({ limit: '50' });
			if (!reset && nextAfterName && nextAfterId) { params.set('after_name', nextAfterName); params.set('after_id', nextAfterId); }
			const result = await client.request<{ collections: Collection[]; next_after_name: string | null; next_after_id: string | null }>(`/v2/collections?${params}`, { signal });
			if (!signal.aborted) { collections = reset ? result.collections : [...collections, ...result.collections]; nextAfterName = result.next_after_name; nextAfterId = result.next_after_id; }
		} catch (reason) { if (!signal.aborted) collectionError = reason instanceof Error ? reason.message : 'Collections are unavailable.'; }
		finally { if (!signal.aborted) collectionsLoading = false; }
	}
	async function createCollection(): Promise<void> {
		const client = workspace.client, activeProject = project, name = collectionName.trim();
		if (!client || !name || !mayEditCollections || collectionBusy) return;
		const operation = new AbortController(); collectionOperation = operation;
		const signal = AbortSignal.any([workspace.signal, operation.signal]);
		collectionBusy = true; collectionError = '';
		try {
			await client.request('/v2/collections', { method: 'POST', signal, body: JSON.stringify({ name }) });
			if (signal.aborted || client !== workspace.client || activeProject?.id !== workspace.project?.id) return;
			collectionName = ''; markDirty(); await loadCollections(true);
		} catch (reason) { if (!signal.aborted && client === workspace.client && activeProject?.id === workspace.project?.id) collectionError = reason instanceof Error ? reason.message : 'Collection could not be created.'; }
		finally { if (collectionOperation === operation) { collectionOperation = null; collectionBusy = false; } }
	}
	function submitCollection(event: SubmitEvent): void { event.preventDefault(); void createCollection(); }
	async function loadStorage(): Promise<void> {
		const client = workspace.client; const activeProject = project;
		if (!client || !activeProject || storageLoading) return;
		cancelLoad(); request = new AbortController(); const signal = AbortSignal.any([workspace.signal, request.signal]);
		storageLoading = true; storageError = '';
		try {
			const [settings, capabilities] = await Promise.all([
				client.request<StorageSettings>('/v2/project-settings/storage', { signal }),
				client.request<CodecCapabilities>('/system/capabilities', { signal }).catch((): CodecCapabilities => ({}))
			]);
			if (!signal.aborted) { storage = settings; draft = effectiveDraft(settings); const supported = capabilities.supported; const allowed = Array.isArray(supported?.image_storage_policy?.allowed_encodings) ? supported.image_storage_policy.allowed_encodings : supported?.image_encodings; const availability = record(supported?.image_codec_availability); encodings = Array.isArray(allowed) ? allowed.filter((value): value is string => typeof value === 'string' && availability[value] === true) : []; }
		} catch (reason) { if (!signal.aborted) storageError = reason instanceof Error ? reason.message : 'Storage settings are unavailable.'; }
		finally { if (!signal.aborted) storageLoading = false; }
	}
	async function saveStorage(): Promise<void> {
		const client = workspace.client; const activeProject = project;
		if (!client || !activeProject || !mayManage || storageBusy) return;
		const operation = new AbortController(); storageOperation = operation;
		const signal = AbortSignal.any([workspace.signal, operation.signal]);
		const integer = (value: string, label: string, min: number, max = Number.MAX_SAFE_INTEGER): number => { const parsed = Number(value); if (!Number.isInteger(parsed) || parsed < min || parsed > max) throw new Error(`${label} must be a whole number from ${min} to ${max}.`); return parsed; };
		try {
			const body = { frame_encoding: draft.frame_encoding, frame_quality: integer(draft.frame_quality, 'Frame quality', 0, 100), small_roi_encoding: draft.small_roi_encoding, large_roi_encoding: draft.large_roi_encoding, large_roi_min_pixels: integer(draft.large_roi_min_pixels, 'Large ROI cutoff', 1), roi_quality: integer(draft.roi_quality, 'ROI quality', 0, 100), mask_encoding: draft.mask_encoding };
			storageBusy = true; storageError = ''; storageStatus = '';
			const response = await client.request<StorageSettings>(`/projects/${encodeURIComponent(activeProject.id || activeProject.project_key)}/storage-settings`, { method: 'PATCH', signal, body: JSON.stringify(body) });
			if (signal.aborted || client !== workspace.client || activeProject.id !== workspace.project?.id) return;
			storage = response; draft = effectiveDraft(response); storageStatus = 'Storage policy saved for newly created products.'; markDirty();
		} catch (reason) { if (!signal.aborted && client === workspace.client && activeProject.id === workspace.project?.id) storageError = reason instanceof Error ? reason.message : 'Storage policy could not be saved.'; }
		finally { if (storageOperation === operation) { storageOperation = null; storageBusy = false; } }
	}
	async function loadPostprocessing(): Promise<void> {
		const client = workspace.client, activeProject = project;
		if (!client || !activeProject || postprocessingLoading) return;
		cancelLoad(); request = new AbortController(); const signal = AbortSignal.any([workspace.signal, request.signal]);
		postprocessingLoading = true; postprocessingError = ''; postprocessingStatus = '';
		try {
			const result = await client.request<PostprocessingSettings>('/v2/project-settings/postprocessing', { signal });
			if (!signal.aborted && client === workspace.client && activeProject.id === workspace.project?.id) { postprocessing = result; postprocessingDraft = effectivePostprocessingDraft(result); }
		} catch (reason) { if (!signal.aborted) postprocessingError = reason instanceof Error ? reason.message : 'Postprocessing settings are unavailable.'; }
		finally { if (!signal.aborted) postprocessingLoading = false; }
	}
	async function savePostprocessing(): Promise<void> {
		const client = workspace.client, activeProject = project;
		if (!client || !activeProject || !mayManage || postprocessingBusy) return;
		const integer = (value: string, label: string, min: number, max = Number.MAX_SAFE_INTEGER): number => { const parsed = Number(value); if (!Number.isInteger(parsed) || parsed < min || parsed > max) throw new Error(`${label} must be a whole number from ${min} to ${max}.`); return parsed; };
		const operation = new AbortController(); postprocessingOperation = operation;
		const signal = AbortSignal.any([workspace.signal, operation.signal]);
		try {
			postprocessingBusy = true; postprocessingError = ''; postprocessingStatus = '';
		const body = { pca_sample_count: integer(postprocessingDraft.pca_sample_count, 'Sample size', 33, 1000000), neighbors: integer(postprocessingDraft.neighbors, 'Neighbors', 1, 1024), seed: integer(postprocessingDraft.seed, 'Seed', 0, 2147483647) };
			const result = await client.request<PostprocessingSettings>('/v2/project-settings/postprocessing', { method: 'PATCH', signal, body: JSON.stringify(body) });
			if (signal.aborted || client !== workspace.client || activeProject.id !== workspace.project?.id) return;
			postprocessing = result; postprocessingDraft = effectivePostprocessingDraft(result); postprocessingStatus = 'Postprocessing settings saved.'; markDirty();
		} catch (reason) { if (!signal.aborted && client === workspace.client && activeProject.id === workspace.project?.id) postprocessingError = reason instanceof Error ? reason.message : 'Postprocessing settings could not be saved.'; }
		finally { if (postprocessingOperation === operation) { postprocessingOperation = null; postprocessingBusy = false; } }
	}

	$effect(() => {
		const desired = section, visible = open;
		let cancelled = false;
		untrack(() => {
			active = desired;
			if (visible) {
				void tick().then(() => { if (!cancelled && dialog && !dialog.open) dialog.showModal(); });
				if (desired === 'collections') void loadCollections();
				if (desired === 'storage') void loadStorage();
				if (desired === 'postprocessing') void loadPostprocessing();
			} else if (dialog?.open) dialog.close();
		});
		return () => { cancelled = true; };
	});
	$effect(() => {
		const next = project ? `${workspace.server}:${project.id}` : '';
		if (scopeKey && scopeKey !== next) { stop(); collections = []; nextAfterName = null; nextAfterId = null; storage = null; postprocessing = null; storageStatus = ''; postprocessingStatus = ''; collectionError = ''; storageError = ''; postprocessingError = ''; if (dialog?.open) dialog.close(); }
		scopeKey = next;
	});
</script>

<dialog bind:this={dialog} class="project-configuration" aria-labelledby="project-configuration-title" onclose={finished}>
	<section>
		<header><div><h2 id="project-configuration-title">{project?.project_name ?? 'Project'} settings</h2><HelpChip topic="project-configuration" /></div><button type="button" class="quiet" aria-label="Close project configuration" onclick={close}>Close</button></header>
		<nav aria-label="Project configuration sections"><button class:active={active === 'vocabulary'} type="button" onclick={() => selectSection('vocabulary')}>Vocabulary</button><button class:active={active === 'collections'} type="button" onclick={() => selectSection('collections')}>Collections</button><button class:active={active === 'storage'} type="button" onclick={() => selectSection('storage')}>Storage codecs</button><button class:active={active === 'postprocessing'} type="button" onclick={() => selectSection('postprocessing')}>Postprocessing</button></nav>
		<div class="content">
			{#if open}
			{#if active === 'vocabulary'}<VocabularyManager embedded onchanged={markDirty} />
			{:else if active === 'collections'}
				<section class="catalog" aria-label="Collection catalog"><div class="topic-title"><h3>Collections</h3><HelpChip topic="imports-and-collections" /></div>{#if collectionError}<p class="error" role="alert">{collectionError}</p>{/if}
					{#if mayEditCollections}<form onsubmit={submitCollection}><label>New empty collection<input required maxlength="160" bind:value={collectionName} disabled={collectionBusy} /></label><button class="primary" disabled={collectionBusy}>{collectionBusy ? 'Creating…' : 'Create collection'}</button></form>{:else}<p class="notice">An editor, manager, or administrator can create collections.</p>{/if}
					<div class="collection-list">{#each collections as item (item.id)}<article><strong>{item.name}</strong><span>{item.asset_count ?? 0} source assets · {item.source_frame_count ?? 0} frames · {item.roi_count ?? 0} ROIs</span></article>{:else}<p>{collectionsLoading ? '' : 'No collections in this project.'}</p>{/each}</div>{#if collectionsLoading}<p role="status">Loading collections…</p>{/if}{#if nextAfterId}<button type="button" disabled={collectionsLoading} onclick={() => void loadCollections(false)}>Load more</button>{/if}</section>
			{:else if active === 'storage'}
				<section class="storage" aria-label="Storage codecs"><div class="topic-title"><h3>Storage codecs</h3><HelpChip topic="storage-codecs" /></div><p>Applies to new results. Existing images keep their recorded codecs.</p>{#if storageError}<p class="error" role="alert">{storageError}</p>{/if}{#if storageStatus}<p role="status">{storageStatus}</p>{/if}
					{#if storageLoading}<p role="status">Loading storage policy…</p>{:else if storage}<form onsubmit={(event) => { event.preventDefault(); void saveStorage(); }}><div class="storage-grid">
						<label>Frame codec <small>{source('frame_encoding')}</small><select aria-label="Frame codec" bind:value={draft.frame_encoding} disabled={!mayManage || storageBusy}>{#each codecOptions(draft.frame_encoding) as value}<option value={value} disabled={unavailable(value)}>{value.toUpperCase()}{unavailable(value) ? ' (unavailable)' : ''}</option>{/each}</select></label><label>Frame quality <small>{source('frame_quality')}</small><input aria-label="Frame quality" type="number" min="0" max="100" step="1" bind:value={draft.frame_quality} disabled={!mayManage || storageBusy} /></label>
						<label>Small ROI codec <small>{source('small_roi_encoding')}</small><select aria-label="Small ROI codec" bind:value={draft.small_roi_encoding} disabled={!mayManage || storageBusy}>{#each codecOptions(draft.small_roi_encoding) as value}<option value={value} disabled={unavailable(value)}>{value.toUpperCase()}{unavailable(value) ? ' (unavailable)' : ''}</option>{/each}</select></label><label>Large ROI codec <small>{source('large_roi_encoding')}</small><select aria-label="Large ROI codec" bind:value={draft.large_roi_encoding} disabled={!mayManage || storageBusy}>{#each codecOptions(draft.large_roi_encoding) as value}<option value={value} disabled={unavailable(value)}>{value.toUpperCase()}{unavailable(value) ? ' (unavailable)' : ''}</option>{/each}</select></label>
						<label>Large ROI cutoff (px²) <small>{source('large_roi_min_pixels')}</small><input aria-label="Large ROI cutoff" type="number" min="1" step="1" bind:value={draft.large_roi_min_pixels} disabled={!mayManage || storageBusy} /></label><label>ROI quality <small>{source('roi_quality')}</small><input aria-label="ROI quality" type="number" min="0" max="100" step="1" bind:value={draft.roi_quality} disabled={!mayManage || storageBusy} /></label>
						<label>Mask codec <small>{source('mask_encoding')} · lossless only</small><select aria-label="Mask codec" bind:value={draft.mask_encoding} disabled={!mayManage || storageBusy}>{#each codecOptions(draft.mask_encoding, true) as value}<option value={value} disabled={codecDisabled(value, true)}>{value.toUpperCase()}{codecDisabled(value, true) ? ' (unavailable)' : ''}</option>{/each}</select></label>
					</div>{#if mayManage}<div class="actions"><button class="primary" disabled={storageBusy || !encodings.length}>{storageBusy ? 'Saving…' : 'Save overrides'}</button><button type="button" class="secondary" disabled={storageBusy} onclick={() => draft = effectiveDraft(storage)}>Discard draft</button></div>{:else}<p class="notice">A project manager can change codec defaults.</p>{/if}
					</form>{/if}</section>
			{:else}
				<section class="postprocessing" aria-label="Postprocessing settings"><div class="topic-title"><h3>Postprocessing</h3><HelpChip topic="project-finalization" /></div>{#if postprocessingError}<p class="error" role="alert">{postprocessingError}</p>{/if}{#if postprocessingStatus}<p role="status">{postprocessingStatus}</p>{/if}
					{#if postprocessingLoading}<p role="status">Loading postprocessing settings…</p>{:else if postprocessing}<form onsubmit={(event) => { event.preventDefault(); void savePostprocessing(); }}><div class="storage-grid">
						<label>Projection dimensions <input aria-label="Projection dimensions" value={postprocessing.effective.dimensions} readonly /></label><label>PCA fitting sample (ROIs) <input aria-label="Postprocessing sample size" type="number" min="33" max="1000000" step="1" bind:value={postprocessingDraft.pca_sample_count} disabled={!mayManage || postprocessingBusy} /></label>
						<label title="Euclidean · 32-D projection; approximate neighbors for large cohorts.">Neighbors per ROI <input aria-label="Postprocessing neighbors" type="number" min="1" max="1024" step="1" bind:value={postprocessingDraft.neighbors} disabled={!mayManage || postprocessingBusy} /></label><label>Random seed <input aria-label="Postprocessing seed" type="number" min="0" max="2147483647" step="1" bind:value={postprocessingDraft.seed} disabled={!mayManage || postprocessingBusy} /></label>
					</div>{#if mayManage}<div class="actions"><button class="primary" disabled={postprocessingBusy}>{postprocessingBusy ? 'Saving…' : 'Save postprocessing settings'}</button><button type="button" class="secondary" disabled={postprocessingBusy} onclick={() => postprocessingDraft = effectivePostprocessingDraft(postprocessing)}>Discard draft</button></div>{:else}<p class="notice">A project manager can change postprocessing settings.</p>{/if}</form>{/if}
				</section>
			{/if}
			{/if}
		</div>
	</section>
</dialog>

<style>
	.topic-title,header>div{display:flex;align-items:center;gap:.5rem;flex-wrap:wrap}
	.project-configuration { width: min(100% - 2rem, 68rem); height: min(100% - 2rem, 48rem); max-width: none; max-height: none; padding: 0; color: var(--wb-text); background: var(--wb-surface); border: 1px solid var(--wb-divider-strong); }.project-configuration::backdrop { background: color-mix(in srgb, #000 52%, transparent); }.project-configuration > section { height: 100%; min-width: 0; display: grid; grid-template-columns: minmax(0, 1fr); grid-template-rows: auto auto minmax(0, 1fr); }.project-configuration header { display: flex; justify-content: space-between; gap: 1rem; align-items: start; padding: .8rem 1rem; border-bottom: 1px solid var(--wb-divider); }.project-configuration header > div { min-width: 0; }.project-configuration header > button { flex-shrink: 0; }.project-configuration h2 { overflow-wrap: anywhere; }.project-configuration h2,.project-configuration h3,.project-configuration p { margin: .2rem 0; }small,.catalog > p,.storage > p,.postprocessing > p { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }.project-configuration nav { min-width: 0; display: flex; gap: .25rem; padding: .45rem .7rem; border-bottom: 1px solid var(--wb-divider); overflow-x: auto; }.project-configuration nav button { background: var(--wb-surface-raised); color: var(--wb-text); border: 1px solid var(--wb-divider-strong); }.project-configuration nav button.active { background: var(--wb-accent-soft); color: var(--wb-accent-strong); }.content { min-width: 0; min-height: 0; overflow: auto; }.catalog,.storage,.postprocessing { padding: 1rem; max-width: 54rem; }.catalog form,.actions { display: flex; flex-wrap: wrap; align-items: end; gap: .5rem; margin: .9rem 0; }.catalog label { display: grid; gap: .25rem; flex: 1 1 15rem; }.collection-list { border-top: 1px solid var(--wb-divider); }.collection-list article { display: flex; justify-content: space-between; gap: .75rem; padding: .55rem .1rem; border-bottom: 1px solid var(--wb-divider); }.collection-list strong { min-width: 0; overflow-wrap: anywhere; }.collection-list span { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); text-align: right; }.storage-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .7rem; }.storage :is(input, select), .postprocessing input { min-width: 0; width: 100%; }.storage label, .postprocessing label { min-width: 0; display: grid; gap: .25rem; }.storage small { min-height: 1em; }.error { color: var(--wb-bad); }.notice { color: var(--wb-text-secondary); }.primary { background: var(--wb-accent); color: var(--wb-accent-text, white); }@media (max-width: 700px) { .project-configuration nav { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); overflow: visible; }.project-configuration nav button { min-width: 0; white-space: normal; }.project-configuration { width: 100vw; height: 100dvh; max-height: none; border: 0; }.storage-grid { grid-template-columns: minmax(0, 1fr); }.collection-list article { display: grid; }.collection-list span { text-align: left; } }
</style>
