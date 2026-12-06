<script lang="ts">
	import type { Snippet } from 'svelte';
	import type { PelagiaClient } from '@pelagia/api-client';
	import AssetSourceThumbnail from './AssetSourceThumbnail.svelte';
	import CollectionSourceThumbnail from './CollectionSourceThumbnail.svelte';
	import TableControls from '../workbench/TableControls.svelte';
	import { addSelection, selectionRange } from '../workbench/selection';
	import type { TableColumn, TableSettings } from '../workbench/tablePreferences';

	export type VirtualCollection = {
		id: string; name: string; asset_count: number; source_frame_count?: number | null; roi_count?: number;
	};
	type LogicalFrame = { asset_id: string; asset_filename: string; frame_index: number };

	let { collections, focusedCollectionId = $bindable<string | null>(null), view, client, signal, name, onfocus, selectedIds = $bindable<string[]>([]), selectionAnchor = $bindable<string | null>(null) }: {
		collections: VirtualCollection[]; focusedCollectionId?: string | null; view: 'list' | 'thumbnail' | 'filmstrip';
		client: PelagiaClient | null; signal: AbortSignal; name?: Snippet<[VirtualCollection]>;
		onfocus?: (collection: VirtualCollection) => void; selectedIds?: string[]; selectionAnchor?: string | null;
	} = $props();
	const columns: TableColumn[] = [{ id: 'name', label: 'Collection', required: true }, { id: 'assets', label: 'Assets' }, { id: 'frames', label: 'Frames' }, { id: 'rois', label: 'ROIs' }, { id: 'id', label: 'Collection ID' }];
	let table = $state<TableSettings>({ columns: ['name', 'assets', 'frames'], sort: 'name', direction: 'asc' });
	const selected = $derived(new Set(selectedIds));
	$effect(() => { client; selectedIds = []; selectionAnchor = null; });
	let frameIndex = $state(0);
	let frame = $state<LogicalFrame | null>(null);
	let frameError = $state(false);
	let resolvedCount = $state<{ id: string; count: number | null } | null>(null);
	const focused = $derived(collections.find((collection) => collection.id === focusedCollectionId) ?? collections[0] ?? null);
	const frameCount = $derived(focused?.source_frame_count ?? (resolvedCount?.id === focused?.id ? resolvedCount?.count ?? null : null));
	const boundedFrame = $derived(frameCount === null ? Math.max(0, frameIndex) : Math.min(Math.max(0, frameIndex), Math.max(0, frameCount - 1)));

	$effect(() => {
		const id = focused?.id ?? null;
		if (id !== focusedCollectionId) focusedCollectionId = id;
		frameIndex = 0;
	});
	$effect(() => {
		const collection = focused;
		frame = null; frameError = false;
		if (view !== 'filmstrip' || !client || !collection || collection.asset_count === 0 || frameCount === 0) return;
		const controller = new AbortController();
		const requestSignal = AbortSignal.any([signal, controller.signal]);
		void client.request<{ frames: LogicalFrame[]; frame_count: number | null }>(`/v2/media-browser/collections/${encodeURIComponent(collection.id)}/frames?offset=${boundedFrame}&limit=1`, { signal: requestSignal })
			.then((result) => { if (!requestSignal.aborted) { frame = result.frames[0] ?? null; frameError = !frame; resolvedCount = { id: collection.id, count: result.frame_count };  } })
			.catch(() => { if (!requestSignal.aborted) frameError = true; });
		return () => controller.abort();
	});

	function focus(collection: VirtualCollection, event?: MouseEvent): void {
		if (event?.target instanceof Element && event.target.closest('input, textarea, select, [data-row-control]')) return;
		if (event?.shiftKey) {
			selectedIds = addSelection(selectedIds, selectionRange(collections, (item) => item.id, selectionAnchor, collection.id).map((item) => item.id));
			if (!collections.some((item) => item.id === selectionAnchor)) selectionAnchor = collection.id;
		} else selectionAnchor = collection.id;
		focusedCollectionId = collection.id;
		frameIndex = 0;
		onfocus?.(collection);
	}
	function toggle(collection: VirtualCollection, event: MouseEvent | KeyboardEvent): void {
		if (event.target instanceof Element && event.target.closest('input, textarea, select, [data-row-control]')) return;
		if (event.shiftKey) return;
		selectedIds = selected.has(collection.id) ? selectedIds.filter((id) => id !== collection.id) : addSelection(selectedIds, [collection.id]);
		selectionAnchor = collection.id;
	}
	function key(collection: VirtualCollection, event: KeyboardEvent): void {
		if (event.key !== ' ' || event.repeat || (event.target instanceof Element && event.target.closest('input, textarea, select, [data-row-control]'))) return;
		event.preventDefault(); event.stopPropagation();
		if (event.shiftKey) { selectedIds = addSelection(selectedIds, selectionRange(collections, (item) => item.id, selectionAnchor, collection.id).map((item) => item.id)); if (!selectionAnchor) selectionAnchor = collection.id; }
		else toggle(collection, event);
	}
	function setFrame(next: number): void {
		if (!Number.isSafeInteger(next) || next < 0 || (frameCount !== null && next >= frameCount)) return;
		frameIndex = next;
	}
	function frameLabel(collection: VirtualCollection): string {
		return `${collection.asset_count.toLocaleString()} source asset${collection.asset_count === 1 ? '' : 's'} · ${collection.source_frame_count == null ? 'frames unavailable' : `${collection.source_frame_count.toLocaleString()} frames`}`;
	}
