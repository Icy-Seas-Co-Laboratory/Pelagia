<script lang="ts">
	import { PelagiaApiError, type PelagiaClient } from '@pelagia/api-client';
	import CollectionPicker, { type CollectionChoice } from './CollectionPicker.svelte';
	import CollectionChips from './CollectionChips.svelte';
	let { client, signal, observationId, editable = false, onchanged = () => {} }: { client: PelagiaClient | null; signal: AbortSignal; observationId: string; editable?: boolean; onchanged?: () => void } = $props();
	let collections = $state<CollectionChoice[]>([]), busy = $state(false), loading = $state(false), error = $state(''), draft = $state('');
	$effect(() => {
		const source = client, id = observationId;
		collections = []; error = ''; draft = ''; busy = false;
		if (!source || !id) return;
		const request = new AbortController(), combined = AbortSignal.any([signal, request.signal]); loading = true;
		void source.request<{ collections: CollectionChoice[] }>(`/v2/observations/${id}/collections`, { signal: combined })
			.then((result) => { if (!combined.aborted) collections = result.collections; })
			.catch((reason) => { if (!combined.aborted) error = reason instanceof Error ? reason.message : 'Collections unavailable.'; })
			.finally(() => { if (!combined.aborted) loading = false; });
		return () => request.abort();
	});
	async function change(collectionId: string, action: 'add' | 'remove') {
		const source = client, id = observationId;
		if (!source || busy || loading || !editable) return;
		busy = true; error = '';
		try {
			const result = await source.request<{ collections: CollectionChoice[] }>(`/v2/observations/${id}/collections?collection_id=${encodeURIComponent(collectionId)}`, { method: 'PUT', signal, body: JSON.stringify({ action, expected_collection_ids: collections.map((item) => item.id) }) });
			if (!signal.aborted && id === observationId && source === client) { collections = result.collections; draft = ''; onchanged(); }
		} catch (reason) {
			if (!signal.aborted && id === observationId && source === client) {
				if (reason instanceof PelagiaApiError && reason.status === 409) {
					const current = await source.request<{ collections: CollectionChoice[] }>(`/v2/observations/${id}/collections`, { signal }).catch(() => null);
					if (current && id === observationId && source === client) collections = current.collections;
					error = 'Collection membership changed. Review the refreshed chips before trying again.';
				} else error = reason instanceof Error ? reason.message : 'Collection change failed.';
			}
		} finally { if (id === observationId && source === client) busy = false; }
	}
</script>
<section class="observation-collections" aria-label="ROI collections" aria-busy={loading || busy}>
	<h3>Collections</h3><CollectionChips {collections} editable={editable && !loading && !busy} onremove={(id) => void change(id, 'remove')} />
	{#if editable}<CollectionPicker {client} {signal} bind:value={draft} disabled={loading || busy} excludedIds={collections.map((item) => item.id)} label="Add ROI to collection" onselect={(item) => void change(item.id, 'add')} />{/if}
	{#if error}<p role="alert">{error}</p>{/if}
</section>
<style>.observation-collections{display:grid;gap:.4rem;border-top:1px solid var(--wb-divider);padding-top:.6rem;margin-top:.6rem;font-size:var(--wb-font-caption)}h3,p{margin:0}h3{font-size:var(--wb-font-small)}p{color:var(--wb-bad)}</style>
