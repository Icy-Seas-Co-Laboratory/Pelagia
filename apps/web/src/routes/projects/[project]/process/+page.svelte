<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { onDestroy, untrack } from 'svelte';
	import { type PelagiaClient, type Schema } from '@pelagia/api-client';
	import { getWorkspace } from '$lib/workspace.svelte';
	import { clearBasket, clearRequestId, loadBasket, requestIdFor, saveBasket } from '$lib/process/state';

	type Asset = Schema['AssetSummary'];
	type Run = Schema['ProcessingRun'];
	type Policy = Schema['SubmitRun']['policy'];

	const workspace = getWorkspace();
	const terminalJobStates = new Set(['succeeded', 'failed', 'cancelled', 'canceled', 'dead_lettered']);
	let assets = $state<Asset[]>([]);
	let nextAfterId = $state<string | null>(null);
	let basket = $state<string[]>([]);
	let loading = $state(false);
	let loadingMore = $state(false);
	let assetError = $state<string | null>(null);
	let policy = $state<Policy>('complete');
	let confirming = $state(false);
	let submitting = $state(false);
	let submitError = $state<string | null>(null);
	let activeRun = $state<Run | null>(null);
	let runError = $state<string | null>(null);
	let pollTimer: ReturnType<typeof setInterval> | null = null;
	let scopeVersion = 0;
	let runVersion = 0;
	let runInFlight = false;
	let controlPending = $state<string | null>(null);
	let confirmDialog = $state<HTMLDialogElement>();
	let activeScope: string | null = null;

	const project = $derived(workspace.project);
	const basketAssets = $derived(assets.filter((asset) => basket.includes(asset.id)));
	const runId = $derived(page.url.searchParams.get('run'));
	const runComplete = $derived(Boolean(activeRun) && activeRun!.generations.length > 0 && activeRun!.generations.every(
		(generation) => generation.completed_at !== null && generation.job_status === 'succeeded'
	));
	const runTerminal = $derived(Boolean(activeRun) && activeRun!.generations.length > 0 && activeRun!.generations.every(
		(generation) => terminalJobStates.has(generation.job_status ?? '')
	));
	const paused = $derived(Boolean(activeRun) && activeRun!.generations.some((generation) => generation.job_status === 'paused'));
	const retryable = $derived(Boolean(activeRun) && activeRun!.generations.some((generation) =>
		['failed', 'cancelled', 'canceled', 'dead_lettered'].includes(generation.job_status ?? '')
	));
	const scope = $derived(project ? `${workspace.server}:${project.id}` : null);

	function errorMessage(error: unknown): string {
		return error instanceof Error ? error.message : 'The request could not be completed.';
	}

	function stopPolling(): void {
		if (pollTimer) clearInterval(pollTimer);
		pollTimer = null;
	}

	async function loadAssets(
		reset: boolean,
		client = workspace.client,
		signal = workspace.signal,
		version = scopeVersion,
	): Promise<void> {
		if (!client || !scope || (loading || (!reset && (loadingMore || !nextAfterId)))) return;
		if (reset) {
			loading = true;
			assetError = null;
		} else {
			loadingMore = true;
		}
		try {
			const result = await client.assets(reset ? undefined : nextAfterId ?? undefined, signal);
			if (signal.aborted || version !== scopeVersion) return;
			assets = reset ? result.assets : [...assets, ...result.assets.filter((asset) => !assets.some((known) => known.id === asset.id))];
			nextAfterId = result.next_after_id;
		} catch (error) {
			if (!signal.aborted && version === scopeVersion) assetError = errorMessage(error);
		} finally {
			if (version === scopeVersion) {
				loading = false;
				loadingMore = false;
			}
		}
	}

	function toggleAsset(assetId: string): void {
		if (!scope) return;
		if (basket.includes(assetId)) basket = basket.filter((id) => id !== assetId);
		else if (basket.length < 16) basket = [...basket, assetId];
		saveBasket(scope, basket);
	}

	function formatBytes(bytes: number): string {
		if (bytes < 1024) return `${bytes} B`;
		if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
		return `${(bytes / (1024 * 1024)).toFixed(1)} MiB`;
	}

	async function submitRun(): Promise<void> {
		const client = workspace.client;
		if (!client || !scope || basket.length === 0) return;
		const submittedAssets = [...basket];
		const submittedPolicy = policy;
		submitting = true;
		submitError = null;
		try {
			const accepted = await client.submit({
				request_id: requestIdFor(scope, submittedPolicy, submittedAssets), asset_ids: submittedAssets, policy: submittedPolicy
			}, workspace.signal);
			clearRequestId(scope, submittedPolicy, submittedAssets);
			confirming = false;
			await goto(`?run=${encodeURIComponent(accepted.id)}`);
		} catch (error) {
			if (!workspace.signal.aborted) submitError = errorMessage(error);
		} finally {
			submitting = false;
		}
	}

	async function refreshRun(
		client = workspace.client,
		signal = workspace.signal,
		id = runId,
		version = runVersion,
	): Promise<void> {
		if (!client || !id || runInFlight) return;
		runInFlight = true;
		try {
			const result = await client.run(id, signal);
			if (signal.aborted || version !== runVersion) return;
			activeRun = result;
			runError = null;
		} catch (error) {
			if (!signal.aborted && version === runVersion) runError = errorMessage(error);
		} finally {
			runInFlight = false;
		}
	}

	async function controlRun(action: 'pause' | 'resume' | 'cancel' | 'retry'): Promise<void> {
		const client = workspace.client;
		const id = runId;
		if (!client || !id || controlPending) return;
		controlPending = action;
		runError = null;
		try {
			await client.controlRun(id, action, workspace.signal);
			await refreshRun();
		} catch (error) {
			if (!workspace.signal.aborted) runError = errorMessage(error);
		} finally {
			controlPending = null;
		}
	}

	function openConfirm(): void {
		confirming = true;
		queueMicrotask(() => confirmDialog?.showModal());
	}

	function closeConfirm(): void {
		confirmDialog?.close();
		confirming = false;
	}

	$effect(() => {
		const projectId = project?.id;
		const client = workspace.client;
		const signal = workspace.signal;
		const newScope = projectId ? `${workspace.server}:${projectId}` : null;
		scopeVersion += 1;
		const version = scopeVersion;
		stopPolling();
		assets = [];
		nextAfterId = null;
		assetError = null;
		if (!newScope && activeScope) clearBasket(activeScope);
		activeScope = newScope;
		basket = newScope ? loadBasket(newScope) : [];
		if (newScope && client) untrack(() => void loadAssets(true, client, signal, version));
	});

	$effect(() => {
		const id = runId;
		const client = workspace.client;
		const signal = workspace.signal;
		runVersion += 1;
		const version = runVersion;
		stopPolling();
		runInFlight = false;
		activeRun = null;
		runError = null;
		if (!id || !client) return;
		untrack(() => void refreshRun(client, signal, id, version));
		pollTimer = setInterval(() => void refreshRun(client, signal, id, version), 3000);
	});

	$effect(() => {
		if (runTerminal) stopPolling();
	});

	onDestroy(stopPolling);
