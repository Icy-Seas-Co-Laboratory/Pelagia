<script lang="ts">
	import { newRequestId } from '@pelagia/desktop-ui/request-id';
	import { onDestroy, untrack } from 'svelte';
	import type { PelagiaClient } from '@pelagia/api-client';
	import CollectionPicker from '../collections/CollectionPicker.svelte';
	import type { ProcessingPreset } from '../presets/types';
	let { client, signal, scopeKey = '', open = $bindable(false), editable = false, assetsOpen = true, inline = false, onimported = () => {} }: {
		client: PelagiaClient | null; signal: AbortSignal; scopeKey?: string; open?: boolean; editable?: boolean; assetsOpen?: boolean; inline?: boolean;
		onimported?: (collectionId: string | null) => void;
	} = $props();
	type Preview = { source_sha256: string; source_kind: string; source_size_bytes: number; item_count: number; current_mask_count: number; missing_mask_count: number; portable_ready: boolean; readiness_blockers: string[]; unknown_tables?: string[]; dataset: { name?: string; dataset_type: string; schema_version: string } };
	type Import = { id: string; status: string; imported_count: number; reused_count: number; collection_id?: string | null; job_id?: string | null; error?: string | null; report?: Record<string, unknown> };
	const MAX_UPLOAD_BYTES = 2 * 1024 ** 3;
	let dialog = $state<HTMLDialogElement>(), uploadInput = $state<HTMLInputElement>();
	let sourcePath = $state(''), collectionName = $state(''), duplicatePolicy = $state<'reuse' | 'reject'>('reuse'), maskPolicy = $state<'preserve' | 'derive_missing'>('preserve'), presetId = $state('');
	let preview = $state<Preview | null>(null), operation = $state<Import | null>(null), presets = $state<ProcessingPreset[]>([]);
	let busy = $state(false), error = $state(''), selectedArchive = $state<File | null>(null), uploading = $state(false), uploadedBytes = $state(0), uploadTotalBytes = $state(0);
	let previewRequest: AbortController | null = null, uploadRequest: AbortController | null = null;
	let intent: { key: string; id: string } | null = null;
	onDestroy(() => { previewRequest?.abort(); uploadRequest?.abort(); });
	const operationId = $derived(operation?.id ?? null);
	const running = $derived(operation !== null && ['queued', 'running'].includes(operation.status));
	$effect(() => { if (!inline && open && dialog && !dialog.open) dialog.showModal(); else if (!open && dialog?.open) dialog.close(); });
	$effect(() => {
		const connection = client;
		scopeKey;
		untrack(() => { uploadRequest?.abort(); uploadRequest = null; selectedArchive = null; uploading = false; uploadedBytes = 0; uploadTotalBytes = 0; preview = null; operation = null; error = ''; busy = false; intent = null; presets = []; sourcePath = ''; collectionName = ''; maskPolicy = 'preserve'; presetId = ''; duplicatePolicy = 'reuse'; if (uploadInput) uploadInput.value = ''; });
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
	function chooseLocalArchive() {
		if (!editable || !assetsOpen || running || uploading) return;
		uploadInput?.click();
	}
	function selectLocalArchive(event: Event) {
		const file = (event.currentTarget as HTMLInputElement).files?.[0] ?? null;
		selectedArchive = null; uploadedBytes = 0; uploadTotalBytes = 0;
		if (!file) return;
		if (file.size > MAX_UPLOAD_BYTES) {
			error = 'SQLite uploads are limited to 2 GiB; use server browsing for larger files.';
			return;
		}
		error = ''; preview = null; intent = null; sourcePath = '';
		selectedArchive = file;
	}
	async function uploadLocalArchive() {
		const connection = client, file = selectedArchive;
		if (!connection || !file || !editable || !assetsOpen || running || uploading) return;
		uploadRequest?.abort(); const request = uploadRequest = new AbortController();
		const combined = AbortSignal.any([signal, request.signal]);
		uploading = true; uploadedBytes = 0; uploadTotalBytes = file.size; error = '';
		try {
			const uploaded = await connection.uploadRoiArchive(file, file.name, {
				signal: combined,
				onProgress: (loaded, total) => { if (!combined.aborted) { uploadedBytes = loaded; uploadTotalBytes = total; } },
			});
			if (!combined.aborted && connection === client) {
				sourcePath = uploaded.path; selectedArchive = null; preview = null; intent = null;
				if (uploadInput) uploadInput.value = '';
			}
		} catch (reason) {
			if (!combined.aborted) error = reason instanceof Error ? reason.message : 'Archive upload failed.';
		} finally {
			if (connection === client) uploading = false;
			if (uploadRequest === request) uploadRequest = null;
		}
	}
	function cancelUpload() { uploadRequest?.abort(); }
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
		const key = JSON.stringify(body); if (intent?.key !== key) intent = { key, id: newRequestId() };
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
	<input bind:this={uploadInput} class="file-input" aria-label="SQLite archive from this computer" type="file" accept=".sqlite,.sqlite3,.db,application/vnd.sqlite3,application/x-sqlite3" disabled={!editable || !assetsOpen || running || uploading} onchange={selectLocalArchive} />
	<section class="local-upload" aria-label="Upload ROI archive from this computer"><strong>From this computer</strong><p>Upload a SQLite archive to this server for the selected project. Your computer path is never sent to Pelagia.</p><button type="button" disabled={!editable || !assetsOpen || running || uploading} onclick={chooseLocalArchive}>Choose SQLite archive…</button>{#if selectedArchive}<span>{selectedArchive.name} · {(selectedArchive.size / 1024 / 1024).toFixed(1)} MiB</span><button type="button" class="primary" disabled={uploading} onclick={() => void uploadLocalArchive()}>Upload to this project</button>{/if}{#if uploading}<p role="status">Uploading archive… {Math.min(uploadedBytes, uploadTotalBytes).toLocaleString()} / {uploadTotalBytes.toLocaleString()} bytes</p><button type="button" onclick={cancelUpload}>Cancel upload</button>{/if}<small>SQLite archives larger than 2 GiB must be selected through server browsing.</small></section>
	<label>Server dataset path<input aria-label="ROI dataset server path" bind:value={sourcePath} disabled={running || uploading} oninput={() => { preview = null; intent = null; }} placeholder="SQLite archive under an import root" /></label>
	<button type="button" disabled={!sourcePath.trim() || busy || running || uploading} onclick={() => void inspect()}>{busy && !preview ? 'Inspecting dataset…' : 'Inspect ROI dataset'}</button>
	{#if preview}
		<dl><div><dt>Dataset</dt><dd>{preview.dataset.name ?? 'Untitled'} · {preview.dataset.dataset_type}</dd></div><div><dt>ROIs</dt><dd>{preview.item_count.toLocaleString()}</dd></div><div><dt>Recorded masks</dt><dd>{preview.current_mask_count.toLocaleString()} · {preview.missing_mask_count.toLocaleString()} missing</dd></div><div><dt>Format</dt><dd>{preview.source_kind} · schema {preview.dataset.schema_version}</dd></div></dl>
		{#each preview.readiness_blockers ?? [] as blocker}<p role="alert">{blocker}</p>{/each}
		<label>Collection<CollectionPicker {client} {signal} bind:value={collectionName} disabled={running || !editable || !assetsOpen} label="Import collection" onselect={(item) => collectionName = item.name} /></label>
		<label>Identical imports<select aria-label="Duplicate ROI policy" bind:value={duplicatePolicy} disabled={running || !editable || !assetsOpen}><option value="reuse">Reuse identical ROIs and add collection membership</option><option value="reject">Reject an already imported dataset</option></select></label>
		{#if preview.missing_mask_count}
			<fieldset disabled={running || !editable || !assetsOpen}><legend>Missing masks</legend><label><input type="radio" bind:group={maskPolicy} value="preserve" /> Preserve as unavailable</label><label><input type="radio" bind:group={maskPolicy} value="derive_missing" /> Calculate missing masks with a pinned threshold preset</label>
			{#if maskPolicy === 'derive_missing'}<label>Threshold preset<select aria-label="Imported mask threshold preset" bind:value={presetId}><option value="">Choose exact preset revision</option>{#each presets as preset (preset.id)}<option value={preset.current_revision.id}>{preset.name} · revision {preset.current_revision.revision_number}</option>{/each}</select></label><p>This applies the preset’s threshold stage to the imported pixels, without its preprocessing or refinement stages. Calculated masks are derived products; they do not recover the original mask. Incompatible correction or crop settings are rejected.</p>{/if}</fieldset>
		{/if}
		<button class="primary" type="button" disabled={!editable || !assetsOpen || !preview.portable_ready || !collectionName.trim() || busy || running || (maskPolicy === 'derive_missing' && !presetId)} onclick={() => void submit()}>Queue ROI import</button>
	{/if}
	{#if operation}<section aria-label="ROI import progress"><p role="status">{operation.status} · {operation.imported_count.toLocaleString()} imported · {operation.reused_count.toLocaleString()} reused</p>{#if running}<button type="button" onclick={() => void cancel()}>Cancel ROI import</button>{/if}{#if operation.error}<p role="alert">{operation.error}</p>{/if}{#if operation.status === 'completed'}<button type="button" onclick={() => { onimported(operation?.collection_id ?? null); open = false; }}>Show imported collection</button>{/if}</section>{/if}
	{#if error}<p role="alert">{error}</p>{/if}
{/snippet}
{#if inline}<section class="archive-form" aria-label="Image archive import">{@render content()}</section>{:else}<dialog bind:this={dialog} aria-labelledby="roi-import-heading" onclose={() => open = false}>{@render content()}</dialog>{/if}
<style>
	.archive-form{max-width:54rem;padding:.8rem;font-size:var(--wb-font-small)}dialog{width:min(44rem,calc(100vw - 2rem));max-height:calc(100dvh - 3rem);overflow:auto;border:1px solid var(--wb-divider-strong);border-radius:var(--wb-radius);background:var(--wb-surface);color:var(--wb-text);padding:1rem;font-size:var(--wb-font-small)}dialog::backdrop{background:#0008}header{display:flex;gap:1rem;align-items:center;justify-content:space-between}h2{font-size:var(--wb-font-title);margin:0}label{display:grid;gap:.3rem;margin:.6rem 0}input,select{min-width:0;width:100%}input[type=radio]{width:auto}.file-input{position:absolute;width:1px;height:1px;opacity:0;pointer-events:none}.local-upload{display:flex;flex-wrap:wrap;align-items:center;gap:.5rem;padding:.65rem;margin:.65rem 0;border:1px solid var(--wb-divider);border-radius:var(--wb-radius)}.local-upload strong,.local-upload p,.local-upload small{width:100%;margin:0}.local-upload span{min-width:0;overflow-wrap:anywhere}.local-upload small{color:var(--wb-text-secondary)}fieldset label{display:flex;align-items:center;gap:.4rem}fieldset{margin:.6rem 0;border:1px solid var(--wb-divider)}p{color:var(--wb-text-secondary);line-height:1.4}p[role=alert]{color:var(--wb-bad)}dl{display:grid;gap:.3rem}dl div{display:grid;grid-template-columns:8rem minmax(0,1fr)}dt{color:var(--wb-text-secondary)}dd{margin:0}.primary{background:var(--wb-accent-soft);color:var(--wb-accent-strong)}
</style>
