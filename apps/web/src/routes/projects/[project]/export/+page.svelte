<script lang="ts">
	import { page } from '$app/state';
	import type { Schema } from '@pelagia/api-client';
	import { getWorkspace } from '$lib/workspace.svelte';

	type Export = { id: string; status: string; created_at: string; artifact_size_bytes?: number | null };
	const workspace = getWorkspace();
	let exports = $state<Export[]>([]);
	let loading = $state(false);
	let error = $state('');
	let generationId = $state('');
	let summary = $state<Schema['GeometrySummary'] | null>(null);
	let geometryError = $state('');
	let preparing = $state(false);
	let downloading = $state(false);

	$effect(() => { generationId = page.url.searchParams.get('generation') ?? ''; });
	$effect(() => {
		if (summary?.generation_id !== generationId.trim().toLowerCase()) summary = null;
	});

	async function preview() {
		const client = workspace.client;
		const signal = workspace.signal;
		const selected = generationId.trim().toLowerCase();
		if (!client || !selected) return;
		preparing = true;
		geometryError = '';
		try {
			const result = await client.geometrySummary(selected, signal);
			if (!signal.aborted && selected === generationId.trim().toLowerCase()) summary = result;
		} catch (reason) {
			if (!signal.aborted) geometryError = reason instanceof Error ? reason.message : 'Preview failed.';
		} finally { preparing = false; }
	}

	async function download() {
		const client = workspace.client;
		const signal = workspace.signal;
		const selected = summary?.generation_id;
		if (!client || !selected) return;
		downloading = true;
		geometryError = '';
		try {
			const archive = await client.geometryExport(selected, signal);
			if (signal.aborted || selected !== summary?.generation_id) return;
			const url = URL.createObjectURL(archive);
			const link = document.createElement('a');
			link.href = url;
			link.download = `refinement-${selected}.zip`;
			link.click();
			setTimeout(() => URL.revokeObjectURL(url), 1_000);
		} catch (reason) {
			if (!signal.aborted) geometryError = reason instanceof Error ? reason.message : 'Download failed.';
		} finally { downloading = false; }
	}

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
<section class="geometry" aria-labelledby="geometry-export-heading">
	<h2 id="geometry-export-heading">Refinement geometry</h2>
	<form onsubmit={(event) => { event.preventDefault(); void preview(); }}>
		<label>Generation UUID <input bind:value={generationId} required spellcheck="false" /></label>
		<button disabled={preparing || !generationId.trim()}>{preparing ? 'Preparing…' : 'Preview geometry'}</button>
	</form>
	{#if geometryError}<p role="alert">{geometryError}</p>{/if}
	{#if summary}
		<p>{summary.observation_count} observations. {summary.missing_area_count} missing area values.</p>
		<table>
			<thead><tr><th scope="col">Area range (px²)</th><th scope="col">Observations</th></tr></thead>
			<tbody>{#each summary.area_bins as interval}
				<tr><td>{interval.lower_inclusive}{interval.upper_exclusive === null ? ' and above' : ` to under ${interval.upper_exclusive}`}</td><td>{interval.count}</td></tr>
			{/each}</tbody>
		</table>
		<button onclick={() => void download()} disabled={downloading}>{downloading ? 'Downloading…' : 'Download geometry ZIP'}</button>
	{/if}
</section>
<h2>Export history</h2>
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
	.geometry { max-width: 40rem; margin-bottom: 2rem; }
	.geometry form { grid-template-columns: minmax(0, 1fr) auto; align-items: end; margin-bottom: 1rem; }
	.geometry table { margin-bottom: 1rem; }
	@media (max-width: 600px) { .geometry form { grid-template-columns: 1fr; } }
	table { width: 100%; border-collapse: collapse; }
	th, td { padding: .7rem; border-bottom: 1px solid #8aa5a2; text-align: left; overflow-wrap: anywhere; }
</style>
