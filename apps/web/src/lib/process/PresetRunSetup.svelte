<script lang="ts">
	import { appPath } from '#lib/app-path';
 import { getWorkspace } from '#lib/workspace.svelte';
 import ProcessingPopulation, { type PopulationSelection } from './ProcessingPopulation.svelte';
 let { focusedAssetId = null, hasSelection = false, selection = { mode: 'explicit', asset_ids: [] }, preferredPresetId = '', preferredPresetRevisionId = '', targetReady = true, compact = false, assetsOpen = true, onrevision, onstatus }: { focusedAssetId?: string | null; hasSelection?: boolean; selection?: PopulationSelection; preferredPresetId?: string; preferredPresetRevisionId?: string; targetReady?: boolean; compact?: boolean; assetsOpen?: boolean; onrevision?: (id: string) => void; onstatus?: (status: string) => void } = $props();
 type Preset = { id: string; name: string; current_revision?: { id: string } };
 type Revision = { id: string; revision_number?: number };
 type Resolution = { execution?: { supported?: boolean; reason?: string; review_projection?: boolean }; compatibility?: { compatible: boolean; checked_asset_count: number; issues: { message: string }[] }; resolved_settings?: unknown; storage?: unknown };
 const workspace = getWorkspace();
 let presets = $state<Preset[]>([]); let revisions = $state<Revision[]>([]);
 let presetId = $state(''); let revisionId = $state(''); let error = $state(''); let loading = $state(false);
 let resolution = $state<Resolution | null>(null);
 $effect(() => onrevision?.(revisionId));
 $effect(() => { const client = workspace.client; const signal = workspace.signal; presetId = ''; revisionId = ''; presets = []; error = ''; if (!client) return;
  void client.request<{ presets: Preset[] }>('/v2/presets', { signal }).then((value) => { if (!signal.aborted) presets = value.presets; }).catch((reason) => { if (!signal.aborted) error = reason.message; });
 });
 $effect(() => { if (preferredPresetId && presets.some((item) => item.id === preferredPresetId)) presetId = preferredPresetId; });
 $effect(() => { const client = workspace.client; const signal = workspace.signal; const id = presetId; const targetRevisionId = preferredPresetRevisionId; revisions = []; revisionId = ''; resolution = null; if (!client || !id) return;
  const controller = new AbortController(); const combined = AbortSignal.any([signal, controller.signal]);
  void client.request<{ revisions: Revision[] }>(`/v2/presets/${encodeURIComponent(id)}/revisions`, { signal: combined }).then((value) => { if (!combined.aborted) { revisions = value.revisions; revisionId = value.revisions.some((revision) => revision.id === targetRevisionId) ? targetRevisionId : value.revisions[0]?.id ?? ''; } }).catch((reason) => { if (!combined.aborted) error = reason.message; });
  return () => controller.abort();
 });
 // A project target names an immutable revision.  Use it only to establish the
 // initial default: changing either selector remains an explicit alternate run.
 $effect(() => { if (preferredPresetRevisionId && revisions.some((item) => item.id === preferredPresetRevisionId)) revisionId = preferredPresetRevisionId; });
 $effect(() => { const client = workspace.client; const scope = workspace.signal; const id = revisionId; const asset = focusedAssetId; resolution = null; loading = false; if (!client || !id) return;
  const controller = new AbortController(); const signal = AbortSignal.any([scope, controller.signal]); loading = true; error = '';
  void client.request<Resolution>(`/v2/preset-revisions/${encodeURIComponent(id)}/resolve`, { method: 'POST', signal, body: JSON.stringify(asset ? { asset_ids: [asset] } : {}) }).then((value) => { if (!signal.aborted) resolution = value; }).catch((reason) => { if (!signal.aborted) error = reason.message; }).finally(() => { if (!signal.aborted) loading = false; });
  return () => controller.abort();
 });
