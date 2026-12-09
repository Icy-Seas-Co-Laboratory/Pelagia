<script lang="ts">
	import { newRequestId } from '@pelagia/desktop-ui/request-id';
	import { untrack } from 'svelte';
	import type { Schema } from '@pelagia/api-client';
	import { getWorkspace } from '#lib/workspace.svelte';
	import { downloadResponse } from './downloadArtifact';
	let { selectionId }: { selectionId: string } = $props();
	const workspace = getWorkspace();
	type Readiness = { ready: boolean; member_count: number; missing_label_count: number; unverified_count: number; missing_mask_count: number; blockers: string[] };
	type Artifact = { id: string; status: string; name: string; task: string; job_id?: string | null; artifact_size_bytes?: number | null; artifact_sha256?: string | null; error?: string | null; report?: Record<string, unknown> };
	let selection = $state<Schema['FrozenObservationSelection'] | null>(null), task = $state<'classification' | 'mask_refinement'>('classification'), name = $state('Training set'), requireVerified = $state(true);
	let readiness = $state<Readiness | null>(null), artifact = $state<Artifact | null>(null), busy = $state(false), error = $state('');
	let validationKey = $state('');
	let intent: { key: string; id: string } | null = null;
	const specification = $derived({ task, require_verified: requireVerified });
	const currentValidationKey = $derived(JSON.stringify({ selectionId, ...specification }));
	const validated = $derived(validationKey === currentValidationKey ? readiness : null);
	const artifactId = $derived(artifact?.id ?? null);
	$effect(() => {
		const client = workspace.client, id = selectionId;
		untrack(() => { selection = null; readiness = null; validationKey = ''; artifact = null; error = ''; busy = false; intent = null; });
		if (!client || !id) return;
		const request = new AbortController(), signal = AbortSignal.any([workspace.signal, request.signal]);
		void client.frozenSelection(id, signal).then((result) => { if (!signal.aborted) selection = result; })
			.catch((reason) => { if (!signal.aborted) error = reason instanceof Error ? reason.message : 'Selected ROI population unavailable.'; });
		return () => request.abort();
	});
	$effect(() => {
		const client = workspace.client, id = artifactId;
		if (!client || !id) return;
		const request = new AbortController(), signal = AbortSignal.any([workspace.signal, request.signal]);
		let timer: ReturnType<typeof setTimeout>;
		async function poll() {
			try {
				const result = await client!.request<{ export: Artifact }>(`/v2/roi-interchange/exports/${id}`, { signal });
				if (signal.aborted) return;
				artifact = result.export;
				if (['queued', 'running'].includes(result.export.status)) timer = setTimeout(() => void poll(), 1000);
			} catch (reason) { if (!signal.aborted) error = reason instanceof Error ? reason.message : 'Training export progress unavailable.'; }
		}
		void poll(); return () => { request.abort(); clearTimeout(timer); };
	});
	async function validate() {
		const client = workspace.client, key = currentValidationKey;
		if (!client || !selection || busy) return;
		busy = true; error = ''; readiness = null;
		try {
			const result = await client.request<Readiness>(`/v2/roi-interchange/selections/${selectionId}/oracle-export-preview`, { method: 'POST', signal: workspace.signal, body: JSON.stringify(specification) });
			if (!workspace.signal.aborted && key === currentValidationKey) { readiness = result; validationKey = key; }
		} catch (reason) { if (!workspace.signal.aborted) error = reason instanceof Error ? reason.message : 'Training validation failed.'; }
		finally { if (!workspace.signal.aborted) busy = false; }
	}
	async function queue() {
		const client = workspace.client;
		if (!client || !validated?.ready || busy || !name.trim()) return;
		const body = { ...specification, name: name.trim() }, key = JSON.stringify({ selectionId, ...body });
		if (intent?.key !== key) intent = { key, id: newRequestId() };
		busy = true; error = '';
		try {
			const result = await client.request<{ export: Artifact }>(`/v2/roi-interchange/selections/${selectionId}/oracle-exports`, { method: 'POST', signal: workspace.signal, body: JSON.stringify({ ...body, request_id: intent.id }) });
			if (!workspace.signal.aborted) artifact = result.export;
		} catch (reason) { if (!workspace.signal.aborted) error = reason instanceof Error ? reason.message : 'Training export could not be queued.'; }
		finally { if (!workspace.signal.aborted) busy = false; }
	}
	async function download() {
		const client = workspace.client, current = artifact;
		if (!client || !current) return;
		busy = true; error = '';
		try { await downloadResponse(`${current.name}.sqlite`, workspace.signal, (active) => client.roiTrainingArchiveResponse(current.id, active)); }
		catch (reason) { if (!workspace.signal.aborted && (!(reason instanceof DOMException) || reason.name !== 'AbortError')) error = reason instanceof Error ? reason.message : 'Training download failed.'; }
		finally { if (!workspace.signal.aborted) busy = false; }
	}
	async function cancel() {
		if (!workspace.client || !artifact?.job_id) return;
		try { await workspace.client.request('/jobs/clear', { method: 'POST', signal: workspace.signal, body: JSON.stringify({ ids: [artifact.job_id], mode: 'cancel', reason: 'Training archive export cancelled by user' }) }); }
		catch (reason) { if (!workspace.signal.aborted) error = reason instanceof Error ? reason.message : 'Cancellation failed.'; }
	}
