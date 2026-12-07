<script lang="ts">
	import { appPath } from '#lib/app-path';
	import '../app.css';
	import { onMount, untrack } from 'svelte';
	import { setWorkspace } from '#lib/workspace.svelte';
	import { page } from '$app/state';
	import HelpCenter from '../lib/help/HelpCenter.svelte';
	import DownloadProgress from '../lib/DownloadProgress.svelte';

	let { children, data } = $props();
	const workspace = setWorkspace(untrack(() => data.servers));
	let sessionState = $state<'restoring' | 'ready' | 'unavailable'>('restoring');
	const helpRoute = $derived(page.route.id?.startsWith('/help') ?? false);

	async function restore() {
		sessionState = 'restoring';
		try {
			await workspace.restoreSession();
			sessionState = 'ready';
		} catch {
			sessionState = 'unavailable';
		}
	}

	onMount(() => {
		workspace.loadTheme();
		void restore();
	});
	$effect(() => {
		document.documentElement.dataset.theme = workspace.theme;
		document.documentElement.dataset.textSize = workspace.textSize;
	});
</script>

<svelte:head><title>Pelagia</title><meta name="color-scheme" content="light dark" /><link rel="icon" href={appPath('/brand/pelagia_icon.png')} /></svelte:head>
{#if sessionState === 'ready' || helpRoute}
	{@render children()}
{:else}
	<main class="login-shell">
		<section class="login-card" aria-label="Pelagia session">
			{#if sessionState === 'restoring'}
				<p role="status">Restoring your session…</p>
			{:else}
				<h1>Couldn’t restore your session</h1>
				<p>The API could not verify your session. Try again or sign in.</p>
				<button type="button" onclick={() => void restore()}>Retry session</button>
				<button type="button" class="quiet" onclick={() => { workspace.clearSession(); sessionState = 'ready'; }}>Go to sign-in</button>
			{/if}
		</section>
	</main>
{/if}
<HelpCenter />
<DownloadProgress />
