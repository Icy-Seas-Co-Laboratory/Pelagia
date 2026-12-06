<script lang="ts">
	import type { PelagiaClient, Schema } from '@pelagia/api-client';
	let { client, signal, assetId, generationId, preferredId, mayManage, ready, projectOpen, onpreferred }: {
		client: PelagiaClient | null; signal: AbortSignal; assetId: string; generationId: string;
		preferredId: string | null; mayManage: boolean; ready: boolean; projectOpen: boolean;
		onpreferred: (id: string) => void;
	} = $props();
	let dialog = $state<HTMLDialogElement>();
	let preference = $state<Schema['ProfilePreference'] | null>(null);
	let busy = $state(false), error = $state('');
	let request: AbortController | null = null;
	$effect(() => {
		client; assetId; generationId; projectOpen; mayManage;
		request?.abort(); request = null; preference = null; busy = false; error = ''; dialog?.close();
		return () => { request?.abort(); request = null; };
	});
	async function open(): Promise<void> {
		const source = client, asset = assetId, generation = generationId;
		if (!source || !mayManage || !ready || !projectOpen || busy) return;
		const controller = new AbortController(); request = controller;
		const combined = AbortSignal.any([signal, controller.signal]);
		busy = true; error = '';
		try {
			const result = await source.productionPreference(asset, combined);
			if (combined.aborted || source !== client || asset !== assetId || generation !== generationId) return;
			if (result.generation_id === generation) { onpreferred(generation); return; }
			preference = result; dialog?.showModal();
		} catch (reason) { if (!combined.aborted) error = reason instanceof Error ? reason.message : 'Production preference unavailable.'; }
		finally { if (request === controller) { request = null; busy = false; } }
	}
	async function confirm(): Promise<void> {
		const source = client, asset = assetId, generation = generationId, expected = preference;
		if (!source || !expected || busy || !mayManage || !projectOpen) return;
		const controller = new AbortController(); request = controller;
		const combined = AbortSignal.any([signal, controller.signal]);
		busy = true; error = '';
		try {
			await source.promoteGeneration(asset, { generation_id: generation, expected_revision: expected.revision }, combined);
			if (combined.aborted || source !== client || asset !== assetId || generation !== generationId) return;
			onpreferred(generation); dialog?.close();
		} catch (reason) { if (!combined.aborted) error = reason instanceof Error ? reason.message : 'Production preference could not be saved.'; }
		finally { if (request === controller) { request = null; busy = false; } }
	}
</script>

<section class="production" aria-label="Production preference">
	{#if preferredId === generationId}<span class="preferred" role="status">Production preferred</span>
	{:else}<span>Not preferred for Production</span>{#if mayManage}<button type="button" disabled={!ready || !projectOpen || busy} title={!projectOpen ? 'Thaw the project before changing Production.' : !ready ? 'Processing must finish before this result can be preferred.' : undefined} onclick={() => void open()}>{busy ? 'Checking…' : 'Use for Production'}</button>{/if}{/if}
	{#if error && !dialog?.open}<p role="alert">{error}</p>{/if}
</section>
<dialog bind:this={dialog} aria-label="Set Production preference" oncancel={(event) => { if (busy) event.preventDefault(); }}>
	<h3>Use this generation for Production?</h3>
	<p>Earlier results remain available in Review.</p>
	{#if preference?.generation_id}<p>Replaces <code>{preference.generation_id}</code></p>{/if}
	{#if error}<p role="alert">{error}</p>{/if}
	<footer><button type="button" disabled={busy} onclick={() => dialog?.close()}>Cancel</button><button type="button" disabled={busy} onclick={() => void confirm()}>{busy ? 'Saving…' : 'Use for Production'}</button></footer>
</dialog>
<style>
	.production{display:grid;gap:.35rem;margin:.5rem 0;font-size:var(--wb-font-caption)}.production button{justify-self:start}.preferred{color:var(--wb-good)}p{margin:.5rem 0}dialog{max-width:min(32rem,calc(100vw - 2rem));border:1px solid var(--wb-divider-strong);background:var(--wb-surface);color:var(--wb-text);padding:1rem}dialog::backdrop{background:rgb(0 0 0/.5)}footer{display:flex;justify-content:flex-end;gap:.5rem}code{overflow-wrap:anywhere}h3{margin:0}
</style>
