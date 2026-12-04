<script lang="ts">
	import type { ProcessingPreset } from '../presets/types';
	let { presets, onselect, oncancel }: { presets: ProcessingPreset[]; onselect: (preset: ProcessingPreset) => void; oncancel: () => void } = $props();
	let selectedId = $state('');
</script>

<section class="preset-picker" aria-label="Add saved preset">
	<label>Saved preset<select aria-label="Saved preset" bind:value={selectedId}><option value="">Choose a saved preset</option>{#each presets as preset (preset.id)}<option value={preset.id}>{preset.name} · revision {preset.current_revision.revision_number}</option>{/each}</select></label>
	{#if !presets.length}<p>No saved presets are available yet.</p>{/if}
	<div><button type="button" disabled={!selectedId} onclick={() => { const preset = presets.find((item) => item.id === selectedId); if (preset) onselect(preset); }}>Add selected preset</button><button type="button" onclick={oncancel}>Cancel</button></div>
</section>

<style>
	.preset-picker { display: grid; gap: .4rem; padding: .5rem; border: 1px solid var(--wb-divider-strong); border-radius: var(--wb-radius-control); background: var(--wb-surface); }
	label { display: grid; gap: .2rem; font-size: var(--wb-font-caption); } select { min-width: 0; width: 100%; } div { display: flex; flex-wrap: wrap; gap: .3rem; } button { min-height: var(--wb-control-compact); padding: .2rem .4rem; font-size: var(--wb-font-caption); } p { margin: 0; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }
</style>
