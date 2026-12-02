<script lang="ts">
	import { getWorkspace } from '$lib/workspace.svelte';

	type Export = { id: string; status: string; created_at: string; artifact_size_bytes?: number | null };
	const workspace = getWorkspace();
	let exports = $state<Export[]>([]);
	let loading = $state(false);
	let error = $state('');

	$effect(() => {
		const client = workspace.client;
		if (!client || !workspace.project) return;
		const request = new AbortController();
		const signal = AbortSignal.any([request.signal, workspace.signal]);
		loading = true;
		error = '';
		exports = [];
		void client.request<{ exports: Export[] }>('/exports?limit=50', { signal }).then((result) => {
			if (!signal.aborted) exports = result.exports;
		}).catch((reason: unknown) => {
			if (!signal.aborted) error = reason instanceof Error ? reason.message : 'Could not load exports.';
		}).finally(() => {
			if (!signal.aborted) loading = false;
		});
		return () => request.abort();
	});
</script>

<svelte:head><title>Exports · Pelagia</title></svelte:head>

<h1>Exports</h1>
{#if loading}
	<p role="status">Loading export history…</p>
{:else if error}
	<p role="alert">{error}</p>
{:else if exports.length === 0}
	<p>This project has no export artifacts.</p>
{:else}
	<table>
		<thead><tr><th scope="col">Artifact UUID</th><th scope="col">Status</th><th scope="col">Created</th></tr></thead>
		<tbody>
			{#each exports as item (item.id)}
				<tr><td>{item.id}</td><td>{item.status}</td><td>{new Date(item.created_at).toLocaleString()}</td></tr>
			{/each}
		</tbody>
	</table>
{/if}

<style>
	table { width: 100%; border-collapse: collapse; }
	th, td { padding: .7rem; border-bottom: 1px solid #8aa5a2; text-align: left; overflow-wrap: anywhere; }
</style>
