<script lang="ts">
  import { onMount } from 'svelte';

  type Workspace = Record<string, unknown>;
  let { workspace, saving = false, onclose, onsave }: { workspace: Workspace; saving?: boolean; onclose: () => void; onsave: (pngBase64: string, notes: string) => void } = $props();

  let canvas = $state<HTMLCanvasElement>();
  let image = $state<HTMLImageElement>();
  let overlay = $state<HTMLCanvasElement>();
  let mask = $state<Uint8Array>(new Uint8Array());
  let history = $state<Uint8Array[]>([]);
  let brush = $state(8);
  let erase = $state(false);
  let drawing = $state(false);
  let notes = $state('');
  let sourceWidth = $state(0);
  let sourceHeight = $state(0);
  let ready = $state(false);
  let initializationError = $state('');
  let candidateVisible = $state(false);
  let truthVisible = $state(true);
  const editable = $derived(ready && workspace.editable === true);
  $effect(() => { if (overlay) overlay.style.visibility = truthVisible ? 'visible' : 'hidden'; });

  onMount(() => { initialize().catch((reason: Error) => initializationError = reason.message); });

  async function initialize(): Promise<void> {
    const raster = await loadImage(String(workspace.image_data_url ?? ''));
    image = raster;
    sourceWidth = Number(workspace.width ?? raster.naturalWidth);
    sourceHeight = Number(workspace.height ?? raster.naturalHeight);
    if (sourceWidth !== raster.naturalWidth || sourceHeight !== raster.naturalHeight) {
      throw new Error('ROI image does not match its pixel grid.');
    }
    mask = new Uint8Array(sourceWidth * sourceHeight);
    await drawImage();
    if (workspace.truth_data_url) await loadMask(String(workspace.truth_data_url));
    redraw();
    ready = true;
  }

  function loadImage(source: string): Promise<HTMLImageElement> {
    return new Promise((resolve, reject) => { const element = new Image(); element.onload = () => resolve(element); element.onerror = () => reject(new Error('Unable to decode mask workspace image.')); element.src = source; });
  }

  async function drawImage(): Promise<void> {
    if (!canvas || !image || !sourceWidth || !sourceHeight) return;
    canvas.width = sourceWidth; canvas.height = sourceHeight;
    canvas.getContext('2d', { alpha: false })?.drawImage(image, 0, 0, sourceWidth, sourceHeight);
  }

  async function loadMask(source: string): Promise<void> {
    const raster = await loadImage(source); const probe = document.createElement('canvas'); probe.width = sourceWidth; probe.height = sourceHeight;
    const context = probe.getContext('2d', { willReadFrequently: true }); if (!context) return;
    context.drawImage(raster, 0, 0, sourceWidth, sourceHeight); const data = context.getImageData(0, 0, sourceWidth, sourceHeight).data;
    mask = Uint8Array.from(mask, (_, index) => data[index * 4 + 3] > 0 && (data[index * 4] > 0 || data[index * 4 + 1] > 0 || data[index * 4 + 2] > 0) ? 1 : 0);
  }

  async function initializeCandidate(): Promise<void> {
    const source = String(workspace.candidate_data_url ?? ''); if (!source || !editable) return;
    remember(); await loadMask(source); truthVisible = true; redraw();
  }

  function redraw(): void {
    if (!overlay || !sourceWidth || !sourceHeight) return;
    overlay.width = sourceWidth; overlay.height = sourceHeight;
    const context = overlay.getContext('2d'); if (!context) return;
    const pixels = context.createImageData(sourceWidth, sourceHeight);
    for (let index = 0; index < mask.length; index += 1) { if (!mask[index]) continue; const offset = index * 4; pixels.data[offset] = 41; pixels.data[offset + 1] = 204; pixels.data[offset + 2] = 188; pixels.data[offset + 3] = 135; }
    context.putImageData(pixels, 0, 0);
  }

  function point(event: PointerEvent): { x: number; y: number } | null {
    if (!overlay) return null; const bounds = overlay.getBoundingClientRect();
    const x = Math.floor((event.clientX - bounds.left) * sourceWidth / bounds.width); const y = Math.floor((event.clientY - bounds.top) * sourceHeight / bounds.height);
    return x >= 0 && y >= 0 && x < sourceWidth && y < sourceHeight ? { x, y } : null;
  }

  function paint(event: PointerEvent): void {
    if (!drawing || !editable) return; const center = point(event); if (!center) return;
    const radius = brush; for (let y = Math.max(0, center.y - radius); y <= Math.min(sourceHeight - 1, center.y + radius); y += 1) for (let x = Math.max(0, center.x - radius); x <= Math.min(sourceWidth - 1, center.x + radius); x += 1) if ((x - center.x) ** 2 + (y - center.y) ** 2 <= radius ** 2) mask[y * sourceWidth + x] = erase ? 0 : 1;
    redraw();
  }

  function remember(): void {
    const limit = Math.max(1, Math.min(30, Math.floor((24 * 1024 * 1024) / mask.length)));
    history = [...history.slice(Math.max(0, history.length - limit + 1)), mask.slice()];
  }

  function start(event: PointerEvent): void { if (!editable || !truthVisible) return; remember(); drawing = true; overlay?.setPointerCapture(event.pointerId); paint(event); }
  function undo(): void { const previous = history.at(-1); if (!previous) return; mask = previous; history = history.slice(0, -1); redraw(); }
  function binaryPng(): string {
    const output = document.createElement('canvas'); output.width = sourceWidth; output.height = sourceHeight; const context = output.getContext('2d'); if (!context) throw new Error('Unable to encode the mask.');
    const pixels = context.createImageData(sourceWidth, sourceHeight); for (let index = 0; index < mask.length; index += 1) { const value = mask[index] ? 255 : 0; const offset = index * 4; pixels.data[offset] = value; pixels.data[offset + 1] = value; pixels.data[offset + 2] = value; pixels.data[offset + 3] = 255; }
    context.putImageData(pixels, 0, 0); return output.toDataURL('image/png').split(',', 2)[1] ?? '';
  }
