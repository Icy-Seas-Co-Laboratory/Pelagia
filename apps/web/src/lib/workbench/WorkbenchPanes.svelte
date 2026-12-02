<script lang="ts">
	import { onMount, untrack } from 'svelte';
	import type { Snippet } from 'svelte';
	import PaneResizeHandle from '../review/PaneResizeHandle.svelte';

	type Widths = { filters: number; inspector: number; lower: number };

	let {
		mode,
		filters,
		inspector,
		lower,
		children,
		filtersOpen = $bindable(true),
		inspectorOpen = $bindable(true),
		lowerOpen = $bindable(true),
		initialLowerHeight = 230,
		minimumLowerHeight = 140,
	}: {
		mode: string;
		filters?: Snippet;
		inspector?: Snippet;
		lower?: Snippet;
		children: Snippet;
		filtersOpen?: boolean;
		inspectorOpen?: boolean;
		lowerOpen?: boolean;
		initialLowerHeight?: number;
		minimumLowerHeight?: number;
	} = $props();

	const defaults: Widths = { filters: 270, inspector: 324, lower: untrack(() => initialLowerHeight) };
	const minimums = $derived<Widths>({ filters: 220, inspector: 270, lower: minimumLowerHeight });
	const maximums: Widths = { filters: 420, inspector: 480, lower: 460 };
	let widths = $state<Widths>({ ...defaults });
	let narrow = $state(false);
	let workbenchWidth = $state(0);
	let workbenchHeight = $state(0);
	let desktopOpen = { filters: true, inspector: true };

	function maximumFor(key: keyof Widths): number {
		if (key === 'lower') return workbenchHeight ? Math.min(maximums.lower, Math.round(workbenchHeight * .52)) : maximums.lower;
		if (!workbenchWidth) return maximums[key];
		const other = key === 'filters' && rightVisible ? widths.inspector + 6 : key === 'inspector' && leftVisible ? widths.filters + 6 : 0;
		return Math.max(minimums[key], Math.min(maximums[key], workbenchWidth - other - 352));
	}

	function constrain(key: keyof Widths, value: number): number {
		const maximum = maximumFor(key);
		return Math.round(Math.max(Math.min(minimums[key], maximum), Math.min(maximum, Number.isFinite(value) ? value : defaults[key])));
	}

	function setWidth(key: keyof Widths, value: number): void {
		widths = { ...widths, [key]: constrain(key, value) };
	}

	function saveWidths(): void {
		try { localStorage.setItem(`pelagia.workbench.panes.${mode}`, JSON.stringify(widths)); } catch { /* Private browsing may disable storage. */ }
	}

	function restoreWidths(): void {
		try {
			const saved = localStorage.getItem(`pelagia.workbench.panes.${mode}`)
				?? (mode === 'review' ? localStorage.getItem('pelagia.review.pane-widths.v1') : null);
			const stored = JSON.parse(saved ?? 'null') as Partial<Widths> | null;
			if (!stored) return;
			widths = {
				filters: constrain('filters', stored.filters ?? defaults.filters),
				inspector: constrain('inspector', stored.inspector ?? defaults.inspector),
				lower: constrain('lower', stored.lower ?? defaults.lower),
			};
		} catch { /* A malformed old preference should not prevent rendering. */ }
	}

	function updateNarrow(matches: boolean): void {
		if (matches === narrow) return;
		if (matches) desktopOpen = { filters: filtersOpen, inspector: inspectorOpen };
		narrow = matches;
		if (matches) {
			filtersOpen = false;
			inspectorOpen = false;
		} else {
			filtersOpen = desktopOpen.filters;
			inspectorOpen = desktopOpen.inspector;
		}
	}

	onMount(() => {
		restoreWidths();
		const media = window.matchMedia('(max-width: 900px)');
		updateNarrow(media.matches);
		const listener = (event: MediaQueryListEvent) => updateNarrow(event.matches);
		media.addEventListener('change', listener);
		return () => media.removeEventListener('change', listener);
	});

	const leftVisible = $derived(Boolean(filters) && filtersOpen && !narrow);
	const rightVisible = $derived(Boolean(inspector) && inspectorOpen && !narrow);
	const leftDrawer = $derived(Boolean(filters) && filtersOpen && narrow);
	const rightDrawer = $derived(Boolean(inspector) && inspectorOpen && narrow);
	const actualFilters = $derived(constrain('filters', widths.filters));
	const actualInspector = $derived(constrain('inspector', widths.inspector));
	const actualLower = $derived(constrain('lower', widths.lower));
	const lowerVisible = $derived(Boolean(lower) && lowerOpen);
	const columns = $derived([
		leftVisible ? `${actualFilters}px` : null,
		leftVisible ? '6px' : null,
		'minmax(0, 1fr)',
		rightVisible ? '6px' : null,
		rightVisible ? `${actualInspector}px` : null,
	].filter(Boolean).join(' '));
