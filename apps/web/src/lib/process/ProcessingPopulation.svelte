<script module lang="ts">
 import { appPath } from '#lib/app-path';
 const operations = new WeakMap<object, string>();
 export type PopulationSelection = { mode: 'explicit'; asset_ids: string[] } | { mode: 'matching'; query: { search?: string; kind?: string; preferred_only?: boolean }; exclude_ids: string[]; include_ids?: string[] };
</script>

<script lang="ts">
 import { newRequestId } from '@pelagia/desktop-ui/request-id';
 import { onDestroy, tick, untrack, type Snippet } from 'svelte';
 import { getWorkspace } from '#lib/workspace.svelte';

 let { selection, presetRevisionId, presetReady, hasSelection, assetsOpen, statusOpen = $bindable(false), onstatus, onremove, onclear, setup }: {
  selection: PopulationSelection;
  presetRevisionId: string;
  presetReady: boolean;
  hasSelection: boolean;
  assetsOpen: boolean;
  statusOpen?: boolean;
  onstatus?: (status: string) => void;
  onremove: (id: string) => void;
  onclear: () => void;
  setup: Snippet<[boolean]>;
 } = $props();

 type Member = { asset_id: string; filename: string; asset_kind: string };
 type Plan = { matching_count: number; sample: Member[]; next_after_id?: string | null; unavailable_asset_ids?: string[] };
 type ReuseOutcome = { mode?: string; generation_id?: string | null; reused_stages?: string[]; executed_stages?: string[] };
 type Status = { id: string; status: string; member_count?: number; planned_count?: number; blocked_count?: number; child_runs?: { id: string | null; type: string | null; position: number; filename: string; status: string; outcome?: { reason?: string; reuse?: ReuseOutcome; reused_stages?: string[]; executed_stages?: string[] } }[]; next_child_after?: number | null; error?: string | null };
 type PreviewInput = { operation: 'prepare' | 'preset'; selection: PopulationSelection; preset_revision_id?: string };
 const workspace = getWorkspace();
 const runningStates = ['accepted', 'queued', 'planning', 'running'];
 const pageSize = 50;
 let dialog = $state<HTMLDialogElement>();
 let operationDialog = $state<HTMLDialogElement>();
 let listHeading = $state<HTMLElement>();
 let basketOpen = $state(false);
 let plan = $state<Plan | null>(null);
 let members = $state<Member[]>([]);
 let unavailable = $state<string[]>([]);
 let nextAfter = $state<string | null>(null);
 let status = $state<Status | null>(null);
 let error = $state('');
 let statusError = $state('');
 let statusLoading = $state(false);
 let assetRows = $state<HTMLUListElement>();
 let previewing = $state(false);
 let submitting = $state(false);
 let cancelling = $state(false);
 let refreshPreview = $state(0);
 let childAfter = $state(0);
 let previewController: AbortController | null = null;
 let operationController: AbortController | null = null;
 let timer: ReturnType<typeof setTimeout> | null = null;
 let checked = $state<{ key: string; requestId: string } | null>(null);
 const input = $derived<PreviewInput>(presetRevisionId
  ? { operation: 'preset', selection, preset_revision_id: presetRevisionId }
  : { operation: 'prepare', selection });
 const inputKey = $derived(JSON.stringify(input));
 const rows = $derived(status?.child_runs ?? []);
 const pageLoading = $derived(rows.length > 0 && rows[0].position !== childAfter + 1);
 const waitingCount = $derived(Math.max(0, (status?.member_count ?? 0) - (status?.planned_count ?? 0) - (status?.blocked_count ?? 0)));
 const canQueue = $derived(Boolean(
  assetsOpen && presetReady && checked?.key === inputKey && plan?.matching_count && !unavailable.length &&
  !previewing && !submitting &&
  (selection.mode !== 'explicit' || plan.matching_count === selection.asset_ids.length)
 ));

 function stageLabel(stage: string): string {
  return ({ preprocessing: 'Preprocessing', segmentation: 'Segmentation', roi_refinement: 'ROI refinement', ml_evidence: 'ML evidence' } as Record<string, string>)[stage] ?? stage.replaceAll('_', ' ');
 }
 function stopStatus() {
  operationController?.abort();
  operationController = null;
  if (timer) clearTimeout(timer);
  timer = null;
 }
 async function refresh(id: string) {
  const client = workspace.client;
  if (!client) return;
  stopStatus();
  const controller = operationController = new AbortController();
  const signal = AbortSignal.any([workspace.signal, controller.signal]);
  try {
   const next = await client.request<Status>(`/v2/processing-populations/${encodeURIComponent(id)}?child_after=${childAfter}&child_limit=${pageSize}`, { signal });
   if (signal.aborted) return;
   status = next;
   statusError = '';
   onstatus?.(next.status);
   if (runningStates.includes(next.status)) timer = setTimeout(() => void refresh(id), 1500);
  } catch (reason) {
   if (!signal.aborted) {
    childAfter = Math.max(0, (rows[0]?.position ?? 1) - 1);
    statusError = reason instanceof Error ? reason.message : 'Unable to refresh the run.';
   }
  }
 }
 async function openRunStatus() {
  const client = workspace.client;
  if (!client || status || statusLoading) return;
  const signal = workspace.signal;
  statusLoading = true;
  statusError = '';
  try {
   const { submissions } = await client.request<{ submissions: { id: string; kind: string }[] }>(
    '/processing/submissions?kind=versioned_population&limit=1', { signal },
   );
   if (signal.aborted || status) return;
   const latest = submissions.find((submission) => submission.kind === 'versioned_population');
   if (latest) {
    operations.set(client, latest.id);
    await refresh(latest.id);
   }
  } catch (reason) {
   if (!signal.aborted) statusError = reason instanceof Error ? reason.message : 'Unable to find the latest run.';
  } finally {
   if (!signal.aborted) statusLoading = false;
  }
 }
 function showPage(after: number) {
  if (!status || pageLoading || after === childAfter) return;
  childAfter = after;
  if (assetRows) assetRows.scrollTop = 0;
  void refresh(status.id);
 }
 function memberStatus(value: string, phase: string): string {
  if (value === 'pending') return phase === 'cancelled' ? 'Cancelled' : 'Waiting to be scheduled';
  return ({ queued: 'Queued', leased: 'Running', working: 'Running', succeeded: 'Complete',
   blocked: 'Blocked', failed: 'Failed', dead_lettered: 'Failed', reused: 'Reused', cancelled: 'Cancelled',
   in_progress: 'In progress', paused: 'Paused', planned: 'Scheduled',
  } as Record<string, string>)[value] ?? value.replaceAll('_', ' ');
 }
 async function cancelOperation() {
  const client = workspace.client, id = status?.id;
  if (!client || !id || cancelling) return;
  stopStatus();
  cancelling = true;
  statusError = '';
  const controller = operationController = new AbortController();
  const signal = AbortSignal.any([workspace.signal, controller.signal]);
  try {
   await client.request(`/v2/processing-populations/${encodeURIComponent(id)}/cancel`, { method: 'POST', signal });
   if (!signal.aborted) void refresh(id);
  } catch (reason) {
   if (!signal.aborted) statusError = reason instanceof Error ? reason.message : 'Unable to cancel the run.';
  } finally {
   cancelling = false;
  }
 }
 function openPreview() {
  basketOpen = true;
  dialog?.showModal();
 }
 function closePreview() {
  basketOpen = false;
  previewController?.abort();
 }
 $effect(() => {
  const open = basketOpen, key = inputKey, selected = hasSelection;
  refreshPreview;
  if (!open) return;
  untrack(() => {
   plan = null;
   members = [];
   unavailable = [];
   nextAfter = null;
   error = '';
   previewing = false;
   if (selected) void loadPage(key);
  });
 });
 async function loadPage(key: string, after?: string) {
  const client = workspace.client;
  if (!client) return;
  previewController?.abort();
  const controller = previewController = new AbortController();
  const signal = AbortSignal.any([workspace.signal, controller.signal]);
  const query = new URLSearchParams({ limit: '50' });
  if (after) query.set('after_id', after);
  previewing = true;
  error = '';
  try {
   const result = await client.request<Plan>(`/v2/processing-populations/preview?${query}`, { method: 'POST', signal, body: key });
   if (signal.aborted || key !== inputKey || !basketOpen) return;
   plan = result;
   members = after ? [...members, ...result.sample] : result.sample;
   unavailable = result.unavailable_asset_ids ?? [];
   nextAfter = result.next_after_id ?? null;
   if (checked?.key !== key) checked = { key, requestId: newRequestId() };
  } catch (reason) {
   if (!signal.aborted) error = reason instanceof Error ? reason.message : 'Unable to preview the selected assets.';
  } finally {
   if (previewController === controller) previewing = false;
  }
 }
 function remove(id: string) {
  listHeading?.focus();
  onremove(id);
 }
 async function submit() {
  const client = workspace.client, acceptedPreview = checked;
  if (!client || !acceptedPreview || !canQueue) return;
  submitting = true;
  error = '';
  const signal = workspace.signal;
  try {
   const accepted = await client.request<{ id: string }>('/v2/processing-populations', {
    method: 'POST', signal, body: JSON.stringify({ ...JSON.parse(acceptedPreview.key), request_id: acceptedPreview.requestId }),
   });
   if (signal.aborted) return;
   operations.set(client, accepted.id);
   checked = null;
   status = { id: accepted.id, status: 'accepted' };
   onstatus?.('accepted');
   childAfter = 0;
   dialog?.close();
   await tick();
   if (signal.aborted) return;
   statusOpen = true;
   void refresh(accepted.id);
  } catch (reason) {
   if (!signal.aborted) error = reason instanceof Error ? reason.message : 'Submission failed. Retry to queue the same run.';
  } finally {
   if (!signal.aborted) submitting = false;
  }
 }
 $effect(() => {
  const client = workspace.client;
  status = null;
  statusError = '';
  statusLoading = false;
  cancelling = false;
  submitting = false;
  childAfter = 0;
  const id = client && operations.get(client);
  if (id) untrack(() => void refresh(id));
  return () => {
   stopStatus();
   previewController?.abort();
   dialog?.close();
   operationDialog?.close();
  };
 });
 $effect(() => {
  if (statusOpen && operationDialog && !operationDialog.open) {
   operationDialog.showModal();
   untrack(() => void openRunStatus());
  }
 });
 onDestroy(() => { stopStatus(); previewController?.abort(); });