</script>

<svelte:head><title>Process assets · Pelagia</title></svelte:head>

<main>
	<header>
		<div><p class="eyebrow">Processing workspace</p><h1>Build a refinement run</h1></div>
		{#if project}<p class="project">{project.project_name} · {project.role}</p>{/if}
	</header>

	{#if !workspace.client || !project}
		<p class="state">Sign in and select a project to load its assets.</p>
	{:else}
		<section class="layout" aria-label="Asset selection">
			<div class="assets">
				<div class="section-heading"><div><h2>Assets</h2><p>Select up to 16 source assets. Selection is saved for this project in this browser.</p></div><span>{basket.length}/16 selected</span></div>
				{#if loading}<p class="state">Loading project assets…</p>
				{:else if assetError}<div class="error"><p>{assetError}</p><button onclick={() => void loadAssets(true)}>Retry</button></div>
				{:else if assets.length === 0}<p class="state">This project has no available assets yet.</p>
				{:else}
					<div class="asset-table" role="table" aria-label="Project assets">
						<div class="row header" role="row"><span></span><span>Filename</span><span>Kind</span><span>Size</span><span>Revision</span></div>
						{#each assets as asset (asset.id)}
							<div class:chosen={basket.includes(asset.id)} class="row" role="row">
								<input type="checkbox" checked={basket.includes(asset.id)} disabled={!basket.includes(asset.id) && basket.length >= 16} onchange={() => toggleAsset(asset.id)} aria-label={`Select ${asset.filename}`} />
								<span title={asset.id}>{asset.filename}</span><span>{asset.kind}</span><span>{formatBytes(asset.size_bytes)}</span><span>{asset.revision ?? '—'}</span>
							</div>
						{/each}
					</div>
					{#if nextAfterId}<button class="secondary" disabled={loadingMore} onclick={() => void loadAssets(false)}>{loadingMore ? 'Loading…' : 'Load more assets'}</button>{/if}
				{/if}
			</div>

			<aside>
				<h2>Build run</h2>
				<p>{basket.length ? `${basket.length} asset${basket.length === 1 ? '' : 's'} ready for a reproducible, versioned refinement.` : 'Choose source assets to begin.'}</p>
				<label>Run policy <select bind:value={policy}><option value="complete">Complete missing work</option><option value="refresh">Reuse completed generations</option><option value="reprocess">Reprocess selected assets</option><option value="experiment">Create an experiment</option></select></label>
				<button class="primary" disabled={basket.length === 0} onclick={() => { submitError = null; openConfirm(); }}>Build run</button>
				{#if basketAssets.length}<ul>{#each basketAssets as asset (asset.id)}<li>{asset.filename}</li>{/each}</ul>{/if}
			</aside>
		</section>
	{/if}

	{#if confirming}
		<dialog bind:this={confirmDialog} onclose={() => confirming = false} aria-labelledby="confirm-title"><h2 id="confirm-title">Build this run?</h2><p>{basket.length} selected asset{basket.length === 1 ? '' : 's'} will be submitted with the <strong>{policy}</strong> policy.</p>{#if submitError}<p class="error-text">{submitError} Your request identifier was retained, so retrying is safe.</p>{/if}<div class="actions"><button class="secondary" disabled={submitting} onclick={closeConfirm}>Cancel</button><button class="primary" disabled={submitting} onclick={() => void submitRun()}>{submitting ? 'Submitting…' : 'Confirm build'}</button></div></dialog>
	{/if}

	{#if runId}
		<section class="run-status" aria-live="polite"><div class="section-heading"><div><p class="eyebrow">Processing run</p><h2>{runId}</h2></div><div class="run-actions"><button class="secondary" onclick={() => void refreshRun()}>Refresh status</button>{#if activeRun && !runTerminal}{#if paused}<button class="secondary" disabled={controlPending !== null} onclick={() => void controlRun('resume')}>{controlPending === 'resume' ? 'Resuming…' : 'Resume'}</button>{:else}<button class="secondary" disabled={controlPending !== null} onclick={() => void controlRun('pause')}>{controlPending === 'pause' ? 'Pausing…' : 'Pause'}</button>{/if}<button class="secondary" disabled={controlPending !== null} onclick={() => void controlRun('cancel')}>{controlPending === 'cancel' ? 'Cancelling…' : 'Cancel'}</button>{:else if retryable}<button class="secondary" disabled={controlPending !== null} onclick={() => void controlRun('retry')}>{controlPending === 'retry' ? 'Retrying…' : 'Retry failed work'}</button>{/if}</div></div>
			{#if runError}<p class="error-text">{runError}</p>
			{:else if !activeRun}<p class="state">Loading run status…</p>
			{:else if activeRun.generations.length === 0}<p class="state">Run accepted; generation planning is still in progress.</p>
			{:else}<p class:success={runComplete} class:warning={!runComplete}>{runComplete ? 'All generation metadata is complete and every job succeeded.' : runTerminal ? 'The run reached a terminal state, but not every generation completed successfully.' : 'Work is still in progress. Completion metadata and job state are shown separately.'}</p><div class="generation-list">{#each activeRun.generations as generation (generation.id)}<article><div><a href={`/projects/${encodeURIComponent(project?.project_key ?? '')}/review?generation=${encodeURIComponent(generation.id)}`}>Generation {generation.id}</a><p>Fingerprint {generation.fingerprint}</p></div><dl><div><dt>Metadata</dt><dd>{generation.completed_at ? new Date(generation.completed_at).toLocaleString() : 'Pending'}</dd></div><div><dt>Job</dt><dd>{generation.job_status ?? 'Not queued'}</dd></div></dl></article>{/each}</div>{/if}
		</section>
	{/if}
</main>

<style>
	main { max-width: 1280px; margin: 0 auto; padding: 2rem; color: #182329; }
	header, .section-heading, .actions, article { display: flex; align-items: center; justify-content: space-between; gap: 1rem; }
	h1, h2, p { margin-top: 0; } h1 { margin-bottom: .25rem; } h2 { font-size: 1.05rem; margin-bottom: .25rem; }
	.eyebrow { color: #3a6975; font-size: .78rem; font-weight: 700; letter-spacing: .08em; text-transform: uppercase; margin-bottom: .4rem; }
	.project, .state { color: #52636a; } .layout { display: grid; grid-template-columns: minmax(0, 1fr) 300px; gap: 1.5rem; margin-top: 2rem; }
	.assets, aside, .run-status { border: 1px solid #ced8da; border-radius: .6rem; padding: 1.1rem; background: #fff; } aside { height: max-content; }
	.asset-table { border-top: 1px solid #dde5e6; margin-top: 1rem; } .row { display: grid; grid-template-columns: 2rem minmax(15rem, 1fr) 7rem 7rem 5rem; gap: .5rem; align-items: center; padding: .65rem .3rem; border-bottom: 1px solid #e4ebec; font-size: .9rem; cursor: pointer; } .row.header { font-weight: 700; color: #52636a; cursor: default; } .row.chosen { background: #eff8f8; } .row span:nth-child(2) { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
	button, select { font: inherit; padding: .55rem .8rem; border-radius: .35rem; border: 1px solid #9aaeb2; } button { cursor: pointer; } button:disabled { opacity: .55; cursor: not-allowed; } .primary { background: #0d5968; color: white; border-color: #0d5968; } .secondary { background: white; margin-top: 1rem; } aside label { display: grid; gap: .4rem; margin: 1.2rem 0; font-size: .9rem; font-weight: 600; } aside ul { padding-left: 1.15rem; max-height: 12rem; overflow: auto; font-size: .86rem; }
	dialog { max-width: 32rem; padding: 1.5rem; border: 0; border-radius: .6rem; background: white; color: inherit; } dialog::backdrop { background: rgb(15 30 34 / .5); } dialog .secondary { margin: 0; }
	.run-status { margin-top: 1.5rem; } .run-actions { display: flex; flex-wrap: wrap; gap: .5rem; } .run-actions .secondary { margin-top: 0; } .generation-list { display: grid; gap: .65rem; } article { padding: .8rem; border: 1px solid #e0e7e8; border-radius: .4rem; } article p { margin-bottom: 0; color: #52636a; font-size: .82rem; } dl { display: flex; gap: 1rem; margin: 0; } dt { font-size: .75rem; color: #52636a; } dd { margin: .2rem 0 0; font-weight: 600; font-size: .85rem; } .success { color: #176638; } .warning, .error-text { color: #9a3d12; } .error { border-left: 3px solid #a5451a; padding-left: 1rem; }
	@media (max-width: 760px) { main { padding: 1rem; } .layout { grid-template-columns: 1fr; } .row { grid-template-columns: 2rem minmax(8rem, 1fr) 5rem; } .row span:nth-child(4), .row span:nth-child(5), .row.header span:nth-child(4), .row.header span:nth-child(5) { display: none; } article { align-items: start; flex-direction: column; } }
</style>