</script>
<section aria-label="Processing preset setup" class:compact>
 {#if compact}
  <div class="preset-controls">
   <div class="preset-fields"><label>Processing preset <select aria-label="Processing preset" bind:value={presetId}><option value="">Choose a preset…</option>{#each presets as preset}<option value={preset.id}>{preset.name}</option>{/each}</select></label>
   <label>Preset revision <select aria-label="Preset revision" bind:value={revisionId} disabled={!presetId}><option value="">Choose a revision…</option>{#each revisions as revision}<option value={revision.id}>Revision {revision.revision_number ?? revision.id.slice(0, 8)}</option>{/each}</select></label></div>
   <ProcessingPopulation {onstatus} {assetsOpen} {selection} presetRevisionId={revisionId} disabled={!targetReady || !hasSelection || loading || !resolution?.execution?.supported} {compact} />
  </div>
 {:else}
  <div class="preset-fields"><label>Processing preset <select aria-label="Processing preset" bind:value={presetId}><option value="">Choose a preset…</option>{#each presets as preset}<option value={preset.id}>{preset.name}</option>{/each}</select></label>
  <label>Preset revision <select aria-label="Preset revision" bind:value={revisionId} disabled={!presetId}><option value="">Choose a revision…</option>{#each revisions as revision}<option value={revision.id}>Revision {revision.revision_number ?? revision.id.slice(0, 8)}</option>{/each}</select></label></div>
  <div class="links"><a href={appPath(`/projects/${encodeURIComponent(workspace.project?.project_key ?? '')}/process?browse=presets`)}>Presets</a><a href={appPath(`/projects/${encodeURIComponent(workspace.project?.project_key ?? '')}/explorer${revisionId ? `?preset_revision_id=${encodeURIComponent(revisionId)}` : ''}${focusedAssetId ? `${revisionId ? '&' : '?'}asset_id=${encodeURIComponent(focusedAssetId)}` : ''}`)}>Open Explorer</a></div>
 {/if}
 {#if error}<p class="error" role="alert">{error}</p>{/if}{#if loading}<p role="status">Resolving preset revision…</p>{/if}
 {#if !revisionId}{#if !compact}<p>Choose a saved preset revision, then preview the selected population before running it.</p>{/if}{:else if resolution}
  {#if resolution.execution?.supported}{#if !compact}<p>Processes every source frame through this exact recipe. Project codecs and preset settings are frozen for the run; previous products are preserved.</p><p class="scope-note">Recorded recipe products open from the run status. They are not yet included in Review’s preferred-generation ROI population.</p>{/if}{:else}<p class="error">{resolution.execution?.reason ?? 'This recipe is not supported by the worker.'}</p>{/if}
  {#each resolution.compatibility?.issues ?? [] as issue}<p class="error">{issue.message}</p>{/each}
  <details><summary>Scientific parameters and storage policy</summary><pre>{JSON.stringify({ settings: resolution.resolved_settings, storage: resolution.storage }, null, 2)}</pre></details>
 {/if}
 {#if !compact}<ProcessingPopulation {onstatus} {assetsOpen} {selection} presetRevisionId={revisionId} disabled={!targetReady || !hasSelection || loading || !resolution?.execution?.supported} />{/if}
</section>
<style>
 section { display: grid; gap: .5rem; } .preset-fields,.links { display: flex; gap: .65rem; flex-wrap: wrap; } label { display: grid; gap: .25rem; } select { min-width: 10rem; max-width: 100%; } p { margin: 0; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); } .error { color: var(--wb-bad); } pre { max-width: 100%; max-height: 12rem; overflow: auto; font-size: var(--wb-font-caption); } .scope-note { font-size: var(--wb-font-caption); }
 .compact { gap: var(--wb-space-2); } .preset-controls { display: flex; flex-wrap: wrap; align-items: center; gap: var(--wb-space-2); } .compact .preset-fields { align-items: center; gap: var(--wb-space-2); } .compact label { display: block; font-size: 0; } .compact select { min-width: 9rem; min-height: var(--wb-control-compact); padding-block: .25rem; font-size: var(--wb-font-body); } .compact :global(.population-actions) { align-self: center; } .compact :global(.population-actions button) { min-height: var(--wb-control-compact); padding-block: .25rem; } .compact p[role=status], .compact details { display: none; }
 @media (max-width: 700px) { .compact .preset-fields { flex: 1 1 100%; } .compact label { flex: 1 1 9rem; } }
</style>
