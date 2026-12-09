<script lang="ts">
	import { onMount, untrack } from 'svelte';
	import {
		normalizeTableSettings,
		tablePreferenceStorageKey,
		type TableColumn,
		type TableSettings,
		type TableSortOption,
	} from './tablePreferences';
	import OrderControl from './OrderControl.svelte';

	let {
		columns,
		preferenceKey,
		settings = $bindable<TableSettings>(),
		sortOptions = [],
		scopeLabel,
		showColumns = true,
		showSort = true,
		persistSort = true,
		onsort,
	}: {
		columns: TableColumn[];
		preferenceKey: string;
		settings: TableSettings;
		sortOptions?: TableSortOption[];
		scopeLabel?: string;
		showColumns?: boolean;
		showSort?: boolean;
		persistSort?: boolean;
		onsort?: (sort: string, direction: 'asc' | 'desc') => void;
	} = $props();

	const defaults: TableSettings = untrack(() => ({
		columns: [...settings.columns],
		sort: settings.sort,
		direction: settings.direction,
	}));
	let ready = $state(false);
	let menuButton = $state<HTMLButtonElement>();
	let menuPosition = $state({ left: 12, top: 12, width: 260, height: 300 });
	const menuId = $derived(`table-columns-${preferenceKey.replace(/[^a-zA-Z0-9_-]/g, '-')}`);
	function positionMenu(event: ToggleEvent): void {
		if (event.newState !== 'open' || !menuButton) return;
		const bounds = menuButton.getBoundingClientRect();
		const width = Math.min(280, window.innerWidth - 24);
		const top = Math.max(12, Math.min(bounds.bottom + 4, window.innerHeight - 220));
		menuPosition = { left: Math.max(12, Math.min(bounds.left, window.innerWidth - width - 12)), top, width, height: window.innerHeight - top - 12 };
	}

	function update(next: Partial<TableSettings>): void {
		const before = { sort: settings.sort, direction: settings.direction };
		settings = normalizeTableSettings({ ...settings, ...next }, defaults, columns, sortOptions);
		if (before.sort !== settings.sort || before.direction !== settings.direction) onsort?.(settings.sort, settings.direction);
	}

	function toggleColumn(column: TableColumn): void {
		if (column.required || (settings.columns.length === 1 && settings.columns.includes(column.id))) return;
		update({ columns: settings.columns.includes(column.id)
			? settings.columns.filter((id) => id !== column.id)
			: [...settings.columns, column.id] });
	}

	function move(columnId: string, offset: -1 | 1): void {
		const index = settings.columns.indexOf(columnId);
		const nextIndex = index + offset;
		if (index < 0 || nextIndex < 0 || nextIndex >= settings.columns.length) return;
		const next = [...settings.columns];
		[next[index], next[nextIndex]] = [next[nextIndex], next[index]];
		update({ columns: next });
	}

	function reset(): void {
		update({ columns: [...defaults.columns], sort: persistSort ? defaults.sort : settings.sort, direction: persistSort ? defaults.direction : settings.direction });
	}

	onMount(() => {
		try {
			const saved = JSON.parse(localStorage.getItem(tablePreferenceStorageKey(preferenceKey)) ?? 'null') as Partial<TableSettings> | null;
			settings = normalizeTableSettings(persistSort ? saved : { ...saved, sort: settings.sort, direction: settings.direction }, defaults, columns, sortOptions);
		} catch { /* The initial table layout remains available if preferences are malformed. */ }
		ready = true;
	});

	$effect(() => {
		if (!ready) return;
		try { localStorage.setItem(tablePreferenceStorageKey(preferenceKey), JSON.stringify(settings)); }
		catch { /* Keep the session preference when browser storage is unavailable. */ }
	});
</script>

<div class="table-controls" aria-label="Table controls">
	{#if scopeLabel}<span class="scope">{scopeLabel}</span>{/if}
	{#if showSort && sortOptions.length}
		<OrderControl options={sortOptions} sort={settings.sort} direction={settings.direction} onchange={(sort, direction) => update({ sort, direction })} />
	{/if}
	{#if showColumns}
		<button bind:this={menuButton} type="button" class="columns-button" popovertarget={menuId} aria-label="Configure table columns" title="Configure table columns">⚙</button>
		<div class="column-menu" id={menuId} popover="auto" onbeforetoggle={positionMenu}
			style:left={`${menuPosition.left}px`} style:top={`${menuPosition.top}px`} style:width={`${menuPosition.width}px`} style:max-height={`${menuPosition.height}px`}>
			{#each columns as column (column.id)}
				<div class="column-option">
					<label><input type="checkbox" checked={settings.columns.includes(column.id)} disabled={column.required || (settings.columns.length === 1 && settings.columns.includes(column.id))} onchange={() => toggleColumn(column)} /> {column.label}</label>
					{#if settings.columns.includes(column.id)}
						<span class="move-buttons"><button type="button" aria-label={`Move ${column.label} left`} disabled={settings.columns.indexOf(column.id) === 0} onclick={() => move(column.id, -1)}>←</button><button type="button" aria-label={`Move ${column.label} right`} disabled={settings.columns.indexOf(column.id) === settings.columns.length - 1} onclick={() => move(column.id, 1)}>→</button></span>
					{/if}
				</div>
			{/each}
			<button type="button" class="reset" onclick={reset}>Reset table</button>
		</div>
	{/if}
</div>

<style>
	.table-controls { display: flex; align-items: center; flex-wrap: wrap; gap: .3rem .55rem; font-size: var(--wb-font-caption); }
	.scope { color: var(--wb-text-secondary); font-size: .92em; }
	label { display: flex; align-items: center; gap: .25rem; font-weight: 700; }
	button { min-height: var(--wb-control-compact); }
	.columns-button { width: var(--wb-control-compact); min-width: var(--wb-control-compact); font: inherit; font-weight: 700; padding: .1rem; color: var(--wb-accent-strong); background: transparent; border-color: var(--wb-divider-strong); }
	.column-menu { position: fixed; inset: auto; margin: 0; overflow: auto; padding: .4rem; border: 1px solid var(--wb-divider); background: var(--wb-surface-raised); color: var(--wb-text); box-shadow: 0 .3rem .9rem rgb(16 35 40 / .18); }
	.column-option { display: flex; align-items: center; justify-content: space-between; gap: .4rem; padding: .12rem 0; }
	.column-option label { min-width: 0; font-weight: 500; }
	.move-buttons { display: flex; gap: .15rem; }
	.move-buttons button { min-width: 1.45rem; padding: 0; }
	.reset { width: 100%; margin-top: .35rem; padding: .15rem .35rem; }
	@media (max-width: 560px) { .scope { width: 100%; } }
</style>
