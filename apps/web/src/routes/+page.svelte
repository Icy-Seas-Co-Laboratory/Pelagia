<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { onMount } from 'svelte';
	import { getWorkspace } from '#lib/workspace.svelte';

	const workspace = getWorkspace();
	let username = $state('');
	let password = $state('');
	let projectKey = $state('');
	let projectName = $state('');
	let server = $state(workspace.server);
	let error = $state('');
	let busy = $state(false);
	onMount(() => {
		if (workspace.project) void openProject(true);
		else if (!workspace.projectCreationRequired) void workspace.checkConnection();
	});

	function checkServer() {
		error = '';
		try {
			workspace.setServer(server);
			void workspace.checkConnection();
		} catch (reason) {
			error = reason instanceof Error ? reason.message : 'Server address is invalid.';
		}
	}

	async function submit() {
		busy = true; error = '';
		try {
			workspace.setServer(server);
			await workspace.login(username, password, projectKey);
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
		{:else if workspace.projectCreationRequired}
			<h1 id="login-title">Create your first project</h1>
			<p class="muted">This administrator account needs its first project. Create one to continue.</p>
			<form onsubmit={(event) => { event.preventDefault(); createProject(); }}>
				<label>Project key <input bind:value={projectKey} autocomplete="organization" required /></label>
				<label>Project name <span class="optional">optional</span><input bind:value={projectName} autocomplete="organization-title" /></label>
				{#if error}<p class="form-error" role="alert">{error}</p>{/if}
				<button disabled={busy}>{busy ? 'Creating…' : 'Create project'}</button>
			</form>
			{#if workspace.projects.length}
				<section class="project-recovery" aria-label="Available projects">
					<p class="muted">A project may already have been created. Open it to continue.</p>
					{#each workspace.projects as item}
						<button class="quiet project-choice" disabled={busy} onclick={() => selectProject(item.project_key)}>Open {item.project_name}</button>
					{/each}
				</section>
			{/if}
			<button class="quiet return-to-login" disabled={busy} onclick={() => workspace.logout()}>Use another account or server</button>
		{:else}
			<h1 id="login-title">Sign in to Pelagia</h1>
			<form onsubmit={(event) => { event.preventDefault(); submit(); }}>
				<label>Server <input bind:value={server} list="servers" autocomplete="url" onchange={checkServer} required /></label>
				<datalist id="servers">{#each workspace.servers as option}<option value={option}></option>{/each}</datalist>
				<label>Username <input bind:value={username} autocomplete="username" required /></label>
				<label>Password <input bind:value={password} type="password" autocomplete="current-password" required /></label>
				<label>Project key <span class="optional">optional</span><input bind:value={projectKey} autocomplete="organization" /></label>
				{#if error}<p class="form-error" role="alert">{error}</p>{/if}
				<button disabled={busy}>{busy ? 'Connecting…' : 'Sign in'}</button>
			</form>
			<p class="connection">Server availability: {workspace.connection === 'incompatible' ? 'does not provide the Pelagia v2 API' : workspace.connection}</p>
		{/if}
	</section>
</main>
