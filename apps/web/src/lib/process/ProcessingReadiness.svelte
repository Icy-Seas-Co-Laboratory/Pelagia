<script lang="ts">
	import type { PelagiaClient } from '@pelagia/api-client';
	import { untrack } from 'svelte';
	import ProductionPreference from '../review/ProductionPreference.svelte';
	import TableSortButton from '../workbench/TableSortButton.svelte';
	import TableControls from '../workbench/TableControls.svelte';
	import type { TableColumn, TableSettings } from '../workbench/tablePreferences';
	import HelpChip from '../help/HelpChip.svelte';
	import { isRowFocusClick } from '../workbench/tableRows';
	let { client, signal, assets, presetRevisionId = '', mayWrite, mayManage, projectOpen,
		onselect, onfocus, onpreferred, selectedIds = [], onassetfocus, onassettoggle, polling = false, refreshKey = 0, hasMore = false, loadingMore = false, onloadmore, sort, direction, onsort }: {
		client: PelagiaClient | null; signal: AbortSignal; assets: { id: string; filename: string }[];
		presetRevisionId?: string; mayWrite: boolean; mayManage: boolean; projectOpen: boolean;
		selectedIds?: string[]; onassetfocus?: (id: string, event: MouseEvent | KeyboardEvent, orderedIds: string[]) => void; onassettoggle?: (id: string, event: MouseEvent | KeyboardEvent, orderedIds: string[]) => void;
		onselect: (ids: string[]) => void; onfocus: (id: string) => void; onpreferred: () => void;
		polling?: boolean; refreshKey?: number; hasMore?: boolean; loadingMore?: boolean; onloadmore: () => Promise<void>;
		sort: string; direction: 'asc' | 'desc'; onsort: () => void;
	} = $props();
	type Stage = { id: string; label: string; required: boolean; state: string; complete?: boolean;
		observation_count?: number; completed_observation_count?: number; model_ref?: string | null;
		consumer_job_id?: string | null; producer_job_id?: string | null; producer_closed?: boolean };
	type Generation = { id: string; job_id: string | null; preset_name: string | null; completed_at: string; job_status: string | null };
	type Item = { asset_id: string; filename: string; stages: Stage[]; ready: boolean; missing_required: string[];
		active_job_id: string | null; job_id: string | null; preset_name: string | null;
		preferred_generation_id: string | null; production: Generation | null; generations: Generation[] };
	type Comparison = { source: 'explicit_revision' | 'project_production_target' | 'recorded_production'; preset_revision_id: string | null;
		preset_name: string | null; preset_revision_number: number | null };
	const columns: TableColumn[] = [{id:'asset',label:'Asset',required:true},{id:'source',label:'Source'},{id:'preprocessing',label:'Preprocess'},{id:'segmentation',label:'Segment'},{id:'roi_refinement',label:'Refine ROIs'},{id:'ml_evidence',label:'ML evidence'},{id:'production',label:'Preferred result'}];
	let table = $state<TableSettings>({columns:columns.map((item)=>item.id),sort:'filename',direction:'asc'});
	let items = $state<Item[]>([]), loading = $state(false), error = $state(''), revision = $state(0);
	let comparison = $state<Comparison | null>(null);
	let focusedId = $state(''), candidateId = $state('');
	let pageIndex = $state(0);
	const focused = $derived(items.find((item) => item.asset_id === focusedId) ?? null);
	const candidate = $derived(focused?.generations.find((item) => item.id === candidateId) ?? null);
	const missing = $derived(items.filter((item) => item.missing_required.length && !item.active_job_id));
	const eligible = $derived(items.filter((item) => item.ready && !item.active_job_id));
	const readyCount = $derived(items.filter((item) => item.ready).length);
	const missingMl = $derived(eligible.filter((item) => item.stages.some((stage) => stage.id === 'ml_evidence' && ['missing', 'failed', 'cancelled', 'unknown'].includes(stage.state))));
	const scope = $derived(JSON.stringify(assets.slice(pageIndex * 50, (pageIndex + 1) * 50).map((item) => item.id)));
	$effect(() => { if (pageIndex && assets.length <= pageIndex * 50) pageIndex = 0; });
	async function nextPage(): Promise<void> {
		if (assets.length <= (pageIndex + 1) * 50 && hasMore) await onloadmore();
		if (assets.length > (pageIndex + 1) * 50) pageIndex++;
	}
	$effect(() => {
		const source = client, ids = JSON.parse(scope) as string[], target = presetRevisionId;
		revision; refreshKey; const watch = polling; items = []; comparison = null; error = ''; loading = false;
		if (!source || !ids.length) return;
		const controller = new AbortController(), combined = AbortSignal.any([signal, controller.signal]);
		let timer: ReturnType<typeof setTimeout> | undefined;
		async function load(): Promise<void> {
			loading = true;
			try {
				const result = await source!.request<{ items: Item[]; comparison: Comparison }>('/v2/dashboard/processing-status', {
					method: 'POST', signal: combined, body: JSON.stringify({ asset_ids: ids, ...(target ? { preset_revision_id: target } : {}) }),
				});
				if (!combined.aborted) { items = result.items; comparison = result.comparison; error = ''; if (watch || items.some((item) => item.active_job_id)) timer = setTimeout(() => void load(), 5000); }
			} catch (reason) { if (!combined.aborted) error = reason instanceof Error ? reason.message : 'Processing status unavailable.'; }
			finally { if (!combined.aborted) loading = false; }
		}
		void load();
		return () => { controller.abort(); if (timer) clearTimeout(timer); };
	});
	$effect(() => {
		const item = focused;
		untrack(() => { if (!item?.generations.some((generation) => generation.id === candidateId)) candidateId = item?.preferred_generation_id ?? item?.generations[0]?.id ?? ''; });
	});
	function label(state: string): string { return ({ complete: 'Complete', not_required: 'Not required', missing: 'Missing', queued: 'Queued', running: 'Processing', scheduled: 'Scheduled', not_applicable: 'Not applicable', incompatible: 'Incompatible', no_valid_frames: 'No valid frames', failed: 'Failed', cancelled: 'Cancelled', paused: 'Paused', unknown: 'Unknown' } as Record<string, string>)[state] ?? state; }
	function mlDetail(stage: Stage): string {
		const total = stage.observation_count ?? 0, covered = stage.completed_observation_count ?? 0;
		return `${covered.toLocaleString()}/${total.toLocaleString()} ROIs with completed evidence from one model${stage.model_ref ? ` (${stage.model_ref})` : ''}.${stage.complete ? '' : ` ${label(stage.state)}.`}`;
	}
	function mlState(stage: Stage): string { return ({ waiting_for_oracle: 'Waiting for Oracle Builder', waiting_for_capacity: 'Waiting for ML capacity', waiting_for_producer: 'Waiting for ROI processing', running: 'Generating ML evidence', queued: 'ML evidence queued', complete: '✓ Complete' } as Record<string, string>)[stage.state] ?? (stage.complete ? '✓ Complete' : label(stage.state)); }
	function focusAsset(id: string, event?: MouseEvent | KeyboardEvent): void { focusedId = id; onfocus(id); if (event) onassetfocus?.(id, event, items.map((item) => item.asset_id)); }
	function rowKey(id: string, event: KeyboardEvent): void { if (event.key !== ' ' || event.repeat) return; event.preventDefault(); focusAsset(id,event); if (!event.shiftKey) onassettoggle?.(id,event,items.map((item)=>item.asset_id)); }
