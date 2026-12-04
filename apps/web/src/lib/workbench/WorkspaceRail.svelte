<script lang="ts">
	import type { Snippet } from 'svelte';
	let { title, children, onclose }: { title: string; children: Snippet; onclose?: () => void } = $props();
</script>

<section class="workspace-rail" aria-label={title}>
	<header><h2>{title}</h2>{#if onclose}<button class="quiet" type="button" aria-label="Close sidebar" onclick={onclose}>×</button>{/if}</header>
	<div class="rail-content">{@render children()}</div>
</section>

<style>
	.workspace-rail { min-width: 0; min-height: 0; display: flex; flex-direction: column; }.workspace-rail header { display: flex; align-items: center; justify-content: space-between; gap: .5rem; padding: .55rem .65rem; border-bottom: 1px solid var(--wb-divider); }.workspace-rail h2 { margin: 0; font-size: var(--wb-font-heading); }.rail-content { min-width: 0; overflow: auto; padding: .65rem; }.quiet { min-height: var(--wb-control-compact); padding: .15rem .35rem; color: var(--wb-accent-strong); background: transparent; border-color: transparent; }
</style>
