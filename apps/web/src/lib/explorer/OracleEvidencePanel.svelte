<script lang="ts">
	import { newRequestId } from '@pelagia/desktop-ui/request-id';
	import { onDestroy } from 'svelte';
	import type { PelagiaClient } from '@pelagia/api-client';
	import EvidenceResults from './EvidenceResults.svelte';
	import type { EvidenceItem } from './evidence';
	import type { PreviewRefinement } from './types';
	import { normalizedMlEvidenceSettings, type MlEvidenceSettings, type PresetSettings } from '../presets/types';

	type OracleModel = { artifact_id: string; fingerprint_sha256: string; name: string; task: 'classification' | 'embedding' | 'clustering'; status: string };
	type EvidenceResponse = {
		evidence_request_id: string; status: 'complete' | 'partial' | 'completed_zero';
		model: { artifact_id: string; fingerprint_sha256?: string; name?: string; task?: string };
		items: EvidenceItem[]; counts: { requested: number; succeeded: number; failed: number };
		refinements: PreviewRefinement[];
		provenance: { settings_hash?: string; source_array_hash?: string; durable_writes: false };
	};

	let { client, signal, requestBody, identityKey, mlEvidence, savedPresetSettings = null, selectionDisabled = false, disabled = false, inverted = false, onchange, onstatuschange }: {
		client: PelagiaClient; signal: AbortSignal; requestBody: Record<string, unknown> | null;
		identityKey: string; mlEvidence?: MlEvidenceSettings; savedPresetSettings?: PresetSettings | null; selectionDisabled?: boolean; disabled?: boolean; inverted?: boolean;
		onchange?: (value: MlEvidenceSettings) => void;
		onstatuschange?: (status: 'ready' | 'pending' | 'stale' | 'not_run' | 'unavailable') => void;
	} = $props();

	let models = $state<OracleModel[]>([]);
	let selectedModel = $state('');
	let catalogLoading = $state(false);
	let catalogUnavailable = $state(false);
	let running = $state(false);
	let elapsedSeconds = $state(0);
	let error = $state('');
	let notice = $state('');
	let noticeIsResult = $state(false);
	let result = $state<EvidenceResponse | null>(null);
	let acceptedIdentity = $state('');
	let catalogController: AbortController | null = null;
	let runController: AbortController | null = null;
	let runningIdentity = '';
	let runningModel = '';
	let catalogClient: PelagiaClient | null = null;
	let elapsedTimer: ReturnType<typeof setInterval> | null = null;

	const resultCurrent = $derived(Boolean(
		result && acceptedIdentity === identityKey && result.model.artifact_id === selectedModel,
	));
	$effect(() => { onstatuschange?.(running ? 'pending' : catalogUnavailable ? 'unavailable' : resultCurrent ? 'ready' : result ? 'stale' : 'not_run'); });
	const model = $derived(models.find((item) => item.artifact_id === selectedModel) ?? null);
	const configuredEvidence = $derived(normalizedMlEvidenceSettings({ ml_evidence: mlEvidence }));
	const savedEvidence = $derived(savedPresetSettings && normalizedMlEvidenceSettings(savedPresetSettings));
	const draftEvidenceChanged = $derived(savedEvidence && (
		configuredEvidence.enabled !== savedEvidence.enabled
		|| configuredEvidence.model_ref !== savedEvidence.model_ref
		|| configuredEvidence.model_fingerprint_sha256 !== savedEvidence.model_fingerprint_sha256
	));
	const pinMismatch = $derived(Boolean(
		configuredEvidence.enabled && model && configuredEvidence.model_fingerprint_sha256 && model.fingerprint_sha256 !== configuredEvidence.model_fingerprint_sha256,
	));
	$effect(() => {
		const configured = normalizedMlEvidenceSettings({ ml_evidence: mlEvidence });
		if (configured.model_ref !== selectedModel && (configured.enabled || !selectedModel)) selectedModel = configured.model_ref ?? '';
	});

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
			noticeIsResult = false;
			notice = 'Input or processing settings changed. Run the selected model again.';
		}
	});

	onDestroy(() => { catalogController?.abort(); runController?.abort(); if (elapsedTimer) clearInterval(elapsedTimer); });

	async function loadModels(): Promise<void> {
		catalogController?.abort();
		const controller = catalogController = new AbortController();
		catalogLoading = true; catalogUnavailable = false; error = '';
		try {
			const response = await client.request<{ status: 'ready' | 'empty'; models: OracleModel[] }>('/v2/explorer/oracle-models', {
				signal: AbortSignal.any([signal, controller.signal]), cache: 'no-store',
			});
			if (controller.signal.aborted || catalogController !== controller) return;
			models = response.models; catalogUnavailable = !models.length;
			// This is an Explorer-only convenience selection. It does not enable
			// production evidence or alter a preset until the user changes it.
			if (!selectedModel) selectedModel = response.models[0]?.artifact_id ?? '';
			if (!models.length) { noticeIsResult = false; notice = 'Oracle Builder has no sealed classification, embedding, or clustering models available.'; }
		} catch (reason) {
			if (!controller.signal.aborted) { catalogUnavailable = true; error = reason instanceof Error ? reason.message : 'Oracle Builder model catalog is unavailable.'; }
		} finally {
			if (catalogController === controller) { catalogController = null; catalogLoading = false; }
		}
	}

	function selectModel(modelRef: string): void {
		selectedModel = modelRef;
		const selected = models.find((item) => item.artifact_id === modelRef);
		if (selected) onchange?.({ enabled: true, model_ref: selected.artifact_id, model_fingerprint_sha256: selected.fingerprint_sha256 });
	}

	function setProductionEvidence(enabled: boolean): void {
		if (!enabled) { onchange?.({ enabled: false, model_ref: null, model_fingerprint_sha256: null }); return; }
		const selected = models.find((item) => item.artifact_id === selectedModel);
		if (selected) onchange?.({ enabled: true, model_ref: selected.artifact_id, model_fingerprint_sha256: selected.fingerprint_sha256 });
	}

	async function runEvidence(): Promise<void> {
		if (!requestBody || !selectedModel || disabled || running) return;
		runController?.abort();
		const controller = runController = new AbortController();
		const requestId = newRequestId();
		const expectedIdentity = identityKey;
		const expectedModel = selectedModel;
		runningIdentity = expectedIdentity;
		runningModel = expectedModel;
		running = true; elapsedSeconds = 0; error = ''; notice = ''; noticeIsResult = false;
		if (elapsedTimer) clearInterval(elapsedTimer);
		const startedAt = Date.now();
		elapsedTimer = setInterval(() => { elapsedSeconds = Math.floor((Date.now() - startedAt) / 1000); }, 1_000);
		try {
			const response = await client.request<EvidenceResponse>('/v2/explorer/oracle-evidence', {
				method: 'POST', signal: AbortSignal.any([signal, controller.signal]),
				body: JSON.stringify({ ...requestBody, model_ref: selectedModel, evidence_request_id: requestId }),
			});
			if (controller.signal.aborted || runController !== controller || identityKey !== expectedIdentity || selectedModel !== expectedModel || response.evidence_request_id !== requestId || response.model.artifact_id !== expectedModel) return;
			result = response; acceptedIdentity = expectedIdentity; noticeIsResult = true;
			notice = response.status === 'completed_zero'
				? 'This exact frame and preset produced no refined ROIs for evidence.'
				: response.status === 'partial'
					? `${response.counts.failed.toLocaleString()} ROI evidence request${response.counts.failed === 1 ? '' : 's'} failed; successful rows remain tied to this exact request.`
					: `Evidence returned for ${response.counts.succeeded.toLocaleString()} refined ROI${response.counts.succeeded === 1 ? '' : 's'}.`;
		} catch (reason) {
			if (!controller.signal.aborted && identityKey === expectedIdentity) error = reason instanceof Error ? reason.message : 'Oracle Builder could not run this evidence preview.';
		} finally {
			if (runController === controller) {
				runController = null; runningIdentity = ''; runningModel = ''; running = false;
				if (elapsedTimer) { clearInterval(elapsedTimer); elapsedTimer = null; }
			}
		}
	}

