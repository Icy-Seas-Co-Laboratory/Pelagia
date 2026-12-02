<script lang="ts">
	import { onDestroy, onMount, untrack } from 'svelte';

	type ImageKind = 'roi' | 'mask';
	type Point = { x: number; y: number };
	type ViewPreset = 'fit' | 'actual';

	let {
		observationId,
		roiIndex,
		loadImage,
		onclose,
		previous,
		next,
		inverted = false,
		region,
	}: {
		observationId: string;
		roiIndex?: number | null;
		loadImage: (kind: ImageKind, signal: AbortSignal) => Promise<Blob>;
		onclose: () => void;
		previous?: () => void;
		next?: () => void;
		inverted?: boolean;
		region?: { x: number; y: number; width: number; height: number };
	} = $props();

	let dialog = $state<HTMLDialogElement>();
	let stage = $state<HTMLDivElement>();
	let image = $state<HTMLImageElement>();
	let imageUrl = $state<string | null>(null);
	let maskUrl = $state<string | null>(null);
	let original = $state<Blob | null>(null);
	let maskImage = $state<Blob | null>(null);
	let maskStatus = $state<string | null>(null);
	let downloadError = $state<string | null>(null);
	let loading = $state(true);
	let failure = $state<string | null>(null);
	let sourceWidth = $state(0);
	let sourceHeight = $state(0);
	let viewportWidth = $state(0);
	let viewportHeight = $state(0);
	let scale = $state(1);
	let offset = $state<Point>({ x: 0, y: 0 });
	// Keep the chosen preset separate from a temporary pan or zoom. Moving to an
	// adjacent ROI restores the last deliberate Fit/1:1 choice instead of
	// carrying a transform that only made sense for the previous crop.
	let selectedPreset = $state<ViewPreset>('fit');
	let transformMode = $state<ViewPreset | 'manual'>('fit');
	let pointer = $state<Point | null>(null);
	let drag = $state<{ pointerId: number; point: Point; offset: Point } | null>(null);
	let measureMode = $state(false);
	let measurement = $state<{ start: Point; end: Point } | null>(null);
	let drawingStart = $state<Point | null>(null);
	let maskVisible = $state(true);
	let maskOpacity = $state(0.42);
	let showScaleBar = $state(true);
	let showBounds = $state(true);
	let displayInverted = $state(false);
	let sourceAction = $state<HTMLElement | null>(null);
	let requestVersion = $state(0);

	const imageStyle = $derived(`width:${sourceWidth}px;height:${sourceHeight}px;transform:translate(${offset.x}px, ${offset.y}px) scale(${scale});`);
	const measurementLength = $derived(measurement ? Math.hypot(measurement.end.x - measurement.start.x, measurement.end.y - measurement.start.y) : 0);
	const sourceReadout = $derived(pointer ? `x ${pointer.x}, y ${pointer.y}` : 'Move over the image for source pixels');
	const scaleBar = $derived(scaleBarPixels(scale));

	onMount(() => {
		displayInverted = inverted;
		sourceAction = document.activeElement instanceof HTMLElement ? document.activeElement : null;
		dialog?.showModal();
		const observer = new ResizeObserver(() => {
			if (!stage) return;
			viewportWidth = stage.clientWidth;
			viewportHeight = stage.clientHeight;
			if (sourceWidth && sourceHeight && transformMode !== 'manual') applyTransform(transformMode);
		});
		if (stage) observer.observe(stage);
		return () => observer.disconnect();
	});

	onDestroy(() => {
		if (imageUrl) URL.revokeObjectURL(imageUrl);
		if (maskUrl) URL.revokeObjectURL(maskUrl);
	});

	$effect(() => {
		const identity = observationId;
		void requestVersion;
		const controller = new AbortController();
		untrack(() => {
			// Adjacent navigation starts at the last explicit preset. Manual
			// transforms are intentionally local to the image being inspected.
			transformMode = selectedPreset;
			loading = true;
			failure = null;
			downloadError = null;
			maskStatus = null;
			if (imageUrl) URL.revokeObjectURL(imageUrl);
			if (maskUrl) URL.revokeObjectURL(maskUrl);
			imageUrl = null;
			maskUrl = null;
			original = null;
			maskImage = null;
			sourceWidth = 0;
			sourceHeight = 0;
			pointer = null;
			drag = null;
			measurement = null;
			drawingStart = null;
			void loadAssets(identity, controller.signal);
		});
		return () => controller.abort();
	});

	async function loadAssets(identity: string, signal: AbortSignal) {
		try {
			const roi = await loadImage('roi', signal);
			if (signal.aborted || identity !== observationId) return;
			const nextUrl = URL.createObjectURL(roi);
			const dimensions = await imageDimensions(nextUrl).catch((error: unknown) => { URL.revokeObjectURL(nextUrl); throw error; });
			if (signal.aborted || identity !== observationId) { URL.revokeObjectURL(nextUrl); return; }
			sourceWidth = dimensions.width;
			sourceHeight = dimensions.height;
			original = roi;
			imageUrl = nextUrl;
			// The mask is optional. Its absence must not make the original unavailable.
			void loadImage('mask', signal).then(async (mask) => {
				if (signal.aborted || identity !== observationId) return;
				maskImage = mask;
				const nextMaskUrl = await transparentMask(mask, sourceWidth, sourceHeight);
				if (signal.aborted || identity !== observationId) {
					if (nextMaskUrl) URL.revokeObjectURL(nextMaskUrl);
					return;
				}
				if (!nextMaskUrl) {
					maskStatus = 'Mask overlay unavailable because its dimensions do not match this ROI or it exceeds the safe display limit.';
					return;
				}
				if (maskUrl) URL.revokeObjectURL(maskUrl);
				maskUrl = nextMaskUrl;
			}).catch(() => { if (!signal.aborted && identity === observationId) maskStatus = 'Mask unavailable.'; });
		} catch (error) {
			if (!signal.aborted && identity === observationId) failure = error instanceof Error ? error.message : 'Original image could not be loaded.';
		} finally {
			if (!signal.aborted && identity === observationId) loading = false;
		}
	}

	function imageLoaded() {
		if (!image) return;
		sourceWidth = image.naturalWidth;
		sourceHeight = image.naturalHeight;
		viewportWidth = stage?.clientWidth ?? 0;
		viewportHeight = stage?.clientHeight ?? 0;
		if (transformMode !== 'manual') applyTransform(transformMode);
	}

	function applyTransform(mode: ViewPreset) {
		if (!sourceWidth || !sourceHeight || !viewportWidth || !viewportHeight) return;
		if (mode === 'actual') {
			scale = 1;
			offset = { x: (viewportWidth - sourceWidth) / 2, y: (viewportHeight - sourceHeight) / 2 };
			return;
		}
		scale = Math.min(viewportWidth / sourceWidth, viewportHeight / sourceHeight) * 0.94;
		offset = { x: (viewportWidth - sourceWidth * scale) / 2, y: (viewportHeight - sourceHeight * scale) / 2 };
	}

	function selectPreset(preset: ViewPreset) {
		selectedPreset = preset;
		transformMode = preset;
		applyTransform(preset);
	}

	function zoomAt(multiplier: number, screenPoint = { x: viewportWidth / 2, y: viewportHeight / 2 }) {
		if (!imageUrl) return;
		const nextScale = clamp(scale * multiplier, 0.02, 32);
		const sourcePoint = { x: (screenPoint.x - offset.x) / scale, y: (screenPoint.y - offset.y) / scale };
		scale = nextScale;
		offset = { x: screenPoint.x - sourcePoint.x * scale, y: screenPoint.y - sourcePoint.y * scale };
		transformMode = 'manual';
	}

	function sourcePoint(event: PointerEvent | WheelEvent): Point | null {
		if (!stage || !sourceWidth || !sourceHeight) return null;
		const rect = stage.getBoundingClientRect();
		const x = Math.floor((event.clientX - rect.left - offset.x) / scale);
		const y = Math.floor((event.clientY - rect.top - offset.y) / scale);
		return x >= 0 && y >= 0 && x < sourceWidth && y < sourceHeight ? { x, y } : null;
	}

	function panStart(event: PointerEvent) {
		if (!imageUrl || !event.isPrimary || event.button !== 0) return;
		const point = sourcePoint(event);
		if (measureMode && point) {
			drawingStart = point;
			measurement = { start: point, end: point };
			stage?.setPointerCapture(event.pointerId);
			return;
		}
		drag = { pointerId: event.pointerId, point: { x: event.clientX, y: event.clientY }, offset: { ...offset } };
		stage?.setPointerCapture(event.pointerId);
	}

	function move(event: PointerEvent) {
		pointer = sourcePoint(event);
		if (drawingStart) {
			const point = sourcePoint(event);
			if (point) measurement = { start: drawingStart, end: point };
		}
		if (drag?.pointerId === event.pointerId) {
			offset = { x: drag.offset.x + event.clientX - drag.point.x, y: drag.offset.y + event.clientY - drag.point.y };
			transformMode = 'manual';
		}
	}

	function endPointer(event: PointerEvent) {
		if (drawingStart) drawingStart = null;
		if (drag?.pointerId === event.pointerId) drag = null;
		if (stage?.hasPointerCapture(event.pointerId)) stage.releasePointerCapture(event.pointerId);
	}

	function wheel(event: WheelEvent) {
		event.preventDefault();
		const rect = stage?.getBoundingClientRect();
		if (!rect) return;
		zoomAt(event.deltaY < 0 ? 1.12 : 1 / 1.12, { x: event.clientX - rect.left, y: event.clientY - rect.top });
	}

	function keyboard(event: KeyboardEvent) {
		const target = event.target;
		if (target instanceof HTMLInputElement || target instanceof HTMLSelectElement || target instanceof HTMLTextAreaElement || (target instanceof HTMLElement && target.isContentEditable)) return;
		if (event.key === 'Escape') { close(); return; }
		if (event.key === '+' || event.key === '=') { event.preventDefault(); zoomAt(1.2); }
		else if (event.key === '-') { event.preventDefault(); zoomAt(1 / 1.2); }
		else if (event.key === '0') { event.preventDefault(); selectPreset('fit'); }
		else if (event.key === '1') { event.preventDefault(); selectPreset('actual'); }
		else if (event.key.toLowerCase() === 'm') { event.preventDefault(); measureMode = !measureMode; }
		else if (event.key === 'ArrowLeft' && previous) { event.preventDefault(); previous(); }
		else if (event.key === 'ArrowRight' && next) { event.preventDefault(); next(); }
	}

	function close() {
		if (dialog?.open) dialog.close();
		else closeFinished();
	}

	function closeFinished() {
		onclose();
		queueMicrotask(() => sourceAction?.focus());
	}

	async function download(kind: ImageKind | 'annotated' | 'masked') {
		const id = observationId;
		downloadError = null;
		try {
			const blob = kind === 'roi' ? original : kind === 'mask' ? maskImage : await composeImage(kind);
			if (id !== observationId) return;
			if (!blob) throw new Error('Image unavailable');
			const anchor = document.createElement('a');
			anchor.href = URL.createObjectURL(blob);
			anchor.download = `pelagia-${safeName(id)}-${kind}.png`;
			anchor.click();
			setTimeout(() => URL.revokeObjectURL(anchor.href), 1_000);
		} catch {
			if (id === observationId) downloadError = 'Unable to prepare this image download.';
		}
	}

	async function composeImage(kind: 'annotated' | 'masked'): Promise<Blob | null> {
		if (!image?.complete || !sourceWidth || !sourceHeight) return null;
		const canvas = document.createElement('canvas');
		canvas.width = sourceWidth;
		canvas.height = sourceHeight;
		const context = canvas.getContext('2d');
		if (!context) return null;
		const bounds = showBounds ? region : undefined;
		const line = measurement;
		const includeMask = kind === 'masked' || maskVisible;
		const opacity = maskOpacity;
		context.drawImage(image, 0, 0);
		if (maskImage && includeMask && maskUrl) {
			const bitmap = kind === 'masked' ? await createImageBitmap(maskImage) : await createImageBitmap(await (await fetch(maskUrl)).blob());
			try {
				context.globalCompositeOperation = kind === 'masked' ? 'multiply' : 'source-over';
				context.globalAlpha = kind === 'masked' ? 1 : opacity;
				context.drawImage(bitmap, 0, 0);
			} finally { bitmap.close(); }
		}
		if (kind === 'annotated') {
			context.globalAlpha = 1;
			context.strokeStyle = '#ffbe3d';
			context.lineWidth = Math.max(1, Math.min(canvas.width, canvas.height) / 256);
			if (bounds) context.strokeRect(bounds.x, bounds.y, bounds.width, bounds.height);
			if (line) {
				context.beginPath();
				context.moveTo(line.start.x, line.start.y);
				context.lineTo(line.end.x, line.end.y);
				context.stroke();
			}
		}
		return new Promise((resolve) => canvas.toBlob(resolve, 'image/png'));
	}

	function scaleBarPixels(currentScale: number) {
		if (!currentScale) return { source: 0, screen: 0 };
		const target = clamp(Math.min(120, Math.max(28, viewportWidth * 0.18)), 1, Math.max(1, viewportWidth * 0.3)) / currentScale;
		const power = 10 ** Math.floor(Math.log10(target));
		const source = [1, 2, 5, 10].map((n) => n * power).reduce((best, n) => Math.abs(n - target) < Math.abs(best - target) ? n : best, power);
		return { source, screen: source * currentScale };
	}

	async function transparentMask(blob: Blob, width: number, height: number): Promise<string | null> {
		if (!width || !height || width * height > 16_000_000) return null;
		const url = URL.createObjectURL(blob);
		try {
			const decoded = new Image();
			decoded.src = url;
			await decoded.decode();
			if (decoded.naturalWidth !== width || decoded.naturalHeight !== height) return null;
			const canvas = document.createElement('canvas');
			canvas.width = width;
			canvas.height = height;
			const context = canvas.getContext('2d', { willReadFrequently: true });
			if (!context) return null;
			context.drawImage(decoded, 0, 0);
			const pixels = context.getImageData(0, 0, width, height);
			const inside = new Uint8Array(width * height);
			for (let point = 0, index = 0; point < inside.length; point += 1, index += 4) {
				const luminance = pixels.data[index] * 0.2126 + pixels.data[index + 1] * 0.7152 + pixels.data[index + 2] * 0.0722;
				inside[point] = pixels.data[index + 3] > 0 && luminance > 12 ? 1 : 0;
			}
			for (let y = 0, point = 0; y < height; y += 1) for (let x = 0; x < width; x += 1, point += 1) {
				const edge = inside[point] && (x === 0 || y === 0 || x === width - 1 || y === height - 1 || !inside[point - 1] || !inside[point + 1] || !inside[point - width] || !inside[point + width]);
				const index = point * 4;
				pixels.data[index] = edge ? 255 : 68;
				pixels.data[index + 1] = edge ? 190 : 205;
				pixels.data[index + 2] = edge ? 55 : 225;
				pixels.data[index + 3] = inside[point] ? (edge ? 255 : 180) : 0;
			}
			context.putImageData(pixels, 0, 0);
			return await new Promise((resolve) => canvas.toBlob((result) => resolve(result ? URL.createObjectURL(result) : null), 'image/png'));
		} finally { URL.revokeObjectURL(url); }
	}

	async function imageDimensions(url: string): Promise<{ width: number; height: number }> {
		const decoded = new Image();
		decoded.src = url;
		await decoded.decode();
		return { width: decoded.naturalWidth, height: decoded.naturalHeight };
	}

	function clamp(value: number, low: number, high: number) { return Math.min(high, Math.max(low, value)); }
	function safeName(value: string) { return value.replace(/[^a-z0-9_-]+/gi, '-').replace(/^-+|-+$/g, '').slice(0, 64) || 'image'; }
