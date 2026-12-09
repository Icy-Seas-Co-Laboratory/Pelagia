<script lang="ts">
	import { appPath } from '#lib/app-path';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { untrack } from 'svelte';
	import UserMenu from '../lib/account/UserMenu.svelte';
	import { groupServersByAccess } from '../lib/connection-directory';
	import ProjectCreateForm, { type ProjectCreationRequest } from '../lib/projects/ProjectCreateForm.svelte';
	import { getWorkspace, type ConnectionState } from '#lib/workspace.svelte';

	const workspace = getWorkspace();
	let username = $state('');
	let password = $state('');
	let error = $state('');
	let busy = $state(false);
	let showProjectForm = $state(false);
	let storageEncodings = $state<string[]>([]);
	let showServerForm = $state(false);
	let serverName = $state('');
	let serverAddress = $state('');
	let serverError = $state('');
	let addingServer = $state(false);
	let probes: AbortController | undefined;
	let credentialIndex = $state(0);
	const selectedServer = $derived(workspace.servers.find((entry) => entry.url === workspace.server));
	const serverGroups = $derived(groupServersByAccess(workspace.servers));
	const selectedCredentials = $derived(selectedServer?.credentials?.[credentialIndex]);
	const mixedContent = $derived(page.url.protocol === 'https:' && workspace.server.startsWith('http://') &&
		!['localhost', '127.0.0.1', '[::1]'].includes(new URL(workspace.server).hostname));

	$effect(() => {
		// Login details belong to one endpoint, including public demo details.
		void workspace.server;
		credentialIndex = 0;
		username = '';
		password = '';
		error = '';
	});

	const projectChooserRequested = $derived(
		page.url.searchParams.get('create') === 'project' || page.url.searchParams.get('projects') === 'choose'
	);

	$effect(() => {
		if (page.url.searchParams.get('create') === 'project') showProjectForm = true;
		if (workspace.project && !projectChooserRequested) void openProject(true);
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

	$effect(() => {
		const client = workspace.client;
		storageEncodings = [];
		if (!client) return;
		const controller = new AbortController();
		const signal = AbortSignal.any([controller.signal, workspace.signal]);
		void client.request<unknown>('/system/capabilities', { signal }).then((body) => {
			if (signal.aborted || !body || typeof body !== 'object') return;
			const supported = (body as { supported?: unknown }).supported;
			if (!supported || typeof supported !== 'object') return;
			const encodings = (supported as { image_encodings?: unknown }).image_encodings;
			const availability = (supported as { image_codec_availability?: unknown }).image_codec_availability;
			if (!Array.isArray(encodings) || !availability || typeof availability !== 'object') return;
			storageEncodings = encodings.filter((encoding): encoding is string =>
				typeof encoding === 'string' && (availability as Record<string, unknown>)[encoding] === true
			);
		}).catch(() => undefined);
		return () => controller.abort();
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
		const project = appPath(`/projects/${encodeURIComponent(workspace.project.project_key)}`);
		const requested = page.url.searchParams.get('next');
		await goto(requested === project || requested?.startsWith(`${project}/`) || requested?.startsWith(`${project}?`) ? requested : project, { replace });
	}

	async function createProject(request: ProjectCreationRequest) {
		busy = true; error = '';
		try {
			await workspace.createProject(request.project_key, request.project_name, {
				description: request.description,
				metadata: request.metadata,
				storage_settings: request.storage_settings
			});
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
	{#if workspace.client}<div class="chooser-account"><UserMenu /></div>{/if}
	<section class="login-card" aria-labelledby="login-title">
		<img class="login-brand" src={appPath('/brand/pelagia_icon.png')} alt="" />
		{#if workspace.project && !projectChooserRequested}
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
			{#if error && !(workspace.canCreateProject && (showProjectForm || !workspace.projects.length))}<p class="form-error" role="alert">{error}</p>{/if}
			{#if workspace.canCreateProject}
				{#if showProjectForm || !workspace.projects.length}
					<ProjectCreateForm onsubmit={createProject} oncancel={workspace.projects.length ? () => { showProjectForm = false; } : undefined} {busy} {error} {storageEncodings} />
				{:else}
					<button type="button" class="quiet directory-action" disabled={busy} onclick={() => { showProjectForm = true; error = ''; }}>New project</button>
				{/if}
			{/if}
			<button type="button" class="quiet return-to-login" disabled={busy} onclick={() => { error = ''; showProjectForm = false; void workspace.logout(); }}>Use another account or server</button>
		{:else}
			<h1 id="login-title">Sign in to Pelagia</h1>
			{#if page.data.discovery}
				<div class="discovery-summary">
					{#if page.data.discovery.directory}
						<p>{page.data.discovery.directory.name}</p>
						{#if page.data.discovery.directory.description}<p class="muted">{page.data.discovery.directory.description}</p>{/if}
						{#if page.data.discovery.directory.rejected}<p class="muted" role="status">{page.data.discovery.directory.rejected} unsupported server {page.data.discovery.directory.rejected === 1 ? 'entry was' : 'entries were'} omitted. Check server names and HTTP or HTTPS API addresses.</p>{/if}
					{:else}
						<p class="muted" role="status">Server discovery is unavailable. Configured and personal servers are still available.</p>
					{/if}
				</div>
			{/if}
			<div class="server-field">
				<div class="server-picker">
					<label for="server">Server</label>
					<select id="server" value={workspace.server} disabled={busy || addingServer} onchange={(event) => { error = ''; workspace.setServer(event.currentTarget.value); }}>
						{#each serverGroups as group (group.label)}
							<optgroup label={group.label}>
								{#each group.servers as entry (entry.url)}
									<option value={entry.url}>{entry.name} · {connectionLabel[workspace.serverStatus(entry.url)]} · {entry.url}</option>
								{/each}
							</optgroup>
						{/each}
					</select>
				</div>
				{#if !page.data.desktop}<button type="button" class="quiet add-server" aria-label="Add server" title="Add server" aria-expanded={showServerForm} disabled={busy || addingServer} onclick={() => { showServerForm = !showServerForm; serverError = ''; }}>+</button>{/if}
			</div>
			<p class="server-status" aria-live="polite">
				<span class="connection-status" class:available={workspace.connection === 'available'} class:unavailable={workspace.connection === 'unavailable'} class:incompatible={workspace.connection === 'incompatible'}>
					{connectionLabel[workspace.connection]}
				</span>
				<span class="server-address">{page.data.desktopApi ?? workspace.server}</span>
			</p>
			{#if selectedServer?.description}<p class="server-description muted">{selectedServer.description}</p>{/if}
			{#if selectedServer?.access?.length}<p class="server-description muted">Access: {selectedServer.access.join(' / ')}{selectedServer.access.some((access) => access === 'vpn' || access === 'lan') ? ' · Connect to the required network before signing in.' : ''}</p>{/if}
			{#if mixedContent}<p class="server-description muted" role="status">Your browser may block this HTTP server from an HTTPS page. Open Pelagia over HTTP on the VPN, or connect through a same-origin proxy.</p>{/if}
			{#if page.data.desktop}<p class="muted">Use the application's Connection menu to choose another server.</p>{/if}
			{#if showServerForm}
				<form class="server-form" aria-label="Add a server" onsubmit={(event) => { event.preventDefault(); void addServer(); }}>
					<label>Server name <input bind:value={serverName} maxlength="64" required /></label>
					<label>API address <input bind:value={serverAddress} maxlength="400" spellcheck="false" required /></label>
					<small class="muted">Use an HTTP or HTTPS API address. Additions are saved in this browser.</small>
					{#if serverError}<p class="form-error" role="alert">{serverError}</p>{/if}
					<button disabled={addingServer}>{addingServer ? 'Saving…' : 'Save server'}</button>
				</form>
			{/if}
			<form onsubmit={(event) => { event.preventDefault(); void submit(); }}>
				{#if selectedCredentials}
					<div class="public-credentials">
						{#if selectedServer?.credentials && selectedServer.credentials.length > 1}
							<label>Demo account
								<select bind:value={credentialIndex} disabled={busy || addingServer} onchange={() => { username = ''; password = ''; error = ''; }}>
									{#each selectedServer.credentials as account, index}
										<option value={index}>{account.name ?? account.username}{account.role ? ` · ${account.role}` : ''}</option>
									{/each}
								</select>
							</label>
						{/if}
						<button type="button" class="quiet" disabled={busy || addingServer} onclick={() => { if (selectedCredentials) { username = selectedCredentials.username; password = selectedCredentials.password; } }}>Use advertised demo credentials</button>
						<small class="muted">These login details are publicly listed by the server directory.</small>
					</div>
				{/if}
				<label>Username <input bind:value={username} autocomplete="username" required /></label>
				<label>Password <input bind:value={password} type="password" autocomplete="current-password" required /></label>
				{#if error}<p class="form-error" role="alert">{error}</p>{/if}
				<button disabled={busy || addingServer}>{busy ? 'Signing in…' : 'Sign in'}</button>
			</form>
		{/if}
	</section>
</main>

<style>
	.chooser-account { position: absolute; right: 1rem; top: 1rem; }
	.discovery-summary { margin-top: 1rem; overflow-wrap: anywhere; }
	.discovery-summary p, .server-description { margin: .35rem 0; }
	.public-credentials { display: grid; gap: .35rem; }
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
