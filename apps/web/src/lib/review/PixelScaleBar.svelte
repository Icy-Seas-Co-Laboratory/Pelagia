<script lang="ts">
	let { sourceWidth, sourceHeight }: { sourceWidth?: number | null; sourceHeight?: number | null } = $props();
	let layer = $state<HTMLSpanElement>();
	let stageWidth = $state(0), stageHeight = $state(0);
	$effect(() => {
		if (!layer) return;
		const observer = new ResizeObserver(([entry]) => {
			stageWidth = entry.contentRect.width; stageHeight = entry.contentRect.height;
		});
		observer.observe(layer);
		return () => observer.disconnect();
	});

	const bar = $derived.by(() => {
		if (typeof sourceWidth !== 'number' || typeof sourceHeight !== 'number' || !Number.isFinite(sourceWidth) || !Number.isFinite(sourceHeight) || sourceWidth <= 0 || sourceHeight <= 0 || sourceWidth > 20_000 || sourceHeight > 20_000) return null;
		const pixels = [1000, 500, 100, 50, 10].find((length) => length <= sourceWidth * .9 && length / sourceWidth <= .48)
			?? [10, 50, 100, 500, 1000].find((length) => length <= sourceWidth);
		if (!pixels) return null;
		if (!stageWidth || !stageHeight) return null;
		// Inspector height constraints and resized panes need not remain square.
		// Project through the actual contained source rectangle, not the proxy.
		const scale = Math.min(stageWidth / sourceWidth, stageHeight / sourceHeight);
		const boxWidth = sourceWidth * scale / stageWidth;
		const boxHeight = sourceHeight * scale / stageHeight;
		return { pixels, width: pixels / sourceWidth * boxWidth * 100, left: (1 - boxWidth) / 2 * 100, bottom: (1 - boxHeight) / 2 * 100 };
	});
</script>

<span class="scale-layer" bind:this={layer}>{#if bar}<span class="scale-bar" aria-label={`${bar.pixels} pixels`} style={`--scale-bar-width:${bar.width}%;--scale-bar-left:${bar.left}%;--scale-bar-bottom:${bar.bottom}%;`}><i></i><small>{bar.pixels.toLocaleString()} px</small></span>{/if}</span>

<style>
	.scale-layer { position: absolute; inset: 0; pointer-events: none; }
	.scale-bar { position: absolute; left: var(--scale-bar-left); bottom: var(--scale-bar-bottom); width: var(--scale-bar-width); min-width: 1px; height: 1.5rem; pointer-events: none; color: #fff; filter: drop-shadow(0 1px 1px #000); }.scale-bar i { position: absolute; left: 0; bottom: .2rem; width: 100%; border-top: 3px solid currentColor; }.scale-bar small { position: absolute; left: 0; bottom: .42rem; font-size: .62rem; font-weight: 700; white-space: nowrap; }
</style>
