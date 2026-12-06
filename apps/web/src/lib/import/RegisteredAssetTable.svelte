<script lang="ts">
	import type { Schema } from '@pelagia/api-client';
	import TableControls from '../workbench/TableControls.svelte';
	import TableSortButton from '../workbench/TableSortButton.svelte';
	import SelectionActions from '../workbench/SelectionActions.svelte';
	import { addSelection, selectionRange } from '../workbench/selection';
	import type { TableColumn, TableSettings } from '../workbench/tablePreferences';

	type Asset = Schema['AssetSummary'];
	let {
		assets,
		matchingCount,
		nextAfterId,
		loading = false,
		loadingMore = false,
		mayWrite = false,
		archived = false,
		serverSorted = false,
		selectedIds = $bindable<string[]>([]),
		selectionAnchor = $bindable<string | null>(null),
		settings = $bindable<TableSettings>(),
		onfocus,
		onedit,
		onremove,
		onloadmore,
	}: {
		assets: Asset[]; matchingCount: number; nextAfterId: string | null;
		loading?: boolean; loadingMore?: boolean; mayWrite?: boolean; archived?: boolean; serverSorted?: boolean; settings: TableSettings;
		selectedIds?: string[]; selectionAnchor?: string | null;
		onfocus: (asset: Asset) => void; onedit: (asset: Asset) => void;
		onremove: (asset: Asset) => void; onloadmore: () => void;
	} = $props();

	const columns: TableColumn[] = [
		{ id: 'filename', label: 'Filename', required: true }, { id: 'kind', label: 'Type' },
		{ id: 'size', label: 'Size' }, { id: 'collections', label: 'Collections' },
		{ id: 'preferred', label: 'Preferred refinement' }, { id: 'id', label: 'Asset ID' },
        { id: 'frames', label: 'Frames' }, { id: 'width', label: 'Width (px)' }, { id: 'height', label: 'Height (px)' },
        { id: 'frame_rate', label: 'Frame rate (Hz)' }, { id: 'scan_rate', label: 'Scan rate (Hz)' }, { id: 'duration', label: 'Duration (s)' },
        { id: 'scan_mode', label: 'Scan type' }, { id: 'polarity', label: 'Polarity' }, { id: 'scan_axis', label: 'Scan axis' },
        { id: 'color', label: 'Color mode' }, { id: 'checksum', label: 'Source identity' },
        { id: 'revision', label: 'Registration revision' }, { id: 'run', label: 'Acquisition run ID' },
	];
	const sortOptions = [
		{ id: 'filename', label: 'Filename' }, { id: 'kind', label: 'Type' }, { id: 'size', label: 'Size' }, { id: 'frames', label: 'Frames' },
	];
	const ordered = $derived.by(() => {
		if (serverSorted) return assets;
		const factor = settings.direction === 'asc' ? 1 : -1;
		const value = (asset: Asset): string | number => {
			switch (settings.sort) {
				case 'kind': return asset.kind; case 'size': return asset.size_bytes;
				case 'collections': return asset.collections.join(', '); case 'preferred': return asset.preferred_generation_id ?? '';
				case 'frames': return asset.media?.frame_count ?? -1; case 'id': return asset.id; default: return asset.filename;
			}
		};
		return [...assets].sort((left, right) => {
			const a = value(left); const b = value(right);
			const comparison = typeof a === 'number' && typeof b === 'number' ? a - b : String(a).localeCompare(String(b));
			return comparison ? comparison * factor : left.id.localeCompare(right.id) * factor;
		});
	});
	function sortColumn(column: string): void {
		const direction = settings.sort === column && settings.direction === 'asc' ? 'desc' : 'asc';
		settings = { ...settings, sort: column, direction };
	}

	function metadataCell(asset: Asset, column: string): string {
        if (column === 'revision') return asset.revision?.toLocaleString() ?? '—';
        if (column === 'run') return asset.acquisition_run_id;
        const keys: Record<string, keyof NonNullable<Asset['media']>> = { frames: 'frame_count', width: 'width_px', height: 'height_px', frame_rate: 'frame_rate_hz', scan_rate: 'scan_rate_hz', duration: 'duration_seconds', scan_mode: 'scan_mode', polarity: 'source_foreground_polarity', scan_axis: 'line_scan_axis', color: 'color_mode', checksum: 'sha256' };
        const value = keys[column] ? asset.media?.[keys[column]] : asset.kind;
        return value == null ? '—' : typeof value === 'number' ? value.toLocaleString(undefined, { maximumFractionDigits: 3 }) : String(value).replaceAll('_', ' ');
    }
    function rowKey(asset: Asset, event: KeyboardEvent): void {
        if (event.key !== ' ' || event.repeat) return;
        event.preventDefault(); event.stopPropagation(); onfocus(asset); toggleSelection(asset,event.shiftKey);
    }
    function formatBytes(bytes: number): string {
		if (bytes < 1024) return `${bytes} B`;
		if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
		return `${(bytes / 1024 / 1024).toFixed(1)} MiB`;
	}
	function toggleSelection(asset: Asset, shiftKey: boolean): void {
		if (shiftKey) {
			selectedIds = addSelection(selectedIds, selectionRange(ordered, (row) => row.id, selectionAnchor, asset.id).map((row) => row.id));
		} else if (selectedIds.includes(asset.id)) {
			selectedIds = selectedIds.filter((id) => id !== asset.id);
		} else {
			selectedIds = addSelection(selectedIds, [asset.id]);
		}
		if (!shiftKey || !ordered.some((row) => row.id === selectionAnchor)) selectionAnchor = asset.id;
	}
	function selectShown(): void { selectedIds = addSelection(selectedIds, ordered.map((asset) => asset.id)); }
