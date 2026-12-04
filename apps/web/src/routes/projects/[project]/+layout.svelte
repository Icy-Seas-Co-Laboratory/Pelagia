<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import UserMenu from '../../../lib/account/UserMenu.svelte';
	import { getWorkspace } from '#lib/workspace.svelte';

	let { children } = $props();
	const workspace = getWorkspace();
	let menuOpen = $state(false);
	let switchingProject = $state(false);
	let switchError = $state('');
	type QueueTotals = { queued?: number; leased?: number; working?: number; paused?: number };
	let queue = $state<QueueTotals | null>(null);
	let queueState = $state<'checking' | 'current' | 'unavailable'>('checking');
	const modes = ['import', 'process', 'review', 'export'];
	const isExplorerRoute = $derived(page.route.id?.split('/').at(-1) === 'explorer');

	$effect(() => {
		if (!workspace.client || !workspace.project) {
			void goto(`/?next=${encodeURIComponent(page.url.pathname + page.url.search)}`);
		} else if (page.params.project !== workspace.project.project_key) {
			void goto(`/projects/${encodeURIComponent(workspace.project.project_key)}/process`);
		}
	});
	function active(mode: string) { const route = page.route.id?.split('/').at(-1); return route === mode || (mode === 'process' && (route === 'presets' || route === 'explorer')); }
	async function chooseProject(event: Event) {
		const select = event.currentTarget as HTMLSelectElement;
		const key = select.value;
		if (key === workspace.project?.project_key) return;
		switchError = '';
		switchingProject = true;
		try {
			await workspace.switchProject(key);
			menuOpen = false;
			if (workspace.project) await goto(`/projects/${encodeURIComponent(workspace.project.project_key)}/process`);
		} catch (reason) {
			select.value = workspace.project?.project_key ?? '';
			switchError = reason instanceof Error ? reason.message : 'Project switch failed.';
		} finally { switchingProject = false; }
	}
	$effect(() => {
		const client = workspace.client;
		if (!client) return;
		const lifetime = new AbortController();
		let checking = false;
		queue = null;
		queueState = 'checking';
		workspace.updateJobSummary(null, 'checking');
		async function refreshQueue() {
			if (!client || checking || document.hidden || lifetime.signal.aborted) return;
			checking = true;
			try {
				const data = await client.request<{ total: QueueTotals }>('/jobs/summary?status=queued,leased,working,paused', {
					signal: AbortSignal.any([lifetime.signal, AbortSignal.timeout(5_000)]),
				});
				if (!lifetime.signal.aborted) { queue = data.total; queueState = 'current'; workspace.updateJobSummary(data.total, 'current'); }
			} catch {
				if (!lifetime.signal.aborted) { queueState = 'unavailable'; workspace.updateJobSummary(null, 'unavailable'); }
			} finally { checking = false; }
		}
		void refreshQueue();
		const timer = window.setInterval(refreshQueue, 15_000);
		document.addEventListener('visibilitychange', refreshQueue);
		return () => {
			lifetime.abort();
			window.clearInterval(timer);
			document.removeEventListener('visibilitychange', refreshQueue);
		};
	});
</script>

<svelte:head>
	{#if isExplorerRoute}<title>Pelagia Explorer</title>{/if}
</svelte:head>

<div class:explorer-shell={isExplorerRoute} class="workspace-shell">
	{#if isExplorerRoute}
		<header class="workspace-header explorer-header">
			<a class="wordmark explorer-wordmark" href={`/projects/${encodeURIComponent(page.params.project ?? '')}/presets`} aria-label="Return to Processing presets">
				<img src="/brand/pelagia_icon.png" alt="" aria-hidden="true" />
				<strong>Pelagia Explorer</strong>
			</a>
			<a class="explorer-return" href={`/projects/${encodeURIComponent(page.params.project ?? '')}/presets`}>Back to presets</a>
			<div class="explorer-tools">
				{#if workspace.user}<UserMenu />{/if}
			</div>
		</header>
	{:else}
		<header class="workspace-header">
			<a class="wordmark" href={`/projects/${encodeURIComponent(workspace.project?.project_key ?? '')}/review`} aria-label="Pelagia workspace home">
				<img src="/brand/pelagia_icon.png" alt="" aria-hidden="true" />
				<strong>Pelagia</strong>
			</a>
			<nav class:open={menuOpen} class="mode-tabs" aria-label="Workspace modes">
				{#each modes as mode}
					<a class:active={active(mode)} aria-current={active(mode) ? 'page' : undefined} href={`/projects/${encodeURIComponent(page.params.project ?? '')}/${mode}`} onclick={() => menuOpen = false}>
						<strong>{mode}</strong>
					</a>
				{/each}
			</nav>
			<div class:open={menuOpen} class="workspace-tools">
				<label class="tool-label"><span>Project</span><select aria-label="Active project" value={workspace.project?.project_key ?? ''} disabled={switchingProject} onchange={chooseProject}>
					{#each workspace.projects as item}<option value={item.project_key}>{item.project_name}</option>{/each}
				</select></label>
				{#if switchError}<span class="switch-error" role="alert">{switchError}</span>{/if}
				{#if workspace.user}<UserMenu />{/if}
				<button class="nav-toggle" aria-expanded={menuOpen} onclick={() => menuOpen = !menuOpen}>Menu</button>
			</div>
		</header>
	{/if}
	<main class="workspace-main">
		{#if workspace.project?.project_key === page.params.project}{@render children()}{/if}
	</main>
	{#if !isExplorerRoute}
		<footer class="workspace-status" aria-label="Application status">
			<span><strong>{workspace.project?.project_name ?? 'No project'}</strong> · {workspace.server}</span>
			{#if queueState === 'current' && queue}
				<span>{(queue.leased ?? 0) + (queue.working ?? 0)} active · {queue.queued ?? 0} queued{#if queue.paused} · {queue.paused} paused{/if}</span>
			{:else if queueState === 'unavailable'}
				<span>Queue status unavailable</span>
			{:else}
				<span>Checking queue</span>
			{/if}
		</footer>
	{/if}
</div>
