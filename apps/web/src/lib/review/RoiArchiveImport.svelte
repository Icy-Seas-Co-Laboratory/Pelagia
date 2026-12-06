<script lang="ts">
	import { onDestroy, untrack } from 'svelte';
	import type { PelagiaClient } from '@pelagia/api-client';
	import CollectionPicker from '../collections/CollectionPicker.svelte';
	import type { ProcessingPreset } from '../presets/types';
	let { client, signal, open = $bindable(false), editable = false, assetsOpen = true, inline = false, onimported = () => {} }: {
		client: PelagiaClient | null; signal: AbortSignal; open?: boolean; editable?: boolean; assetsOpen?: boolean; inline?: boolean;
		onimported?: (collectionId: string | null) => void;
	} = $props();
	type Preview = { source_sha256: string; source_kind: string; source_size_bytes: number; item_count: number; current_mask_count: number; missing_mask_count: number; portable_ready: boolean; readiness_blockers: string[]; unknown_tables?: string[]; dataset: { name?: string; dataset_type: string; schema_version: string } };
	type Import = { id: string; status: string; imported_count: number; reused_count: number; collection_id?: string | null; job_id?: string | null; error?: string | null; report?: Record<string, unknown> };
	let dialog = $state<HTMLDialogElement>();
	let sourcePath = $state(''), collectionName = $state(''), duplicatePolicy = $state<'reuse' | 'reject'>('reuse'), maskPolicy = $state<'preserve' | 'derive_missing'>('preserve'), presetId = $state('');
	let preview = $state<Preview | null>(null), operation = $state<Import | null>(null), presets = $state<ProcessingPreset[]>([]);
	let busy = $state(false), error = $state('');
	let previewRequest: AbortController | null = null;
	let intent: { key: string; id: string } | null = null;
	onDestroy(() => previewRequest?.abort());
	const operationId = $derived(operation?.id ?? null);
	const running = $derived(operation !== null && ['queued', 'running'].includes(operation.status));
	$effect(() => { if (!inline && open && dialog && !dialog.open) dialog.showModal(); else if (!open && dialog?.open) dialog.close(); });
	$effect(() => {
		const connection = client;
		untrack(() => { preview = null; operation = null; error = ''; busy = false; intent = null; presets = []; sourcePath = ''; collectionName = ''; maskPolicy = 'preserve'; presetId = ''; duplicatePolicy = 'reuse'; });
		if (!connection) return;
		const request = new AbortController(), combined = AbortSignal.any([signal, request.signal]);
		void connection.request<{ presets: ProcessingPreset[] }>('/v2/presets', { signal: combined })
			.then((result) => { if (!combined.aborted) presets = result.presets; }).catch(() => {});
		return () => request.abort();
	});
	$effect(() => {
		const connection = client, id = operationId;
		if (!connection || !id) return;
		const request = new AbortController(), combined = AbortSignal.any([signal, request.signal]);
		let inFlight = false;
		let timer: number | undefined;
		async function poll() {
			if (inFlight || combined.aborted) return;
			inFlight = true;
			try {
				const result = await connection!.request<{ import: Import }>(`/v2/roi-interchange/imports/${id}`, { signal: combined });
				if (combined.aborted) return;
				operation = result.import;
				if (!['queued', 'running'].includes(result.import.status) && timer !== undefined) clearInterval(timer);
			} catch (reason) { if (!combined.aborted) error = reason instanceof Error ? reason.message : 'Import progress unavailable.'; }
			finally { inFlight = false; }
		}
		void poll();
		timer = window.setInterval(() => void poll(), 1000);
		return () => { request.abort(); if (timer !== undefined) clearInterval(timer); };
	});
	async function inspect() {
		const connection = client, path = sourcePath.trim();
		if (!connection || !path || busy) return;
		previewRequest?.abort(); previewRequest = new AbortController();
		const combined = AbortSignal.any([signal, previewRequest.signal]);
		busy = true; error = ''; preview = null;
		try {
			const result = await connection.request<Preview>('/v2/roi-interchange/imports/preview', { method: 'POST', signal: combined, body: JSON.stringify({ source_path: path }) });
			if (!combined.aborted && path === sourcePath.trim()) { preview = result; collectionName ||= result.dataset.name ?? ''; }
		} catch (reason) { if (!combined.aborted) error = reason instanceof Error ? reason.message : 'Dataset inspection failed.'; }
		finally { if (!combined.aborted) busy = false; }
	}
	async function submit() {
		const connection = client;
		if (!connection || !preview || !preview.portable_ready || !collectionName.trim() || busy || !assetsOpen || !editable) return;
		const body = { source_path: sourcePath.trim(), source_sha256: preview.source_sha256, collection_name: collectionName.trim(), duplicate_policy: duplicatePolicy, mask_policy: maskPolicy, mask_preset_revision_id: maskPolicy === 'derive_missing' ? presetId : null };
		const key = JSON.stringify(body); if (intent?.key !== key) intent = { key, id: crypto.randomUUID() };
		busy = true; error = '';
		try {
			const result = await connection.request<{ import: Import }>('/v2/roi-interchange/imports', { method: 'POST', signal, body: JSON.stringify({ ...body, request_id: intent.id }) });
			if (!signal.aborted && connection === client) operation = result.import;
		} catch (reason) { if (!signal.aborted && connection === client) error = reason instanceof Error ? reason.message : 'Import could not be queued.'; }
		finally { if (connection === client) busy = false; }
	}
	async function cancel() {
		if (!client || !operation?.job_id) return;
		try { await client.request('/jobs/clear', { method: 'POST', signal, body: JSON.stringify({ ids: [operation.job_id], mode: 'cancel', reason: 'ROI import cancelled by user' }) }); }
		catch (reason) { if (!signal.aborted) error = reason instanceof Error ? reason.message : 'Import cancellation failed.'; }
	}