</script>

<div class="table-settings"><TableControls {columns} preferenceKey="import.registered-assets-table" bind:settings {sortOptions} showSort={false} /><SelectionActions matchingCount={ordered.length} selectLabel={`Select ${ordered.length} shown`} onselectall={selectShown} onclear={() => { selectedIds = []; selectionAnchor = null; }} /></div>
{#if loading}<p class="state">Loading registered assets…</p>
{:else if !assets.length}<p class="state">No registered assets match this scope.</p>
{:else}
	<div class="table-wrap"><table aria-label="Registered assets"><thead><tr><th scope="col" aria-label="Selected"></th>{#each settings.columns as column (column)}<th scope="col" aria-sort={sortOptions.some((option) => option.id === column) ? (settings.sort === column ? (settings.direction === 'asc' ? 'ascending' : 'descending') : 'none') : undefined}>{#if sortOptions.some((option) => option.id === column)}<TableSortButton label={columns.find((item) => item.id === column)?.label ?? column} {column} sort={settings.sort} direction={settings.direction} onsort={sortColumn} />{:else}{columns.find((item) => item.id === column)?.label}{/if}</th>{/each}{#if mayWrite}<th scope="col" aria-label="Actions"></th>{/if}</tr></thead><tbody>{#each ordered as asset (asset.id)}
		<tr data-focusable-row data-asset-id={asset.id} class:selected={selectedIds.includes(asset.id)} onkeydown={(event) => { if (!(event.target instanceof Element && event.target.closest('input, textarea, select, .actions'))) rowKey(asset,event); }} ondblclick={(event) => { if (!event.shiftKey && !(event.target instanceof Element && event.target.closest('.selection-toggle, .actions'))) toggleSelection(asset,false); }} onclick={(event) => { onfocus(asset); if (event.shiftKey) toggleSelection(asset, true); else selectionAnchor = asset.id; }}><td><button class="selection-toggle" type="button" aria-label={`Select ${asset.filename}`} aria-pressed={selectedIds.includes(asset.id)} onclick={(event) => { event.stopPropagation(); toggleSelection(asset, event.shiftKey); }}>{selectedIds.includes(asset.id) ? '✓' : ''}</button></td>{#each settings.columns as column (column)}<td>{#if column === 'filename'}<button class="asset-name" type="button" title={asset.id} onclick={(event) => { event.stopPropagation(); onfocus(asset); if (event.shiftKey) toggleSelection(asset, true); else selectionAnchor = asset.id; }}>{asset.filename}</button>{:else if column === 'size'}{formatBytes(asset.size_bytes)}{:else if column === 'collections'}{asset.collections.length ? asset.collections.join(', ') : '—'}{:else if column === 'preferred'}{asset.preferred_generation_id ? 'Available' : 'None'}{:else if column === 'id'}<code>{asset.id}</code>{:else}<span title={column === 'checksum' ? asset.media?.sha256 ?? undefined : undefined}>{metadataCell(asset,column)}</span>{/if}</td>{/each}{#if mayWrite}<td class="actions">{#if archived}<button class="quiet" type="button" onclick={(event) => { event.stopPropagation(); onfocus(asset); }}>Inspect</button>{:else}<button class="quiet" type="button" onclick={(event) => { event.stopPropagation(); onedit(asset); }}>Edit</button><button class="danger" type="button" onclick={(event) => { event.stopPropagation(); onremove(asset); }}>Remove</button>{/if}</td>{/if}</tr>
	{/each}</tbody></table></div>
	{#if nextAfterId}<button class="quiet load-more" type="button" disabled={loadingMore} onclick={onloadmore}>{loadingMore ? 'Loading…' : 'Load more assets'}</button>{/if}
{/if}
<p class="count">{assets.length} loaded · {matchingCount} matching</p>

<style>
	.table-settings { display: flex; flex-wrap: wrap; align-items: center; gap: .5rem; padding: .35rem .75rem; border-bottom: 1px solid var(--wb-divider); }.table-wrap { min-height: 0; flex: 1; overflow: auto; }.table-wrap table { width: 100%; border-collapse: collapse; font-size: var(--wb-font-small); } th { position: sticky; top: 0; z-index: 1; background: var(--wb-surface-raised); text-align: left; color: var(--wb-text-secondary); } th, td { padding: .4rem .6rem; border-bottom: 1px solid var(--wb-divider); white-space: nowrap; } tbody tr { cursor: pointer; } tbody tr:hover { background: var(--wb-surface-subtle); } tbody tr.selected { background: var(--wb-selection-bg); }.selection-toggle { width: 1.4rem; height: 1.4rem; padding: 0; border-color: var(--wb-divider-strong); background: var(--wb-surface); color: var(--wb-accent-strong); }.selection-toggle[aria-pressed="true"] { border-color: var(--wb-accent); background: var(--wb-accent-soft); }.asset-name { padding: 0; border: 0; color: var(--wb-accent-strong); background: transparent; text-align: left; } code { font-size: .8em; } .actions { display: flex; gap: .35rem; } .quiet { color: var(--wb-accent-strong); background: transparent; border-color: var(--wb-divider-strong); }.danger { color: var(--wb-bad); background: transparent; border-color: var(--wb-divider-strong); }.load-more, .count, .state { margin: .65rem .75rem; } .count { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }
</style>