</script>

<div class="collection-browser-content">
<div class="collection-tools">
	{#if view === 'list'}<TableControls {columns} preferenceKey="collections.browser" bind:settings={table} showSort={false} />{/if}
	{#if selectedIds.length}<span role="status">{selectedIds.length.toLocaleString()} selected</span><button class="quiet" type="button" onclick={() => { selectedIds = []; selectionAnchor = null; }}>Clear selection</button>{/if}
</div>
{#if !collections.length}
	<p class="state">No project collections are available.</p>
{:else if view === 'list'}
<div class="collection-table"><table aria-label="Project collections"><thead><tr>{#each table.columns as column}<th scope="col">{columns.find((item) => item.id === column)?.label}</th>{/each}</tr></thead><tbody>{#each collections as collection (collection.id)}<tr data-focusable-row class:focused={collection.id === focused?.id} class:selected={selected.has(collection.id)} onclick={(event) => focus(collection, event)} ondblclick={(event) => toggle(collection, event)} onkeydown={(event) => key(collection, event)}>{#each table.columns as column}<td>{#if column === 'name'}{#if name}{@render name(collection)}{:else}<button type="button" class="collection-name" aria-pressed={selected.has(collection.id)}>{collection.name}</button>{/if}{:else if column === 'assets'}{collection.asset_count.toLocaleString()}{:else if column === 'frames'}{collection.source_frame_count?.toLocaleString() ?? 'Unavailable'}{:else if column === 'rois'}{collection.roi_count?.toLocaleString() ?? 'Unavailable'}{:else}<code>{collection.id}</code>{/if}</td>{/each}</tr>{/each}</tbody></table></div>
{:else if view === 'thumbnail'}
	<div class="collection-cards collection-gallery" aria-label="Collection cards">{#each collections as collection (collection.id)}<!-- svelte-ignore a11y_no_noninteractive_element_interactions (native buttons provide keyboard selection) -->
<article class:focused={collection.id === focused?.id} class:selected={selected.has(collection.id)} onclick={(event) => focus(collection, event)} ondblclick={(event) => toggle(collection, event)} onkeydown={(event) => key(collection, event)}><button type="button" class="collection-preview" aria-label={`Focus ${collection.name}`} aria-pressed={selected.has(collection.id)}><CollectionSourceThumbnail collectionId={collection.id} {client} {signal} size={172} maxEdge={256} alt={`First source frame in ${collection.name}`} /></button>{#if name}{@render name(collection)}{:else}<button type="button" class="collection-name" aria-pressed={selected.has(collection.id)}>{collection.name}</button>{/if}<small>{frameLabel(collection)}</small></article>{/each}</div>
{:else if focused}
	<section class="collection-filmstrip" aria-label="Collection filmstrip">
		<div class="focused-preview"><div class="preview-image">{#if frame}<AssetSourceThumbnail assetId={frame.asset_id} frameIndex={frame.frame_index} {client} {signal} maxEdge={1024} size={1024} alt={`${frame.asset_filename}, frame ${frame.frame_index + 1}`} />{:else if frameCount === 0 || focused.asset_count === 0}<span class="unavailable">No source imagery</span>{:else if frameError}<span class="unavailable">Source frame unavailable</span>{:else}<span class="unavailable">Loading source frame…</span>{/if}</div><div class="preview-caption"><strong>{frame?.asset_filename ?? focused.name}</strong><span>{frame ? `Source frame ${frame.frame_index + 1} · ` : ''}{#if frameCount === 0 || focused.asset_count === 0}0 source frames{:else}Collection frame {boundedFrame + 1}{frameCount !== null ? ` of ${frameCount.toLocaleString()}` : ''}{/if}</span></div></div>
		{#if frameCount !== null && frameCount > 0}<div class="scrub-controls"><button type="button" class="secondary" onclick={() => setFrame(boundedFrame - 1)} disabled={boundedFrame <= 0}>Previous frame</button><label>Frame <input aria-label="Frame number" type="number" min="1" max={frameCount} value={boundedFrame + 1} onchange={(event) => setFrame(Number((event.currentTarget as HTMLInputElement).value) - 1)} /></label><input class="slider" aria-label="Frame slider" type="range" min="1" max={frameCount} value={boundedFrame + 1} oninput={(event) => setFrame(Number((event.currentTarget as HTMLInputElement).value) - 1)} /><button type="button" class="secondary" onclick={() => setFrame(boundedFrame + 1)} disabled={boundedFrame >= frameCount - 1}>Next frame</button></div>{/if}
		<div class="collection-strip thumbnail-strip" aria-label="Collections">
			{#each collections as collection (collection.id)}
				<!-- svelte-ignore a11y_no_noninteractive_element_interactions (native buttons provide keyboard selection) -->
<article class:active={collection.id === focused.id} class:selected={selected.has(collection.id)} onclick={(event) => focus(collection, event)} ondblclick={(event) => toggle(collection, event)} onkeydown={(event) => key(collection, event)}>
					<button type="button" class="strip-preview" aria-current={collection.id === focused.id ? 'true' : undefined} aria-label={`Focus ${collection.name}`} aria-pressed={selected.has(collection.id)}><CollectionSourceThumbnail collectionId={collection.id} {client} {signal} size={88} maxEdge={160} alt="" /></button>
					{#if name}{@render name(collection)}{:else}<button class="collection-name" type="button" aria-pressed={selected.has(collection.id)}>{collection.name}</button>{/if}
					<small title={frameLabel(collection)}>{frameLabel(collection)}</small>
				</article>
			{/each}
		</div>
	</section>
{/if}

</div>

<style>
	.collection-browser-content { display:flex; flex-direction:column; min-height:0; height:100%; gap:.35rem; }.collection-tools{display:flex;flex-wrap:wrap;align-items:center;gap:.4rem;font-size:var(--wb-font-caption)}.collection-tools:empty{display:none}.collection-table{flex:1;min-height:0}
	.state, .unavailable { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }
	.collection-table { overflow: auto; }
	.collection-table table { width: 100%; border-collapse: collapse; }
	.collection-table th, .collection-table td { padding: .45rem .55rem; text-align: left; border-bottom: 1px solid var(--wb-divider); }
	.collection-table th { background: var(--wb-surface-subtle); }
	.collection-table tr.focused { background: var(--wb-focused-bg); }
	.collection-name { min-width: 0; min-height: auto; padding: 0; border: 0; color: var(--wb-text); background: transparent; font: inherit; font-weight: 700; text-align: left; overflow-wrap: anywhere; }
	.collection-cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 12rem), 1fr)); gap: .55rem; align-content: start; }
	.collection-cards article { display: grid; min-width: 0; align-content: start; gap: .3rem; padding: .35rem; border: 1px solid var(--wb-divider); background: var(--wb-surface); }
	.collection-cards article.focused, .collection-strip article.active { background: var(--wb-focused-bg); }
	.collection-preview { padding: 0; border: 0; background: transparent; min-width: 0; }
	.collection-cards :global(.collection-thumb) { width: 100% !important; height: auto !important; aspect-ratio: 1; }
	.collection-cards :global(.collection-thumb .asset-thumb) { width: 100% !important; height: 100% !important; }
	.collection-cards small, .collection-strip small { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }
	.collection-filmstrip { container-type: inline-size; height: 100%; min-height: 25rem; display: flex; flex-direction: column; gap: .55rem; }
	.focused-preview { flex: 1 1 16rem; min-height: 10rem; display: flex; flex-direction: column; overflow: hidden; background: var(--wb-stage); border: 1px solid var(--wb-divider-strong); }
	.preview-image { flex: 1; min-height: 0; position: relative; display: grid; place-items: center; }
	.preview-image :global(.asset-thumb) { position: absolute; inset: 0; width: 100% !important; height: 100% !important; border: 0; }
	.preview-image :global(.asset-thumb img) { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; }
	.preview-caption { display: flex; flex-wrap: wrap; justify-content: space-between; gap: .25rem .5rem; padding: .35rem .55rem; background: var(--wb-surface); font-size: var(--wb-font-caption); }
	.preview-caption strong { min-width: 0; overflow-wrap: anywhere; }
	.scrub-controls { display: grid; grid-template-columns: auto auto minmax(5rem, 1fr) auto; align-items: center; gap: .45rem; flex-shrink: 0; }
	.scrub-controls label { display: inline-flex; gap: .3rem; align-items: center; font-size: var(--wb-font-caption); }
	.scrub-controls input[type='number'] { width: 5.5rem; }
	.collection-strip { display: flex; gap: .4rem; flex: 0 0 auto; min-height: 8.8rem; overflow-x: auto; overflow-y: hidden; padding-bottom: .2rem; }
	.collection-strip article { display: grid; grid-template-rows: 88px auto auto; align-content: start; flex: 0 0 11rem; min-width: 0; gap: .15rem; padding: .2rem; background: var(--wb-surface); }
	.strip-preview { display: grid; place-items: center; min-width: 0; padding: 0; border: 0; background: transparent; }
	.collection-strip :global(.collection-thumb) { width: 100% !important; }
	.collection-strip small { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
	@container (max-width: 34rem) {
		.scrub-controls { grid-template-columns: auto minmax(4.5rem, 1fr) auto; }
		.scrub-controls .slider { grid-column: 1 / -1; grid-row: 2; }
		.scrub-controls > button:last-child { grid-column: 3; grid-row: 1; }
	}
.collection-table tr.selected,.collection-cards article.selected,.collection-strip article.selected{background:var(--wb-selection-bg)}
</style>
