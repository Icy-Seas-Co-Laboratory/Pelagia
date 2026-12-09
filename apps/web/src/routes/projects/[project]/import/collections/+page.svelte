<script lang="ts">
	import { tick } from 'svelte';
	import { appPath } from '#lib/app-path';
	import { getWorkspace } from '#lib/workspace.svelte';
	import WorkbenchPanes from '../../../../../lib/workbench/WorkbenchPanes.svelte';
	import WorkspaceRail from '../../../../../lib/workbench/WorkspaceRail.svelte';
	import CollectionAssetBrowser from '../../../../../lib/process/CollectionAssetBrowser.svelte';
	import ViewModeControl from '../../../../../lib/workbench/ViewModeControl.svelte';

	const workspace = getWorkspace();
	let filtersOpen = $state(true), inspectorOpen = $state(true);
	type Collection = { id: string; name: string; asset_count: number; source_frame_count?: number | null; source_size_bytes?: number | null; source_duration_seconds?: number | null; source_duration_asset_count?: number | null; roi_count?: number };
	let collections = $state<Collection[]>([]), nextAfterName = $state<string | null>(null), nextAfterId = $state<string | null>(null), error = $state(''), loading = $state(false), loadingMore = $state(false), revision = $state(0);
	let renameInput = $state<HTMLInputElement>(), renameInInspector = $state(false);
	let renameId = $state<string | null>(null), renameValue = $state(''), renameError = $state(''), renameBusy = $state(false);
	let deleteDialog = $state<HTMLDialogElement>(), deleteName = $state(''), deleteError = $state(''), deleteBusy = $state(false);
	let focusedCollectionId = $state<string | null>(null);
	let collectionView = $state<'list' | 'thumbnail' | 'filmstrip'>('thumbnail');
	const focusedCollection = $derived(collections.find((item) => item.id === focusedCollectionId) ?? collections[0] ?? null);
	const mayImport = $derived(['editor', 'manager', 'admin'].includes(workspace.project?.role ?? ''));
	$effect(() => {
		const client = workspace.client; revision; collections = []; error = ''; loading = false;
		if (!client) return;
		const controller = new AbortController(), signal = AbortSignal.any([workspace.signal, controller.signal]);
		loading = true;
		void client.request<{ collections: Collection[]; next_after_name: string | null; next_after_id: string | null }>('/v2/collections?limit=100', { signal })
			.then((value) => { if (!signal.aborted) { collections = value.collections; nextAfterName = value.next_after_name; nextAfterId = value.next_after_id; } })
			.catch((reason) => { if (!signal.aborted) error = reason instanceof Error ? reason.message : 'Collections unavailable.'; })
			.finally(() => { if (!signal.aborted) loading = false; });
		return () => controller.abort();
	});
	async function loadMoreCollections() {
		const client = workspace.client;
		if (!client || !nextAfterName || !nextAfterId || loadingMore) return;
		loadingMore = true;
		try { const value = await client.request<{ collections: Collection[]; next_after_name: string | null; next_after_id: string | null }>(`/v2/collections?limit=100&after_name=${encodeURIComponent(nextAfterName)}&after_id=${encodeURIComponent(nextAfterId)}`, { signal: workspace.signal }); collections = [...collections, ...value.collections]; nextAfterName = value.next_after_name; nextAfterId = value.next_after_id; }
		finally { loadingMore = false; }
	}
	async function beginRename(collection: Collection, inInspector = false): Promise<void> {
		if (renameBusy) return;
		renameInInspector = inInspector;
		renameId = collection.id; renameValue = collection.name; renameError = '';
		await tick();
		renameInput?.focus();
	}
	function cancelRename() { renameId = null; renameValue = ''; renameError = ''; }
	function formatBytes(bytes: number | null | undefined): string {
		if (bytes === null || bytes === undefined) return 'Unavailable';
		if (bytes < 1024) return `${bytes.toLocaleString()} B`;
		if (bytes < 1024 ** 2) return `${(bytes / 1024).toFixed(1)} KiB`;
		if (bytes < 1024 ** 3) return `${(bytes / 1024 ** 2).toFixed(1)} MiB`;
		return `${(bytes / 1024 ** 3).toFixed(2)} GiB`;
	}
	function formatDuration(seconds: number | null | undefined): string {
		if (seconds === null || seconds === undefined || !Number.isFinite(seconds) || seconds <= 0) return 'Unavailable';
		if (seconds < .001) return '<0.001s';
		if (seconds < 60) return `${seconds.toLocaleString(undefined, { maximumFractionDigits: 3 })}s`;
		const rounded = Math.round(seconds);
		const hours = Math.floor(rounded / 3600), minutes = Math.floor((rounded % 3600) / 60), remaining = rounded % 60;
		return hours ? `${hours}h ${minutes}m ${remaining}s` : minutes ? `${minutes}m ${remaining}s` : `${remaining}s`;
	}
	function durationSummary(collection: Collection): string {
		const assets = collection.asset_count ?? 0, known = collection.source_duration_asset_count ?? 0;
		if (!assets) return 'No source assets';
		if (!known) return 'No recorded duration';
		const duration = formatDuration(collection.source_duration_seconds);
		return known === assets ? duration : `${duration} (${known.toLocaleString()} of ${assets.toLocaleString()} assets)`;
	}
	function openDelete(collection: Collection): void { focusedCollectionId = collection.id; deleteName = ''; deleteError = ''; queueMicrotask(() => deleteDialog?.showModal()); }
	async function deleteCollection(): Promise<void> {
		const client = workspace.client, collection = focusedCollection;
		if (!client || !collection || deleteName !== collection.name || deleteBusy) return;
		deleteBusy = true; deleteError = '';
		try {
			await client.request(`/v2/collections/${encodeURIComponent(collection.id)}`, { method: 'DELETE', signal: workspace.signal, body: JSON.stringify({ expected_name: collection.name }) });
			collections = collections.filter((item) => item.id !== collection.id);
			focusedCollectionId = collections[0]?.id ?? null;
			deleteDialog?.close();
		} catch (reason) { deleteError = reason instanceof Error ? reason.message : 'Collection could not be deleted.'; }
		finally { deleteBusy = false; }
	}
	async function commitRename(collection: Collection) {
		const client = workspace.client; const name = renameValue.trim();
		if (!client || !name || name === collection.name || renameBusy) { if (name === collection.name) cancelRename(); return; }
		renameBusy = true; renameError = '';
		try {
			const updated = await client.request<Collection>(`/v2/collections/${encodeURIComponent(collection.id)}`, { method: 'PATCH', signal: workspace.signal, body: JSON.stringify({ name, expected_name: collection.name }) });
			collections = collections.map((item) => item.id === updated.id ? { ...item, ...updated } : item).sort((a, b) => a.name.localeCompare(b.name));
			cancelRename();
		} catch (reason) { renameError = reason instanceof Error ? reason.message : 'Collection could not be renamed.'; }
		finally { renameBusy = false; }
	}