</script>

<dialog bind:this={dialog} aria-label={`Scientific image viewer for ${observationId}`} onclose={closeFinished} onkeydown={keyboard}>
	<header>
		<div class="identity"><strong>ROI {roiIndex ?? observationId.slice(-8)}</strong><span>{sourceWidth && sourceHeight ? `${sourceWidth.toLocaleString()} × ${sourceHeight.toLocaleString()} px · ${Math.round(scale * 100)}%` : loading ? 'Loading original pixels' : 'Original unavailable'}</span></div>
		<div class="toolbar" aria-label="Viewer controls">
			<button class:active={measureMode} type="button" title="Measure line (M)" aria-pressed={measureMode} onclick={() => measureMode = !measureMode}>Measure</button>
			<button class:active={transformMode === 'fit'} type="button" title="Fit image (0)" aria-pressed={transformMode === 'fit'} onclick={() => selectPreset('fit')}>Fit</button>
			<button class:active={transformMode === 'actual'} type="button" title="Actual pixels (1)" aria-pressed={transformMode === 'actual'} onclick={() => selectPreset('actual')}>1:1</button>
			<button type="button" title="Zoom out (-)" aria-label="Zoom out" onclick={() => zoomAt(1 / 1.2)}>−</button>
			<button type="button" title="Zoom in (+)" aria-label="Zoom in" onclick={() => zoomAt(1.2)}>+</button>
			<button type="button" title="Previous image (←)" disabled={!previous} onclick={previous}>Previous</button>
			<button type="button" title="Next image (→)" disabled={!next} onclick={next}>Next</button>
			<button class="close" type="button" aria-label="Close viewer" onclick={close}>Close</button>
		</div>
	</header>

	<section class="viewer-body">
		<div class:measuring={measureMode} class="stage" bind:this={stage} role="application" aria-label="Scientific image stage. Drag to pan. Mouse wheel zooms. Press M to measure." onwheel={wheel} onpointerdown={panStart} onpointermove={move} onpointerup={endPointer} onpointercancel={endPointer} onpointerleave={() => { if (!drag && !drawingStart) pointer = null; }}>
			{#if imageUrl}
				<div class="image-plane" style={imageStyle}>
					<img bind:this={image} src={imageUrl} alt={`Original ROI ${observationId}`} style:filter={displayInverted ? 'invert(1)' : undefined} draggable="false" onload={imageLoaded} />
					{#if maskUrl && maskVisible}
						<img class="mask" src={maskUrl} alt="" aria-hidden="true" draggable="false" style:opacity={maskOpacity} />
					{/if}
					{#if measurement || (region && showBounds)}
						<svg class="overlay" viewBox={`0 0 ${sourceWidth} ${sourceHeight}`} aria-hidden="true"
							style:--overlay-stroke={`${1.5 / scale}px`} style:--overlay-dash={`${5 / scale}px ${3 / scale}px`}>
							{#if region && showBounds}<rect class="region" x={region.x} y={region.y} width={region.width} height={region.height} />{/if}
							{#if measurement}<line x1={measurement.start.x} y1={measurement.start.y} x2={measurement.end.x} y2={measurement.end.y} />{/if}
						</svg>
					{/if}
				</div>
			{:else if loading}
				<p class="stage-message">Loading original image…</p>
			{:else}
				<div class="stage-message error"><p role="alert">{failure ?? 'Original image unavailable.'}</p><button type="button" onclick={() => requestVersion += 1}>Retry original image</button></div>
			{/if}
			{#if showScaleBar && sourceWidth}
				<div class="scale-bar"><i style:width={`${scaleBar.screen}px`}></i><span>{scaleBar.source.toLocaleString()} px</span></div>
			{/if}
		</div>

		<aside aria-label="Image layers and readout">
			<h2>Source pixels</h2>
			<p class="readout">{sourceReadout}</p>
			{#if measurement}<p class="measurement">Line {measurementLength.toFixed(1)} px <button type="button" class="text-button" onclick={() => measurement = null}>Clear</button></p>{/if}
			<fieldset>
				<legend>Display layers</legend>
				<label><input type="checkbox" bind:checked={displayInverted} /> Invert image display</label>
				<label><input type="checkbox" bind:checked={showBounds} disabled={!region} /> Detection bounds</label>
				<label><input type="checkbox" bind:checked={maskVisible} disabled={!maskUrl} /> ROI mask</label>
				<label><input type="checkbox" bind:checked={showScaleBar} /> Pixel scale bar</label>
				<label class="mask-opacity">Mask opacity <input type="range" min="0" max="1" step="0.05" bind:value={maskOpacity} disabled={!maskUrl} /></label>
			</fieldset>
			{#if maskStatus}<p class="note">{maskStatus}</p>{/if}
			<p class="note">Scale and measurements are source pixels. No physical calibration is available for this image.</p>
			<div class="downloads" aria-label="PNG downloads">
				<button type="button" disabled={!original} onclick={() => download('roi')}>Download original-size PNG</button>
				<button type="button" disabled={!maskImage} onclick={() => download('mask')}>Download mask</button>
				<button type="button" disabled={!maskUrl} onclick={() => download('masked')}>Download masked ROI</button>
				<button type="button" disabled={!original} onclick={() => download('annotated')}>Download annotated ROI</button>
			</div>
			{#if downloadError}<p class="download-error" role="status">{downloadError}</p>{/if}
		</aside>
	</section>
</dialog>

<style>
	dialog { width: min(96vw, 112rem); height: min(93dvh, 66rem); max-width: none; max-height: none; padding: 0; overflow: hidden; border: 1px solid var(--wb-divider-strong); border-radius: var(--wb-radius-overlay); background: var(--wb-surface); color: var(--wb-text); box-shadow: 0 1.5rem 4rem rgb(0 0 0 / .38); }
	dialog[open] { display: grid; grid-template-rows: auto minmax(0, 1fr); }
	dialog::backdrop { background: rgb(6 15 17 / .64); }
	header { display: flex; align-items: center; justify-content: space-between; gap: .75rem; min-height: 3.1rem; padding: .4rem .55rem .4rem .85rem; border-bottom: 1px solid var(--wb-divider); background: var(--wb-surface-subtle); }
	.identity { display: grid; min-width: 9rem; line-height: 1.15; }.identity strong { font-size: var(--wb-font-small); }.identity span { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); font-variant-numeric: tabular-nums; }
	.toolbar { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: .3rem; }.toolbar button, .downloads button { min-height: var(--wb-control-compact); padding: .25rem .5rem; font-size: var(--wb-font-caption); }.toolbar button { border-color: var(--wb-divider-strong); background: var(--wb-surface-raised); color: var(--wb-text); }.toolbar button:hover, .toolbar button.active { border-color: var(--wb-accent); background: var(--wb-accent-soft); color: var(--wb-accent-strong); }.toolbar .close { border-color: var(--wb-accent-strong); background: var(--wb-accent-strong); color: var(--wb-button-text); }
	.viewer-body { display: grid; grid-template-columns: minmax(0, 1fr) 16.75rem; min-height: 0; }
	.stage { position: relative; min-width: 0; min-height: 0; overflow: hidden; outline: none; background: var(--wb-stage); cursor: grab; touch-action: none; }.stage:focus-visible { box-shadow: inset var(--wb-focus); }.stage.measuring { cursor: crosshair; }
	.image-plane { position: absolute; transform-origin: 0 0; will-change: transform; }.image-plane > img:first-child { display: block; width: 100%; height: 100%; object-fit: fill; user-select: none; }.mask { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; }
	.overlay { position: absolute; inset: 0; width: 100%; height: 100%; overflow: visible; pointer-events: none; }
	.overlay line, .overlay .region { fill: none; stroke: #ffbe3d; stroke-width: var(--overlay-stroke); }
	.overlay .region { stroke-dasharray: var(--overlay-dash); }
	.stage-message { position: absolute; top: 50%; left: 50%; margin: 0; transform: translate(-50%, -50%); color: #d8e3e5; }.stage-message.error { color: #ffb4a8; }
	.scale-bar { position: absolute; bottom: 14px; left: 14px; display: grid; gap: .2rem; padding: .35rem .45rem; background: rgb(8 14 13 / 85%); color: #fff; font-size: .7rem; font-variant-numeric: tabular-nums; pointer-events: none; }.scale-bar i { display: block; min-width: 1px; border-bottom: 3px solid currentColor; }.scale-bar span { white-space: nowrap; }
	aside { overflow: auto; padding: .8rem; border-left: 1px solid var(--wb-divider); background: var(--wb-surface); } aside h2 { margin: 0 0 .5rem; font-size: var(--wb-font-heading); }.readout, .measurement, .note, .download-error { margin: .55rem 0; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); font-variant-numeric: tabular-nums; }.measurement { color: var(--wb-text); }.note { padding-top: .65rem; border-top: 1px solid var(--wb-divider); }.download-error { color: var(--wb-bad); }.text-button { min-height: auto; padding: 0; border: 0; background: transparent; color: var(--wb-accent-strong); font-size: inherit; text-decoration: underline; }
	fieldset { display: grid; gap: .55rem; margin: .8rem 0; padding: .65rem; border: 1px solid var(--wb-divider); border-radius: var(--wb-radius-control); }
	legend { padding: 0 .2rem; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); font-weight: 700; }
	fieldset label { display: flex; align-items: center; gap: .5rem; font-size: var(--wb-font-caption); }
	fieldset .mask-opacity { justify-content: space-between; }
	fieldset input[type='checkbox'] { min-height: auto; width: 1rem; height: 1rem; margin: 0; accent-color: var(--wb-accent-strong); }
	fieldset input[type='range'] { min-height: auto; width: 6rem; padding: 0; accent-color: var(--wb-accent-strong); }
	.downloads { display: grid; gap: .35rem; }
	.downloads button { border-color: var(--wb-divider-strong); background: var(--wb-surface-raised); color: var(--wb-text); text-align: left; }
	.downloads button:hover:not(:disabled) { background: var(--wb-accent-soft); color: var(--wb-accent-strong); }
	@media (max-width: 760px) { dialog { width: 100vw; height: 100dvh; max-height: none; border: 0; border-radius: 0; } header { align-items: flex-start; }.toolbar { max-width: 70%; }.viewer-body { grid-template-columns: minmax(0, 1fr); grid-template-rows: minmax(0, 1fr) auto; } aside { max-height: 13rem; border-top: 1px solid var(--wb-divider); border-left: 0; } }
</style>
