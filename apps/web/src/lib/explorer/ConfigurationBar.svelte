<script lang="ts">
	import type { ExplorerConfiguration } from './types';
	let { configurations, activeId, comparisonIds, disabled = false, canSave = true, compact = false, onchange, ontogglecompare, oncreate, onclone, onremove, onrename, ontogglelock, onsave, onloadpreset }: {
		configurations: ExplorerConfiguration[]; activeId: string; comparisonIds: string[]; disabled?: boolean; canSave?: boolean; compact?: boolean;
		onchange: (id: string) => void; ontogglecompare: (id: string) => void; oncreate: () => void;
		onclone: (id: string) => void; onremove: (id: string) => void; onrename: (id: string, name: string) => void;
		ontogglelock: (id: string) => void; onsave: (id: string) => void; onloadpreset: () => void;
	} = $props();
	let draftNames = $state<Record<string, string>>({});
	function clearDraft(id: string): void { const next = { ...draftNames }; delete next[id]; draftNames = next; }
	function commitName(configuration: ExplorerConfiguration, input: HTMLInputElement): void {
		const name = input.value.trim();
		if (name && name !== configuration.name) onrename(configuration.id, name);
		else input.value = configuration.name;
		clearDraft(configuration.id);
	}
</script>

<section class:compact class="configuration-bar" aria-label="Explorer presets">
	<header><h2>Presets</h2><div><button type="button" onclick={oncreate} disabled={disabled}>New preset</button><button type="button" onclick={onloadpreset} disabled={disabled}>Add preset</button></div></header>
	<div class="preset-list">
		{#each configurations as configuration (configuration.id)}
			<article class:active={configuration.id === activeId}>
				<div class="preset-row">
					<input type="checkbox" checked={comparisonIds.includes(configuration.id)} disabled={disabled} onchange={() => ontogglecompare(configuration.id)} aria-label={`Show ${configuration.name} in comparison`} />
					<input class="preset-name" aria-label={`Preset name for ${configuration.name}`} title="Select or rename this preset" value={draftNames[configuration.id] ?? configuration.name} maxlength="120" disabled={disabled} onfocus={() => onchange(configuration.id)} oninput={(event) => draftNames = { ...draftNames, [configuration.id]: event.currentTarget.value }} onblur={(event) => commitName(configuration, event.currentTarget)} onkeydown={(event) => { if (event.key === 'Enter') { event.preventDefault(); event.currentTarget.blur(); } else if (event.key === 'Escape') { event.preventDefault(); event.currentTarget.value = configuration.name; clearDraft(configuration.id); event.currentTarget.blur(); } }} />
					{#if configuration.locked}<small class="lock-state">Locked</small>{/if}
				</div>
				{#if configuration.id === activeId}<div class="preset-actions">
					<button type="button" disabled={disabled || !canSave} onclick={() => onsave(configuration.id)}>Save preset</button>
					<button type="button" disabled={disabled} onclick={() => ontogglelock(configuration.id)}>{configuration.locked ? 'Unlock' : 'Lock'}</button>
					<button type="button" disabled={disabled} onclick={() => onclone(configuration.id)}>Clone</button>
					<button type="button" class="danger" disabled={disabled || configurations.length === 1} onclick={() => onremove(configuration.id)}>Remove</button>
				</div>{/if}
			</article>
		{/each}
	</div>
</section>

<style>
	.configuration-bar { display: grid; gap: .4rem; min-width: 0; }
	header, header > div, .preset-row, .preset-actions { display: flex; align-items: center; gap: .3rem; } header { justify-content: space-between; flex-wrap: wrap; } h2 { margin: 0; font-size: var(--wb-font-small); }
	button { min-height: var(--wb-control-compact); padding: .2rem .4rem; font-size: var(--wb-font-caption); }
	.preset-list { display: grid; gap: .3rem; min-width: 0; } article { min-width: 0; padding: .3rem; border: 1px solid var(--wb-divider); border-radius: var(--wb-radius-control); background: var(--wb-surface-subtle); } article.active { border-color: var(--wb-accent-strong); }
	.preset-row { min-width: 0; }.preset-name { flex: 1; width: 0; min-width: 0; min-height: var(--wb-control-compact); padding: .2rem .3rem; border: 1px solid transparent; background: transparent; color: var(--wb-text); font-size: var(--wb-font-small); font-weight: 600; text-overflow: ellipsis; }.preset-name:hover { border-color: var(--wb-divider-strong); }.preset-name:focus { background: var(--wb-surface); border-color: var(--wb-accent-strong); }
	.preset-actions { flex-wrap: wrap; margin-top: .25rem; }.preset-actions button:first-child { background: var(--wb-accent-strong); color: var(--wb-button-text); }.preset-actions button:not(:first-child) { background: var(--wb-surface); color: var(--wb-text-secondary); border-color: var(--wb-divider-strong); }.preset-actions button.danger { color: var(--wb-bad); }.lock-state { font-size: var(--wb-font-caption); color: var(--wb-text-secondary); }
</style>
