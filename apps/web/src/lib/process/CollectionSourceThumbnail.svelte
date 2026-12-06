<script lang="ts">
	import AssetSourceThumbnail from './AssetSourceThumbnail.svelte';
	import type { PelagiaClient } from '@pelagia/api-client';

	type LogicalFrame = { asset_id: string; asset_filename: string; frame_index: number };
	let { collectionId, client, signal, offset = 0, size = 152, maxEdge = 256, alt = '' }: {
		collectionId: string; client: PelagiaClient | null; signal: AbortSignal; offset?: number;
		size?: number; maxEdge?: number; alt?: string;
	} = $props();
	let host = $state<HTMLElement>();
	let visible = $state(false);
	let frame = $state<LogicalFrame | null>(null);
	let unavailable = $state(false);

	$effect(() => {
		if (!host) return;
		const observer = new IntersectionObserver((entries) => visible = entries.some((entry) => entry.isIntersecting), { rootMargin: '280px' });
		observer.observe(host);
		return () => observer.disconnect();
	});
	$effect(() => {
		frame = null; unavailable = false;
		if (!visible || !client) return;
		const controller = new AbortController();
		const requestSignal = AbortSignal.any([signal, controller.signal]);
		void client.request<{ frames: LogicalFrame[] }>(`/v2/media-browser/collections/${encodeURIComponent(collectionId)}/frames?offset=${Math.max(0, Math.round(offset))}&limit=1`, { signal: requestSignal })
			.then((result) => { if (!requestSignal.aborted) { frame = result.frames[0] ?? null; unavailable = !frame; } })
			.catch(() => { if (!requestSignal.aborted) unavailable = true; });
		return () => controller.abort();
	});
</script>

<span bind:this={host} class="collection-thumb" style:width={`${size}px`} style:height={`${size}px`}>
	{#if frame}<AssetSourceThumbnail assetId={frame.asset_id} frameIndex={frame.frame_index} {client} {signal} {size} {maxEdge} {alt} />
	{:else if unavailable}<span title="Source frame unavailable">—</span>
	{:else}<i aria-hidden="true"></i>{/if}
</span>

<style>
	.collection-thumb { display: grid; place-items: center; overflow: hidden; border: 1px solid var(--wb-divider-strong); background: var(--wb-stage); }
	.collection-thumb :global(.asset-thumb) { border: 0; }
	.collection-thumb i { width: 30%; height: 1px; background: var(--wb-text-secondary); opacity: .6; }
</style>
