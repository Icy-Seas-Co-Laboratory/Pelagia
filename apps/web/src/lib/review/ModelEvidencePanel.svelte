<script lang="ts">
	import EvidenceSummary from '../evidence/EvidenceSummary.svelte';
	import type { EvidenceItem } from '../evidence/evidence';

	export type ModelEvidence = {
		id: string; inference_run_id: string; status: 'complete'; model_ref: string; model_fingerprint_sha256?: string | null; model_task: string;
		inference_run_status?: string | null;
		input_sha256: string; decision?: Record<string, unknown> | null; probabilities?: Record<string, unknown>[] | null;
		evidence?: Record<string, unknown> | null; clustering_evidence?: Record<string, unknown> | null;
		embedding?: { dimension: number; dtype: string; normalized: boolean | null; l2_norm: number } | null; created_at: string;
	};
	let { evidence }: { evidence: ModelEvidence } = $props();
	const item = $derived<EvidenceItem>({ refinement_id: evidence.id, candidate_id: evidence.id, roi_index: 0, status: 'ok', input_sha256: evidence.input_sha256, decision: evidence.decision ?? undefined, probabilities: evidence.probabilities ?? undefined, evidence: evidence.evidence ?? undefined, clustering_evidence: evidence.clustering_evidence ?? undefined, embedding: evidence.embedding ?? undefined });
	const embedding = $derived(evidence.embedding ? `${evidence.embedding.dimension.toLocaleString()}D · ${evidence.embedding.dtype}${evidence.embedding.normalized ? ' · normalized' : ''} · ‖v‖ ${evidence.embedding.l2_norm.toFixed(3)}` : null);
</script>

<section class="model-evidence" aria-labelledby="model-evidence-heading">
	<div class="heading"><h3 id="model-evidence-heading">ML evidence</h3><span>Recorded model result</span></div>
	{#if evidence.inference_run_status && evidence.inference_run_status !== 'complete'}<span class="run-status">Run incomplete</span>{/if}
	<!-- Confidence is a class probability; prototype similarity remains separately labelled. -->
	<EvidenceSummary {item} compact />
	<details>
		<summary>Model and provenance</summary>
		<dl><dt>Status</dt><dd>{evidence.status}</dd>{#if evidence.inference_run_status}<dt>Inference run status</dt><dd>{evidence.inference_run_status}</dd>{/if}<dt>Model</dt><dd><code>{evidence.model_ref}</code></dd>{#if evidence.model_fingerprint_sha256}<dt>Artifact fingerprint</dt><dd><code>{evidence.model_fingerprint_sha256}</code></dd>{/if}<dt>Task</dt><dd>{evidence.model_task}</dd><dt>Inference run</dt><dd><code>{evidence.inference_run_id}</code></dd><dt>Input SHA-256</dt><dd><code>{evidence.input_sha256}</code></dd><dt>Recorded</dt><dd><time datetime={evidence.created_at}>{new Date(evidence.created_at).toLocaleString()}</time></dd>{#if embedding}<dt>Embedding</dt><dd>{embedding}</dd>{/if}</dl>
	</details>
	{#if evidence.evidence || evidence.clustering_evidence}<details><summary>Nearest neighbors and recorded evidence</summary><pre>{JSON.stringify({ evidence: evidence.evidence, clustering: evidence.clustering_evidence }, null, 2)}</pre></details>{/if}
</section>

<style>
	.model-evidence { display: grid; gap: .4rem; margin-top: .7rem; border-top: 1px solid var(--wb-divider); padding-top: .6rem; }.heading { display: flex; align-items: baseline; justify-content: space-between; gap: .5rem; }.model-evidence h3 { margin: 0; font-size: var(--wb-font-small); }.heading span, details, .run-status { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }.run-status{justify-self:start;padding:.1rem .3rem;border:1px solid var(--wb-divider);border-radius:var(--wb-radius-control)}summary { cursor: pointer; font-weight: 700; }.model-evidence dl { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: .25rem .45rem; margin: .45rem 0 0; }.model-evidence dd { margin: 0; overflow-wrap: anywhere; }.model-evidence code { overflow-wrap: anywhere; }.model-evidence pre { max-height: 14rem; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; }
</style>
