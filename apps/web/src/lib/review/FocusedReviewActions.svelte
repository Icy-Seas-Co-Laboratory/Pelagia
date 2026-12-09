<script lang="ts">
	import { newRequestId } from '@pelagia/desktop-ui/request-id';
	import type { PelagiaClient } from '@pelagia/api-client';
	import { freezePopulation } from './freezePopulation';

	type ReviewStatus = 'verified' | 'needs_review' | 'rejected' | 'unreviewed' | null | undefined;
	type Operation = { id: string; status: string; total_count: number; processed_count: number; applied_count: number; conflict_count: number; failed_count: number };

	let {
		client, signal, observationId, reviewStatus, currentLabel = null, editable, mayVerify, ready,
		onchanged, onadvance,
	}: {
		client: PelagiaClient | null; signal: AbortSignal; observationId: string | null; reviewStatus: ReviewStatus;
		currentLabel?: string | null; editable: boolean; mayVerify: boolean; ready: boolean;
		onchanged: (id: string) => void; onadvance?: () => void;
	} = $props();

	let operation = $state<Operation | null>(null);
	let busy = $state(false);
	let error = $state('');
	let submittedFor = $state<string | null>(null);
	let submitController: AbortController | null = null;
	const pending = $derived(Boolean(operation && ['queued', 'running'].includes(operation.status)));

	function reviewText(status: ReviewStatus): string {
		return status === 'verified' ? 'Verified' : status === 'needs_review' ? 'Flagged' : status === 'rejected' ? 'Rejected' : 'Unreviewed';
	}
	$effect(() => {
		observationId; client;
		submitController?.abort(); submitController = null;
		operation = null; busy = false; error = ''; submittedFor = null;
	});
	$effect(() => {
		const source = client, pending = operation, id = submittedFor;
		if (!source || !pending || !id || !['queued', 'running'].includes(pending.status)) return;
		const request = new AbortController();
		const combined = AbortSignal.any([signal, request.signal]);
		const timer = window.setTimeout(() => {
			void source.request<Operation>(`/v2/selection-operations/${pending.id}`, { signal: combined }).then((result) => {
				if (combined.aborted || source !== client || id !== observationId) return;
				operation = result;
				if (result.status === 'completed') { onchanged(id); onadvance?.(); }
			}).catch((reason: unknown) => {
				if (!combined.aborted && source === client && id === observationId) error = reason instanceof Error ? reason.message : 'Review status unavailable.';
			});
		}, 900);
		return () => { window.clearTimeout(timer); request.abort(); };
	});

	async function setStatus(status: Exclude<ReviewStatus, null | undefined>): Promise<void> {
		const source = client, id = observationId;
		if (!source || !id || busy || pending || !ready || !editable || (status === 'verified' && !mayVerify)) return;
		busy = true; error = ''; operation = null; submittedFor = id;
		const request = new AbortController();
		submitController = request;
		const combined = AbortSignal.any([signal, request.signal]);
		try {
			const selection = await freezePopulation(source, {
				request_id: newRequestId(), observation_ids: [id], exclude_ids: [], population: 'retained',
				annotation_state: 'any', review_state: 'any', evidence_state: 'any', evidence_disagreement: false,
			}, combined);
			if (combined.aborted || source !== client || id !== observationId) return;
			const accepted = await source.request<Operation>('/v2/selection-operations', {
				method: 'POST', signal: combined, body: JSON.stringify({ request_id: newRequestId(), selection_id: selection.id, kind: 'set_review_status', review_status: status }),
			});
			if (combined.aborted || source !== client || id !== observationId) return;
			operation = accepted;
		} catch (reason) {
			if (!combined.aborted && source === client && id === observationId) error = reason instanceof Error ? reason.message : 'Review decision could not be submitted.';
		} finally {
			if (submitController === request) submitController = null;
			if (!combined.aborted && source === client && id === observationId) busy = false;
		}
	}
</script>

<section class="focused-review-actions" aria-label="Focused ROI review actions">
	<div class="summary"><strong>Review: {reviewText(reviewStatus)}</strong>{#if currentLabel}<span>{currentLabel}</span>{/if}</div>
	<div class="actions">
		<button type="button" disabled={!ready || busy || pending || !editable || !mayVerify || reviewStatus === 'verified'} onclick={() => void setStatus('verified')}>Verify</button>
		<button type="button" disabled={!ready || busy || pending || !editable || reviewStatus === 'needs_review'} onclick={() => void setStatus('needs_review')}>Flag</button>
		<button type="button" class="reject" disabled={!ready || busy || pending || !editable || reviewStatus === 'rejected'} onclick={() => void setStatus('rejected')}>Reject</button>
	</div>
	{#if operation}<p role="status">{operation.status} · {operation.processed_count}/{operation.total_count}</p>{/if}
	{#if error}<p class="error" role="alert">{error}</p>{/if}
</section>

<style>
	.focused-review-actions { display: grid; gap: .35rem; margin-top: .55rem; border-top: 1px solid var(--wb-divider); padding-top: .55rem; font-size: var(--wb-font-caption); }.summary, .actions { display: flex; align-items: center; gap: .35rem; flex-wrap: wrap; }.summary span, p { margin: 0; color: var(--wb-text-secondary); }.actions button { color: var(--wb-text); background: var(--wb-surface-raised); border-color: var(--wb-divider-strong); min-height: var(--wb-control-compact); padding: .15rem .45rem; }.actions button:first-child { color: var(--wb-accent-strong); background: var(--wb-accent-soft); border-color: var(--wb-accent); }.actions .reject { color: var(--wb-bad); border-color: var(--wb-bad); }.actions .reject:hover:not(:disabled) { background: color-mix(in srgb, var(--wb-bad) 10%, var(--wb-surface)); }.error { color: var(--wb-bad); }
</style>
