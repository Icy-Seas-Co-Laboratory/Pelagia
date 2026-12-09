<script lang="ts">
	import { newRequestId } from '@pelagia/desktop-ui/request-id';
	import { untrack } from 'svelte';
	import HelpChip from '../help/HelpChip.svelte';
	import type { PelagiaClient } from '@pelagia/api-client';
	export type AnalysisProduct = { id: string; kind: string; status: string; point_count: number; manifest: Record<string, unknown> };
	type Lifecycle = { state: string; revision: number; active_finalization_id: string | null };
	type Finalization = { id: string; status: string; observation_count: number; asset_count: number; evidence_count: number; failure_message?: string | null };
	type Current = { lifecycle: Lifecycle; finalization: Finalization | null };
	type Preview = { lifecycle: Lifecycle; eligible_asset_count: number; ready_asset_count: number; missing_preferred_assets: { asset_id: string; filename: string }[]; active_job_count: number; observation_count: number; evidence_count: number; ml_evidence_status: 'none' | 'complete' | 'incomplete'; ml_evidence_ready: boolean; ml_evidence_covered_observation_count: number; ml_evidence_reason: string; ready_to_finalize: boolean; unsupported_asset_kinds: string[] };
	let { client, signal, mayManage, onchanged, onproducts, onstate, onerror, projectName = 'This project', showSummary = true }: { client: PelagiaClient | null; signal: AbortSignal; mayManage: boolean; onchanged: () => void; onproducts?: (products: AnalysisProduct[]) => void; onstate?: (state: string, finalizationStatus?: string) => void; onerror?: (message: string) => void; projectName?: string; showSummary?: boolean } = $props();
	let current = $state<Current | null>(null), products = $state<AnalysisProduct[]>([]), preview = $state<Preview | null>(null);
	let busy = $state(false), error = $state(''), refresh = $state(0);
	let dialog = $state<HTMLDialogElement>(), action = $state<'finalize' | 'thaw'>('finalize');
	let retryIntent: { action: string; revision: number; requestId: string } | null = null;
	let previousState: string | undefined;
	const stateLabels: Record<string, string> = { open: 'Open for processing', sealing: 'Finalizing project', postprocessing: 'Finalized · postprocessing', finalized: 'Finalized', thawing: 'Returning to processing' };
	function productLabel(kind: string): string {
		if (kind === 'geometry_pca') return 'Geometry PCA';
		if (kind === 'embedding_umap_hdbscan') return 'UMAP / clusters';
		if (/neighbor|knn|graph/i.test(kind)) return 'Nearest-neighbor graph';
		if (/embedding|pca|projection/i.test(kind)) return '32D projection';
		return kind;
	}
	$effect(() => { client; untrack(() => { current = null; products = []; preview = null; error = ''; busy = false; previousState = undefined; retryIntent = null; dialog?.close(); onstate?.(''); }); });
	$effect(() => {
		const source = client, abort = new AbortController(), combined = AbortSignal.any([signal, abort.signal]);
		refresh;
		if (!source) { current = null; products = []; onstate?.(''); return; }
		void source.request<Current>('/v2/project-finalization', { signal: combined }).then(async (result) => {
			const resultProducts = result.finalization ? await source.request<{ products: AnalysisProduct[] }>(`/v2/project-finalizations/${result.finalization.id}/products`, { signal: combined }) : { products: [] };
			if (combined.aborted) return;
			const changed = previousState !== undefined && previousState !== result.lifecycle.state;
			previousState = result.lifecycle.state; current = result; products = resultProducts.products;
			onstate?.(result.lifecycle.state, result.finalization?.status);
			onproducts?.(result.lifecycle.state === 'finalized' ? products : []);
			if (changed) onchanged();
		}).catch((reason: unknown) => { if (!combined.aborted) { error = reason instanceof Error ? reason.message : 'Project finalization unavailable.'; onerror?.(error); } });
		return () => abort.abort();
	});
	$effect(() => {
		if (!current || !['sealing', 'postprocessing', 'thawing'].includes(current.lifecycle.state) || ['failed','cancelled'].includes(current.finalization?.status ?? '')) return;
		const timer = window.setTimeout(() => refresh++, 1500);
		return () => window.clearTimeout(timer);
	});
	async function open(next: 'finalize' | 'thaw') {
		if (!client || busy) return;
		action = next; busy = true; error = ''; preview = null;
		try {
			if (next === 'finalize') preview = await client.request<Preview>('/v2/project-finalization/preview', { signal });
			if (!signal.aborted) dialog?.showModal();
		} catch (reason) { if (!signal.aborted) error = reason instanceof Error ? reason.message : 'Readiness preview unavailable.'; }
		finally { if (!signal.aborted) busy = false; }
	}
	export async function showProjectAction() { if (current && mayManage) await open(current.lifecycle.state === 'open' ? 'finalize' : 'thaw'); }
	export function refreshStatus() { refresh++; }
	async function retry() {
		if (!client || !current?.finalization || busy) return;
		busy = true; error = '';
		try { await client.request(`/v2/project-finalizations/${current.finalization.id}/retry`, { method: 'POST', signal, body: JSON.stringify({ request_id: newRequestId(), expected_lifecycle_revision: current.lifecycle.revision }) }); if (!signal.aborted) refresh++; }
		catch (reason) { if (!signal.aborted) error = reason instanceof Error ? reason.message : 'Retry unavailable.'; }
		finally { if (!signal.aborted) busy = false; }
	}
	async function submit() {
		if (!client || !current || busy) return;
		busy = true; error = '';
		const revision = preview?.lifecycle.revision ?? current.lifecycle.revision;
		if (retryIntent?.action !== action || retryIntent.revision !== revision) retryIntent = { action, revision, requestId: newRequestId() };
		try {
			await client.request(action === 'thaw' ? `/v2/project-finalizations/${current.finalization?.id}/thaw` : '/v2/project-finalizations', {
			method: 'POST', signal, body: JSON.stringify({ request_id: retryIntent.requestId, expected_lifecycle_revision: revision }),
			});
			if (signal.aborted) return;
			retryIntent = null; dialog?.close(); preview = null; refresh++;
		} catch (reason) { if (!signal.aborted) error = reason instanceof Error ? reason.message : 'The project lifecycle changed; refresh and retry.'; }
		finally { if (!signal.aborted) busy = false; }
	}
