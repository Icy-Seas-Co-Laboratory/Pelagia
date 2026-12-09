<script module lang="ts">
	import { appPath } from '#lib/app-path';
 const operations = new WeakMap<object, string>();
</script>
<script lang="ts">
	import { newRequestId } from '@pelagia/desktop-ui/request-id';
 import { onDestroy, untrack } from 'svelte';
 import { getWorkspace } from '#lib/workspace.svelte';
 export type PopulationSelection = { mode: 'explicit'; asset_ids: string[] } | { mode: 'matching'; query: { search?: string; kind?: string; preferred_only?: boolean }; exclude_ids: string[]; include_ids?: string[] };
 let { selection, policy = 'complete', presetRevisionId = null, disabled = false, assetsOpen = true, compact = false, onstatus }: { selection: PopulationSelection; policy?: string; presetRevisionId?: string | null; disabled?: boolean; assetsOpen?: boolean; compact?: boolean; onstatus?: (status: string) => void } = $props();
 type Plan = { matching_count: number; sample?: { asset_id: string; filename: string }[] };
 type ReuseOutcome = { mode?: string; generation_id?: string | null; reused_stages?: string[]; executed_stages?: string[] };
 type Status = { id: string; status: string; member_count?: number; planned_count?: number; blocked_count?: number; child_runs?: { id: string | null; type: string | null; filename: string; status: string; outcome?: { reason?: string; reuse?: ReuseOutcome; reused_stages?: string[]; executed_stages?: string[] } }[]; next_child_after?: number | null; error?: string | null };
 const workspace = getWorkspace();
 let dialog = $state<HTMLDialogElement>();
 let plan = $state<Plan | null>(null); let status = $state<Status | null>(null);
 let error = $state(''); let busy = $state(false);
 let intent: { operation: 'prepare' | 'refine' | 'preset'; selection: PopulationSelection; policy: string; request_id: string; preset_revision_id?: string } | null = null;
 let childAfter = $state(0);
 let controller: AbortController | null = null; let timer: ReturnType<typeof setTimeout> | null = null;
 function stageLabel(stage: string): string {
  return ({ preprocessing: 'Preprocessing', segmentation: 'Segmentation', roi_refinement: 'ROI refinement', ml_evidence: 'ML evidence' } as Record<string, string>)[stage] ?? stage.replaceAll('_', ' ');
 }
 function stop() { controller?.abort(); controller = null; if (timer) clearTimeout(timer); timer = null; }
 async function refresh(id: string) {
  const client = workspace.client; if (!client) return;
  controller?.abort(); controller = new AbortController(); const signal = AbortSignal.any([workspace.signal, controller.signal]);
  try { const next = await client.request<Status>(`/v2/processing-populations/${encodeURIComponent(id)}?child_after=${childAfter}`, { signal });
   if (signal.aborted) return; status = next; onstatus?.(next.status);
   if (['accepted', 'queued', 'planning', 'running'].includes(next.status)) timer = setTimeout(() => void refresh(id), 1500);
  } catch (reason) { if (!signal.aborted) error = reason instanceof Error ? reason.message : 'Unable to refresh operation.'; }
 }
 async function cancelOperation() {
  const client = workspace.client; const id = status?.id; if (!client || !id) return;
  stop(); busy = true; error = ''; controller = new AbortController(); const signal = AbortSignal.any([workspace.signal, controller.signal]);
  try { await client.request(`/v2/processing-populations/${encodeURIComponent(id)}/cancel`, { method: 'POST', signal }); if (!signal.aborted) void refresh(id); }
  catch (reason) { if (!signal.aborted) error = reason instanceof Error ? reason.message : 'Unable to cancel operation.'; }
  finally { busy = false; }
 }
 async function preview(operation: 'prepare' | 'refine' | 'preset') {
  const client = workspace.client; if (!client || !assetsOpen) return;
  stop(); intent = { operation, selection: JSON.parse(JSON.stringify(selection)), policy, request_id: newRequestId(), ...(operation === 'preset' && presetRevisionId ? { preset_revision_id: presetRevisionId } : {}) };
  const captured = intent; plan = null; error = ''; busy = true; dialog?.showModal();
  controller = new AbortController(); const signal = AbortSignal.any([workspace.signal, controller.signal]);
  try { const next = await client.request<Plan>('/v2/processing-populations/preview', { method: 'POST', signal, body: JSON.stringify({ operation: captured.operation, selection: captured.selection, policy: captured.policy, ...(captured.preset_revision_id ? { preset_revision_id: captured.preset_revision_id } : {}) }) });
   if (!signal.aborted && intent === captured) plan = next;
  } catch (reason) { if (!signal.aborted) error = reason instanceof Error ? reason.message : 'Unable to plan operation.'; }
  finally { if (intent === captured) busy = false; }
 }
 async function submit() {
  const client = workspace.client; const captured = intent; if (!client || !captured || !plan || !assetsOpen) return;
  busy = true; error = ''; controller = new AbortController(); const signal = AbortSignal.any([workspace.signal, controller.signal]);
  try { const accepted = await client.request<{ id: string }>('/v2/processing-populations', { method: 'POST', signal, body: JSON.stringify(captured) });
   if (signal.aborted) return; operations.set(client, accepted.id); onstatus?.('accepted'); childAfter = 0; dialog?.close(); void refresh(accepted.id);
  } catch (reason) { if (!signal.aborted) error = reason instanceof Error ? reason.message : 'Submission failed; retry uses the same request ID.'; }
  finally { busy = false; }
 }
 $effect(() => { const client = workspace.client; const scope = workspace.signal; status = null; error = ''; const id = client && operations.get(client); if (id) untrack(() => void refresh(id)); return () => { stop(); if (scope.aborted) dialog?.close(); }; });
 onDestroy(stop);
