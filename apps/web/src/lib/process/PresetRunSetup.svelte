<script lang="ts">
	import { getWorkspace } from '#lib/workspace.svelte';
 import { normalizedMlEvidenceSettings, type PresetSettings } from '../presets/types';
 import ProcessingPopulation, { type PopulationSelection } from './ProcessingPopulation.svelte';
 let {
  hasSelection, selection, preferredPresetId = '', preferredPresetRevisionId = '',
  targetReady = true, assetsOpen = true, statusOpen = $bindable(false), onrevision, onstatus, onremove, onclear
 }: {
  hasSelection: boolean;
  selection: PopulationSelection;
  preferredPresetId?: string;
  preferredPresetRevisionId?: string;
  targetReady?: boolean;
  assetsOpen?: boolean;
  statusOpen?: boolean;
  onrevision?: (id: string) => void;
  onstatus?: (status: string) => void;
  onremove: (id: string) => void;
  onclear: () => void;
 } = $props();
 type Preset = { id: string; name: string; current_revision?: { id: string } };
 type Revision = { id: string; revision_number?: number };
 type Resolution = { execution?: { supported?: boolean; reason?: string; review_projection?: boolean }; compatibility?: { compatible: boolean; checked_asset_count: number; issues: { message: string }[] }; resolved_settings?: PresetSettings; storage?: unknown };
 const workspace = getWorkspace();
 let presets = $state<Preset[]>([]); let revisions = $state<Revision[]>([]);
 let presetId = $state(''); let revisionId = $state(''); let error = $state(''); let loading = $state(false);
 let resolution = $state<Resolution | null>(null);
 let resolvedRevision = $state('');
 const mlEvidence = $derived(resolution?.resolved_settings ? normalizedMlEvidenceSettings(resolution.resolved_settings) : null);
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
 $effect(() => { const client = workspace.client; const scope = workspace.signal; const id = revisionId; resolution = null; resolvedRevision = ''; loading = false; if (!client || !id) return;
  const controller = new AbortController(); const signal = AbortSignal.any([scope, controller.signal]); loading = true; error = '';
  void client.request<Resolution>(`/v2/preset-revisions/${encodeURIComponent(id)}/resolve`, { method: 'POST', signal, body: '{}' }).then((value) => { if (!signal.aborted) { resolution = value; resolvedRevision = id; } }).catch((reason) => { if (!signal.aborted) error = reason.message; }).finally(() => { if (!signal.aborted) loading = false; });
  return () => controller.abort();
 });
</script>
{#snippet setup(busy: boolean)}
 <section aria-label="Processing preset setup">
  <div class="preset-fields">
   <label>Processing preset
    <select aria-label="Processing preset" bind:value={presetId} disabled={busy || !targetReady}>
     <option value="">Choose a preset…</option>
     {#each presets as preset}<option value={preset.id}>{preset.name}</option>{/each}
    </select>
   </label>
   <label>Preset revision
    <select aria-label="Preset revision" bind:value={revisionId} disabled={busy || !presetId}>
     <option value="">Choose a revision…</option>
     {#each revisions as revision}<option value={revision.id}>Revision {revision.revision_number ?? revision.id.slice(0, 8)}</option>{/each}
    </select>
   </label>
  </div>
  {#if error}<p class="error" role="alert">{error}</p>{/if}
  {#if !targetReady || loading}<p role="status">Resolving preset revision…</p>{/if}
  {#if resolution}
   {#if mlEvidence}
    <p>ML evidence · {mlEvidence.enabled ? 'Enabled' : 'Disabled for this revision'}</p>
   {/if}
   {#if !resolution.execution?.supported}<p class="error">{resolution.execution?.reason ?? 'This recipe is not supported by the worker.'}</p>{/if}
   {#each resolution.compatibility?.issues ?? [] as issue}<p class="error">{issue.message}</p>{/each}
   <details>
    <summary>Scientific parameters and storage policy</summary>
    <pre>{JSON.stringify({ settings: resolution.resolved_settings, storage: resolution.storage }, null, 2)}</pre>
   </details>
  {/if}
 </section>
{/snippet}

<ProcessingPopulation {onstatus} {assetsOpen} {selection} {hasSelection} {onremove} {onclear} {setup}
 presetRevisionId={revisionId} presetReady={targetReady && resolvedRevision === revisionId && Boolean(resolution?.execution?.supported)}
 bind:statusOpen />

<style>
 section { display: grid; gap: .5rem; }
 .preset-fields { display: flex; gap: .65rem; flex-wrap: wrap; }
 label { display: grid; flex: 1 1 10rem; min-width: 0; gap: .25rem; }
 select { min-width: 0; width: 100%; }
 p { margin: 0; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }
 .error { color: var(--wb-bad); }
 pre { max-width: 100%; max-height: 12rem; overflow: auto; font-size: var(--wb-font-caption); }
</style>
