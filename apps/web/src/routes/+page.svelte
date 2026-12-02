<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { onMount, untrack } from 'svelte';
	import { getWorkspace, type ConnectionState } from '#lib/workspace.svelte';

	const workspace = getWorkspace();
	let username = $state('');
	let password = $state('');
	let projectKey = $state('');
	let projectName = $state('');
	let error = $state('');
	let busy = $state(false);
	let showProjectForm = $state(false);
	let showServerForm = $state(false);
	let serverName = $state('');
	let serverAddress = $state('');
	let serverError = $state('');
	let addingServer = $state(false);
	let probes: AbortController | undefined;

	onMount(() => {
		if (workspace.project) void openProject(true);
	});

	$effect(() => {
		if (workspace.client) return;
		const scope = new AbortController();
		probes = scope;
		for (const entry of untrack(() => workspace.servers)) {
			void workspace.checkConnection(entry.url, scope.signal);
		}
		return () => scope.abort();
	});

	const connectionLabel: Record<ConnectionState, string> = {
		unknown: 'Checking…', available: 'Available', unavailable: 'Unavailable', incompatible: 'Incompatible API'
	};

	async function addServer() {
		if (!probes) return;
		addingServer = true;
		serverError = '';
		const { signal } = probes;
		try {
			const url = await workspace.addServer({ name: serverName, url: serverAddress }, signal);
			if (signal.aborted) return;
			workspace.setServer(url);
			void workspace.checkConnection(url, signal);
			serverName = '';
			serverAddress = '';
			showServerForm = false;
			error = '';
		} catch (reason) {
			serverError = reason instanceof Error ? reason.message : 'Unable to add the server.';
		} finally {
			addingServer = false;
		}
	}

	async function submit() {
		busy = true; error = '';
		try {
			await workspace.login(username, password);
			password = '';
			if (workspace.project) await openProject();
		} catch (reason) { error = reason instanceof Error ? reason.message : 'Unable to sign in.'; }
		finally { busy = false; }
	}

	async function openProject(replace = false) {
		if (!workspace.project) return;
		const project = `/projects/${encodeURIComponent(workspace.project.project_key)}`;
		const requested = page.url.searchParams.get('next');
		await goto(requested?.startsWith(`${project}/`) ? requested : `${project}/process`, { replace });
	}

	async function createProject() {
		busy = true; error = '';
		try {
			await workspace.createProject(projectKey, projectName);
			await openProject();
		} catch (reason) { error = reason instanceof Error ? reason.message : 'Unable to create the project.'; }
		finally { busy = false; }
	}

	async function selectProject(key: string) {
		busy = true; error = '';
		try {
			await workspace.switchProject(key);
			await openProject();
		} catch (reason) { error = reason instanceof Error ? reason.message : 'Unable to open the project.'; }
		finally { busy = false; }
	}
</script>