</script>

<svelte:head><title>Collections · Pelagia</title></svelte:head>

{#snippet renameEditor(collection: Collection)}
	<input aria-label={`Rename ${collection.name}`} bind:this={renameInput} bind:value={renameValue} disabled={renameBusy} onkeydown={(event) => { if (event.key === 'Enter') { event.preventDefault(); void commitRename(collection); } else if (event.key === 'Escape') { event.preventDefault(); cancelRename(); } }} onblur={() => void commitRename(collection)} />
	{#if renameError}<small class="error" role="alert">{renameError}</small>{/if}
{/snippet}

<main class="collection-import" aria-label="Collection browser">
	{#if !workspace.client || !workspace.project}
		<p>Sign in and select a project to import an ROI collection.</p>
	{:else}
			<WorkbenchPanes mode="import" bind:filtersOpen bind:inspectorOpen lowerOpen={false}>
				{#snippet filters()}
					<WorkspaceRail title="Import workspace" onclose={() => filtersOpen = false}>
						<section><h3>Browser</h3><nav aria-label="Import views"><a href={appPath(`/projects/${encodeURIComponent(workspace.project!.project_key)}/import`)}>Assets</a><a aria-current="page" href={appPath(`/projects/${encodeURIComponent(workspace.project!.project_key)}/import/collections`)}>Collections</a></nav></section>
						{#if mayImport}<section><h3>Add</h3><nav><a href={appPath(`/projects/${encodeURIComponent(workspace.project!.project_key)}/import?view=sources`)}>Add raw sources</a><a href={appPath(`/projects/${encodeURIComponent(workspace.project!.project_key)}/import/archive`)}>Import Image Archive</a></nav></section>{/if}
					</WorkspaceRail>
				{/snippet}
				{#snippet inspector()}
					<section class="collection-inspector" aria-label="Collection inspector">
						<header><h2>Collection</h2><button class="quiet" type="button" aria-label="Close inspector" onclick={() => inspectorOpen = false}>×</button></header>
						{#if focusedCollection}
							<dl>
								<div><dt>Name</dt><dd>{#if renameInInspector && renameId === focusedCollection.id}{@render renameEditor(focusedCollection)}{:else}{focusedCollection.name}{/if}</dd></div>
								<div><dt>Source assets</dt><dd>{focusedCollection.asset_count.toLocaleString()}</dd></div>
								<div><dt>Total file size</dt><dd>{formatBytes(focusedCollection.source_size_bytes)}</dd></div>
								<div><dt>Total duration</dt><dd>{durationSummary(focusedCollection)}</dd></div>
								<div><dt>Source frames</dt><dd>{focusedCollection.source_frame_count?.toLocaleString() ?? 'Unavailable'}</dd></div>
								<div><dt>ROI members</dt><dd>{focusedCollection.roi_count ?? 0}</dd></div>
							</dl>
							{#if mayImport}<div class="inspector-actions"><button class="quiet" type="button" onclick={() => void beginRename(focusedCollection!, true)}>Edit name</button><button class="danger" type="button" onclick={() => openDelete(focusedCollection!)}>Delete collection tag</button></div>{/if}
							<a href={appPath(`/projects/${encodeURIComponent(workspace.project!.project_key)}/review?collection_id=${encodeURIComponent(focusedCollection.id)}`)}>Open Annotate</a>
						{:else}<p>Select a collection to inspect it.</p>{/if}
					</section>
				{/snippet}
				<section class="content">
					<header><div><h1>Collections</h1><small>{collections.length.toLocaleString()} shown</small></div><div class="header-actions">
						{#if !filtersOpen}<button type="button" onclick={() => filtersOpen = true}>Open sidebar</button>{/if}
						<ViewModeControl label="Collection view" thumbnailLabel="Gallery" bind:value={collectionView} />
						{#if !inspectorOpen}<button type="button" onclick={() => inspectorOpen = true}>Open inspector</button>{/if}
						{#if mayImport}<a class="button" href={appPath(`/projects/${encodeURIComponent(workspace.project!.project_key)}/import/archive`)}>Import image archive</a>{/if}
					</div></header>
					<div class="catalog" class:filmstrip-mode={collectionView === 'filmstrip'}>
						{#if error}<p role="alert">{error}</p><button type="button" onclick={() => revision++}>Retry</button>{/if}
						{#if loading}<p role="status">Loading collections…</p>{:else if !error && !collections.length}<p>No collections yet.</p>{/if}
						<CollectionAssetBrowser {collections} bind:focusedCollectionId view={collectionView} client={workspace.client} signal={workspace.signal}>
							{#snippet name(collection)}
								<div class="collection-name-row">
									{#if !renameInInspector && renameId === collection.id}
										{@render renameEditor(collection)}
									{:else}
										<button class="collection-name" type="button" onclick={() => focusedCollectionId = collection.id}>{collection.name}</button>
										{#if mayImport}<button class="edit quiet" type="button" data-row-control aria-label={`Rename ${collection.name}`} title="Rename collection" onclick={() => void beginRename(collection)}>✎</button>{/if}
									{/if}
								</div>
							{/snippet}
						</CollectionAssetBrowser>
						{#if nextAfterId}<button class="more" type="button" disabled={loadingMore} onclick={() => void loadMoreCollections()}>{loadingMore ? 'Loading…' : 'Load more collections'}</button>{/if}
					</div>
				</section>
			</WorkbenchPanes>
			<dialog bind:this={deleteDialog} aria-labelledby="delete-collection-title" oncancel={(event) => { if (deleteBusy) event.preventDefault(); }} onclose={() => { deleteName = ''; deleteError = ''; }}>
				<section class="delete-dialog"><header><h2 id="delete-collection-title">Delete collection tag</h2><button class="quiet" type="button" disabled={deleteBusy} onclick={() => deleteDialog?.close()}>Close</button></header>{#if focusedCollection}<p>Deleting this collection removes its tag from source assets and its Review membership. Source assets and ROI records are retained.</p><label>Type <strong>{focusedCollection.name}</strong> to confirm <input aria-label="Confirm collection name" bind:value={deleteName} disabled={deleteBusy} /></label>{#if deleteError}<p class="error" role="alert">{deleteError}</p>{/if}<div class="dialog-actions"><button class="quiet" type="button" disabled={deleteBusy} onclick={() => deleteDialog?.close()}>Cancel</button><button class="danger" type="button" disabled={deleteBusy || deleteName !== focusedCollection.name} onclick={() => void deleteCollection()}>{deleteBusy ? 'Deleting…' : 'Delete collection tag'}</button></div>{/if}</section>
			</dialog>
	{/if}
</main>

<style>
	.collection-import, .content { height: 100%; min-height: 0; }
	.content { display: flex; flex-direction: column; background: var(--wb-bg); }
	header { display: flex; align-items: center; justify-content: space-between; gap: .5rem; flex-wrap: wrap; padding: .5rem .75rem; border-bottom: 1px solid var(--wb-divider); background: var(--wb-surface); }
	header > div { display: flex; align-items: center; gap: .5rem; flex-wrap: wrap; }
	.button { padding: .35rem .55rem; border: 1px solid var(--wb-divider-strong); border-radius: var(--wb-radius-control); color: var(--wb-text); text-decoration: none; }
	h1 { margin: 0; font-size: var(--wb-font-heading); } h2 { margin: 0; font-size: var(--wb-font-body); }
	small, p { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); } p { margin: 0 0 .5rem; }
	.collection-inspector dl { display: grid; gap: .6rem; margin: .75rem; }
	.collection-inspector dl > div { display: grid; grid-template-columns: 7rem minmax(0, 1fr); gap: .5rem; font-size: var(--wb-font-caption); }
	.collection-inspector dt { color: var(--wb-text-secondary); }
	.collection-inspector dd { margin: 0; overflow-wrap: anywhere; }
	.collection-inspector dd small { display: block; margin-top: .2rem; }
	.collection-inspector > a { display: inline-block; margin: .25rem .75rem; }
	.inspector-actions { display: flex; flex-wrap: wrap; gap: .4rem; padding: .25rem .75rem; }
	button.danger { color: var(--wb-bad); background: var(--wb-surface); border-color: var(--wb-divider-strong); }
	.catalog { padding: .65rem; overflow: auto; flex: 1; min-height: 0; }
	.collection-name-row { display: flex; align-items: center; flex-wrap: wrap; gap: .25rem; min-width: 0; }
	.collection-name-row input, .collection-inspector input { width: 100%; min-width: 0; }
	.collection-name-row small { flex-basis: 100%; color: var(--wb-bad); }
	.collection-name { padding: 0; border: 0; background: transparent; color: var(--wb-text); text-align: left; overflow-wrap: anywhere; font-weight: 700; }
	.edit { padding: .15rem .3rem; flex-shrink: 0; }
	.delete-dialog { display: grid; gap: .75rem; min-width: min(32rem, calc(100vw - 2rem)); }
	.delete-dialog header { margin: -.5rem -.5rem 0; }
	.delete-dialog label { display: grid; gap: .3rem; }
	.delete-dialog input { width: 100%; }
	.dialog-actions { display: flex; justify-content: flex-end; gap: .5rem; }
	.error { color: var(--wb-bad); }
	nav { display: grid; gap: .15rem; } nav a { padding: .4rem .55rem; color: var(--wb-text); text-decoration: none; border: 1px solid transparent; background: transparent; text-align: left; }
	nav a[aria-current=page] { color: var(--wb-accent-strong); background: var(--wb-focused-bg); }
</style>
