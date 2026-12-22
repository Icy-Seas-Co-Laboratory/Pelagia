<script lang="ts">
  import { onMount } from 'svelte';

  let { width, height, pixelScale }: {
    width?: number | null;
    height?: number | null;
    pixelScale?: number;
  } = $props();

  let bar: HTMLElement;
  let boxWidth = $state(0);
  let boxHeight = $state(0);
  onMount(() => {
    const parent = bar.parentElement;
    if (!parent) return;
    const observer = new ResizeObserver(([entry]) => {
      boxWidth = entry.contentRect.width;
      boxHeight = entry.contentRect.height;
    });
    observer.observe(parent);
    return () => observer.disconnect();
  });

  const ratio = $derived(width && height ? (pixelScale ?? Math.min(boxWidth / width, boxHeight / height)) : 0);
  const sourcePixels = $derived.by(() => {
    if (!width || !ratio || boxWidth < 9 || boxHeight < 9) return 0;
    const limit = Math.min(width * 0.75, 65 / ratio, (boxWidth - 6) / ratio);
    if (limit < 1) return 0;
    const power = 10 ** Math.floor(Math.log10(limit));
    return (limit / power >= 5 ? 5 : limit / power >= 2 ? 2 : 1) * power;
  });
</script>

<span class="raster-scale" bind:this={bar} data-pixels={sourcePixels} title={sourcePixels ? `${sourcePixels} source pixels` : undefined}>
  {#if sourcePixels}
    <span class="raster-scale-mark" style:width={`${sourcePixels * ratio}px`}></span>
    {#if boxWidth >= 24 && boxHeight >= 15}<span>{sourcePixels} px</span>{/if}
  {/if}
</span>

<style>
  .raster-scale { position:absolute; z-index:1; right:4px; bottom:4px; display:grid; justify-items:end; gap:2px; pointer-events:none; color:#fff; font:600 9px/1.05 ui-sans-serif,system-ui,sans-serif; text-shadow:0 1px 2px #000,0 0 4px #000; }
  .raster-scale-mark { display:block; height:4px; border:1px solid white; border-top:0; filter:drop-shadow(0 0 1px #000); }
</style>
