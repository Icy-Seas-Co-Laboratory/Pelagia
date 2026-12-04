<script lang="ts">
	import { onDestroy } from 'svelte';
	import type { PelagiaClient } from '@pelagia/api-client';
	import RoiImage from './RoiImage.svelte';
	import type { PreviewRefinement } from './types';

	type OracleModel = { artifact_id: string; fingerprint_sha256: string; name: string; task: 'classification' | 'embedding' | 'clustering'; status: string };
	type EvidenceItem = {
		refinement_id: string; candidate_id: string; roi_index: number; status: 'ok' | 'failed';
		input_sha256: string; duration_ms?: number | null; decision?: Record<string, unknown>;
		probabilities?: Record<string, unknown>[]; embedding?: { dimension: number; dtype: string; normalized: boolean | null; l2_norm: number } | null;
		evidence?: Record<string, unknown>; clustering_evidence?: Record<string, unknown> | null;
		error?: { type: string; message: string };
	};
	type EvidenceResponse = {
		evidence_request_id: string; status: 'complete' | 'partial' | 'completed_zero';
		model: { artifact_id: string; fingerprint_sha256?: string; name?: string; task?: string };
		items: EvidenceItem[]; counts: { requested: number; succeeded: number; failed: number };
		refinements: PreviewRefinement[];
		provenance: { settings_hash?: string; source_array_hash?: string; durable_writes: false };
	};

	let { client, signal, requestBody, identityKey, disabled = false, inverted = false }: {
		client: PelagiaClient; signal: AbortSignal; requestBody: Record<string, unknown> | null;
		identityKey: string; disabled?: boolean; inverted?: boolean;
	} = $props();

	let models = $state<OracleModel[]>([]);
	let selectedModel = $state('');
	let catalogLoading = $state(false);
	let running = $state(false);
	let error = $state('');
	let notice = $state('');
	let result = $state<EvidenceResponse | null>(null);
	let acceptedIdentity = $state('');
	let catalogController: AbortController | null = null;
	let runController: AbortController | null = null;
	let runningIdentity = '';
	let runningModel = '';
	let catalogClient: PelagiaClient | null = null;

	const resultCurrent = $derived(Boolean(
		result && acceptedIdentity === identityKey && result.model.artifact_id === selectedModel,
	));
	const evidenceById = $derived(new Map((resultCurrent ? result?.items ?? [] : []).map((item) => [item.refinement_id, item])));
	const model = $derived(models.find((item) => item.artifact_id === selectedModel) ?? null);

	$effect(() => {
		const currentClient = client;
		if (catalogClient === currentClient) return;
		catalogClient = currentClient;
		void loadModels();
	});
	$effect(() => {
		const current = identityKey;
		const currentModel = selectedModel;
		if (runningIdentity && (runningIdentity !== current || runningModel !== currentModel)) {
			runController?.abort();
			runningIdentity = ''; runningModel = '';
			running = false;
			notice = 'Input or processing settings changed. Run the selected model again.';
		}
	});

	onDestroy(() => { catalogController?.abort(); runController?.abort(); });

	async function loadModels(): Promise<void> {
		catalogController?.abort();
		const controller = catalogController = new AbortController();
		catalogLoading = true; error = '';
		try {
			const response = await client.request<{ status: 'ready' | 'empty'; models: OracleModel[] }>('/v2/explorer/oracle-models', {
				signal: AbortSignal.any([signal, controller.signal]), cache: 'no-store',
			});
			if (controller.signal.aborted || catalogController !== controller) return;
			models = response.models;
			if (!models.some((item) => item.artifact_id === selectedModel)) selectedModel = models[0]?.artifact_id ?? '';
			if (!models.length) notice = 'Oracle Builder has no sealed classification, embedding, or clustering models available.';
		} catch (reason) {
			if (!controller.signal.aborted) error = reason instanceof Error ? reason.message : 'Oracle Builder model catalog is unavailable.';
		} finally {
			if (catalogController === controller) { catalogController = null; catalogLoading = false; }
		}
	}

	async function runEvidence(): Promise<void> {
		if (!requestBody || !selectedModel || disabled || running) return;
		runController?.abort();
		const controller = runController = new AbortController();
		const requestId = crypto.randomUUID();
		const expectedIdentity = identityKey;
		const expectedModel = selectedModel;
		runningIdentity = expectedIdentity;
		runningModel = expectedModel;
		running = true; error = ''; notice = '';
		try {
			const response = await client.request<EvidenceResponse>('/v2/explorer/oracle-evidence', {
				method: 'POST', signal: AbortSignal.any([signal, controller.signal]),
				body: JSON.stringify({ ...requestBody, model_ref: selectedModel, evidence_request_id: requestId }),
			});
			if (controller.signal.aborted || runController !== controller || identityKey !== expectedIdentity || selectedModel !== expectedModel || response.evidence_request_id !== requestId || response.model.artifact_id !== expectedModel) return;
			result = response; acceptedIdentity = expectedIdentity;
			notice = response.status === 'completed_zero'
				? 'This exact frame and preset produced no refined ROIs for evidence.'
				: response.status === 'partial'
					? `${response.counts.failed.toLocaleString()} ROI evidence request${response.counts.failed === 1 ? '' : 's'} failed; successful rows remain tied to this exact request.`
					: `Evidence returned for ${response.counts.succeeded.toLocaleString()} refined ROI${response.counts.succeeded === 1 ? '' : 's'}.`;
		} catch (reason) {
			if (!controller.signal.aborted && identityKey === expectedIdentity) error = reason instanceof Error ? reason.message : 'Oracle Builder could not run this evidence preview.';
		} finally {
			if (runController === controller) { runController = null; runningIdentity = ''; runningModel = ''; running = false; }
		}
	}

	function probability(row: Record<string, unknown>): number {
		const value = row.probability ?? row.score ?? row.similarity;
		return typeof value === 'number' && Number.isFinite(value) ? value : 0;
	}
	function classLabel(row: Record<string, unknown>): string {
		return String(row.class_name ?? row.label ?? row.class_id ?? row.class_index ?? 'Class');
	}
	function decisionLabel(row: Record<string, unknown> | undefined): string {
		if (!row) return 'No primary decision';
		return String(row.class_name ?? row.label ?? row.class_id ?? row.cluster_id ?? 'Primary decision');
	}
	function hasSupplemental(item: EvidenceItem): boolean {
		return Boolean(item.evidence?.knn || item.evidence?.prototype || item.clustering_evidence);
	}