</script>
{#snippet content()}
	<header><h2 id="roi-import-heading">{inline ? 'Archive details' : 'Import ROI collection'}</h2>{#if !inline}<button type="button" aria-label="Close ROI import" onclick={() => open = false}>×</button>{/if}</header>
	<p>Import a SQLite ROI archive as a named collection. Original pixels and recorded metadata are retained.</p>
	{#if !assetsOpen}<p role="alert">Choose Revert to Processing before importing new imagery.</p>{/if}
	<label>Server dataset path<input aria-label="ROI dataset server path" bind:value={sourcePath} disabled={running} oninput={() => { preview = null; intent = null; }} placeholder="SQLite file, portable dataset folder or ZIP under an import root" /></label>
	<button type="button" disabled={!sourcePath.trim() || busy || running} onclick={() => void inspect()}>{busy && !preview ? 'Inspecting dataset…' : 'Inspect ROI dataset'}</button>
	{#if preview}
		<dl><div><dt>Dataset</dt><dd>{preview.dataset.name ?? 'Untitled'} · {preview.dataset.dataset_type}</dd></div><div><dt>ROIs</dt><dd>{preview.item_count.toLocaleString()}</dd></div><div><dt>Recorded masks</dt><dd>{preview.current_mask_count.toLocaleString()} · {preview.missing_mask_count.toLocaleString()} missing</dd></div><div><dt>Format</dt><dd>{preview.source_kind} · schema {preview.dataset.schema_version}</dd></div></dl>
		{#each preview.readiness_blockers ?? [] as blocker}<p role="alert">{blocker}</p>{/each}
		<label>Collection<CollectionPicker {client} {signal} bind:value={collectionName} disabled={running} label="Import collection" onselect={(item) => collectionName = item.name} /></label>
		<label>Identical imports<select aria-label="Duplicate ROI policy" bind:value={duplicatePolicy} disabled={running}><option value="reuse">Reuse identical ROIs and add collection membership</option><option value="reject">Reject an already imported dataset</option></select></label>
		{#if preview.missing_mask_count}
			<fieldset disabled={running}><legend>Missing masks</legend><label><input type="radio" bind:group={maskPolicy} value="preserve" /> Preserve as unavailable</label><label><input type="radio" bind:group={maskPolicy} value="derive_missing" /> Calculate missing masks with a pinned threshold preset</label>
			{#if maskPolicy === 'derive_missing'}<label>Threshold preset<select aria-label="Imported mask threshold preset" bind:value={presetId}><option value="">Choose exact preset revision</option>{#each presets as preset (preset.id)}<option value={preset.current_revision.id}>{preset.name} · revision {preset.current_revision.revision_number}</option>{/each}</select></label><p>This applies the preset’s threshold stage to the imported pixels, without its preprocessing or refinement stages. Calculated masks are derived products; they do not recover the original mask. Incompatible correction or crop settings are rejected.</p>{/if}</fieldset>
		{/if}
		<button class="primary" type="button" disabled={!editable || !assetsOpen || !preview.portable_ready || !collectionName.trim() || busy || running || (maskPolicy === 'derive_missing' && !presetId)} onclick={() => void submit()}>Queue ROI import</button>
	{/if}
	{#if operation}<section aria-label="ROI import progress"><p role="status">{operation.status} · {operation.imported_count.toLocaleString()} imported · {operation.reused_count.toLocaleString()} reused</p>{#if running}<button type="button" onclick={() => void cancel()}>Cancel ROI import</button>{/if}{#if operation.error}<p role="alert">{operation.error}</p>{/if}{#if operation.status === 'completed'}<button type="button" onclick={() => { onimported(operation?.collection_id ?? null); open = false; }}>Show imported collection</button>{/if}</section>{/if}
	{#if error}<p role="alert">{error}</p>{/if}
{/snippet}
{#if inline}<section class="archive-form" aria-label="Image archive import">{@render content()}</section>{:else}<dialog bind:this={dialog} aria-labelledby="roi-import-heading" onclose={() => open = false}>{@render content()}</dialog>{/if}
<style>
	.archive-form{max-width:54rem;padding:.8rem;font-size:var(--wb-font-small)}dialog{width:min(44rem,calc(100vw - 2rem));max-height:calc(100dvh - 3rem);overflow:auto;border:1px solid var(--wb-divider-strong);border-radius:var(--wb-radius);background:var(--wb-surface);color:var(--wb-text);padding:1rem;font-size:var(--wb-font-small)}dialog::backdrop{background:#0008}header{display:flex;gap:1rem;align-items:center;justify-content:space-between}h2{font-size:var(--wb-font-title);margin:0}label{display:grid;gap:.3rem;margin:.6rem 0}input,select{min-width:0;width:100%}input[type=radio]{width:auto}fieldset label{display:flex;align-items:center;gap:.4rem}fieldset{margin:.6rem 0;border:1px solid var(--wb-divider)}p{color:var(--wb-text-secondary);line-height:1.4}p[role=alert]{color:var(--wb-bad)}dl{display:grid;gap:.3rem}dl div{display:grid;grid-template-columns:8rem minmax(0,1fr)}dt{color:var(--wb-text-secondary)}dd{margin:0}.primary{background:var(--wb-accent-soft);color:var(--wb-accent-strong)}
</style>
