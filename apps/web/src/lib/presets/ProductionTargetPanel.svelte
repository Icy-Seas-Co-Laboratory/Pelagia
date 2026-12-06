<script lang="ts">
	import type { PelagiaClient } from '@pelagia/api-client';
	import type { ProcessingPreset } from './types';
	import { updateProductionTarget, type ProductionPresetTarget } from './productionTarget';

	let { client, signal, presets, target: suppliedTarget, mayManage, onchange }: {
		client: PelagiaClient | null;
		signal: AbortSignal;
		presets: ProcessingPreset[];
		target: ProductionPresetTarget | null;
		mayManage: boolean;
		onchange?: (target: ProductionPresetTarget) => void;
	} = $props();
	let target = $state<ProductionPresetTarget | null>(null);
	let selectedRevisionId = $state('');
	let saving = $state(false);
	let error = $state('');
	let dismissedUpdateKey = $state<string | null>(null);
	let synchronizedClient: PelagiaClient | null = null;
	let synchronizedSignal: AbortSignal | null = null;
	let synchronizedTargetKey = '';
	const updateKey = $derived(target?.update_available ? `${target.revision}:${target.preset_current_revision_id ?? ''}` : null);

	function targetKey(value: ProductionPresetTarget | null): string {
		if (!value) return 'none';
		return [
			value.revision, value.preset_id, value.preset_revision_id, value.preset_name,
			value.preset_revision_number, value.preset_current_revision_id,
			value.preset_current_revision_number, value.update_available, value.updated_at,
		].join('|');
	}

	$effect(() => {
		const supplied = suppliedTarget;
		const suppliedKey = targetKey(supplied);
		if (client === synchronizedClient && signal === synchronizedSignal && suppliedKey === synchronizedTargetKey) return;
		synchronizedClient = client;
		synchronizedSignal = signal;
		synchronizedTargetKey = suppliedKey;
		target = supplied;
		selectedRevisionId = supplied?.preset_revision_id ?? '';
		saving = false;
		error = '';
		dismissedUpdateKey = null;
	});

	async function save(revisionId: string | null): Promise<void> {
		const current = target;
		const source = client;
		const scope = signal;
		if (!source || !current || !mayManage || saving) return;
		saving = true; error = '';
		try {
			const updated = await updateProductionTarget(source, scope, revisionId, current.revision);
			if (scope.aborted || source !== client) return;
			target = updated;
			selectedRevisionId = updated.preset_revision_id ?? '';
			dismissedUpdateKey = null;
			synchronizedClient = source;
			synchronizedSignal = scope;
			synchronizedTargetKey = targetKey(updated);
			onchange?.(updated);
		} catch (reason) {
			if (!scope.aborted && source === client) error = reason instanceof Error ? reason.message : 'Production target was not changed.';
		} finally { if (!scope.aborted && source === client) saving = false; }
	}
</script>

{#if target}
	<section class="production-target-panel" aria-labelledby="process-production-target-heading">
		<div class="summary"><h3 id="process-production-target-heading">Production target</h3>{#if target.preset_revision_id}<p><strong>{target.preset_name}</strong> · revision {target.preset_revision_number}. Processing readiness and queue defaults use this pinned recipe.</p>{:else}<p>Choose the immutable recipe used to assess project processing readiness.</p>{/if}</div>
		{#if mayManage}<div class="target-controls"><label>Target preset<select aria-label="Production target preset" bind:value={selectedRevisionId} disabled={saving}><option value="">No target</option>{#if target.preset_revision_id && !presets.some((preset) => preset.current_revision.id === target?.preset_revision_id)}<option value={target.preset_revision_id}>{target.preset_name} · revision {target.preset_revision_number} (pinned)</option>{/if}{#each presets as preset (preset.id)}<option value={preset.current_revision.id}>{preset.name} · revision {preset.current_revision.revision_number}</option>{/each}</select></label><button type="button" disabled={saving || selectedRevisionId === (target.preset_revision_id ?? '')} onclick={() => void save(selectedRevisionId || null)}>{saving ? 'Saving…' : selectedRevisionId ? 'Set Production target' : 'Clear target'}</button></div>{/if}
		{#if target.update_available && dismissedUpdateKey !== updateKey}<div class="available" role="status"><p><strong>New revision available.</strong> Production remains pinned to revision {target.preset_revision_number}; revision {target.preset_current_revision_number} is now current.</p><div>{#if mayManage}<button type="button" disabled={saving || !target.preset_current_revision_id} onclick={() => void save(target?.preset_current_revision_id ?? null)}>Update Production target</button>{/if}<button class="quiet" type="button" disabled={saving} onclick={() => dismissedUpdateKey = updateKey}>Keep revision {target.preset_revision_number}</button></div></div>{/if}
		<p class="boundary">Changing this comparison target does not promote existing results or queue processing.</p>
		{#if error}<p class="error" role="alert">{error}</p>{/if}
	</section>
{/if}

<style>
	.production-target-panel { display: grid; grid-template-columns: minmax(14rem, 1fr) auto; gap: .45rem .75rem; align-items: center; padding: .65rem; border: 1px solid var(--wb-divider-strong); background: var(--wb-surface-raised); }
	h3, p { margin: 0; } h3 { font-size: var(--wb-font-body); }.summary p, .boundary { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }.target-controls, .available, .available > div { display: flex; align-items: end; gap: .4rem; flex-wrap: wrap; }.target-controls label { display: grid; gap: .2rem; font-size: var(--wb-font-caption); font-weight: 700; }.target-controls select { min-width: min(22rem, 55vw); }.available { grid-column: 1 / -1; justify-content: space-between; padding-top: .45rem; border-top: 1px solid var(--wb-divider); }.available p { font-size: var(--wb-font-caption); }.boundary, .error { grid-column: 1 / -1; }.quiet { background: transparent; color: var(--wb-accent-strong); }.error { color: var(--wb-bad); }
	@media (max-width: 700px) { .production-target-panel { grid-template-columns: 1fr; }.target-controls { align-items: stretch; }.target-controls label, .target-controls select { width: 100%; min-width: 0; }.available { flex-direction: column; align-items: stretch; }.available > div { align-items: stretch; } }
</style>