</script>
<div class="population" class:compact>
<div class="population-actions">
 {#if presetRevisionId !== null}<button type="button" class="primary" disabled={busy || !assetsOpen || disabled || !presetRevisionId} onclick={() => void preview('preset')}>Preview run</button>
 {:else}<button type="button" class="secondary" disabled={busy || !assetsOpen || disabled} onclick={() => void preview('prepare')}>Prepare selected assets</button>
 <button type="button" class="primary" disabled={busy || !assetsOpen || disabled} onclick={() => void preview('refine')}>Build selected run</button>{/if}
</div>
{#if error}<p class="error" role="alert">{error}</p>{/if}
{#if status}<section class="population-status" aria-label="Population processing status" aria-live="polite"><strong>{status.status}</strong>{#if ['accepted', 'queued', 'planning', 'running'].includes(status.status)}<button type="button" disabled={busy} onclick={() => void cancelOperation()}>Cancel operation</button>{/if}{#if ['accepted', 'planning'].includes(status.status) && !status.member_count}<p>Freezing selected population…</p>{:else}<p>{status.member_count ?? 0} frozen assets · {status.planned_count ?? 0} planned · {status.blocked_count ?? 0} blocked</p>{/if}{#if status.error}<p class="error">{status.error}</p>{/if}<button type="button" onclick={() => { stop(); void refresh(status!.id); }}>Refresh operation</button>{#each status.child_runs ?? [] as run}<div><strong>{run.filename}</strong> · {run.status}{#if run.outcome?.reason}<p class="error">{run.outcome.reason}</p>{/if}{#if run.outcome?.reuse?.reused_stages?.length || run.outcome?.reused_stages?.length}<p>Reused: {(run.outcome?.reuse?.reused_stages ?? run.outcome?.reused_stages ?? []).map(stageLabel).join(', ')}.</p>{/if}{#if run.outcome?.reuse?.executed_stages?.length || run.outcome?.executed_stages?.length}<p>Executed: {(run.outcome?.reuse?.executed_stages ?? run.outcome?.executed_stages ?? []).map(stageLabel).join(', ')}.</p>{/if}{#if run.id && run.type === 'processing_run'}<a href={appPath(`/projects/${encodeURIComponent(workspace.project?.project_key ?? '')}/process?run=${encodeURIComponent(run.id)}`)}>Inspect child run</a>{/if}{#if run.id && run.type === 'preset_job'}<a href={appPath(`/projects/${encodeURIComponent(workspace.project?.project_key ?? '')}/process?recipe_job=${encodeURIComponent(run.id)}`)}>Open recorded products</a>{/if}</div>{/each}{#if status.next_child_after}<button type="button" onclick={() => { stop(); childAfter = status!.next_child_after!; void refresh(status!.id); }}>Next result page</button>{/if}{#if childAfter}<button type="button" onclick={() => { stop(); childAfter = 0; void refresh(status!.id); }}>First result page</button>{/if}</section>{/if}
<dialog bind:this={dialog} aria-labelledby="population-title"><h2 id="population-title">Plan selected work</h2><p>The server captures exact membership before planning any work. Work is planned incrementally through the existing job queue.</p>{#if busy}<p role="status">Planning…</p>{/if}{#if error}<p class="error" role="alert">{error}</p>{/if}{#if plan}<p>{plan.matching_count} matching assets</p><p>This count is a preview; the operation records its exact frozen membership.</p><ul>{#each plan.sample ?? [] as asset}<li>{asset.filename}</li>{/each}</ul>{/if}<div class="population-actions"><button type="button" disabled={busy} onclick={() => { stop(); dialog?.close(); }}>Cancel</button><button type="button" class="primary" disabled={busy || !assetsOpen || !plan?.matching_count} onclick={() => void submit()}>Confirm operation</button></div></dialog>
 </div>
<style>
 .population-actions { display: flex; flex-wrap: wrap; gap: .5rem; } section { display: grid; gap: .4rem; } section p { margin: 0; } .error { color: var(--wb-bad); } dialog { width: min(100% - 2rem, 38rem); background: var(--wb-surface); color: var(--wb-text); border: 1px solid var(--wb-divider); border-radius: var(--wb-radius-overlay); } dialog::backdrop { background: rgb(12 25 29 / .45); } dialog ul { max-height: 12rem; overflow: auto; }
 .population.compact { display: contents; } .population.compact > .population-status, .population.compact > .error { flex-basis: 100%; } .population.compact .population-actions button { min-height: var(--wb-control-compact); padding-block: .25rem; }
</style>