</script>
<section class="training-export" aria-labelledby="training-export-heading">
	<h2 id="training-export-heading">Oracle Builder training dataset</h2>
	<p>Validate the selected ROI population, then queue an immutable SQLite training archive. Pelagia metadata, original payloads and provenance travel with the training tables for reimport.</p>
	{#if selection}<p><strong>{selection.member_count.toLocaleString()} selected ROIs</strong> · annotations and collection membership are captured for this exact population.</p>{/if}
	<div class="controls"><label>Training task<select aria-label="Oracle training task" bind:value={task}><option value="classification">Classification</option><option value="mask_refinement">Mask refinement</option></select></label><label>Dataset name<input aria-label="Oracle training dataset name" bind:value={name} maxlength="120" /></label></div>
	<label class="check"><input type="checkbox" bind:checked={requireVerified} /> Require verified human review decisions</label>
	<p>{task === 'classification' ? 'Every ROI needs an accepted captured human label. Masks can be unavailable.' : 'Every ROI needs the required recorded image, candidate mask and accepted target mask.'} Unavailable measurements remain unknown.</p>
	<button type="button" disabled={!selection || busy} onclick={() => void validate()}>Validate training population</button>
	{#if validated}<section aria-label="Training validation"><dl><div><dt>ROIs</dt><dd>{validated.member_count.toLocaleString()}</dd></div><div><dt>Missing labels</dt><dd>{validated.missing_label_count.toLocaleString()}</dd></div><div><dt>Unverified</dt><dd>{validated.unverified_count.toLocaleString()}</dd></div><div><dt>Missing masks</dt><dd>{validated.missing_mask_count.toLocaleString()}</dd></div></dl>{#each validated.blockers as blocker}<p role="alert">{blocker}</p>{/each}<button type="button" disabled={!validated.ready || !name.trim() || busy} onclick={() => void queue()}>Queue Oracle training archive</button></section>{/if}
	{#if artifact}<p role="status">Training export {artifact.status}{artifact.artifact_size_bytes ? ` · ${(artifact.artifact_size_bytes / 2 ** 20).toFixed(1)} MiB` : ''}</p>{#if artifact.status === 'completed'}<button type="button" disabled={busy} onclick={() => void download()}>Download Oracle training SQLite</button>{:else if ['queued', 'running'].includes(artifact.status)}<button type="button" onclick={() => void cancel()}>Cancel training export</button>{/if}{#if artifact.error}<p role="alert">{artifact.error}</p>{/if}{/if}
	{#if error}<p role="alert">{error}</p>{/if}
</section>
<style>
	.training-export{display:grid;gap:.6rem;margin-top:1rem;padding-top:1rem;border-top:1px solid var(--wb-divider);font-size:var(--wb-font-small)}h2,p{margin:0}h2{font-size:var(--wb-font-title)}p{color:var(--wb-text-secondary);line-height:1.4}.controls{display:flex;gap:.75rem;flex-wrap:wrap}label{display:grid;gap:.3rem;min-width:0}label.check{display:flex;align-items:center;gap:.4rem}input,select{min-width:0;max-width:100%}button{justify-self:start}p[role=alert]{color:var(--wb-bad)}dl{display:flex;flex-wrap:wrap;gap:1rem}dt{color:var(--wb-text-secondary)}dd{margin:0}
</style>
