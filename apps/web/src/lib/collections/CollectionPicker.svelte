<script lang="ts">
	import type { PelagiaClient } from '@pelagia/api-client';
	export type CollectionChoice = { id: string; name: string; asset_count?: number; roi_count?: number };
	let { client, signal, value = $bindable(''), disabled = false, allowCreate = true, label = 'Find or create collection', excludedIds = [], onselect = () => {}, oncreated = () => {} }: {
		client: PelagiaClient | null; signal: AbortSignal; value?: string; disabled?: boolean; allowCreate?: boolean; label?: string; excludedIds?: string[];
		onselect?: (collection: CollectionChoice) => void; oncreated?: (collection: CollectionChoice) => void;
	} = $props();
	const id = $props.id();
	let host = $state<HTMLDivElement>();
	let input = $state<HTMLInputElement>();
	let matches = $state<CollectionChoice[]>([]), open = $state(false), highlighted = $state(-1), busy = $state(false), error = $state('');
	const choices = $derived(matches.filter((item) => item.id && !excludedIds.includes(item.id)));
	const canCreate = $derived(allowCreate && Boolean(value.trim()) && !matches.some((item) => item.name.toLocaleLowerCase() === value.trim().toLocaleLowerCase()));
	const optionCount = $derived(choices.length + (canCreate ? 1 : 0));
	$effect(() => {
		const source = client, query = value.trim(), expanded = open;
		highlighted = -1;
		if (!source || !expanded || disabled) return;
		const request = new AbortController(), combined = AbortSignal.any([signal, request.signal]);
		const timer = window.setTimeout(() => {
			void source.request<{ collections: CollectionChoice[] }>(`/v2/collections?q=${encodeURIComponent(query)}&limit=12`, { signal: combined })
				.then((result) => { if (!combined.aborted) { matches = result.collections; error = ''; } })
				.catch((reason) => { if (!combined.aborted) error = reason instanceof Error ? reason.message : 'Collections unavailable.'; });
		}, 150);
		return () => { window.clearTimeout(timer); request.abort(); };
	});
	function choose(item: CollectionChoice) { value = item.name; open = false; highlighted = -1; onselect(item); input?.focus(); }
	async function create() {
		const source = client, name = value.trim();
		if (!source || !name || busy || !allowCreate) return;
		busy = true; error = '';
		try {
			const item = await source.request<CollectionChoice>('/v2/collections', { method: 'POST', signal, body: JSON.stringify({ name }) });
			if (!signal.aborted && source === client) { oncreated(item); choose(item); }
		} catch (reason) { if (!signal.aborted && source === client) error = reason instanceof Error ? reason.message : 'Collection could not be created.'; }
		finally { if (source === client) busy = false; }
	}
	function key(event: KeyboardEvent) {
		if (event.key === 'Escape' && open) { event.preventDefault(); event.stopPropagation(); open = false; return; }
		if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
			event.preventDefault(); open = true;
			highlighted = optionCount ? (highlighted + (event.key === 'ArrowDown' ? 1 : -1) + optionCount) % optionCount : -1;
		} else if (event.key === 'Enter') {
			event.preventDefault();
			if (highlighted >= 0 && highlighted < choices.length) choose(choices[highlighted]);
			else if (highlighted === choices.length && canCreate) void create();
			else { const exact = choices.find((item) => item.name.toLocaleLowerCase() === value.trim().toLocaleLowerCase()); if (exact) choose(exact); else if (canCreate) void create(); }
		}
	}
</script>
<div class="collection-picker" bind:this={host} onfocusout={(event) => { if (!host?.contains(event.relatedTarget as Node | null)) open = false; }}>
	<input bind:this={input} role="combobox" aria-label={label} aria-controls={`${id}-options`} aria-expanded={open} aria-autocomplete="list" aria-activedescendant={open && highlighted >= 0 ? `${id}-${highlighted}` : undefined} autocomplete="off" bind:value onfocus={() => open = true} oninput={() => open = true} onkeydown={key} disabled={disabled || busy} placeholder={allowCreate ? 'Find or create collection' : 'Find collection'} />
	{#if open && !disabled}<div id={`${id}-options`} class="menu" role="listbox" aria-label={label}>
		{#each choices as item, index (item.id)}<button id={`${id}-${index}`} type="button" role="option" aria-selected={highlighted === index} onpointerdown={(event) => event.preventDefault()} onclick={() => choose(item)}>{item.name}<small>{item.roi_count?.toLocaleString() ?? '—'} ROIs · {item.asset_count?.toLocaleString() ?? '—'} assets</small></button>{/each}
		{#if canCreate}<button id={`${id}-${choices.length}`} type="button" role="option" aria-selected={highlighted === choices.length} onpointerdown={(event) => event.preventDefault()} onclick={() => void create()} disabled={busy}>Create “{value.trim()}”</button>{/if}
		{#if !optionCount}<span class="empty">{value ? 'No matching collections' : 'Type a collection name'}</span>{/if}
	</div>{/if}
	{#if error}<small role="alert">{error}</small>{/if}
</div>
<style>
	.collection-picker{position:relative;min-width:0}.collection-picker input{width:100%;min-width:0}.menu{position:absolute;z-index:20;left:0;right:0;max-height:14rem;overflow:auto;border:1px solid var(--wb-divider-strong);background:var(--wb-surface);box-shadow:0 4px 12px #0002}.menu button{display:grid;gap:.15rem;width:100%;text-align:left;border:0;border-bottom:1px solid var(--wb-divider);background:transparent;padding:.35rem .45rem}.menu button[aria-selected=true]{background:var(--wb-focused-bg)}.menu small,.empty{color:var(--wb-text-secondary)}.empty{display:block;padding:.4rem}
</style>