</script>

<button type="button" class="primary" disabled={!assetsOpen || !hasSelection} onclick={openPreview}>Preview run</button>
<dialog bind:this={dialog} aria-labelledby="population-title" onclose={closePreview} oncancel={(event) => { if (submitting) event.preventDefault(); }}>
 <div class="dialog-content">
  <h2 id="population-title">Preview run</h2>
  {@render setup(submitting)}
  <div class="members">
   <div class="member-heading">
    <h3 bind:this={listHeading} tabindex="-1">Selected assets{plan ? ` · ${plan.matching_count.toLocaleString()}` : ''}</h3>
    <button type="button" class="quiet" disabled={!hasSelection || submitting} onclick={() => { listHeading?.focus(); onclear(); }}>Clear basket</button>
   </div>
   {#if selection.mode === 'matching'}<p>Matching membership is captured when the run is queued.</p>{/if}
   {#if previewing}<p role="status">Loading selected assets…</p>{/if}
   {#if !hasSelection || (plan?.matching_count === 0 && !unavailable.length)}<p>No assets selected.</p>{/if}
   {#if members.length || unavailable.length}
    <ul aria-label="Selected assets">
     {#each members as asset (asset.asset_id)}
      <li><span><strong>{asset.filename}</strong><small>{asset.asset_kind.replaceAll('_', ' ')}</small></span><button type="button" class="quiet" disabled={submitting} aria-label={`Remove ${asset.filename}`} onclick={() => remove(asset.asset_id)}>Remove</button></li>
     {/each}
     {#each unavailable as id (id)}
      <li><span><strong>Unavailable asset</strong><small>{id}</small></span><button type="button" class="quiet" disabled={submitting} aria-label={`Remove unavailable asset ${id}`} onclick={() => remove(id)}>Remove</button></li>
     {/each}
    </ul>
   {/if}
   {#if nextAfter}<button type="button" disabled={previewing || submitting} onclick={() => void loadPage(inputKey, nextAfter!)}>Load more assets</button>{/if}
   {#if unavailable.length}<p>Remove unavailable assets to continue.</p>{/if}
   {#if error}
    <p class="error" role="alert">{error}</p>
    {#if !plan}<button type="button" onclick={() => refreshPreview++}>Retry preview</button>{/if}
   {/if}
  </div>
  <div class="dialog-actions">
   <button type="button" class="quiet" disabled={submitting} onclick={() => dialog?.close()}>Close</button>
   <button type="button" class="primary" disabled={!canQueue} onclick={() => void submit()}>{submitting ? 'Queueing…' : 'Queue run'}</button>
  </div>
 </div>
</dialog>

<dialog bind:this={operationDialog} aria-labelledby="run-status-title" onclose={() => statusOpen = false}>
 <div class="dialog-content">
  <h2 id="run-status-title">Run status</h2>
  {#if statusError}<p class="error" role="alert">{statusError}</p>{/if}
  {#if statusLoading}<p role="status">Loading latest run…</p>{/if}
  {#if !status && !statusLoading && !statusError}<p>No population runs in this project.</p>{/if}
  {#if !status && statusError}<button type="button" onclick={() => void openRunStatus()}>Retry</button>{/if}
  {#if status}
   <section class="population-status" aria-label="Population processing status" aria-live="polite">
    <strong>{status.status}</strong>
    {#if runningStates.includes(status.status)}<button type="button" disabled={cancelling} onclick={() => void cancelOperation()}>Cancel operation</button>{/if}
    {#if ['accepted', 'planning'].includes(status.status) && !status.member_count}<p>Freezing selected population…</p>
    {:else}<p>{(status.member_count ?? 0).toLocaleString()} frozen assets · {(status.planned_count ?? 0).toLocaleString()} planned · {(status.blocked_count ?? 0).toLocaleString()} blocked{#if runningStates.includes(status.status) && waitingCount} · {waitingCount.toLocaleString()} waiting to be scheduled{/if}</p>{/if}
    {#if status.error}<p class="error">{status.error}</p>{/if}
    <button type="button" onclick={() => void refresh(status!.id)}>Refresh operation</button>
    {#if rows.length}
     <nav class="asset-pagination" aria-label="Run asset pages">
      <p>Showing {rows[0].position.toLocaleString()}–{rows[rows.length - 1].position.toLocaleString()} of {(status.member_count ?? 0).toLocaleString()} assets</p>
      <div>
       <button type="button" disabled={!childAfter || pageLoading} onclick={() => showPage(0)}>First</button>
       <button type="button" disabled={!childAfter || pageLoading} onclick={() => showPage(Math.max(0, childAfter - pageSize))}>Previous</button>
       <button type="button" disabled={!status.next_child_after || pageLoading} onclick={() => showPage(status!.next_child_after!)}>Next</button>
       <button type="button" disabled={!status.next_child_after || pageLoading} onclick={() => showPage(Math.floor(((status!.member_count ?? 1) - 1) / pageSize) * pageSize)}>Last</button>
      </div>
     </nav>
     <!-- svelte-ignore a11y_no_noninteractive_tabindex (The asset list scrolls independently and needs keyboard focus.) -->
     <ul aria-label="Run assets" bind:this={assetRows} tabindex="0">
      {#each rows as run (run.position)}
       <li>
        <span>
         <strong>{run.filename}</strong>
         <small>{memberStatus(run.status, status.status)}</small>
         {#if run.outcome?.reason}<p class="error">{run.outcome.reason}</p>{/if}
         {#if run.outcome?.reuse?.reused_stages?.length || run.outcome?.reused_stages?.length}<p>Reused: {(run.outcome?.reuse?.reused_stages ?? run.outcome?.reused_stages ?? []).map(stageLabel).join(', ')}.</p>{/if}
         {#if run.outcome?.reuse?.executed_stages?.length || run.outcome?.executed_stages?.length}<p>Executed: {(run.outcome?.reuse?.executed_stages ?? run.outcome?.executed_stages ?? []).map(stageLabel).join(', ')}.</p>{/if}
         {#if run.id && run.type === 'processing_run'}<a href={appPath(`/projects/${encodeURIComponent(workspace.project?.project_key ?? '')}/process?run=${encodeURIComponent(run.id)}`)} onclick={() => operationDialog?.close()}>Inspect child run</a>{/if}
         {#if run.id && run.type === 'preset_job'}<a href={appPath(`/projects/${encodeURIComponent(workspace.project?.project_key ?? '')}/process?recipe_job=${encodeURIComponent(run.id)}`)} onclick={() => operationDialog?.close()}>Open recorded products</a>{/if}
        </span>
       </li>
      {/each}
     </ul>
    {/if}
   </section>
  {/if}
  <div class="dialog-actions"><button type="button" class="quiet" onclick={() => operationDialog?.close()}>Close</button></div>
 </div>
</dialog>

<style>
 dialog { width: min(calc(100% - 2rem), 44rem); max-height: calc(100dvh - 2rem); background: var(--wb-surface); color: var(--wb-text); border: 1px solid var(--wb-divider); border-radius: var(--wb-radius-overlay); }
 dialog::backdrop { background: rgb(12 25 29 / .45); }
 .dialog-content, .members, .population-status { display: grid; gap: .5rem; }
 h2, h3, p { margin: 0; }
 h2 { font-size: var(--wb-font-heading, 1rem); }
 h3 { font-size: var(--wb-font-body); }
 .member-heading, .dialog-actions, li { display: flex; align-items: center; gap: .75rem; }
 .member-heading, li { justify-content: space-between; }
 .dialog-actions { justify-content: flex-end; }
 ul { margin: 0; padding: 0; list-style: none; max-height: min(38dvh, 24rem); overflow: auto; border-block: 1px solid var(--wb-divider); }
 li { padding: .3rem .45rem; }
 li + li { border-top: 1px solid var(--wb-divider); }
 li span { display: grid; min-width: 0; overflow-wrap: anywhere; }
 small, p { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }
 .asset-pagination, .asset-pagination div { display: flex; flex-wrap: wrap; align-items: center; gap: .35rem; }
 .asset-pagination { justify-content: space-between; }
 .error { color: var(--wb-bad); }
 .population-status > button, .members > button { justify-self: start; }
</style>
