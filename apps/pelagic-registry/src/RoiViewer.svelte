<script lang="ts">
  import RasterScaleBar from './RasterScaleBar.svelte';
  import { dialogFocus } from './dialogFocus';

  let { open, imageUrl, intrinsic, width, height, title, position, total, onclose, onprevious, onnext }: {
    open: boolean; imageUrl: string | null; intrinsic: boolean; width?: number | null; height?: number | null; title: string; position: number;
    total: number; onclose: () => void; onprevious: () => void; onnext: () => void;
  } = $props();
  let zoom = $state(1);
  let fit = $state(true);
  let panX = $state(0);
  let panY = $state(0);
  let lastPointer = $state<{ x: number; y: number } | null>(null);
  let rasterWidth = $state(0);
  let deviceRatio = $state(window.devicePixelRatio || 1);

  $effect(() => { if (open) reset(true); });
  $effect(() => { void imageUrl; rasterWidth = 0; });

  function reset(toFit: boolean) {
    fit = toFit; zoom = 1; panX = 0; panY = 0;
  }

  function wheel(event: WheelEvent) {
    event.preventDefault();
    fit = false;
    zoom = Math.max(0.1, Math.min(10, zoom * (event.deltaY < 0 ? 1.12 : 0.88)));
  }

  function pointerDown(event: PointerEvent) {
    if (event.button !== 0) return;
    lastPointer = { x: event.clientX, y: event.clientY };
    (event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
  }

  function pointerMove(event: PointerEvent) {
    if (!lastPointer) return;
    panX += event.clientX - lastPointer.x;
    panY += event.clientY - lastPointer.y;
    lastPointer = { x: event.clientX, y: event.clientY };
  }

  function navigate(event: KeyboardEvent) {
    if (event.target instanceof HTMLInputElement) return;
    if (event.key === 'ArrowLeft') { event.preventDefault(); onprevious(); }
    if (event.key === 'ArrowRight') { event.preventDefault(); onnext(); }
  }
</script>

<svelte:window onresize={() => deviceRatio = window.devicePixelRatio || 1} />
{#if open}
  <div class="viewer-backdrop" role="presentation" onclick={onclose}>
    <div class="roi-viewer" role="dialog" aria-modal="true" aria-label="ROI viewer"
      use:dialogFocus={onclose} onclick={(event) => event.stopPropagation()} onkeydown={navigate} tabindex="-1">
      <header>
        <div><strong>{title}</strong> <small>{position} of {total}</small></div>
        <div class="button-row">
          <button class:active={fit} aria-pressed={fit} onclick={() => reset(true)}>Fit</button>
          <button onclick={() => reset(false)}>Original pixels</button>
          <button onclick={onclose}>Close</button>
        </div>
      </header>
      <div class="viewer-stage" role="application" aria-label="ROI image stage" onwheel={wheel}
        onpointerdown={pointerDown} onpointermove={pointerMove} onlostpointercapture={() => lastPointer = null}>
        {#if imageUrl}
          <img class="roi-intensity" src={imageUrl} alt={title} class:fit draggable="false"
            onload={(event) => rasterWidth = (event.currentTarget as HTMLImageElement).naturalWidth}
            style:width={!fit && rasterWidth ? `${rasterWidth / deviceRatio}px` : null}
            style:transform={`translate(${panX}px,${panY}px) scale(${fit ? 1 : zoom})`} />
          <RasterScaleBar {width} {height} pixelScale={fit || !width || !rasterWidth ? undefined : rasterWidth * zoom / (width * deviceRatio)} />
        {:else}<p>Preview unavailable.</p>{/if}
      </div>
      <footer>
        <button onclick={onprevious} disabled={position <= 1}>Previous</button>
        <label>Scale <input aria-label="Viewer scale" type="range" min="0.1" max="10" step="0.1" bind:value={zoom} oninput={() => fit = false} /></label>
        <span>{fit ? 'Fit display' : `${zoom.toFixed(1)}×`} · {intrinsic ? 'ROI pixel grid' : 'Preview grid'}</span>
        <button onclick={onnext} disabled={position >= total}>Next</button>
      </footer>
    </div>
  </div>
{/if}
