<script lang="ts">
	import type { PelagiaClient } from '@pelagia/api-client';
	import { galleryImage } from './thumbnailPool';

	let { observationId, client, signal, inverted = false, size }: {
		observationId: string;
		client: PelagiaClient | null;
		signal: AbortSignal;
		inverted?: boolean;
		size: number;
	} = $props();
	let host = $state<HTMLElement>();
	let visible = $state(false);
	let imageUrl = $state<string | null>(null);
	let failed = $state(false);

	$effect(() => {
		if (!host) return;
		const observer = new IntersectionObserver((entries) => {
			visible = entries.some((entry) => entry.isIntersecting);
		}, { rootMargin: '240px' });
		observer.observe(host);
		return () => observer.disconnect();
	});

	$effect(() => {
		imageUrl = null;
		failed = false;
		if (!visible || !client) return;
		const controller = new AbortController();
		const request = AbortSignal.any([signal, controller.signal]);
		let url: string | undefined;
		void galleryImage(client, observationId, false, request).then((blob) => {
			if (!request.aborted) { url = URL.createObjectURL(blob); imageUrl = url; }
		}).catch(() => { if (!request.aborted) failed = true; });
		return () => { controller.abort(); if (url) URL.revokeObjectURL(url); };
	});
</script>

<span bind:this={host} class="thumbnail" style:width={`${size}px`} style:height={`${size}px`}>
	{#if imageUrl}<img src={imageUrl} alt="" decoding="async" style:filter={inverted ? 'invert(1)' : undefined} />
	{:else if failed}<span class="unavailable" title="ROI preview unavailable">—</span>
	{:else}<span class="skeleton" aria-hidden="true"></span>{/if}
</span>

<style>
	.thumbnail { display: block; position: relative; overflow: hidden; border: 1px solid var(--wb-divider-strong); background: var(--wb-stage); }
	img, .skeleton, .unavailable { display: block; width: 100%; height: 100%; object-fit: contain; }
	.skeleton { background: var(--wb-surface-subtle); }
	.unavailable { display: grid; place-items: center; color: var(--wb-text-secondary); background: var(--wb-surface-subtle); }
</style>
