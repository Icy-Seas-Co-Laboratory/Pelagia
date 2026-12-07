<script lang="ts">
	import { appPath } from '#lib/app-path';
	import { getWorkspace } from '#lib/workspace.svelte';
	import UserMenu from '../../lib/account/UserMenu.svelte';
	import AdminProjects from '../../lib/administration/AdminProjects.svelte';
	import AdminPeople from '../../lib/administration/AdminPeople.svelte';
	import AdminWorkers from '../../lib/administration/AdminWorkers.svelte';
	import AdminSettings from '../../lib/administration/AdminSettings.svelte';
	import '../../lib/administration/administration.css';
	const workspace = getWorkspace();
	let tab = $state<'overview' | 'projects' | 'people' | 'workers' | 'settings'>('overview');
	type StoreStatus = { configured?: boolean; initialized?: boolean; healthy?: boolean; error?: string };
	type Overview = { postgres: { healthy: boolean; schema?: string; error?: string }; database?: { schema?: string; ready?: boolean; migrations?: { pending_count?: number } }; storage: { cold: StoreStatus; hot: StoreStatus }; queue: Record<string, number>; workers: Record<string, number> };
	let overview = $state<Overview | null>(null);
	let loading = $state(false);
	let error = $state('');
	let refresh = $state(0);
	const allowed = $derived(workspace.canAdminSystem || workspace.canManageProject);
	const back = $derived(appPath(workspace.project ? `/projects/${encodeURIComponent(workspace.project.project_key)}/review` : '/?projects=choose'));
	$effect(() => {
		const client = workspace.client, signal = workspace.signal, global = workspace.canAdminSystem;
		refresh;
		const scope = new AbortController();
		overview = null; error = ''; loading = false;
		if (!client || !global || tab !== 'overview') return;
		loading = true;
		void client.request<Overview>('/v2/administration/overview', { signal: AbortSignal.any([signal, scope.signal]), cache: 'no-store' })
			.then((result) => { if (!signal.aborted && !scope.signal.aborted) overview = result; })
			.catch((reason) => { if (!signal.aborted && !scope.signal.aborted) error = reason instanceof Error ? reason.message : 'Unable to load system status.'; })
			.finally(() => { if (!signal.aborted && !scope.signal.aborted) loading = false; });
		return () => scope.abort();
	});
</script>

<svelte:head><title>Administration · Pelagia</title></svelte:head>
<div class="administration-shell">
	<header class="administration-header"><a class="wordmark" href={back}><img src={appPath('/brand/pelagia_icon.png')} alt="" /><strong>Pelagia</strong></a><span class="header-context">{workspace.canAdminSystem ? 'System administration' : 'Project administration'}</span>{#if workspace.client}<UserMenu />{/if}</header>
	{#if !workspace.client}<main class="access-state"><h1>Sign in required</h1><p>Sign in to manage authorized projects and system settings.</p><a href={appPath('/')}>Sign in</a></main>
	{:else if !allowed}<main class="access-state"><h1>Administration unavailable</h1><p>Your account does not have administration permission for this project or server.</p><a href={back}>Return to workspace</a></main>
	{:else}
		<nav class="administration-nav" aria-label="Administration sections">{#if workspace.canAdminSystem}<button class:active={tab === 'overview'} aria-current={tab === 'overview' ? 'page' : undefined} onclick={() => tab = 'overview'}>Overview</button>{/if}<button class:active={tab === 'projects' || !workspace.canAdminSystem && tab === 'overview'} aria-current={tab === 'projects' ? 'page' : undefined} onclick={() => tab = 'projects'}>Projects</button><button class:active={tab === 'people'} aria-current={tab === 'people' ? 'page' : undefined} onclick={() => tab = 'people'}>People</button>{#if workspace.canAdminSystem}<button class:active={tab === 'workers'} aria-current={tab === 'workers' ? 'page' : undefined} onclick={() => tab = 'workers'}>Workers</button><button class:active={tab === 'settings'} aria-current={tab === 'settings' ? 'page' : undefined} onclick={() => tab = 'settings'}>Settings</button>{/if}<a href={back}>Return to workbench</a></nav>
		<main class="administration-main"><div class="section-title"><div><p class="eyebrow">{workspace.canAdminSystem ? 'Server management' : workspace.project?.project_name}</p><h1>{tab === 'overview' && workspace.canAdminSystem ? 'System overview' : tab === 'people' ? 'People and access' : tab === 'workers' ? 'Workers' : tab === 'settings' ? 'Settings' : 'Projects'}</h1></div>{#if tab === 'overview' && workspace.canAdminSystem}<button class="quiet" disabled={loading} onclick={() => refresh++}>Refresh status</button>{/if}</div>
		{#if tab === 'overview' && workspace.canAdminSystem}
			{#if error}<p class="form-error" role="alert">{error}</p>{/if}{#if loading}<p role="status">Checking system status…</p>{/if}
			{#if overview}<section class="system-overview" aria-label="System health"><div class="health-grid"><section><h2>PostgreSQL</h2><strong class:good={overview.postgres?.healthy}>{overview.postgres?.healthy ? 'Connected' : 'Unavailable'}</strong><p class="muted">{overview.postgres?.schema ?? overview.database?.schema ?? 'Operational database'}</p>{#if overview.database?.ready === false}<p class="form-error">Database schema requires attention{overview.database.migrations?.pending_count ? ` · ${overview.database.migrations.pending_count} pending migrations` : ''}.</p>{/if}{#if overview.postgres?.error}<p class="form-error">{overview.postgres.error}</p>{/if}</section>{#each (['cold', 'hot'] as const) as tier}<section><h2>{tier === 'cold' ? 'Cold payload store' : 'Hot payload store'}</h2><strong>{overview.storage?.[tier]?.healthy ? 'Connected' : overview.storage?.[tier]?.configured === false ? 'Not configured' : overview.storage?.[tier]?.initialized ? 'Initialized' : 'Unavailable'}</strong><p class="muted">{overview.storage?.[tier]?.error ?? 'Scientific image payload storage'}</p></section>{/each}</div><section class="status-section"><h2>Job queue</h2><dl class="status-metrics">{#each Object.entries(overview.queue ?? {}) as [key, count]}{#if typeof count === 'number'}<div><dt>{key.replaceAll('_', ' ')}</dt><dd>{count.toLocaleString()}</dd></div>{/if}{:else}<p class="muted">No jobs recorded.</p>{/each}</dl></section><section class="status-section"><h2>Workers</h2><dl class="status-metrics">{#each Object.entries(overview.workers ?? {}) as [key, count]}{#if typeof count === 'number'}<div><dt>{key.replaceAll('_', ' ')}</dt><dd>{count.toLocaleString()}</dd></div>{/if}{:else}<p class="muted">No worker summary available.</p>{/each}</dl><p class="muted">Status is a snapshot. Refresh to check for changes.</p></section></section>{/if}
		{:else if tab === 'people'}<AdminPeople />{:else if tab === 'workers' && workspace.canAdminSystem}<AdminWorkers />{:else if tab === 'settings' && workspace.canAdminSystem}<AdminSettings />{:else}<AdminProjects />{/if}
		</main>
	{/if}
	<footer class="administration-footer"><span>{workspace.server}</span><span>{workspace.project?.project_name ?? 'No active project'}</span></footer>
</div>
