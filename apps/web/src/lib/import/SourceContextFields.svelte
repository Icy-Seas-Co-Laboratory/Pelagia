<script lang="ts">
	import { getWorkspace } from '#lib/workspace.svelte';
	import type { SourceContext } from './selection';

	let { value = $bindable<SourceContext>(), disabled = false, sourceFactsEditable = true, collectionsEditable = true, requireExplicitAxis = false, onchange = () => {} }: { value: SourceContext; disabled?: boolean; sourceFactsEditable?: boolean; collectionsEditable?: boolean; requireExplicitAxis?: boolean; onchange?: (value: SourceContext) => void } = $props();
	const workspace = getWorkspace();
	const collectionsId = $props.id();
	let collectionText = $state('');
	let suggestions = $state<string[]>([]);
	let loadedFor = '';

	function normalizeCollections(text: string): string[] | null {
		const values = [...new Set(text.split(',').map((entry) => entry.trim()).filter(Boolean))];
		return values.length ? values : null;
	}
	function setValue(next: SourceContext): void { value = next; onchange(next); }
	function updateCollections(): void {
		const collections = normalizeCollections(collectionText);
		loadedFor = JSON.stringify(collections ?? []);
		setValue({ ...value, collections });
	}
	function updateScan(mode: SourceContext['scan_mode']): void {
		setValue({ ...value, scan_mode: mode, line_scan_axis: mode === 'line_scan' ? (value.line_scan_axis ?? (requireExplicitAxis ? null : 'y')) : null });
	}
	$effect(() => {
		const expected = JSON.stringify(value.collections ?? []);
		if (expected !== loadedFor) { collectionText = (value.collections ?? []).join(', '); loadedFor = expected; }
	});
	$effect(() => {
		const client = workspace.client;
		const signal = workspace.signal;
		if (!client) { suggestions = []; return; }
		void client.request<{ collections: Array<{ collection: string }> }>('/collections?limit=100', { signal })
			.then((reply) => { if (!signal.aborted) suggestions = reply.collections.map((row) => row.collection); })
			.catch(() => { if (!signal.aborted) suggestions = []; });
	});
</script>

<fieldset class="source-context">
	<legend>Registration details</legend>
	<label>Collections <input aria-label="Collections" disabled={disabled || !collectionsEditable} list={collectionsId} bind:value={collectionText} oninput={(event) => { collectionText = event.currentTarget.value; updateCollections(); }} placeholder="Optional, comma-separated" /><small>{collectionsEditable ? 'Optional source grouping.' : 'Preserved from the original registration during acquisition-fact correction.'}</small></label>
	<datalist id={collectionsId}>{#each suggestions as collection}<option value={collection}></option>{/each}</datalist>
	<label>Scan type <select aria-label="Scan type" required disabled={disabled || !sourceFactsEditable} value={value.scan_mode ?? ''} onchange={(event) => updateScan((event.currentTarget.value || null) as SourceContext['scan_mode'])}><option value="" disabled>Select scan type</option><option value="area_scan">Area scan</option><option value="line_scan">Line scan</option></select></label>
	{#if value.scan_mode === 'line_scan'}<label>Line scan axis <select aria-label="Line scan axis" disabled={disabled || !sourceFactsEditable} required={requireExplicitAxis} value={value.line_scan_axis ?? ''} onchange={(event) => setValue({ ...value, line_scan_axis: event.currentTarget.value as 'x' | 'y' })}><option value="" disabled>Select axis</option><option value="x">x</option><option value="y">y</option></select></label>{/if}
	<label>Acquisition field polarity <select aria-label="Source polarity" required disabled={disabled || !sourceFactsEditable} value={value.source_foreground_polarity ?? ''} onchange={(event) => setValue({ ...value, source_foreground_polarity: (event.currentTarget.value || null) as SourceContext['source_foreground_polarity'] })}><option value="" disabled>Select polarity</option><option value="dark">Light-field (light background · invert)</option><option value="bright">Dark-field (dark background · keep)</option></select></label>
</fieldset>

<style>
	.source-context { display: grid; min-width: 0; gap: .6rem; margin: 1rem 0; padding: .65rem; border: 1px solid var(--wb-divider); }.source-context label { display: grid; gap: .25rem; }.source-context input, .source-context select { width: 100%; min-width: 0; }.source-context small { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }
</style>
