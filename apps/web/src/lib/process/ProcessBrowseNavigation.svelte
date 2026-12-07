<script lang="ts">
	import { appPath } from '#lib/app-path';
	import { goto } from '$app/navigation';
	let { projectKey, active, assetCount, presetCount, onbrowse }: {
		projectKey: string;
		active: 'assets' | 'collections' | 'presets' | 'progress' | 'queue';
		assetCount?: number;
		presetCount?: number;
		onbrowse?: (view: 'assets' | 'collections' | 'presets' | 'progress') => void;
	} = $props();
	const base = $derived(appPath(`/projects/${encodeURIComponent(projectKey)}/process`));
	async function openQueue(event: MouseEvent): Promise<void> {
		if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
		event.preventDefault();
		// Keep the authenticated workspace and its in-memory selection context.
		// A queue visit is a normal SvelteKit navigation, not a document reload.
		await goto(`${base}/queue`);
	}
</script>

<nav class="process-navigation" aria-label="Process entities">
	{#each ['progress', 'assets', 'collections', 'presets'] as item}
		{@const view = item as 'assets' | 'collections' | 'presets' | 'progress'}
		{@const count = view === 'assets' ? assetCount : view === 'presets' ? presetCount : undefined}
		{#if onbrowse}
			<button type="button" class:active={active === view} aria-pressed={active === view} onclick={() => onbrowse?.(view)}>{view === 'progress' ? 'Processing steps' : view === 'assets' ? 'Assets' : view === 'collections' ? 'Collections' : 'Presets'}{#if count !== undefined}<span>{count}</span>{/if}</button>
		{:else}
			<a href={`${base}?browse=${view}`} class:active={active === view} aria-current={active === view ? 'page' : undefined}>{view === 'progress' ? 'Processing steps' : view === 'assets' ? 'Assets' : view === 'collections' ? 'Collections' : 'Presets'}</a>
		{/if}
	{/each}
	<a href={`${base}/queue`} class:active={active === 'queue'} aria-current={active === 'queue' ? 'page' : undefined} onclick={openQueue}>Job Queue</a>
</nav>

<style>
	.process-navigation { display: grid; gap: .15rem; }
	button, a { display: flex; justify-content: space-between; align-items: center; gap: .4rem; min-height: var(--wb-control-compact); padding: .4rem .55rem; text-align: left; color: var(--wb-text); background: transparent; border: 1px solid transparent; border-radius: var(--wb-radius, 4px); font: inherit; text-decoration: none; }
	.active { color: var(--wb-accent-strong); background: var(--wb-focused-bg); }
</style>
