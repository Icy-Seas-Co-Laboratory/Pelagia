<script lang="ts">
	import '../app.css';
	import { onMount, untrack } from 'svelte';
	import { setWorkspace } from '#lib/workspace.svelte';

	let { children, data } = $props();
	const workspace = setWorkspace(untrack(() => data.servers));
	onMount(() => workspace.loadTheme());
	$effect(() => {
		document.documentElement.dataset.theme = workspace.theme;
	});
</script>

<svelte:head><title>Pelagia</title><meta name="color-scheme" content="light dark" /><link rel="icon" href="/brand/pelagia_icon.png" /></svelte:head>
{@render children()}
