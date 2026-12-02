<script lang="ts">
	import { page } from '$app/state';
	import type { Schema } from '@pelagia/api-client';
	import { getWorkspace } from '#lib/workspace.svelte';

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

<section class="export-workbench" aria-labelledby="exports-heading">
<h1 id="exports-heading">Exports</h1>
<div class="export-regions">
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
<section class="history" aria-labelledby="export-history-heading">
<h2 id="export-history-heading">Export history</h2>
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
</section>
</div>
</section>

<style>
	.export-workbench { padding: 1rem; }
	h1 { margin: 0 0 .75rem; font-size: 1.2rem; }
	h2 { margin: 0 0 .5rem; font-size: 1rem; }
	.export-regions { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: .75rem; align-items: start; }
	.geometry, .history { min-width: 0; padding: .75rem; border: 1px solid var(--wb-divider); background: var(--wb-surface); }
	.geometry form { grid-template-columns: minmax(0, 1fr) auto; align-items: end; margin: .55rem 0 .75rem; }
	.geometry table { margin-bottom: .75rem; }
	table { width: 100%; border-collapse: collapse; }
	th, td { padding: .45rem; border-bottom: 1px solid var(--wb-divider); text-align: left; overflow-wrap: anywhere; }
	th { background: var(--wb-surface-subtle); }
	@media (max-width: 900px) { .export-regions { grid-template-columns: 1fr; } }
	@media (max-width: 560px) { .geometry form { grid-template-columns: 1fr; } }
</style>
