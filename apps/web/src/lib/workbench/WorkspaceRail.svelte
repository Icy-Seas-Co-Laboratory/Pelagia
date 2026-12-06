<script lang="ts">
	import type { Snippet } from 'svelte';
	let { title, children, onclose, fill = false }: { title: string; children: Snippet; onclose?: () => void; fill?: boolean } = $props();
</script>

<section class="workspace-rail" class:fill aria-label={title}>
	<header><h2>{title}</h2>{#if onclose}<button class="quiet" type="button" aria-label="Close sidebar" onclick={onclose}>×</button>{/if}</header>
	<div class="rail-content">{@render children()}</div>
</section>

<style>
	.workspace-rail { min-width: 0; min-height: 0; display: flex; flex-direction: column; }.workspace-rail.fill { height: 100%; }.workspace-rail header { flex: 0 0 auto; display: flex; align-items: center; justify-content: space-between; gap: .5rem; padding: .55rem .65rem; border-bottom: 1px solid var(--wb-divider); }.workspace-rail h2 { margin: 0; font-size: var(--wb-font-heading); }.rail-content { min-width: 0; overflow: auto; padding: .65rem; }.workspace-rail.fill .rail-content { flex: 1 1 auto; min-height: 0; overflow: hidden; padding: 0; }.quiet { min-height: var(--wb-control-compact); padding: .15rem .35rem; color: var(--wb-accent-strong); background: transparent; border-color: transparent; }
</style>
