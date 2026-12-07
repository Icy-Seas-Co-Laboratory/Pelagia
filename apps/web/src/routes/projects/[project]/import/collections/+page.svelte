<script lang="ts">
	import { appPath } from '#lib/app-path';
	import { getWorkspace } from '#lib/workspace.svelte';
	import WorkbenchPanes from '../../../../../lib/workbench/WorkbenchPanes.svelte';
	import WorkspaceRail from '../../../../../lib/workbench/WorkspaceRail.svelte';
	import CollectionAssetBrowser from '../../../../../lib/process/CollectionAssetBrowser.svelte';
	import ViewModeControl from '../../../../../lib/workbench/ViewModeControl.svelte';

	const workspace = getWorkspace();
	let filtersOpen = $state(true), inspectorOpen = $state(true);
	type Collection = { id: string; name: string; asset_count: number; source_frame_count?: number | null; roi_count?: number };
	let collections = $state<Collection[]>([]), nextAfterName = $state<string | null>(null), nextAfterId = $state<string | null>(null), error = $state(''), loading = $state(false), loadingMore = $state(false), revision = $state(0);
	let renameId = $state<string | null>(null), renameValue = $state(''), renameError = $state(''), renameBusy = $state(false);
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
	function beginRename(collection: Collection) { renameId = collection.id; renameValue = collection.name; renameError = ''; }
	function cancelRename() { renameId = null; renameValue = ''; renameError = ''; }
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
					<section class="collection-inspector" aria-label="Collection inspector"><header><h2>Collection</h2><button class="quiet" type="button" aria-label="Close inspector" onclick={() => inspectorOpen = false}>×</button></header>{#if focusedCollection}<dl><div><dt>Name</dt><dd>{focusedCollection.name}</dd></div><div><dt>Source assets</dt><dd>{focusedCollection.asset_count ?? 0}</dd></div><div><dt>Source frames</dt><dd>{focusedCollection.source_frame_count?.toLocaleString() ?? 'Unavailable'}</dd></div><div><dt>ROI members</dt><dd>{focusedCollection.roi_count ?? 0}</dd></div></dl><a href={appPath(`/projects/${encodeURIComponent(workspace.project!.project_key)}/review?collection_id=${encodeURIComponent(focusedCollection.id)}`)}>Open Annotate</a>{:else}<p>Select a collection to inspect it.</p>{/if}</section>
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
									{#if renameId === collection.id}
										<input aria-label={`Rename ${collection.name}`} bind:value={renameValue} disabled={renameBusy} onkeydown={(event) => { if (event.key === 'Enter') { event.preventDefault(); void commitRename(collection); } else if (event.key === 'Escape') { event.preventDefault(); cancelRename(); } }} onblur={() => void commitRename(collection)} />
									{:else}
										<button class="collection-name" type="button" onclick={() => focusedCollectionId = collection.id}>{collection.name}</button>
										{#if mayImport}<button class="edit quiet" type="button" data-row-control aria-label={`Rename ${collection.name}`} title="Rename collection" onclick={() => beginRename(collection)}>✎</button>{/if}
									{/if}
									{#if renameId === collection.id && renameError}<small role="alert">{renameError}</small>{/if}
								</div>
							{/snippet}
						</CollectionAssetBrowser>
						{#if nextAfterId}<button class="more" type="button" disabled={loadingMore} onclick={() => void loadMoreCollections()}>{loadingMore ? 'Loading…' : 'Load more collections'}</button>{/if}
					</div>
				</section>
			</WorkbenchPanes>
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
	.collection-inspector > a { display: inline-block; margin: .25rem .75rem; }
	.catalog { padding: .65rem; overflow: auto; flex: 1; min-height: 0; }
	.collection-name-row { display: flex; align-items: center; flex-wrap: wrap; gap: .25rem; min-width: 0; }
	.collection-name-row input { width: 100%; min-width: 0; }
	.collection-name-row small { flex-basis: 100%; color: var(--wb-bad); }
	.collection-name { padding: 0; border: 0; background: transparent; color: var(--wb-text); text-align: left; overflow-wrap: anywhere; font-weight: 700; }
	.edit { padding: .15rem .3rem; flex-shrink: 0; }
	nav { display: grid; gap: .15rem; } nav a { padding: .4rem .55rem; color: var(--wb-text); text-decoration: none; border: 1px solid transparent; background: transparent; text-align: left; }
	nav a[aria-current=page] { color: var(--wb-accent-strong); background: var(--wb-focused-bg); }
</style>
