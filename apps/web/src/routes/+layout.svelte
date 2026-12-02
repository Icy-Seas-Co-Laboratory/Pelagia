<script lang="ts">
	import '../app.css';
	import { onMount } from 'svelte';
	import { setWorkspace } from '$lib/workspace.svelte';

	let { children } = $props();
	const workspace = setWorkspace();
	onMount(() => workspace.loadTheme());
	$effect(() => {
		document.documentElement.dataset.theme = workspace.theme;
	});
</script>

<svelte:head><title>Pelagia</title><meta name="color-scheme" content="light dark" /></svelte:head>
{@render children()}
