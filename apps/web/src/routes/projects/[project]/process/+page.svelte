<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { onDestroy, tick, untrack } from 'svelte';
	import { PelagiaApiError, type PelagiaClient, type Schema } from '@pelagia/api-client';
	import { getWorkspace } from '#lib/workspace.svelte';
	import { clearBasket, clearRequestId, loadBasket, requestIdFor, saveBasket } from '#lib/process/state';
	import WorkbenchPanes from '../../../../lib/workbench/WorkbenchPanes.svelte';

	type Asset = Schema['AssetSummary'];
	type Run = Schema['ProcessingRun'];
	type Policy = NonNullable<Schema['SubmitRun']['policy']>;
	type Generation = Schema['Generation'];
	type Promotion = { generation: Generation; preference: Schema['ProfilePreference'] };
	type PreviewDraft = { input: { asset_ids: string[]; policy: Policy }; plan: Schema['RunPreview'] };

	const workspace = getWorkspace();
	const lifetime = new AbortController();
	const terminalJobStates = new Set(['succeeded', 'failed', 'cancelled', 'canceled', 'dead_lettered']);
	let assets = $state<Asset[]>([]);
	let nextAfterId = $state<string | null>(null);
	let basket = $state<string[]>([]);
	let loading = $state(false);
	let loadingMore = $state(false);
	let assetError = $state<string | null>(null);
	let policy = $state<Policy>('complete');
	let confirming = $state(false);
	let previewing = $state(false);
	let previewDraft = $state<PreviewDraft | null>(null);
	let previewRequest: AbortController | null = null;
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
	let promotionDialog = $state<HTMLDialogElement>();
	let promotion = $state<Promotion | null>(null);
	let promotionPending = $state(false);
	let promotionError = $state<string | null>(null);
	let promotionNotice = $state<string | null>(null);
	let activeScope: string | null = null;
	let inspectorOpen = $state(true);
	let lowerOpen = $state(true);
	let focusedAssetId = $state<string | null>(null);

	const project = $derived(workspace.project);
	const basketAssets = $derived(basket.map((id) => ({ id, name: assets.find((asset) => asset.id === id)?.filename ?? id })));
	const focusedAsset = $derived(assets.find((asset) => asset.id === focusedAssetId) ?? null);
	const mayWrite = $derived(['editor', 'manager', 'admin'].includes(project?.role ?? ''));
	const mayPromote = $derived(['manager', 'admin'].includes(project?.role ?? ''));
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
	const previewCounts = $derived(previewDraft?.plan.targets.reduce((counts, target) => {
		counts[target.decision]++;
		return counts;
	}, { queue: 0, reuse: 0, blocked: 0 }));
	const decisionLabel = { queue: 'Queue refinement', reuse: 'Reuse generation', blocked: 'Blocked' };

	$effect(() => {
		if (!mayWrite) lowerOpen = false;
	});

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
		if (!scope || !mayWrite) return;
		if (basket.includes(assetId)) basket = basket.filter((id) => id !== assetId);
		else if (basket.length < 16) basket = [...basket, assetId];
		saveBasket(scope, basket);
	}

	function assetRowAction(event: MouseEvent, assetId: string): void {
		if (event.target instanceof Element && event.target.closest('a')) return;
		if (event.type === 'dblclick') toggleAsset(assetId);
		else focusedAssetId = assetId;
	}

	function assetKey(event: KeyboardEvent, assetId: string): void {
		if (event.key !== ' ' || !mayWrite) return;
		event.preventDefault();
		if (event.repeat) return;
		focusedAssetId = assetId;
		toggleAsset(assetId);
	}

	function emptyBasket(): void {
		if (!scope) return;
		basket = [];
		clearBasket(scope);
	}

	function formatBytes(bytes: number): string {
		if (bytes < 1024) return `${bytes} B`;
		if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
		return `${(bytes / (1024 * 1024)).toFixed(1)} MiB`;
	}

	async function loadPreview(): Promise<void> {
		const client = workspace.client;
		if (!client || !mayWrite || basket.length === 0) return;
		previewRequest?.abort();
		previewRequest = new AbortController();
		const signal = AbortSignal.any([workspace.signal, lifetime.signal, previewRequest.signal]);
		const input = { asset_ids: [...basket], policy };
		previewDraft = null;
		previewing = true;
		submitError = null;
		try {
			const plan = await client.previewRun(input, signal);
			if (!signal.aborted) previewDraft = { input, plan };
		} catch (error) {
			if (signal.aborted) return;
			submitError = error instanceof PelagiaApiError && error.status === 404
				? 'Update this Pelagia backend to enable run previews.' : errorMessage(error);
		} finally {
			if (!signal.aborted) previewing = false;
		}
	}

	async function submitRun(): Promise<void> {
		const client = workspace.client;
		const submittedScope = scope;
		const signal = AbortSignal.any([workspace.signal, lifetime.signal]);
		const draft = previewDraft;
		const digest = draft?.plan.plan_digest;
		if (!client || !submittedScope || !mayWrite || !draft || !digest || submitting) return;
		const { asset_ids: submittedAssets, policy: submittedPolicy } = draft.input;
		submitting = true;
		submitError = null;
		try {
			const accepted = await client.submit({
				...draft.input,
				request_id: requestIdFor(submittedScope, submittedPolicy, submittedAssets, digest),
				expected_plan_digest: digest,
			}, signal);
			clearRequestId(submittedScope, submittedPolicy, submittedAssets, digest);
			if (signal.aborted) return;
			confirming = false;
			await goto(`?run=${encodeURIComponent(accepted.id)}`);
		} catch (error) {
			if (!signal.aborted) {
				submitError = errorMessage(error);
				if (error instanceof PelagiaApiError && error.status === 409) previewDraft = null;
			}
		} finally {
			if (!signal.aborted) submitting = false;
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
			if (version === runVersion) runInFlight = false;
		}
	}

	async function controlRun(action: 'pause' | 'resume' | 'cancel' | 'retry'): Promise<void> {
		const client = workspace.client;
		const id = runId;
		const version = runVersion;
		const signal = AbortSignal.any([workspace.signal, lifetime.signal]);
		if (!client || !id || !mayWrite || controlPending) return;
		controlPending = action;
		runError = null;
		try {
			await client.controlRun(id, action, signal);
			if (!signal.aborted && version === runVersion) await refreshRun(client, signal, id, version);
		} catch (error) {
			if (!signal.aborted && version === runVersion) runError = errorMessage(error);
		} finally {
			if (version === runVersion) controlPending = null;
		}
	}

	async function preparePromotion(generation: Generation): Promise<void> {
		const client = workspace.client;
		const signal = AbortSignal.any([workspace.signal, lifetime.signal]);
		const version = runVersion;
		if (!client || !mayPromote || promotionPending || !generation.completed_at || generation.job_status !== 'succeeded') return;
		promotionPending = true;
		promotionError = null;
		promotionNotice = null;
		try {
			const preference = await client.productionPreference(generation.asset_id, signal);
			if (signal.aborted || version !== runVersion) return;
			if (preference.generation_id === generation.id) {
				promotionNotice = 'This generation is already preferred in Production.';
				return;
			}
			promotion = { generation, preference };
			await tick();
			if (!signal.aborted && version === runVersion) promotionDialog?.showModal();
		} catch (error) {
			if (!signal.aborted && version === runVersion) promotionError = errorMessage(error);
		} finally {
			if (version === runVersion) promotionPending = false;
		}
	}

	async function confirmPromotion(): Promise<void> {
		const client = workspace.client;
		const signal = AbortSignal.any([workspace.signal, lifetime.signal]);
		const version = runVersion;
		const proposed = promotion;
		if (!client || !proposed || !mayPromote || promotionPending) return;
		promotionPending = true;
		promotionError = null;
		try {
			const { generation, preference } = proposed;
			await client.promoteGeneration(generation.asset_id, {
				generation_id: generation.id, expected_revision: preference.revision,
			}, signal);
			if (signal.aborted || version !== runVersion) return;
			assets = assets.map((asset) => asset.id === generation.asset_id
				? { ...asset, preferred_generation_id: generation.id } : asset);
			promotionNotice = 'Production now prefers this generation.';
			promotionDialog?.close();
		} catch (error) {
			if (signal.aborted || version !== runVersion) return;
			if (error instanceof PelagiaApiError && error.status === 409) {
				promotionDialog?.close();
				promotionError = `${error.message} Open the preference again to review the current revision.`;
			} else {
				promotionError = errorMessage(error);
			}
		} finally {
			if (version === runVersion) promotionPending = false;
		}
	}

	function openConfirm(): void {
		confirming = true;
		queueMicrotask(() => confirmDialog?.showModal());
		void loadPreview();
	}

	function closeConfirm(): void {
		confirming = false;
		previewRequest?.abort();
		previewDraft = null;
		previewing = false;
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
		focusedAssetId = null;
		loading = false;
		loadingMore = false;
		nextAfterId = null;
		assetError = null;
		confirming = false;
		previewRequest?.abort();
		previewing = false;
		previewDraft = null;
		submitting = false;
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
		controlPending = null;
		activeRun = null;
		runError = null;
		untrack(() => promotionDialog?.close());
		promotion = null;
		promotionPending = false;
		promotionError = null;
		promotionNotice = null;
		if (!id || !client) return;
		untrack(() => void refreshRun(client, signal, id, version));
		pollTimer = setInterval(() => void refreshRun(client, signal, id, version), 3000);
	});

	$effect(() => {
		if (runTerminal) stopPolling();
	});

	onDestroy(() => { stopPolling(); lifetime.abort(); });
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
		{#snippet inspector()}
			<div class="pane-heading"><h2>Processing inspector</h2><button class="secondary" type="button" aria-label="Close inspector" onclick={() => inspectorOpen = false}>×</button></div>
			{#if focusedAsset}<dl class="asset-details"><div><dt>Source asset</dt><dd>{focusedAsset.filename}</dd></div><div><dt>Kind</dt><dd>{focusedAsset.kind}</dd></div><div><dt>Size</dt><dd>{formatBytes(focusedAsset.size_bytes)}</dd></div><div><dt>Preferred refinement</dt><dd>{focusedAsset.preferred_generation_id ? 'Available' : 'None'}</dd></div></dl>{:else}<p class="state">Choose an asset to inspect its processing status.</p>{/if}
			{#if runId}<section class="compact-run-status" aria-live="polite"><h3>Current run</h3><code>{runId}</code>{#if runError}<p class="error-text">{runError}</p>{:else if !activeRun}<p class="state">Loading status…</p>{:else}<p class:success={runComplete} class:warning={!runComplete}>{runComplete ? 'Complete' : runTerminal ? 'Finished with issues' : 'In progress'}</p><p class="state">{activeRun.generations.length} generation{activeRun.generations.length === 1 ? '' : 's'}</p>{/if}<a href={`/projects/${encodeURIComponent(project?.project_key ?? '')}/review?run=${encodeURIComponent(runId)}`}>Review run results</a></section>{/if}
		{/snippet}
		{#snippet lower()}
			<section class="basket" aria-label="Run basket">
				<div class="section-heading"><h2>Run basket <span class="count">{basket.length} / 16</span></h2><div><button class="secondary" type="button" aria-label="Collapse run basket" onclick={() => lowerOpen = false}>×</button><button class="secondary" disabled={basket.length === 0} onclick={emptyBasket}>Clear basket</button></div></div>
				{#if basketAssets.length}<ul>{#each basketAssets as asset (asset.id)}<li><span>{asset.name}</span><button class="secondary" aria-label={`Remove ${asset.name} from basket`} onclick={() => toggleAsset(asset.id)}>Remove</button></li>{/each}</ul>{/if}
				<p class="state">Choose assets with completed segmentation to build a versioned refinement run.</p><div class="basket-actions"><label>Run policy <select bind:value={policy}><option value="complete">Complete missing work</option><option value="refresh">Reuse completed generations</option><option value="reprocess">Reprocess selected assets</option><option value="experiment">Create an experiment</option></select></label><button class="primary" disabled={basket.length === 0} onclick={() => { submitError = null; openConfirm(); }}>Build run</button></div>
			</section>
		{/snippet}
		<WorkbenchPanes mode="process" bind:inspectorOpen bind:lowerOpen {inspector} {lower}>
			<section class="assets" aria-label="Asset selection">
				<div class="section-heading"><div><h2>Assets</h2><span>{assets.length} loaded</span></div><div class="pane-actions">{#if !inspectorOpen}<button class="secondary" type="button" onclick={() => inspectorOpen = true}>Open inspector</button>{/if}{#if mayWrite && !lowerOpen}<button class="secondary" type="button" onclick={() => lowerOpen = true}>Open run basket</button>{/if}</div></div>
				{#if loading}<p class="state">Loading project assets…</p>
				{:else if assetError}<div class="error"><p>{assetError}</p><button onclick={() => void loadAssets(true)}>Retry</button></div>
				{:else if assets.length === 0}<p class="state">This project has no available assets yet.</p>
				{:else}
					<div class="asset-table">
						<table aria-label="Project assets">
							<thead><tr><th scope="col">Filename</th><th scope="col">Kind</th><th scope="col">Size</th><th scope="col">Preferred refinement</th></tr></thead>
							<tbody>
								{#each assets as asset (asset.id)}
									<!-- svelte-ignore a11y_click_events_have_key_events a11y_no_noninteractive_element_interactions (the filename button provides keyboard access) -->
									<tr class:chosen={basket.includes(asset.id)} class:focused={focusedAssetId === asset.id}
										onclick={(event) => assetRowAction(event, asset.id)} ondblclick={(event) => assetRowAction(event, asset.id)}>
										<td><button class="asset-name" type="button" title={asset.id} aria-pressed={mayWrite ? basket.includes(asset.id) : undefined} onkeydown={(event) => assetKey(event, asset.id)}>{asset.filename}</button></td><td>{asset.kind}</td><td>{formatBytes(asset.size_bytes)}</td>
									<td>{#if asset.preferred_generation_id}<a href={`/projects/${encodeURIComponent(project.project_key)}/review?generation=${encodeURIComponent(asset.preferred_generation_id)}`}>View preferred</a>{:else}<span class="state">None</span>{/if}</td>
									</tr>
								{/each}
							</tbody>
						</table>
					</div>
					{#if nextAfterId}<button class="secondary" disabled={loadingMore} onclick={() => void loadAssets(false)}>{loadingMore ? 'Loading…' : 'Load more assets'}</button>{/if}
				{/if}
			</section>
		</WorkbenchPanes>
	{/if}

	{#if confirming}
		<dialog bind:this={confirmDialog} onclose={closeConfirm} oncancel={(event) => { if (submitting) event.preventDefault(); }} aria-labelledby="confirm-title">
			<h2 id="confirm-title">Preview refinement run</h2>
			{#if previewing}<p role="status">Checking refinement inputs…</p>{/if}
			{#if submitError}<p class="error-text" role="alert">{submitError}</p>{/if}
			{#if previewDraft && previewCounts}
				<p class="state">New jobs {previewCounts.queue} · Reused {previewCounts.reuse} · Blocked {previewCounts.blocked}</p>
				<ul class="preview-targets">
					{#each previewDraft.plan.targets as target (target.asset_id)}
						<li>
							<strong>{basketAssets.find((asset) => asset.id === target.asset_id)?.name ?? target.asset_id}</strong>
							<span class:error-text={target.decision === 'blocked'}>{decisionLabel[target.decision]}{#if target.candidate_count !== null} · {target.candidate_count} candidate input{target.candidate_count === 1 ? '' : 's'}{/if}</span>
							{#if target.reason}<span class="state">{target.reason}</span>{/if}
						</li>
					{/each}
				</ul>
				{#if previewCounts.blocked}<p class="state">Remove blocked assets or choose another policy before submitting.</p>{/if}
			{/if}
			<div class="actions">
				<button class="secondary" disabled={submitting} onclick={() => confirmDialog?.close()}>Cancel</button>
				<button class="secondary" disabled={previewing || submitting} onclick={() => void loadPreview()}>Refresh preview</button>
				<button class="primary" disabled={!previewDraft?.plan.plan_digest || previewing || submitting} onclick={() => void submitRun()}>{submitting ? 'Submitting…' : 'Confirm build'}</button>
			</div>
		</dialog>
	{/if}

	{#if runId}
		<section class="run-status" aria-live="polite">
			<div class="section-heading">
				<div><h2>Processing run</h2><code>{runId}</code></div>
				<div class="run-actions">
					<a class="secondary" href={`/projects/${encodeURIComponent(project?.project_key ?? '')}/review?run=${encodeURIComponent(runId)}`}>Review run results</a>
					<button class="secondary" onclick={() => void refreshRun()}>Refresh status</button>
					{#if mayWrite && activeRun && !runTerminal}
						{#if paused}<button class="secondary" disabled={controlPending !== null} onclick={() => void controlRun('resume')}>{controlPending === 'resume' ? 'Resuming…' : 'Resume'}</button>
						{:else}<button class="secondary" disabled={controlPending !== null} onclick={() => void controlRun('pause')}>{controlPending === 'pause' ? 'Pausing…' : 'Pause'}</button>{/if}
						<button class="secondary" disabled={controlPending !== null} onclick={() => void controlRun('cancel')}>{controlPending === 'cancel' ? 'Cancelling…' : 'Cancel'}</button>
					{:else if mayWrite && retryable}
						<button class="secondary" disabled={controlPending !== null} onclick={() => void controlRun('retry')}>{controlPending === 'retry' ? 'Retrying…' : 'Retry failed work'}</button>
					{/if}
				</div>
			</div>
			{#if promotionNotice}<p class="success" role="status">{promotionNotice}</p>{/if}
			{#if promotionError && !promotion}<p class="error-text" role="alert">{promotionError}</p>{/if}
			{#if runError}<p class="error-text">{runError}</p>
			{:else if !activeRun}<p class="state">Loading run status…</p>
			{:else if activeRun.generations.length === 0}<p class="state">Run accepted; generation planning is still in progress.</p>
			{:else}
				<p class:success={runComplete} class:warning={!runComplete}>{runComplete ? 'All generation metadata is complete and every job succeeded.' : runTerminal ? 'The run finished with incomplete or unsuccessful generations.' : 'Work is still in progress.'}</p>
				<div class="generation-list">
					{#each activeRun.generations as generation (generation.id)}
						<article>
							<div><a href={`/projects/${encodeURIComponent(project?.project_key ?? '')}/review?generation=${encodeURIComponent(generation.id)}`}>Generation {generation.id}</a><p>Fingerprint {generation.fingerprint}</p></div>
							<dl><div><dt>Metadata</dt><dd>{generation.completed_at ? new Date(generation.completed_at).toLocaleString() : 'Pending'}</dd></div><div><dt>Job</dt><dd>{generation.job_status ?? 'Not queued'}</dd></div></dl>
							{#if mayPromote && generation.completed_at && generation.job_status === 'succeeded'}
								{#if assets.some((asset) => asset.id === generation.asset_id && asset.preferred_generation_id === generation.id)}
									<span class="success">Preferred in Production</span>
								{:else}
									<button class="secondary" disabled={promotionPending} onclick={() => void preparePromotion(generation)}>Make preferred</button>
								{/if}
							{/if}
						</article>
					{/each}
				</div>
			{/if}
		</section>
	{/if}

	<dialog bind:this={promotionDialog} onclose={() => promotion = null} oncancel={(event) => { if (promotionPending) event.preventDefault(); }} aria-labelledby="promotion-title">
		{#if promotion}
			<h2 id="promotion-title">Set Production preference?</h2>
			<p>Production will use generation <code>{promotion.generation.id}</code> for this asset. Earlier generations remain available in Review.</p>
			{#if promotion.preference.generation_id}<p>Currently preferred <code>{promotion.preference.generation_id}</code></p>{/if}
			{#if promotionError}<p class="error-text" role="alert">{promotionError}</p>{/if}
			<div class="actions"><button class="secondary" disabled={promotionPending} onclick={() => promotionDialog?.close()}>Cancel</button><button class="primary" disabled={promotionPending} onclick={() => void confirmPromotion()}>{promotionPending ? 'Saving…' : 'Set preference'}</button></div>
		{/if}
	</dialog>
</main>

<style>
	main { min-width: 0; min-height: 0; height: 100%; display: flex; flex-direction: column; color: var(--wb-text, #1d2b30); }
	header, .section-heading, .actions, article { display: flex; align-items: center; justify-content: space-between; gap: .75rem; }
	header { flex: 0 0 auto; margin: 0; padding: .65rem 1rem; border-bottom: 1px solid var(--wb-divider, #d9e3e6); background: var(--wb-surface, #fff); }
	h1, h2, p { margin-top: 0; }
	h1 { margin-bottom: .25rem; font-size: 1.2rem; }
	h2 { margin-bottom: .25rem; font-size: 1rem; }
	.eyebrow { color: var(--wb-text-secondary, #52666d); font-size: .73rem; margin-bottom: .3rem; }
	.project, .state, .section-heading span { color: var(--wb-text-secondary, #52666d); }
	:global(.workbench-panes) { flex: 1; }
	.assets, .basket, .run-status { border: 1px solid var(--wb-divider, #d9e3e6); padding: .75rem; background: var(--wb-surface, #fff); }
	.assets { height: 100%; box-sizing: border-box; overflow: auto; border: 0; }
	.assets > .section-heading { margin-bottom: .55rem; }
	.basket, .run-status { margin-top: .65rem; }
	.basket .state { margin: .55rem 0; }
	.basket-actions, .run-actions { display: flex; align-items: end; flex-wrap: wrap; gap: .5rem; }
	.pane-actions { display: flex; flex-wrap: wrap; gap: .4rem; }
	.basket ul { list-style: none; padding: 0; margin: .5rem 0; max-height: 8rem; overflow: auto; }
	.basket li { display: flex; align-items: center; justify-content: space-between; gap: .5rem; border-bottom: 1px solid var(--wb-divider, #d9e3e6); padding-block: .2rem; }
	.basket li span { overflow-wrap: anywhere; }
	.pane-heading { display: flex; align-items: center; justify-content: space-between; gap: .5rem; padding: .65rem .75rem; border-bottom: 1px solid var(--wb-divider, #d9e3e6); }
	.asset-details { display: grid; gap: .55rem; margin: .75rem; }
	.compact-run-status { margin: .75rem; padding-top: .75rem; border-top: 1px solid var(--wb-divider, #d9e3e6); }
	.compact-run-status h3 { margin: 0 0 .35rem; font-size: .85rem; }
	.compact-run-status p { margin: .45rem 0; }
	.asset-name { min-height: auto; padding: 0; border: 0; color: var(--wb-accent-strong, #176d7d); background: transparent; font: inherit; text-align: left; }
	.count { margin-left: .3rem; color: var(--wb-text-secondary, #52666d); font-size: .8em; }
	.asset-table { overflow-x: auto; }
	table { width: 100%; border-collapse: collapse; font-size: .86rem; }
	th, td { border-block: 1px solid var(--wb-divider, #d9e3e6); padding: .45rem .55rem; text-align: left; }
	tbody tr { cursor: pointer; touch-action: manipulation; }
	.focused > td:first-child { box-shadow: inset 3px 0 0 var(--wb-accent); }
	th { background: var(--wb-surface-subtle, #f7fafb); }
	.chosen > td { background: var(--wb-accent-soft, #e4f2f5); }
	.assets > button, .run-status > p { margin-top: .55rem; }
	button.secondary, a.secondary { background: var(--wb-surface-raised, #fff); color: var(--wb-text, #1d2b30); border-color: var(--wb-divider-strong, #bdcdd1); }
	dialog { max-width: min(32rem, calc(100vw - 2rem)); padding: 1.25rem; border: 1px solid var(--wb-divider, #d9e3e6); border-radius: .5rem; background: var(--wb-surface, #fff); color: inherit; }
	dialog::backdrop { background: rgb(15 30 34 / .5); }
	.preview-targets { list-style: none; padding: 0; margin: .55rem 0; max-height: 14rem; overflow: auto; }
	.preview-targets li { display: grid; gap: .2rem; padding: .5rem 0; border-top: 1px solid var(--wb-divider); overflow-wrap: anywhere; }
	article { padding: .65rem; border: 1px solid var(--wb-divider, #d9e3e6); }
	article > div { min-width: 0; }
	article p { margin-bottom: 0; color: var(--wb-text-secondary, #52666d); font-size: .8rem; overflow-wrap: anywhere; }
	article a, code { overflow-wrap: anywhere; }
	.generation-list { display: grid; gap: .45rem; }
	dl { display: flex; gap: .75rem; margin: 0; }
	dt { font-size: .75rem; color: var(--wb-text-secondary, #52666d); }
	dd { margin: .2rem 0 0; font-weight: 600; font-size: .82rem; }
	.success { color: var(--wb-good, #267a5c); }
	.warning { color: var(--wb-warn, #9a681c); }
	.error, .error-text { color: var(--wb-bad, #a4433b); overflow-wrap: anywhere; }
	@media (max-width: 700px) {
		header, article { align-items: start; flex-direction: column; }
		.project { margin: 0; }
		table { min-width: 28rem; }
	}
</style>