</script>

<section class="oracle-evidence" aria-label="Oracle Builder ROI evidence">
	<header>
		<div><h3>ML evidence</h3><p>Run a sealed Oracle Builder model manually against this exact refined ROI population.</p></div>
		<div class="run-controls">
			<label>Model<select bind:value={selectedModel} disabled={catalogLoading || running || !models.length}>
				{#each models as option (option.artifact_id)}<option value={option.artifact_id}>{option.name} · {option.task}</option>{/each}
			</select></label>
			<button type="button" onclick={runEvidence} disabled={disabled || running || catalogLoading || !selectedModel || !requestBody}>{running ? 'Running…' : 'Run model'}</button>
			<button class="quiet" type="button" onclick={loadModels} disabled={catalogLoading || running}>{catalogLoading ? 'Checking…' : 'Refresh models'}</button>
		</div>
	</header>
	{#if model}<p class="model-note"><strong>{model.task}</strong> · sealed artifact <code>{model.artifact_id}</code>. Evidence stays in this browser session and is not a scientific record.</p>{/if}
	{#if error}<p class="error" role="alert">{error}</p>{/if}
	{#if notice}<p class="notice" role="status">{notice}</p>{/if}
	{#if result && !resultCurrent}<p class="stale" role="status">The last evidence belongs to another input or processing configuration and is withheld.</p>{/if}
	{#if resultCurrent && result?.items.length}
		<div class="evidence-gallery">
			{#each result.refinements as roi, index (roi.refinement_id ?? roi.candidate_id ?? index)}
				{@const item = evidenceById.get(roi.refinement_id ?? '')}
				{#if item}
					<article class:failed={item.status !== 'ok'}>
						<div class="thumbnail"><RoiImage {roi} index={index + 1} overlay="image" refined {inverted} /></div>
						<div class="evidence-body">
							<h4>ROI {index + 1}</h4>
							{#if item.status === 'ok'}
								<p class="decision">{decisionLabel(item.decision)}</p>
								{#if item.probabilities?.length}<div class="probabilities">
									{#each item.probabilities.slice(0, 5) as row}<div><span>{classLabel(row)}</span><meter min="0" max="1" value={probability(row)}></meter><b>{(probability(row) * 100).toFixed(1)}%</b></div>{/each}
								</div>{/if}
								{#if item.embedding}<p class="embedding">Embedding · {item.embedding.dimension.toLocaleString()}D · ‖v‖ {item.embedding.l2_norm.toFixed(3)}{item.embedding.normalized ? ' · normalized' : ''}</p>{/if}
								{#if hasSupplemental(item)}<details><summary>Neighbor, prototype, and cluster evidence</summary><pre>{JSON.stringify({ ...item.evidence, cluster: item.clustering_evidence }, null, 2)}</pre></details>{/if}
							{:else}<p class="item-error">{item.error?.message ?? 'Oracle Builder rejected this ROI.'}</p>{/if}
							<small title={item.input_sha256}>Input {item.input_sha256.slice(0, 12)}…{item.duration_ms != null ? ` · ${item.duration_ms.toFixed(1)} ms` : ''}</small>
						</div>
					</article>
				{/if}
			{/each}
		</div>
	{/if}
</section>

<style>
	.oracle-evidence { flex: 0 0 auto; display: grid; gap: .45rem; max-height: 44%; overflow: auto; padding: .6rem .7rem; border-top: 1px solid var(--wb-divider-strong); background: var(--wb-surface-subtle); color: var(--wb-text); }
	header { display: flex; align-items: end; justify-content: space-between; gap: .75rem; }
	h3, h4, p { margin: 0; } h3 { font-size: var(--wb-font-small); } h4 { font-size: var(--wb-font-caption); }
	header p, .model-note, .notice, .stale, .error { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }
	.run-controls { display: flex; align-items: end; flex-wrap: wrap; justify-content: end; gap: .35rem; }
	.run-controls label { display: grid; gap: .15rem; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }
	.run-controls select { min-width: min(22rem, 48vw); min-height: var(--wb-control-compact); }
	.run-controls button { min-height: var(--wb-control-compact); padding: .25rem .55rem; }
	.run-controls .quiet { background: var(--wb-surface); color: var(--wb-text-secondary); }
	.model-note code { overflow-wrap: anywhere; }.notice { color: var(--wb-good); }.stale { color: var(--wb-warn); }.error, .item-error { color: var(--wb-bad); }
	.evidence-gallery { display: grid; grid-template-columns: repeat(auto-fill, minmax(20rem, 1fr)); gap: .45rem; }
	article { min-width: 0; display: grid; grid-template-columns: 7rem minmax(0, 1fr); gap: .45rem; padding: .35rem; border: 1px solid var(--wb-divider-strong); border-left: 3px solid var(--wb-accent-strong); background: var(--wb-surface); }
	article.failed { border-left-color: var(--wb-bad); }.thumbnail { min-width: 0; height: 7rem; overflow: hidden; background: var(--wb-canvas); }.thumbnail :global(.roi-image) { height: 100%; }
	.evidence-body { min-width: 0; display: grid; align-content: start; gap: .22rem; }.decision { font-weight: 700; color: var(--wb-accent-strong); }
	.probabilities { display: grid; gap: .1rem; }.probabilities div { display: grid; grid-template-columns: minmax(5rem, 1fr) 5rem 3.2rem; align-items: center; gap: .25rem; font-size: var(--wb-font-caption); }.probabilities span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }.probabilities b { text-align: right; font-variant-numeric: tabular-nums; }
	.embedding, small, summary { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }.evidence-body small { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
	details pre { max-height: 10rem; overflow: auto; margin: .25rem 0 0; padding: .3rem; background: var(--wb-canvas); color: var(--wb-text); font-size: .7rem; }
	@media (max-width: 760px) { header { align-items: stretch; flex-direction: column; }.run-controls { justify-content: stretch; }.run-controls label, .run-controls select { width: 100%; }.oracle-evidence { max-height: 55%; } }
</style>