</script>

<section class="mask-editor" aria-label="Mask editor">
  <header><div><strong>Mask editor</strong><small>{sourceWidth} × {sourceHeight} intrinsic pixels</small></div><div><button onclick={onclose}>Close</button></div></header>
  <div class="toolbar"><button class:active={!erase} onclick={() => erase = false} disabled={!editable}>Brush</button><button class:active={erase} onclick={() => erase = true} disabled={!editable}>Erase</button><label>Brush <input type="range" min="1" max="64" bind:value={brush} disabled={!editable} /> {brush}px</label><button onclick={undo} disabled={!editable || !history.length}>Undo</button><label><input type="checkbox" bind:checked={truthVisible} /> Truth overlay</label>{#if workspace.candidate_data_url}<label><input type="checkbox" bind:checked={candidateVisible} /> Candidate overlay</label><button onclick={() => initializeCandidate().catch((reason: Error) => initializationError = reason.message)} disabled={!editable}>Initialize from candidate</button>{/if}</div>
  <div class="stage"><canvas class="roi-intensity" bind:this={canvas}></canvas>{#if candidateVisible && workspace.candidate_data_url}<img class="candidate-layer" src={String(workspace.candidate_data_url)} alt="Candidate mask overlay" />{/if}<canvas bind:this={overlay} class="overlay" onpointerdown={start} onpointermove={paint} onpointerup={() => drawing = false} onpointercancel={() => drawing = false}></canvas></div>
  {#if initializationError}<div role="alert">{initializationError}</div>{/if}
  <label class="notes">Notes<textarea bind:value={notes} disabled={!editable} placeholder="Describe this mask revision"></textarea></label>
  <footer><span>{editable ? 'Manual edits are saved as a new binary mask revision.' : 'This workspace is read-only.'}</span><button class="primary" onclick={() => onsave(binaryPng(), notes)} disabled={!editable || saving}>{saving ? 'Saving…' : 'Save mask revision'}</button></footer>
</section>

<style>
  .mask-editor { display:grid; grid-template-rows:auto auto minmax(0,1fr) auto auto; height:100%; min-height:0; color:var(--text,#172529); background:var(--surface,#fff); }
  header,footer,.toolbar { display:flex; gap:8px; justify-content:space-between; align-items:center; padding:9px; border-bottom:1px solid var(--line,#c7d4d4); } footer { border-top:1px solid var(--line,#c7d4d4); border-bottom:0; font-size:12px; color:var(--muted,#65777a); } header small { display:block; color:var(--muted,#65777a); font-size:11px; } .toolbar { justify-content:flex-start; flex-wrap:wrap; font-size:12px; } button { border:1px solid var(--line,#c7d4d4); border-radius:4px; padding:5px 8px; background:var(--surface,#fff); color:inherit; } button.active,.primary { background:var(--accent,#087980); color:#fff; border-color:var(--accent,#087980); } button:disabled { opacity:.5; } .stage { min-height:0; overflow:auto; position:relative; display:grid; place-items:center; background:#10191c; } canvas { grid-area:1 / 1; image-rendering:pixelated; max-width:none; } .candidate-layer { grid-area:1 / 1; pointer-events:none; image-rendering:pixelated; opacity:.45; mix-blend-mode:screen; } .overlay { touch-action:none; cursor:crosshair; } .notes { display:grid; gap:4px; padding:9px; font-size:12px; } textarea { min-height:50px; resize:vertical; } input { vertical-align:middle; }
</style>
