<script lang="ts">
	import type { Schema } from '@pelagia/api-client';
	import { getWorkspace } from '#lib/workspace.svelte';

	let { selectionId }: { selectionId: string } = $props();
	const workspace = getWorkspace();
	let selection = $state<Schema['FrozenObservationSelection'] | null>(null);
	let summary = $state<Schema['FrozenSelectionGeometrySummary'] | null>(null);
	let error = $state('');
	let loading = $state(false);
	let preparing = $state(false);
	let downloading = $state(false);
	let operation: AbortController | undefined;
	function message(reason: unknown) { return reason instanceof Error ? reason.message : 'The geometry product could not be prepared.'; }

	$effect(() => {
		const client = workspace.client;
		const id = selectionId;
		selection = null; summary = null; error = ''; preparing = false; downloading = false;
		operation?.abort();
		if (!client) return;
		const controller = new AbortController();
		const signal = AbortSignal.any([controller.signal, workspace.signal]);
		loading = true;
		void client.frozenSelection(id, signal).then((result) => { if (!signal.aborted) selection = result; })
			.catch((reason) => { if (!signal.aborted) error = message(reason); })
			.finally(() => { if (!signal.aborted) loading = false; });
		return () => { controller.abort(); operation?.abort(); };
	});

	async function preview() {
		const client = workspace.client;
		if (!client || !selection) return;
		const id = selection.id;
		operation?.abort(); operation = new AbortController();
		const signal = AbortSignal.any([operation.signal, workspace.signal]);
		preparing = true; error = ''; summary = null;
		try {
			const result = await client.frozenGeometrySummary(id, signal);
			if (!signal.aborted && selectionId === id) summary = result;
		} catch (reason) { if (!signal.aborted) error = message(reason); }
		finally { if (!signal.aborted) preparing = false; }
	}

	async function download() {
		const client = workspace.client;
		if (!client || !summary || !selection) return;
		const id = selection.id;
		operation?.abort(); operation = new AbortController();
		const signal = AbortSignal.any([operation.signal, workspace.signal]);
		downloading = true; error = '';
		try {
			const blob = await client.frozenGeometryExport(id, signal);
			if (signal.aborted || selectionId !== id) return;
			const url = URL.createObjectURL(blob);
			const link = document.createElement('a');
			link.href = url; link.download = `selection-${id}-geometry.zip`; link.click();
			setTimeout(() => URL.revokeObjectURL(url), 1_000);
		} catch (reason) { if (!signal.aborted) error = message(reason); }
		finally { if (!signal.aborted) downloading = false; }
	}
</script>

<section aria-label="Frozen selection geometry">
	<h2>Frozen selection geometry</h2>
	{#if loading}<p role="status">Loading frozen population…</p>{/if}
	{#if error}<p role="alert">{error}</p>{/if}
	{#if selection}
		<p><strong>{selection.member_count.toLocaleString()} frozen ROIs</strong> · {new Date(selection.created_at).toLocaleString()}</p>
		<dl><div><dt>Selection</dt><dd><code>{selection.id}</code></dd></div><div><dt>Membership</dt><dd>{selection.selection_mode === 'matching' ? 'Complete filter-defined population' : 'Explicit observation IDs'}</dd></div></dl>
		<details><summary>Frozen query scope</summary><pre>{JSON.stringify(selection.scope, null, 2)}</pre></details>
		<p>The ZIP preserves exact observation, generation, and human annotation references. Area uses source pixels squared.</p>
		<button type="button" disabled={preparing || downloading} onclick={() => void preview()}>{preparing ? 'Preparing…' : 'Preview geometry'}</button>
	{/if}
	{#if summary}
		<p>{summary.observation_count.toLocaleString()} observations · {summary.generation_count.toLocaleString()} generations · {summary.missing_area_count.toLocaleString()} missing area values.</p>
		{#if summary.generation_count > 1}<p>Counts describe retained observations. Alternative generations can represent the same source; inspect generation provenance before combining biological counts.</p>{/if}
		<table><thead><tr><th scope="col">Area range (px²)</th><th scope="col">Observations</th></tr></thead><tbody>
			{#each summary.area_bins as interval}<tr><td>{interval.lower_inclusive}{interval.upper_exclusive === null ? ' and above' : ` to under ${interval.upper_exclusive}`}</td><td>{interval.count.toLocaleString()}</td></tr>{/each}
		</tbody></table>
		<button type="button" disabled={downloading || preparing} onclick={() => void download()}>{downloading ? 'Preparing download…' : 'Download frozen geometry ZIP'}</button>
	{/if}
</section>

<style>
	section { max-width: 64rem; font-size: var(--wb-font-small); }
	h2 { font-size: 1rem; margin: 0 0 .6rem; }
	p { margin: .6rem 0; line-height: 1.5; }
	dl { margin: .65rem 0; } dl div { display: flex; gap: .7rem; padding: .3rem 0; border-bottom: 1px solid var(--wb-divider); }
	dt { color: var(--wb-text-secondary); min-width: 5rem; } dd { margin: 0; overflow-wrap: anywhere; }
	pre { font-size: .75rem; max-height: 14rem; overflow: auto; }
	summary { cursor: pointer; }
	table { width: 100%; margin: .8rem 0; border-collapse: collapse; }
	th, td { text-align: left; padding: .4rem; border-bottom: 1px solid var(--wb-divider); }
</style>