</script>

<section class="oracle-evidence" aria-label="Oracle Builder ROI evidence">
	<header>
		<div><h3>ML evidence</h3><p>Run a model on this frame’s refined ROIs.</p></div>
		<div class="run-controls">
			<label>Oracle model artifact<select value={selectedModel} onchange={(event) => selectModel(event.currentTarget.value)} disabled={selectionDisabled || catalogLoading || running || !models.length}>
				<option value="">Choose a sealed model</option>
				{#each models as option (option.artifact_id)}<option value={option.artifact_id}>{option.name} · {option.task}</option>{/each}
			</select></label>
			<button type="button" onclick={runEvidence} disabled={disabled || running || catalogLoading || !selectedModel || !requestBody || pinMismatch}>{running ? `Running · ${elapsedSeconds}s` : 'Run model'}</button>
			<button class="quiet" type="button" onclick={loadModels} disabled={catalogLoading || running}>{catalogLoading ? 'Checking…' : 'Refresh models'}</button>
		</div>
	</header>
	<div class="production-setting">
		<label><input type="checkbox" checked={configuredEvidence.enabled} onchange={(event) => setProductionEvidence(event.currentTarget.checked)} disabled={selectionDisabled || !selectedModel} /> Run this sealed model during production processing</label>
		<span role="status">
			{#if savedEvidence && draftEvidenceChanged}
				Unsaved ML changes. The saved revision has ML {savedEvidence.enabled ? 'enabled.' : 'disabled.'} Select Save preset to create a revision with these changes.
			{:else if savedEvidence}
				Saved revision · ML {savedEvidence.enabled ? 'enabled' : 'disabled'}
			{:else}
				Save preset to publish these ML settings to Process.
			{/if}
		</span>
		{#if configuredEvidence.enabled}<span>Artifact fingerprint <code>{configuredEvidence.model_fingerprint_sha256}</code></span>{/if}
	</div>
	{#if model}<details class="model-note"><summary>Model details</summary><p><strong>{model.task}</strong> · sealed artifact <code>{model.artifact_id}</code> · fingerprint <code>{model.fingerprint_sha256}</code>. Explorer evidence stays in this browser session and is not a scientific record.</p></details>{/if}
	{#if pinMismatch}<p class="error" role="alert">The catalog fingerprint does not match this preset’s sealed artifact pin. Choose an updated model in an editable configuration; this pinned configuration cannot be rerun against a drifted artifact.</p>{/if}
	{#if error}<p class="error" role="alert">{error}</p>{/if}
	{#if running}<p class="running" role="status">Running evidence for the selected model. Preparing refined ROIs and awaiting Oracle Builder. <span role="timer" aria-live="off">{elapsedSeconds}s elapsed</span></p>{/if}
	{#if notice && (!noticeIsResult || resultCurrent)}<p class="notice" role="status">{notice}</p>{/if}
	{#if result && !resultCurrent}<p class="stale" role="status">The last evidence belongs to another input or processing configuration and is withheld.</p>{/if}
	{#if resultCurrent && result?.items.length}<EvidenceResults items={result.items} refinements={result.refinements} {inverted} />{/if}
</section>

<style>
	.oracle-evidence { display: grid; align-content: start; gap: .45rem; height: 100%; box-sizing: border-box; overflow: auto; padding: .6rem .7rem; border-top: 1px solid var(--wb-divider-strong); background: var(--wb-surface-subtle); color: var(--wb-text); }
	header { display: flex; align-items: end; justify-content: space-between; gap: .75rem; }
	h3, p { margin: 0; } h3 { font-size: var(--wb-font-small); }
	header p, .model-note, .notice, .stale, .error, .running { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }
	.run-controls { display: flex; align-items: end; flex-wrap: wrap; justify-content: end; gap: .35rem; }
	.run-controls label { display: grid; gap: .15rem; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }
	.run-controls select { min-width: min(22rem, 48vw); min-height: var(--wb-control-compact); }
	.run-controls button { min-height: var(--wb-control-compact); padding: .25rem .55rem; }
	.run-controls .quiet { background: var(--wb-surface); color: var(--wb-text-secondary); }
	.production-setting { display: grid; gap: .2rem; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }.production-setting label { display: flex; align-items: center; gap: .35rem; color: var(--wb-text); }.production-setting code { overflow-wrap: anywhere; }
	.model-note { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }.model-note summary { cursor: pointer; }.model-note code { overflow-wrap: anywhere; }.running { color: var(--wb-text-secondary); }.notice { color: var(--wb-good); }.stale { color: var(--wb-warn); }.error { color: var(--wb-bad); }
	@media (max-width: 760px) { header { align-items: stretch; flex-direction: column; }.run-controls { justify-content: stretch; }.run-controls label, .run-controls select { width: 100%; } }
</style>
