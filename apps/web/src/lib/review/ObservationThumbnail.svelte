<script lang="ts">
	import { onDestroy } from 'svelte';
	import type { PelagiaClient } from '@pelagia/api-client';
	import { queueThumbnail } from './thumbnailPool';

	let {
		observationId,
		area,
		client,
		signal,
		selected = false,
		inverted = false,
		onselect,
	}: {
		observationId: string;
		area: number | null;
		client: PelagiaClient | null;
		signal: AbortSignal;
		selected?: boolean;
		inverted?: boolean;
		onselect: () => void;
	} = $props();

	let host = $state<HTMLElement>();
	let visible = $state(false);
	let imageUrl = $state<string | null>(null);
	let failed = $state(false);

	$effect(() => {
		if (!host) return;
		const observer = new IntersectionObserver(
			(entries) => { visible = entries.some((entry) => entry.isIntersecting); },
			{ rootMargin: '280px' },
		);
		observer.observe(host);
		return () => observer.disconnect();
	});

	$effect(() => {
		if (!visible) {
			if (imageUrl) URL.revokeObjectURL(imageUrl);
			imageUrl = null;
			failed = false;
			return;
		}
		if (!client || imageUrl || failed) return;
		const controller = new AbortController();
		const requestSignal = AbortSignal.any([signal, controller.signal]);
		void queueThumbnail(requestSignal, () => client.observationThumbnail(observationId, requestSignal))
			.then((blob) => {
				if (!requestSignal.aborted) imageUrl = URL.createObjectURL(blob);
			})
			.catch(() => {
				if (!requestSignal.aborted) failed = true;
			});
		return () => controller.abort();
	});

	onDestroy(() => { if (imageUrl) URL.revokeObjectURL(imageUrl); });
</script>

<button bind:this={host} class:selected type="button" aria-pressed={selected} aria-label={`Open ROI tile ${observationId}`} onclick={onselect}>
	<span class="image-stage">
		{#if imageUrl}
			<img src={imageUrl} alt={`ROI ${observationId}`} style:filter={inverted ? 'invert(1)' : undefined} />
		{:else if failed}
			<span class="unavailable">Preview unavailable</span>
		{:else}
			<span class="skeleton" aria-hidden="true"></span>
		{/if}
	</span>
	<span class="caption">ROI {observationId.slice(-8)}{#if area !== null}<small>{area.toLocaleString(undefined, { maximumFractionDigits: 2 })} px²</small>{/if}</span>
</button>

<style>
	button { display: flex; flex-direction: column; min-width: 0; overflow: hidden; border: 1px solid var(--wb-divider-strong); border-radius: var(--wb-radius-control); background: var(--wb-surface); color: var(--wb-text); cursor: pointer; padding: 0; text-align: left; }
	button:hover, button.selected { border-color: var(--wb-accent, #5dc7d9); box-shadow: 0 0 0 2px var(--wb-accent-soft, rgb(93 199 217 / .18)); }
	.image-stage { display: block; width: 100%; aspect-ratio: 1; background: var(--wb-stage); }
	img { width: 100%; height: 100%; object-fit: contain; display: block; }
	.caption { display: grid; padding: .35rem .45rem; font-size: var(--wb-font-caption); }
	.caption small { font-size: var(--wb-font-caption); font-weight: 500; color: var(--wb-text-secondary); }
	.skeleton { display: block; width: 100%; height: 100%; background: linear-gradient(110deg, var(--wb-surface-subtle, #182431) 35%, var(--wb-surface-raised, #243444) 50%, var(--wb-surface-subtle, #182431) 65%); background-size: 220% 100%; animation: shimmer 1.4s infinite linear; }
	.unavailable { display: grid; place-items: center; width: 100%; height: 100%; padding: .5rem; color: var(--wb-text-muted, #89a0ae); font-size: .72rem; }
	@keyframes shimmer { to { background-position-x: -220%; } }
	@media (prefers-reduced-motion: reduce) { .skeleton { animation: none; } }
</style>
