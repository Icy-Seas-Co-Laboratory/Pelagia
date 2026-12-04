<script lang="ts">
	import { stages, type ExplorerStage } from './types';
	let { active, onselect, status = {} }: { active: ExplorerStage; onselect: (value: ExplorerStage) => void; status?: Partial<Record<ExplorerStage, 'ready' | 'pending' | 'stale' | 'not_run' | 'unavailable'>> } = $props();
</script>
<nav class="stages" aria-label="Processing stage">
	{#each stages as stage (stage.id)}<button type="button" class:active={active === stage.id} class:ready={status[stage.id] === 'ready'} class:pending={status[stage.id] === 'pending'} aria-label={`${stage.label}: ${(status[stage.id] ?? 'not_run').replaceAll('_', ' ')}`} onclick={() => onselect(stage.id)}>{stage.label}<small class={status[stage.id] ?? 'unavailable'}>{(status[stage.id] ?? 'not_run').replaceAll('_', ' ')}</small></button>{/each}
</nav>
<style>
	.stages { flex-shrink: 0; min-height: 0; overflow-x: auto; overflow-y: hidden; }
	.stages button { background: var(--wb-surface); color: var(--wb-text-secondary); min-height: var(--wb-control-compact); padding: .2rem .55rem; align-content: center; }
	.stages button.active { color: var(--wb-accent-strong); }
	.stages small { line-height: 1.2; }
.stages { display: flex; gap: .25rem; overflow: auto; padding: .3rem .65rem; border-bottom: 1px solid var(--wb-divider); }.stages button { display: flex; align-items: center; gap: .35rem; text-align: left; white-space: nowrap; }.stages button.active { border-color: var(--wb-accent-strong); background: var(--wb-accent-soft); }.stages small { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }.stages small.ready { color: var(--wb-good); }.stages small.pending, .stages small.stale { color: var(--wb-warn); }</style>