</script>
{#if showSummary}
<section class="project-finalization" aria-label="Project finalization status">
	<header><h3>Project finalization</h3><span role="status">{current?.finalization?.status === 'failed' ? 'Finalized · postprocessing failed' : (current ? stateLabels[current.lifecycle.state] ?? current.lifecycle.state : 'Checking…')}</span></header>
	{#if current?.finalization}{#if current.finalization.status === 'sealing'}<p>Capturing the whole project population…</p>{:else}<p>{current.finalization.asset_count.toLocaleString()} assets · {current.finalization.observation_count.toLocaleString()} ROIs</p>{/if}{/if}
	{#each products as product}<details><summary>{productLabel(product.kind)} · {product.status} · {product.point_count.toLocaleString()} ROIs</summary>{#if product.manifest.reason}<p>{String(product.manifest.reason)}</p>{/if}<pre>{JSON.stringify(product.manifest, null, 2)}</pre></details>{/each}
	{#if current?.finalization?.failure_message}<p role="alert">{current.finalization.failure_message}</p>{/if}
	{#if mayManage && current}<button type="button" disabled={busy} onclick={() => void open(current!.lifecycle.state === 'open' ? 'finalize' : 'thaw')}>{current.lifecycle.state === 'open' ? 'Finalize project' : 'Revert to Processing'}</button>{/if}
	{#if mayManage && current?.finalization?.status === 'failed'}<button type="button" disabled={busy} onclick={() => void retry()}>Retry postprocessing</button>{/if}
	<button type="button" class="quiet" disabled={busy} onclick={() => refresh++}>Refresh project status</button>
	{#if error}<p role="alert">{error}</p>{/if}
</section>
{/if}
<dialog bind:this={dialog} aria-labelledby="finalization-title">
	<header><div class="title"><h2 id="finalization-title">{action === 'thaw' ? 'Revert to Processing' : 'Finalize project'}</h2><HelpChip topic="project-finalization" /></div><button type="button" aria-label="Close project finalization" disabled={busy} onclick={() => dialog?.close()}>×</button></header>
	<p><strong>{projectName}</strong> · whole project</p>
	{#if action === 'finalize' && preview}
		<p>Includes the whole project's completed Production results and imported ROIs, regardless of Review filters.</p>
		<dl><dt>Ready assets</dt><dd>{preview.ready_asset_count} / {preview.eligible_asset_count}</dd><dt>ROIs</dt><dd>{preview.observation_count.toLocaleString()}</dd><dt>ML evidence</dt><dd>{preview.ml_evidence_status === 'none' ? 'None' : `${preview.ml_evidence_covered_observation_count.toLocaleString()} / ${preview.observation_count.toLocaleString()} ROIs`}</dd><dt>Active processing jobs</dt><dd>{preview.active_job_count}</dd></dl>
		{#if preview.missing_preferred_assets.length}<p>These assets need a completed preferred generation:</p><ul>{#each preview.missing_preferred_assets as asset}<li>{asset.filename}</li>{/each}</ul>{/if}
		{#if !preview.ml_evidence_ready}<p role="status">{preview.ml_evidence_reason}</p>{:else if !preview.ready_to_finalize}<p role="status">Complete the outstanding imagery processing before finalizing the project.</p>{/if}
		<p>Finalizing builds embedding projections, neighbor graphs and UMAP/HDBSCAN analyses where eligible. Imagery and ML evidence become fixed; human annotation stays available.</p>
	{:else}<p>Reverting reopens processing and archives the current analysis products. Source imagery, retained ROIs, evidence and annotations remain available.</p><p>Finalize again after processing to build fresh postprocessing artifacts.</p>{/if}
	{#if error}<p role="alert">{error}</p>{/if}
	<footer><button type="button" disabled={busy} onclick={() => dialog?.close()}>Cancel</button><button type="button" class="primary" disabled={busy || (action === 'finalize' && !preview?.ready_to_finalize)} onclick={() => void submit()}>{busy ? 'Submitting…' : action === 'finalize' ? 'Finalize project and queue postprocessing' : 'Revert to Processing'}</button></footer>
</dialog>
<style>
	.title{display:flex;align-items:center;gap:.5rem;min-width:0}
	details { margin: .35rem 0; }summary { cursor: pointer; }pre { max-height: 12rem; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; font-size: var(--wb-font-caption); }
	.project-finalization { border-top: 1px solid var(--wb-divider); margin-top: .6rem; padding-top: .6rem; font-size: var(--wb-font-caption); }header, footer { display: flex; align-items: center; gap: .5rem; justify-content: space-between; }h3, h2, p { margin: 0; }h3 { font-size: var(--wb-font-small); }h2 { font-size: var(--wb-font-heading); }p { color: var(--wb-text-secondary); margin: .4rem 0; }button { margin-top: .25rem; max-width: 100%; }.quiet { border: 0; background: transparent; color: var(--wb-text-secondary); }dialog { color: var(--wb-text); background: var(--wb-surface); border: 1px solid var(--wb-divider-strong); max-width: min(36rem, calc(100vw - 2rem)); max-height: calc(100vh - 2rem); padding: .8rem; }dialog::backdrop { background: rgb(0 0 0 / .4); }dialog p { overflow-wrap: anywhere; margin: .75rem 0; line-height: 1.5; }dl { display: grid; grid-template-columns: 1fr 1fr; gap: .35rem; }dd { margin: 0; text-align: right; }ul { max-height: 10rem; overflow: auto; }.primary { color: var(--wb-accent-strong); border-color: var(--wb-accent); background: var(--wb-accent-soft); }
</style>
