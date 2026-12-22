<script lang="ts">
  let { open, imageUrl, intrinsic, title, position, total, onclose, onprevious, onnext }: { open: boolean; imageUrl: string | null; intrinsic: boolean; title: string; position: number; total: number; onclose: () => void; onprevious: () => void; onnext: () => void } = $props();
  let dialog: HTMLDivElement | undefined = $state();
  $effect(() => { if (open && dialog) { const previous = document.activeElement; dialog.focus(); return () => { if (previous instanceof HTMLElement) previous.focus(); }; } });
  let zoom = $state(1);
  let fit = $state(true);
  let panX = $state(0);
  let panY = $state(0);
  let dragging = $state(false);
  let lastX = $state(0);
  let lastY = $state(0);
  function reset() { zoom = 1; fit = true; panX = 0; panY = 0; }
  function wheel(event: WheelEvent) { event.preventDefault(); fit = false; zoom = Math.max(.25, Math.min(8, zoom * (event.deltaY < 0 ? 1.12 : .88))); }
  function pointerDown(event: PointerEvent) { dragging = true; lastX = event.clientX; lastY = event.clientY; (event.currentTarget as HTMLElement).setPointerCapture(event.pointerId); }
  function pointerMove(event: PointerEvent) { if (!dragging) return; panX += event.clientX - lastX; panY += event.clientY - lastY; lastX = event.clientX; lastY = event.clientY; }
</script>

{#if open}<div class="viewer-backdrop" role="presentation" onclick={onclose}><div class="roi-viewer" bind:this={dialog} role="dialog" aria-modal="true" aria-label="ROI viewer" onclick={(event) => event.stopPropagation()} onkeydown={(event) => { if (event.key === 'Escape') onclose(); if (event.key === 'ArrowLeft') onprevious(); if (event.key === 'ArrowRight') onnext(); }} tabindex="-1"><header><div><strong>{title}</strong><small>{position} of {total}</small></div><div><button onclick={() => { fit = true; zoom = 1; }}>Fit</button><button onclick={() => { fit = false; zoom = 1; }}>1:1 display</button><button onclick={reset}>Reset</button><button onclick={onclose}>Close</button></div></header><div class="viewer-stage" role="application" aria-label="ROI image stage" onwheel={wheel} onpointerdown={pointerDown} onpointermove={pointerMove} onpointerup={() => dragging = false}>{#if imageUrl}<img src={imageUrl} alt={title} class:fit style={`transform:translate(${panX}px,${panY}px) scale(${zoom})`} />{:else}<p>Preview unavailable.</p>{/if}</div><footer><button onclick={onprevious} disabled={position <= 1}>Previous</button><span>{fit ? 'Fit display' : `${Math.round(zoom * 100)}% display scale`} · {intrinsic ? 'ROI pixel grid' : 'Preview grid'}</span><button onclick={onnext} disabled={position >= total}>Next</button></footer></div></div>{/if}