</script>

<div bind:clientWidth={workbenchWidth} bind:clientHeight={workbenchHeight} class:has-lower={lowerVisible} class="workbench-panes" style:--workbench-lower-height={`${actualLower}px`}>
	<div class="workbench-main" style:grid-template-columns={columns}>
		{#if leftVisible}
			<aside class="workbench-pane filter-pane" aria-label="Filters">{@render filters!()}</aside>
			<PaneResizeHandle label="Resize filters" value={actualFilters} min={minimums.filters} max={maximumFor('filters')} direction={1}
				onresize={(value: number) => setWidth('filters', value)} oncommit={saveWidths} />
		{/if}

		<section class="workbench-content">{@render children()}</section>

		{#if rightVisible}
			<PaneResizeHandle label="Resize inspector" value={actualInspector} min={minimums.inspector} max={maximumFor('inspector')} direction={-1}
				onresize={(value: number) => setWidth('inspector', value)} oncommit={saveWidths} />
			<aside class="workbench-pane inspector-pane" aria-label="Inspector">{@render inspector!()}</aside>
		{/if}
	</div>

	{#if leftDrawer}<aside class="workbench-pane drawer filter-drawer" aria-label="Filters">{@render filters!()}</aside>{/if}
	{#if rightDrawer}<aside class="workbench-pane drawer inspector-drawer" aria-label="Inspector">{@render inspector!()}</aside>{/if}

	{#if lowerVisible}
		<PaneResizeHandle label="Resize lower workspace" value={actualLower} min={Math.min(minimums.lower, maximumFor('lower'))} max={maximumFor('lower')} direction={-1}
			orientation="horizontal" onresize={(value: number) => setWidth('lower', value)} oncommit={saveWidths} />
		<aside class="workbench-pane lower-pane" aria-label="Workspace tray">{@render lower!()}</aside>
	{/if}
</div>

<style>
	.workbench-panes { position: relative; min-width: 0; min-height: 0; height: 100%; display: grid; grid-template-rows: minmax(0, 1fr); overflow: hidden; background: var(--wb-bg); }
	.workbench-panes.has-lower { grid-template-rows: minmax(0, 1fr) 6px var(--workbench-lower-height); }
	.workbench-main { min-width: 0; min-height: 0; display: grid; overflow: hidden; }
	.workbench-content, .workbench-pane { min-width: 0; min-height: 0; }
	.workbench-content { overflow: hidden; }
	.workbench-pane { overflow: auto; background: var(--wb-surface-subtle); }
	.lower-pane { border-top: 0; background: var(--wb-surface); }
	.drawer { position: absolute; z-index: 3; top: 0; bottom: 0; width: min(22rem, calc(100% - 2.5rem)); border-inline: 1px solid var(--wb-divider); box-shadow: 0 12px 32px rgb(13 32 37 / .25); }
	.filter-drawer { left: 0; }
	.inspector-drawer { right: 0; }
</style>