<main class="login-shell">
	<section class="login-card" aria-labelledby="login-title">
		<img class="login-brand" src="/brand/pelagia_icon.png" alt="" />
		{#if workspace.project}
			<h1 id="login-title">Opening project…</h1>
		{:else if workspace.client}
			<h1 id="login-title">Choose a project</h1>
			<p class="muted">Signed in to {workspace.servers.find((entry) => entry.url === workspace.server)?.name ?? workspace.server}.</p>
			{#if workspace.projects.length}
				<div class="project-list" aria-label="Available projects" role="group">
					{#each workspace.projects as item (item.project_key)}
						<button type="button" class="quiet project-choice" aria-label={`Open ${item.project_name}`} aria-describedby={item.project_name === item.project_key ? undefined : `project-key-${item.id}`} disabled={busy} onclick={() => selectProject(item.project_key)}>
							<span>{item.project_name}</span>
							{#if item.project_name !== item.project_key}<small id={`project-key-${item.id}`}>{item.project_key}</small>{/if}
						</button>
					{/each}
				</div>
			{:else}
				<p class="muted">{workspace.canCreateProject ? 'Create a project to open the workspace.' : 'No projects are assigned to this account. Contact your Pelagia administrator for access.'}</p>
			{/if}
			{#if error}<p class="form-error" role="alert">{error}</p>{/if}
			{#if workspace.canCreateProject}
				{#if showProjectForm || !workspace.projects.length}
					<form aria-label="Create a project" onsubmit={(event) => { event.preventDefault(); void createProject(); }}>
						<label>Project key <input bind:value={projectKey} autocomplete="off" required /></label>
						<label>Project name <span class="optional">optional</span><input bind:value={projectName} /></label>
						<button disabled={busy}>{busy ? 'Creating…' : 'Create project'}</button>
						{#if workspace.projects.length}
							<button type="button" class="quiet" disabled={busy} onclick={() => { showProjectForm = false; }}>Cancel</button>
						{/if}
					</form>
				{:else}
					<button type="button" class="quiet directory-action" disabled={busy} onclick={() => { showProjectForm = true; error = ''; }}>New project</button>
				{/if}
			{/if}
			<button type="button" class="quiet return-to-login" disabled={busy} onclick={() => { error = ''; showProjectForm = false; void workspace.logout(); }}>Use another account or server</button>
		{:else}
			<h1 id="login-title">Sign in to Pelagia</h1>
			<div class="server-field">
				<div class="server-picker">
					<label for="server">Server</label>
					<select id="server" value={workspace.server} disabled={busy || addingServer} onchange={(event) => { error = ''; workspace.setServer(event.currentTarget.value); }}>
						{#each workspace.servers as entry (entry.url)}
							<option value={entry.url}>{entry.name} · {connectionLabel[workspace.serverStatus(entry.url)]} · {entry.url}</option>
						{/each}
					</select>
				</div>
				<button type="button" class="quiet add-server" aria-label="Add server" title="Add server" aria-expanded={showServerForm} disabled={busy || addingServer} onclick={() => { showServerForm = !showServerForm; serverError = ''; }}>+</button>
			</div>
			<p class="server-status" aria-live="polite">
				<span class="connection-status" class:available={workspace.connection === 'available'} class:unavailable={workspace.connection === 'unavailable'} class:incompatible={workspace.connection === 'incompatible'}>
					{connectionLabel[workspace.connection]}
				</span>
				<span class="server-address">{workspace.server}</span>
			</p>
			{#if showServerForm}
				<form class="server-form" aria-label="Add a server" onsubmit={(event) => { event.preventDefault(); void addServer(); }}>
					<label>Server name <input bind:value={serverName} maxlength="64" required /></label>
					<label>API address <input bind:value={serverAddress} maxlength="400" spellcheck="false" required /></label>
					<small class="muted">Use an HTTPS API address. Additions are saved in this browser.</small>
					{#if serverError}<p class="form-error" role="alert">{serverError}</p>{/if}
					<button disabled={addingServer}>{addingServer ? 'Saving…' : 'Save server'}</button>
				</form>
			{/if}
			<form onsubmit={(event) => { event.preventDefault(); void submit(); }}>
				<label>Username <input bind:value={username} autocomplete="username" required /></label>
				<label>Password <input bind:value={password} type="password" autocomplete="current-password" required /></label>
				{#if error}<p class="form-error" role="alert">{error}</p>{/if}
				<button disabled={busy || addingServer}>{busy ? 'Signing in…' : 'Sign in'}</button>
			</form>
		{/if}
	</section>
</main>

<style>
	.server-field { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: end; gap: var(--wb-space-2); margin-top: 1.45rem; }
	.server-picker { display: grid; gap: .35rem; min-width: 0; }
	select { width: 100%; min-width: 0; }
	button.add-server { width: var(--wb-control-standard); padding: 0; border-color: var(--wb-divider-strong); font-size: 1.2rem; line-height: 1; }
	.server-status { display: flex; flex-wrap: wrap; gap: .25rem .75rem; margin: .4rem 0 0; }
	.server-address { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); overflow-wrap: anywhere; }
	.server-form { padding: var(--wb-space-3); border: 1px solid var(--wb-divider); border-radius: var(--wb-radius-control); background: var(--wb-surface-subtle); }
	.project-list { display: grid; gap: var(--wb-space-2); max-height: min(40dvh, 20rem); overflow-y: auto; margin: 1rem 0; padding: 3px; }
	button.project-choice { display: grid; gap: .1rem; border-color: var(--wb-divider-strong); text-align: left; overflow-wrap: anywhere; }
	.project-choice small { color: var(--wb-text-secondary); font-weight: 400; }
	button.project-choice:hover, button.add-server:hover { background: var(--wb-accent-soft); }
	button.directory-action, button.return-to-login { display: block; padding-inline: 0; }
	button.directory-action { color: var(--wb-accent-strong); }
	button.return-to-login { margin-top: 1.2rem; }
</style>