</script>

<section class="readiness" aria-label="Processing steps">
	<header><div><span title={comparison?.source === 'project_production_target' ? 'Each stage is compared with the project’s pinned immutable Production target.' : comparison?.source === 'explicit_revision' ? 'Each stage is compared with the explicitly selected immutable preset revision.' : 'No project Production target is set; recorded preferred results are shown.'}>{comparison?.source === 'project_production_target' ? `Production target · ${comparison.preset_name ?? 'Preset'} v${comparison.preset_revision_number ?? '—'}` : comparison?.source === 'explicit_revision' ? 'Compared with selected preset revision' : 'No Production target set'}</span> <HelpChip topic="processing" label="Help with completing processing" /></div>
		<div class="actions"><button type="button" disabled={!mayWrite || !projectOpen || !missing.length || loading} onclick={() => onselect(missing.map((item) => item.asset_id))}>Select incomplete ({missing.length})</button><button type="button" disabled={!eligible.length || loading} onclick={() => onselect(eligible.map((item) => item.asset_id))}>Select complete ({eligible.length})</button><button type="button" disabled={!mayWrite || !projectOpen || !missingMl.length || loading} onclick={() => onselect(missingMl.map((item) => item.asset_id))}>Select missing ML ({missingMl.length})</button></div></header>
	<p class="scope">{items.length} assets · {readyCount} ready for Review</p>
	{#if error}<p class="error" role="alert">{error}<button type="button" onclick={() => revision++}>Retry</button></p>{/if}
	{#if loading && !items.length}<p role="status">Checking recorded processing…</p>{:else if !assets.length}<p>No matching source assets.</p>{/if}
	<div class="column-controls"><TableControls {columns} preferenceKey="process.readiness" bind:settings={table} showSort={false} persistSort={false} /></div>
	<div class="table-scroll"><table aria-label="Asset processing steps"><thead><tr>{#each table.columns as column}<th scope="col" aria-sort={column === 'asset' ? sort === 'filename' ? direction === 'asc' ? 'ascending' : 'descending' : 'none' : undefined}>{#if column === 'asset'}<TableSortButton label="Asset" column="filename" {sort} {direction} {onsort} />{:else}{columns.find((item) => item.id === column)?.label}{/if}</th>{/each}</tr></thead><tbody>
		{#each items as item (item.asset_id)}
		<!-- svelte-ignore a11y_click_events_have_key_events a11y_no_noninteractive_element_interactions (the asset button provides keyboard activation) -->
		<tr data-focusable-row data-asset-id={item.asset_id} class:focused={item.asset_id === focusedId} class:selected={selectedIds.includes(item.asset_id)} onclick={(event) => { if (isRowFocusClick(event)) focusAsset(item.asset_id,event); }} ondblclick={(event) => { if (isRowFocusClick(event) && !event.shiftKey) onassettoggle?.(item.asset_id,event,items.map((value)=>value.asset_id)); }}>
		{#each table.columns as column}<td>{#if column === 'asset'}<button class="asset" type="button" aria-pressed={selectedIds.includes(item.asset_id)} onclick={(event) => focusAsset(item.asset_id,event)} ondblclick={(event) => { event.stopPropagation(); if (!event.shiftKey) onassettoggle?.(item.asset_id,event,items.map((value)=>value.asset_id)); }} onkeydown={(event)=>rowKey(item.asset_id,event)}>{item.filename}</button>{:else if column === 'source'}<span class="step complete" title="Source registration is recorded; this does not attest filesystem availability.">✓ Registered</span>{:else if column === 'production'}<button class="asset" type="button" onclick={(event) => focusAsset(item.asset_id,event)}>{item.production?.preset_name ?? (item.preferred_generation_id ? 'Selected generation' : 'Choose result')}</button>{:else}{@const stage = item.stages.find((value)=>value.id===column)}{#if stage}{#if stage.id === 'ml_evidence'}<span class="step" class:complete={stage.complete} class:missing={!stage.complete} class:pending={['queued','running','waiting_for_oracle','waiting_for_capacity','waiting_for_producer'].includes(stage.state)} title={mlDetail(stage)}>{mlState(stage)}</span>{:else}<span class="step" class:complete={stage.state === 'complete'} class:missing={stage.state === 'missing'} class:failed={stage.state === 'failed' || stage.state === 'no_valid_frames'} class:pending={['queued','running','scheduled','paused'].includes(stage.state)}>{stage.state === 'complete' ? '✓ ' : stage.state === 'missing' ? '○ ' : ''}{label(stage.state)}</span>{/if}{/if}{/if}</td>{/each}</tr>{/each}
	</tbody></table></div>
	<footer class="actions"><button type="button" disabled={!pageIndex || loading} onclick={() => pageIndex--}>Previous assets</button><span>Page {pageIndex + 1}</span><button type="button" disabled={loading || loadingMore || (!hasMore && assets.length <= (pageIndex + 1) * 50)} onclick={() => void nextPage()}>Next assets</button></footer>
	{#if focused}<section class="production-choice" aria-label="Processing Production result"><h3>{focused.filename}</h3>
		{#if focused.generations.length}<label>Completed run <select aria-label="Production run candidate" bind:value={candidateId}>{#each focused.generations as generation}<option value={generation.id}>{generation.preset_name ?? 'Refinement'} · {new Date(generation.completed_at).toLocaleString()}{generation.id === focused.preferred_generation_id ? ' · Production' : ''}</option>{/each}</select></label>
			{#if candidate}<ProductionPreference {client} {signal} assetId={focused.asset_id} generationId={candidate.id} preferredId={focused.preferred_generation_id} {mayManage} ready={candidate.job_status === 'succeeded' || candidate.job_status === null} {projectOpen} onpreferred={() => { revision++; onpreferred(); }} />{/if}
		{:else}<p>No completed generation is available for Production.</p>{/if}
	</section>{/if}
</section>

<style>
	.column-controls{display:flex;justify-content:flex-end;padding:.25rem .5rem}
	.readiness{min-width:0;display:flex;flex-direction:column;gap:.65rem;min-height:0;padding:.7rem}header{display:flex;justify-content:space-between;align-items:start;gap:.5rem;flex-wrap:wrap}h3,p{margin:0}h3{font-size:var(--wb-font-body)}header span,.scope{font-size:var(--wb-font-caption);color:var(--wb-text-secondary)}.actions{display:flex;gap:.35rem;flex-wrap:wrap}button,select{min-height:var(--wb-control-compact)}.table-scroll{overflow:auto;min-height:0}table{border-collapse:collapse;min-width:48rem;width:100%;font-size:var(--wb-font-caption)}th,td{padding:.5rem;border-bottom:1px solid var(--wb-divider);text-align:left}th{position:sticky;top:0;background:var(--wb-surface)}td:first-child{max-width:16rem}.asset{border:0;background:transparent;color:var(--wb-accent-strong);padding:.1rem;text-align:left;overflow-wrap:anywhere}.step{white-space:nowrap}.complete{color:var(--wb-good)}.missing{color:var(--wb-text-secondary)}.failed,.error{color:var(--wb-bad)}.pending{color:var(--wb-accent-strong)}tr.focused{background:var(--wb-focused-bg)}.production-choice{display:flex;gap:.5rem;flex-direction:column;padding:.65rem;border-top:1px solid var(--wb-divider)}label{display:grid;gap:.2rem;max-width:32rem}
.table-scroll tr.selected{background:var(--wb-selection-bg)}
</style>
