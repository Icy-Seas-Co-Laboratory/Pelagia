<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { onMount } from 'svelte';
	import { getWorkspace } from '$lib/workspace.svelte';

	const workspace = getWorkspace();
	let username = $state('');
	let password = $state('');
	let projectKey = $state('');
	let server = $state(workspace.server);
	let error = $state('');
	let busy = $state(false);
	onMount(() => { void workspace.checkConnection(); });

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
			if (workspace.project) {
				const project = `/projects/${encodeURIComponent(workspace.project.project_key)}`;
				const requested = page.url.searchParams.get('next');
				await goto(requested?.startsWith(`${project}/`) ? requested : `${project}/process`);
			}
		} catch (reason) { error = reason instanceof Error ? reason.message : 'Unable to sign in.'; }
		finally { busy = false; }
	}
</script>

<main class="login-shell">
	<section class="login-card" aria-labelledby="login-title">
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
		<p class="connection">Server availability: {workspace.connection}</p>
	</section>
</main>
