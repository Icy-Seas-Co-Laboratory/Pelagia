<script lang="ts">
	import { appPath } from '#lib/app-path';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import UserMenu from '../../../lib/account/UserMenu.svelte';
	import ProjectConfiguration from '../../../lib/projects/ProjectConfiguration.svelte';
	import { getWorkspace } from '#lib/workspace.svelte';
	import { openHelp, type HelpTopicId } from '../../../lib/help/topics';

	let { children } = $props();
	const workspace = getWorkspace();
	let menuOpen = $state(false);
	let switchingProject = $state(false);
	let switchError = $state('');
	let projectConfigurationButton = $state<HTMLButtonElement>();
	type QueueTotals = { queued?: number; leased?: number; working?: number; paused?: number };
	let queue = $state<QueueTotals | null>(null);
	let queueState = $state<'checking' | 'current' | 'unavailable'>('checking');
	const modes = ['status', 'import', 'process', 'review', 'export'];
	const isExplorerRoute = $derived(page.route.id?.split('/').at(-1) === 'explorer');
	const projectSettings = $derived.by(() => {
		const value = page.url.searchParams.get('project_settings');
		return value === 'collections' || value === 'storage' || value === 'vocabulary' ? value : null;
	});
	const projectSettingsHref = $derived.by(() => {
		const url = new URL(page.url.href);
		url.searchParams.set('project_settings', 'vocabulary');
		return `${url.pathname}${url.search}`;
	});
	async function closeProjectSettings() {
		const url = new URL(page.url.href);
		url.searchParams.delete('project_settings');
		await goto(`${url.pathname}${url.search}`, { replaceState: true });
		projectConfigurationButton?.focus();
	}
	function openProjectSettings() { void goto(projectSettingsHref); }

	$effect(() => {
		if (!workspace.client || !workspace.project) {
			void goto(appPath(`/?next=${encodeURIComponent(page.url.pathname + page.url.search)}`));
		} else if (page.params.project !== workspace.project.project_key) {
			void goto(appPath(`/projects/${encodeURIComponent(workspace.project.project_key)}`));
		}
	});
	const modeHelp = $derived<HelpTopicId>(isExplorerRoute ? 'processing' : active('import') ? 'imports-and-collections' : active('process') ? 'processing' : active('review') ? 'annotation' : active('export') ? 'exports' : 'getting-started');
	function active(mode: string) { const route = page.route.id?.split('/').at(-1); return (mode === 'status' && page.route.id === '/projects/[project]') || route === mode || (mode === 'import' && page.route.id?.startsWith('/projects/[project]/import/')) || (mode === 'process' && (route === 'presets' || route === 'explorer' || page.route.id?.startsWith('/projects/[project]/process/'))); }
	async function chooseProject(event: Event) {
		const select = event.currentTarget as HTMLSelectElement;
		const key = select.value;
		if (key === workspace.project?.project_key) return;
		switchError = '';
		switchingProject = true;
		try {
			await workspace.switchProject(key);
			menuOpen = false;
			if (workspace.project) await goto(appPath(`/projects/${encodeURIComponent(workspace.project.project_key)}`));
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
			<a class="wordmark explorer-wordmark" href={appPath(`/projects/${encodeURIComponent(page.params.project ?? '')}/presets`)} aria-label="Return to Processing presets">
				<img src={appPath('/brand/pelagia_icon.png')} alt="" aria-hidden="true" />
				<strong>Pelagia Explorer</strong>
			</a>
			<a class="explorer-return" href={appPath(`/projects/${encodeURIComponent(page.params.project ?? '')}/presets`)}>Back to presets</a>
			<div class="explorer-tools">
				<button class="workspace-help" type="button" onclick={(event) => openHelp(modeHelp, event.currentTarget)}>Help</button>
				{#if workspace.user}<UserMenu />{/if}
			</div>
		</header>
	{:else}
		<header class="workspace-header">
			<a class="wordmark" href={appPath(`/projects/${encodeURIComponent(workspace.project?.project_key ?? '')}`)} aria-label="Pelagia workspace home">
				<img src={appPath('/brand/pelagia_icon.png')} alt="" aria-hidden="true" />
				<strong>Pelagia</strong>
			</a>
			<nav class:open={menuOpen} class="mode-tabs" aria-label="Workspace modes">
				{#each modes as mode}
					<a class:active={active(mode)} aria-current={active(mode) ? 'page' : undefined} href={appPath(`/projects/${encodeURIComponent(page.params.project ?? '')}${mode === 'status' ? '' : `/${mode}`}`)} onclick={() => menuOpen = false}>
						<strong>{mode[0].toUpperCase() + mode.slice(1)}</strong>
					</a>
				{/each}
			</nav>
			<div class:open={menuOpen} class="workspace-tools">
				<label class="tool-label"><span>Project</span><select aria-label="Active project" value={workspace.project?.project_key ?? ''} disabled={switchingProject} onchange={chooseProject}>
					{#each workspace.projects as item}<option value={item.project_key}>{item.project_name}</option>{/each}
				</select></label>
				<button class="project-settings" bind:this={projectConfigurationButton} type="button" aria-label="Project configuration" aria-expanded={Boolean(projectSettings)} title="Project configuration" onclick={openProjectSettings}>⚙</button>
				<button class="workspace-help" type="button" onclick={(event) => openHelp(modeHelp, event.currentTarget)}>Help</button>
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
		<ProjectConfiguration open={projectSettings !== null} section={projectSettings ?? 'vocabulary'} onclose={closeProjectSettings} />
	{/if}
</div>
