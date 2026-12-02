<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { getWorkspace } from '#lib/workspace.svelte';

	let { children } = $props();
	const workspace = getWorkspace();
	let menuOpen = $state(false);
	let switchingProject = $state(false);
	let switchError = $state('');
	type QueueTotals = { queued?: number; leased?: number; working?: number; paused?: number };
	let queue = $state<QueueTotals | null>(null);
	let queueState = $state<'checking' | 'current' | 'unavailable'>('checking');
	const modes = [
		{ id: 'import', detail: 'Register sources' },
		{ id: 'process', detail: 'Build processing runs' },
		{ id: 'review', detail: 'Inspect observations' },
		{ id: 'export', detail: 'Deliver products' },
	];

	$effect(() => {
		if (!workspace.client || !workspace.project) {
			void goto(`/?next=${encodeURIComponent(page.url.pathname + page.url.search)}`);
		} else if (page.params.project !== workspace.project.project_key) {
			void goto(`/projects/${encodeURIComponent(workspace.project.project_key)}/process`);
		}
	});
	function active(mode: string) { return page.route.id?.split('/').at(-1) === mode; }
	const activeMode = $derived(modes.find((mode) => active(mode.id)) ?? modes[1]);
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
		async function refreshQueue() {
			if (!client || checking || document.hidden || lifetime.signal.aborted) return;
			checking = true;
			try {
				const data = await client.request<{ total: QueueTotals }>('/jobs/summary?status=queued,leased,working,paused', {
					signal: AbortSignal.any([lifetime.signal, AbortSignal.timeout(5_000)]),
				});
				if (!lifetime.signal.aborted) { queue = data.total; queueState = 'current'; }
			} catch {
				if (!lifetime.signal.aborted) queueState = 'unavailable';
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
	function connectionLabel(): string {
		const state = workspace.connection;
		return state === 'available' ? 'API connected' : state === 'incompatible' ? 'Incompatible API' : state === 'unavailable' ? 'API unavailable' : 'Checking connection';
	}
</script>

<div class="workspace-shell">
	<header class="workspace-header">
		<a class="wordmark" href={`/projects/${encodeURIComponent(workspace.project?.project_key ?? '')}/review`} aria-label="Pelagia workspace home">
			<img src="/brand/pelagia_icon.png" alt="" aria-hidden="true" />
			<strong>Pelagia</strong>
		</a>
		<nav class:open={menuOpen} class="mode-tabs" aria-label="Workspace modes">
			{#each modes as mode}
				<a class:active={active(mode.id)} aria-current={active(mode.id) ? 'page' : undefined} href={`/projects/${encodeURIComponent(page.params.project ?? '')}/${mode.id}`} onclick={() => menuOpen = false}>
					<strong>{mode.id}</strong>
				</a>
			{/each}
		</nav>
		<div class:open={menuOpen} class="workspace-tools">
			<label class="tool-label"><span>Project</span><select aria-label="Active project" value={workspace.project?.project_key ?? ''} disabled={switchingProject} onchange={chooseProject}>
				{#each workspace.projects as item}<option value={item.project_key}>{item.project_name}</option>{/each}
			</select></label>
			<label class="image-toggle"><input type="checkbox" checked={workspace.invertImages} onchange={(event) => workspace.setImageInversion(event.currentTarget.checked)} />Invert images</label>
			<label class="tool-label"><span>Theme</span><select aria-label="Color theme" value={workspace.theme} onchange={(event) => workspace.setTheme((event.currentTarget as HTMLSelectElement).value as 'system' | 'light' | 'dark')}>
				<option value="system">System</option><option value="light">Light</option><option value="dark">Dark</option>
			</select></label>
			<button class="quiet" onclick={() => workspace.logout().then(() => goto('/'))}>Log out</button>
			<button class="nav-toggle" aria-expanded={menuOpen} onclick={() => menuOpen = !menuOpen}>Menu</button>
		</div>
	</header>
	<div class="workspace-context">
		<div class="workspace-context-copy"><strong>{activeMode.id}</strong><span>{activeMode.detail} in {workspace.project?.project_name ?? 'this project'}</span></div>
		{#if switchError}<span class="switch-error" role="alert">{switchError}</span>{/if}
		<span class:available={workspace.connection === 'available'} class:unavailable={workspace.connection === 'unavailable'} class:incompatible={workspace.connection === 'incompatible'} class="connection-status">{connectionLabel()}</span>
	</div>
	<main class="workspace-main">
		{#if workspace.project?.project_key === page.params.project}{@render children()}{/if}
	</main>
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
</div>
