<script lang="ts">
	export type AssetMetadataPatch = { collections?: { operation: 'set' | 'add' | 'remove'; values: string[] }; metadata?: { set?: Record<string, string | number | boolean | null>; remove?: string[] } };
	let { count = 1, scopeLabel = '', emptyCollectionsLabel = 'Unfiled', collections = [], metadata = {}, disabled = false, disabledReason = '', onapply }: { count?: number; scopeLabel?: string; emptyCollectionsLabel?: string; collections?: { id?: string; name: string }[]; metadata?: Record<string, string | number | boolean | null>; disabled?: boolean; disabledReason?: string; onapply: (patch: AssetMetadataPatch) => void } = $props();
	let collection = $state('');
	let key = $state('');
	let value = $state('');
	function split(value: string) { return [...new Set(value.split(',').map((part) => part.trim()).filter(Boolean))]; }
	function addCollections() { const values = split(collection); if (values.length) { onapply({ collections: { operation: 'add', values } }); collection = ''; } }
</script>

<section class="asset-metadata" aria-label="Asset metadata editor" title={disabledReason || undefined}>
	<div class="scope">{scopeLabel || `${count} selected`}</div>
	<div class="chips">{#each collections as item (item.id ?? item.name)}<button type="button" disabled={disabled} aria-label={`Remove ${item.name}`} onclick={() => onapply({ collections: { operation: 'remove', values: [item.name] } })}>{item.name} ×</button>{:else}<span class="muted">{emptyCollectionsLabel}</span>{/each}</div>
	<div class="controls"><input aria-label="Collections" bind:value={collection} placeholder="Add collections" disabled={disabled} onblur={addCollections} onkeydown={(event) => { if (event.key === 'Enter' || event.key === ',') { event.preventDefault(); addCollections(); } }} /></div>
	<div class="controls"><input aria-label="Field name" bind:value={key} placeholder="Field name" disabled={disabled} /><input aria-label="Metadata value" bind:value={value} placeholder="Value" disabled={disabled} /><button type="button" disabled={disabled || !key.trim()} onclick={() => { onapply({ metadata: { set: { [key.trim()]: value } } }); key = ''; value = ''; }}>Set</button></div>
	{#if Object.keys(metadata).length}<dl>{#each Object.entries(metadata) as [name, current] (name)}<div><dt>{name}</dt><dd>{String(current)}</dd><button type="button" disabled={disabled} aria-label={`Remove ${name}`} onclick={() => onapply({ metadata: { remove: [name] } })}>×</button></div>{/each}</dl>{/if}
</section>

<style>
.asset-metadata{display:grid;gap:.35rem;padding:.45rem;border-top:1px solid var(--wb-divider);font-size:var(--wb-font-caption)}.scope,.muted{color:var(--wb-text-secondary)}.chips,.controls{display:flex;gap:.25rem;flex-wrap:wrap;align-items:center}.chips button{color:var(--wb-accent-strong);border:1px solid var(--wb-accent);background:var(--wb-accent-soft);padding:.1rem .35rem;border-radius:4px}.controls input{min-width:0;flex:1 1 7rem}button,input{min-height:var(--wb-control-compact)}dl{display:grid;gap:.2rem;margin:0}dl div{display:flex;gap:.35rem;align-items:baseline}dt{font-weight:700}dd{margin:0;flex:1;overflow-wrap:anywhere}dl button{min-height:0;padding:0 .25rem}
</style>
