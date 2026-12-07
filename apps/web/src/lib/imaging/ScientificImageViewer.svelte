<script lang="ts">
	import { onDestroy, onMount, tick, untrack } from 'svelte';
	import { validScientificViewport, type ScientificImageViewport, type SourceBounds } from './viewport';
	import { saveBlob } from '../downloads';

	type ImageKind = 'roi' | 'mask';
	type Point = { x: number; y: number };
	type ViewPreset = 'fit' | 'actual';
	type CoordinateSpace = 'source' | 'image';
	type Region = { x: number; y: number; width: number; height: number; coordinateSpace?: CoordinateSpace };
	type OverlayRegion = Region & { label?: string; color?: string; lineStyle?: 'solid' | 'dashed' };
	type Calibration = { xPerPixel: number; yPerPixel: number; unit: string; source: string };
	type AcceptedScientificMetadata = {
		identity: string;
		token: string;
		title?: string;
		origin: Point;
		calibration?: Calibration;
		region?: Region;
		overlays: OverlayRegion[];
		maskTint?: 'red';
		maskRendering: 'binary' | 'rgba' | 'none';
		scientificContext?: string;
	};
	type PendingImage = {
		url: string;
		blob: Blob;
		identity: string;
		metadata: AcceptedScientificMetadata;
		dimensions: { width: number; height: number };
		signal: AbortSignal;
	};

	let {
		observationId,
		roiIndex,
		loadImage,
		onclose,
		previous,
		next,
		inverted = false,
		region,
		embedded = false,
		title,
		showInspector = true,
		updateToken = '',
		overlayRegions = [],
		coordinateOrigin = { x: 0, y: 0 },
		calibration,
		maskTint,
		maskRendering = 'binary',
		scientificContext,
		viewport = null,
		viewportContextKey = '',
		onViewportChange,
		publishInitialViewport = true,
	}: {
		observationId: string;
		roiIndex?: number | null;
		loadImage: (kind: ImageKind, signal: AbortSignal) => Promise<Blob>;
		onclose?: () => void;
		previous?: () => void;
		next?: () => void;
		inverted?: boolean;
		region?: Region;
		embedded?: boolean;
		title?: string;
		showInspector?: boolean;
		updateToken?: string;
		overlayRegions?: OverlayRegion[];
		coordinateOrigin?: Point;
		calibration?: Calibration;
		maskTint?: 'red';
		maskRendering?: 'binary' | 'rgba' | 'none';
		scientificContext?: string;
		viewport?: ScientificImageViewport | null;
		viewportContextKey?: string;
		onViewportChange?: (viewport: ScientificImageViewport) => void;
		publishInitialViewport?: boolean;
	} = $props();

	let dialog = $state<HTMLElement>();
	let stage = $state<HTMLDivElement>();
	let image = $state<HTMLImageElement>();
	let imageUrl = $state<string | null>(null);
	let pendingImage = $state.raw<PendingImage | null>(null);
	let maskUrl = $state<string | null>(null);
	let original = $state<Blob | null>(null);
	let maskImage = $state<Blob | null>(null);
	let maskStatus = $state<string | null>(null);
	let downloadError = $state<string | null>(null);
	let downloadOperation: AbortController | undefined;
	let loading = $state(true);
	let failure = $state<string | null>(null);
	let sourceWidth = $state(0);
	let sourceHeight = $state(0);
	let viewportWidth = $state(0);
	let viewportHeight = $state(0);
	let viewportWindow = $state({ x: 0, y: 0, width: 0, height: 0 });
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
	let loadedIdentity = '';
	let viewportRevision = 0;
	let acceptedMetadata = $state<AcceptedScientificMetadata | null>(null);
	const displayedObjectUrls = new Set<string>();

	const displayWidth = $derived(sourceWidth || pendingImage?.dimensions.width || 0);
	const displayHeight = $derived(sourceHeight || pendingImage?.dimensions.height || 0);
	const imageResources = $derived([
		...(imageUrl ? [{ url: imageUrl, accepted: true }] : []),
		...(pendingImage && pendingImage.url !== imageUrl ? [{ url: pendingImage.url, accepted: false }] : []),
	]);
	const imageStyle = $derived(`width:${displayWidth}px;height:${displayHeight}px;transform:translate(${offset.x - viewportWindow.x}px, ${offset.y - viewportWindow.y}px) scale(${scale});`);
	const viewportWindowStyle = $derived(`left:${viewportWindow.x}px;top:${viewportWindow.y}px;width:${viewportWindow.width}px;height:${viewportWindow.height}px;`);
	const measurementLength = $derived(measurement ? Math.hypot(measurement.end.x - measurement.start.x, measurement.end.y - measurement.start.y) : 0);
	const acceptedOrigin = $derived(acceptedMetadata?.origin ?? { x: 0, y: 0 });
	const acceptedTitle = $derived(acceptedMetadata ? acceptedMetadata.title : title);
	const acceptedRegion = $derived(acceptedMetadata?.region ? toImageRegion(acceptedMetadata.region, acceptedOrigin) : undefined);
	const acceptedOverlays = $derived((acceptedMetadata?.overlays ?? []).map((box) => ({ ...box, ...toImageRegion(box, acceptedOrigin) })));
	const sourceReadout = $derived(pointer ? `x ${pointer.x + acceptedOrigin.x}, y ${pointer.y + acceptedOrigin.y}` : 'Move over the image for source pixels');
	const scaleBar = $derived(scaleBarPixels(scale));
	const acceptedCalibration = $derived(acceptedMetadata?.calibration);
	const validCalibration = $derived(acceptedCalibration && Number.isFinite(acceptedCalibration.xPerPixel) && acceptedCalibration.xPerPixel > 0 && Number.isFinite(acceptedCalibration.yPerPixel) && acceptedCalibration.yPerPixel > 0 && acceptedCalibration.unit.trim() && acceptedCalibration.source.trim() ? acceptedCalibration : null);
	const physicalLength = $derived(measurement && validCalibration ? Math.hypot((measurement.end.x - measurement.start.x) * validCalibration.xPerPixel, (measurement.end.y - measurement.start.y) * validCalibration.yPerPixel) : null);
	const displayingActualPixels = $derived(transformMode === 'actual' && Math.abs(scale - 1) < 0.001);
	const sharedViewport = $derived(validScientificViewport(viewport, viewportContextKey) ? viewport : null);

	onMount(() => {
		displayInverted = inverted;
		sourceAction = document.activeElement instanceof HTMLElement ? document.activeElement : null;
		if (!embedded && dialog instanceof HTMLDialogElement) dialog.showModal();
		const observer = new ResizeObserver(() => {
			if (!stage) return;
			viewportWidth = stage.clientWidth;
			viewportHeight = stage.clientHeight;
			const linked = compatibleViewport();
			if (sourceWidth && sourceHeight && linked) applyLinkedViewport(linked);
			else if (sourceWidth && sourceHeight) {
				viewportWindow = { x: 0, y: 0, width: viewportWidth, height: viewportHeight };
				if (transformMode !== 'manual') applyTransform(transformMode);
			}
		});
		if (stage) observer.observe(stage);
		return () => observer.disconnect();
	});

	onDestroy(() => {
		downloadOperation?.abort();
		for (const url of displayedObjectUrls) URL.revokeObjectURL(url);
		displayedObjectUrls.clear();
	});

	$effect(() => { displayInverted = inverted; });

	$effect(() => {
		const requested = viewport;
		const context = viewportContextKey;
		void viewportWidth; void viewportHeight; void sourceWidth; void sourceHeight;
		untrack(() => {
			if (!imageUrl || !validScientificViewport(requested, context)) return;
			viewportRevision = Math.max(viewportRevision, requested.revision);
			applyLinkedViewport(requested);
		});
	});

	// Geometry and labels may change without a science recompute. Apply those
	// display-layer updates only when they describe the pixels currently
	// accepted by this viewer; pending metadata must never relabel last-good pixels.
	$effect(() => {
		const next = scientificMetadata(observationId, updateToken);
		const current = acceptedMetadata;
		untrack(() => {
			if (!current || current.identity !== next.identity || current.token !== next.token) return;
			if (metadataEqual(current, next)) return;
			const reset = coordinateMappingChanged(current, next);
			acceptedMetadata = next;
			if (reset) resetScientificView();
		});
	});

	$effect(() => {
		const identity = observationId;
		const token = updateToken;
		void requestVersion;
		const controller = new AbortController();
		untrack(() => {
			const requestedMetadata = scientificMetadata(identity, token);
			// Adjacent navigation starts at the last explicit preset. Manual
			// transforms are intentionally local to the image being inspected.
			const changedInput = loadedIdentity !== identity;
			if (changedInput) transformMode = selectedPreset;
			loading = true;
			failure = null;
			downloadError = null;
			maskStatus = null;
			if (pendingImage) {
				const retired = pendingImage.url;
				pendingImage = null;
				retireDisplayedUrl(retired);
			}
			if (changedInput) {
				downloadOperation?.abort();
				const retiredImage = imageUrl;
				const retiredMask = maskUrl;
				imageUrl = null; maskUrl = null;
				original = null; maskImage = null;
				sourceWidth = 0; sourceHeight = 0;
				measurement = null;
				acceptedMetadata = null;
				loadedIdentity = '';
				image = undefined;
				if (retiredImage) retireDisplayedUrl(retiredImage);
				if (retiredMask) retireDisplayedUrl(retiredMask);
			}
			pointer = null;
			drag = null;
			drawingStart = null;
			void loadAssets(identity, requestedMetadata, controller.signal);
		});
		return () => controller.abort();
	});

	async function loadAssets(identity: string, requestedMetadata: AcceptedScientificMetadata, signal: AbortSignal) {
		try {
			const roi = await loadImage('roi', signal);
			if (signal.aborted || identity !== observationId) return;
			const nextUrl = displayedObjectUrl(roi);
			const dimensions = await imageDimensions(nextUrl).catch((error: unknown) => { revokeDisplayedUrl(nextUrl); throw error; });
			if (signal.aborted || identity !== observationId || requestedMetadata.token !== updateToken) {
				revokeDisplayedUrl(nextUrl);
				return;
			}
			// Pre-decoding validates the payload and provides a stable layout. The
			// scientific snapshot is not accepted until this exact DOM image loads.
			pendingImage = { url: nextUrl, blob: roi, identity, metadata: requestedMetadata, dimensions, signal };
		} catch (error) {
			if (!signal.aborted && identity === observationId) failure = error instanceof Error ? error.message : 'Original image could not be loaded.';
		} finally {
			if (!signal.aborted && identity === observationId && !pendingImage) loading = false;
		}
	}

	function scientificMetadata(identity: string, token: string): AcceptedScientificMetadata {
		return {
			identity,
			token,
			title,
			origin: { x: coordinateOrigin.x, y: coordinateOrigin.y },
			...(calibration ? { calibration: { ...calibration } } : {}),
			...(region ? { region: { ...region } } : {}),
			overlays: overlayRegions.map((box) => ({ ...box })),
			maskRendering,
			...(scientificContext ? { scientificContext } : {}),
			...(maskTint ? { maskTint } : {}),
		};
	}

	function metadataEqual(left: AcceptedScientificMetadata, right: AcceptedScientificMetadata): boolean {
		return JSON.stringify(left) === JSON.stringify(right);
	}

	function coordinateMappingChanged(left: AcceptedScientificMetadata, right: AcceptedScientificMetadata): boolean {
		return left.origin.x !== right.origin.x || left.origin.y !== right.origin.y ||
			JSON.stringify(left.calibration ?? null) !== JSON.stringify(right.calibration ?? null);
	}


	function toImageRegion(value: Region, origin: Point): Region {
		return value.coordinateSpace === 'source'
			? { ...value, x: value.x - origin.x, y: value.y - origin.y, coordinateSpace: 'image' }
			: value;
	}

	function resetScientificView() {
		if (drag && stage?.hasPointerCapture(drag.pointerId)) stage.releasePointerCapture(drag.pointerId);
		drag = null;
		drawingStart = null;
		pointer = null;
		measurement = null;
		const linked = compatibleViewport();
		if (linked) applyLinkedViewport(linked);
		else { transformMode = selectedPreset; applyTransform(selectedPreset); }
	}

	function imageLoaded(event: Event, url: string) {
		const target = event.currentTarget;
		if (!(target instanceof HTMLImageElement)) return;
		if (url === imageUrl) {
			image = target;
			return;
		}
		const candidate = pendingImage;
		if (!candidate || candidate.url !== url) return;
		if (
			candidate.signal.aborted || candidate.identity !== observationId ||
			candidate.metadata.token !== updateToken
		) {
			pendingImage = null;
			retireDisplayedUrl(url);
			return;
		}
		if (
			!target.naturalWidth || !target.naturalHeight ||
			target.naturalWidth !== candidate.dimensions.width ||
			target.naturalHeight !== candidate.dimensions.height
		) {
			pendingImage = null;
			retireDisplayedUrl(url);
			failure = 'The rendered image dimensions did not match the decoded source pixels.';
			loading = false;
			return;
		}

		const retiredImage = imageUrl;
		const retiredMask = maskUrl;
		const reset = Boolean(
			acceptedMetadata && (
				sourceWidth !== candidate.dimensions.width || sourceHeight !== candidate.dimensions.height ||
				coordinateMappingChanged(acceptedMetadata, candidate.metadata)
			)
		);
		image = target;
		imageUrl = candidate.url;
		pendingImage = null;
		maskUrl = null;
		maskImage = null;
		sourceWidth = target.naturalWidth;
		sourceHeight = target.naturalHeight;
		original = candidate.blob;
		loadedIdentity = candidate.identity;
		acceptedMetadata = candidate.metadata;
		loading = false;
		if (retiredImage && retiredImage !== imageUrl) retireDisplayedUrl(retiredImage);
		if (retiredMask) retireDisplayedUrl(retiredMask);
		viewportWidth = stage?.clientWidth ?? 0;
		viewportHeight = stage?.clientHeight ?? 0;
		if (reset) resetScientificView();
		else {
			const linked = compatibleViewport();
			if (linked) applyLinkedViewport(linked);
			else {
				if (transformMode !== 'manual') applyTransform(transformMode);
				if (publishInitialViewport && onViewportChange && viewportContextKey) publishPreset(selectedPreset);
			}
		}
		if (candidate.metadata.maskRendering !== 'none') void loadMask(candidate);
	}

	function imageFailed(url: string) {
		if (pendingImage?.url !== url) return;
		pendingImage = null;
		retireDisplayedUrl(url);
		failure = 'The decoded image could not be attached to the viewer.';
		loading = false;
	}

	async function loadMask(candidate: PendingImage) {
		try {
			const mask = await loadImage('mask', candidate.signal);
			if (!acceptedCandidate(candidate)) return;
			const nextMaskUrl = await transparentMask(mask, sourceWidth, sourceHeight, candidate.metadata.maskTint, candidate.metadata.maskRendering === 'rgba');
			if (nextMaskUrl) displayedObjectUrls.add(nextMaskUrl);
			if (!acceptedCandidate(candidate)) {
				if (nextMaskUrl) revokeDisplayedUrl(nextMaskUrl);
				return;
			}
			if (!nextMaskUrl) {
				maskStatus = 'Mask overlay unavailable because its dimensions do not match this ROI or it exceeds the safe display limit.';
				return;
			}
			const retired = maskUrl;
			maskImage = mask;
			maskUrl = nextMaskUrl;
			if (retired) retireDisplayedUrl(retired);
		} catch {
			if (acceptedCandidate(candidate)) maskStatus = 'Mask unavailable.';
		}
	}

	function acceptedCandidate(candidate: PendingImage): boolean {
		return !candidate.signal.aborted && imageUrl === candidate.url &&
			acceptedMetadata?.identity === candidate.identity && acceptedMetadata.token === candidate.metadata.token;
	}

	function applyTransform(mode: ViewPreset) {
		if (!sourceWidth || !sourceHeight || !viewportWidth || !viewportHeight) return;
		viewportWindow = { x: 0, y: 0, width: viewportWidth, height: viewportHeight };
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
		if (onViewportChange && viewportContextKey) publishPreset(preset);
	}

	function zoomAt(multiplier: number, screenPoint = { x: viewportWidth / 2, y: viewportHeight / 2 }) {
		if (!imageUrl) return;
		if (!insideViewportWindow(screenPoint)) return;
		const nextScale = clamp(scale * multiplier, 0.02, 32);
		const sourcePoint = { x: (screenPoint.x - offset.x) / scale, y: (screenPoint.y - offset.y) / scale };
		scale = nextScale;
		offset = { x: screenPoint.x - sourcePoint.x * scale, y: screenPoint.y - sourcePoint.y * scale };
		transformMode = 'manual';
		publishCurrentViewport('manual');
	}

	function compatibleViewport(): ScientificImageViewport | null {
		return sharedViewport;
	}

	function applyLinkedViewport(value: ScientificImageViewport) {
		if (!sourceWidth || !sourceHeight || !viewportWidth || !viewportHeight) return;
		const nextScale = Math.min(viewportWidth / value.bounds.width, viewportHeight / value.bounds.height);
		if (!Number.isFinite(nextScale) || nextScale <= 0) return;
		const width = value.bounds.width * nextScale;
		const height = value.bounds.height * nextScale;
		viewportWindow = { x: (viewportWidth - width) / 2, y: (viewportHeight - height) / 2, width, height };
		scale = nextScale;
		offset = {
			x: viewportWindow.x + (acceptedOrigin.x - value.bounds.x) * scale,
			y: viewportWindow.y + (acceptedOrigin.y - value.bounds.y) * scale,
		};
		transformMode = value.mode;
		if (value.mode !== 'manual') selectedPreset = value.mode;
	}

	function publishPreset(preset: ViewPreset) {
		if (!sourceWidth || !sourceHeight || !viewportWidth || !viewportHeight || !viewportContextKey || !onViewportChange) return;
		const center = { x: acceptedOrigin.x + sourceWidth / 2, y: acceptedOrigin.y + sourceHeight / 2 };
		const bounds: SourceBounds = preset === 'fit'
			? { x: acceptedOrigin.x, y: acceptedOrigin.y, width: sourceWidth, height: sourceHeight }
			: { x: center.x - viewportWidth / 2, y: center.y - viewportHeight / 2, width: viewportWidth, height: viewportHeight };
		publishViewport({ contextKey: viewportContextKey, mode: preset, bounds, revision: nextViewportRevision() });
	}

	function publishCurrentViewport(mode: 'manual') {
		if (!viewportContextKey || !onViewportChange || !scale || !viewportWindow.width || !viewportWindow.height) return;
		const bounds = {
			x: acceptedOrigin.x + (viewportWindow.x - offset.x) / scale,
			y: acceptedOrigin.y + (viewportWindow.y - offset.y) / scale,
			width: viewportWindow.width / scale,
			height: viewportWindow.height / scale,
		};
		publishViewport({ contextKey: viewportContextKey, mode, bounds, revision: nextViewportRevision() });
	}

	function publishViewport(value: ScientificImageViewport) {
		viewportRevision = value.revision;
		applyLinkedViewport(value);
		onViewportChange?.(value);
	}

	function nextViewportRevision(): number {
		return Math.max(viewportRevision, viewport?.revision ?? 0) + 1;
	}

	function insideViewportWindow(point: Point): boolean {
		return point.x >= viewportWindow.x && point.y >= viewportWindow.y && point.x <= viewportWindow.x + viewportWindow.width && point.y <= viewportWindow.y + viewportWindow.height;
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
			publishCurrentViewport('manual');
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
		if (event.key === 'Escape' && !embedded) { close(); return; }
		if (event.key === '+' || event.key === '=') { event.preventDefault(); zoomAt(1.2); }
		else if (event.key === '-') { event.preventDefault(); zoomAt(1 / 1.2); }
		else if (event.key === '0') { event.preventDefault(); selectPreset('fit'); }
		else if (event.key === '1') { event.preventDefault(); selectPreset('actual'); }
		else if (event.key.toLowerCase() === 'm') { event.preventDefault(); measureMode = !measureMode; }
		else if (event.key === 'ArrowLeft' && previous) { event.preventDefault(); previous(); }
		else if (event.key === 'ArrowRight' && next) { event.preventDefault(); next(); }
	}

	function close() {
		if (dialog instanceof HTMLDialogElement && dialog.open) dialog.close();
		else closeFinished();
	}

	function closeFinished() {
		downloadOperation?.abort();
		onclose?.();
		queueMicrotask(() => sourceAction?.focus());
	}

	async function download(kind: ImageKind | 'annotated' | 'masked') {
		const id = observationId;
		downloadOperation?.abort();
		const operation = new AbortController();
		downloadOperation = operation;
		downloadError = null;
		try {
			const blob = kind === 'roi' ? original : kind === 'mask' ? maskImage : await composeImage(kind);
			if (id !== observationId) return;
			if (!blob) throw new Error('Image unavailable');
			await saveBlob(`pelagia-${safeName(id)}-${kind}.png`, blob, operation.signal);
		} catch (reason) {
			if (id === observationId && !operation.signal.aborted && (!(reason instanceof DOMException) || reason.name !== 'AbortError')) downloadError = 'Unable to save this image download.';
		}
	}

	async function composeImage(kind: 'annotated' | 'masked'): Promise<Blob | null> {
		if (!image?.complete || !sourceWidth || !sourceHeight) return null;
		const canvas = document.createElement('canvas');
		canvas.width = sourceWidth;
		canvas.height = sourceHeight;
		const context = canvas.getContext('2d');
		if (!context) return null;
		const bounds = showBounds ? acceptedRegion : undefined;
		const boxes = acceptedOverlays.map((box) => ({ ...box }));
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
			for (const box of boxes) {
				context.strokeStyle = box.color ?? '#50bec5';
				context.strokeRect(box.x, box.y, box.width, box.height);
			}
			context.strokeStyle = '#ffbe3d';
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

	async function transparentMask(blob: Blob, width: number, height: number, tint?: 'red', preserveRgba = false): Promise<string | null> {
		if (!width || !height || width * height > 16_000_000) return null;
		const url = URL.createObjectURL(blob);
		try {
			const decoded = new Image();
			decoded.src = url;
			await decoded.decode();
			if (decoded.naturalWidth !== width || decoded.naturalHeight !== height) return null;
			if (preserveRgba) return URL.createObjectURL(blob);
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
				pixels.data[index] = tint === 'red' ? 255 : edge ? 255 : 68;
				pixels.data[index + 1] = tint === 'red' ? 0 : edge ? 190 : 205;
				pixels.data[index + 2] = tint === 'red' ? 0 : edge ? 55 : 225;
				pixels.data[index + 3] = inside[point] ? (tint === 'red' || edge ? 255 : 180) : 0;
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

	function displayedObjectUrl(blob: Blob): string {
		const url = URL.createObjectURL(blob);
		displayedObjectUrls.add(url);
		return url;
	}

	function revokeDisplayedUrl(url: string) {
		if (!displayedObjectUrls.delete(url)) return;
		URL.revokeObjectURL(url);
	}

	function retireDisplayedUrl(url: string) {
		// Let Svelte remove or retarget the DOM node before invalidating the URL.
		void tick().then(() => revokeDisplayedUrl(url));
	}

	function clamp(value: number, low: number, high: number) { return Math.min(high, Math.max(low, value)); }
	function safeName(value: string) { return value.replace(/[^a-z0-9_-]+/gi, '-').replace(/^-+|-+$/g, '').slice(0, 64) || 'image'; }
</script>

<svelte:element this={embedded ? 'section' : 'dialog'} bind:this={dialog} class="scientific-viewer" class:embedded class:compact={!showInspector} role={embedded ? 'application' : 'dialog'} aria-label={`Scientific image viewer for ${acceptedTitle ?? observationId}`} onclose={closeFinished} onkeydown={keyboard} tabindex={embedded ? 0 : undefined}>
	<header>
		<div class="identity"><strong>{acceptedTitle ?? `ROI ${roiIndex ?? observationId.slice(-8)}`}</strong><span>{sourceWidth && sourceHeight ? `${sourceWidth.toLocaleString()} × ${sourceHeight.toLocaleString()} px · ${Math.round(scale * 100)}%` : loading ? 'Loading original pixels' : 'Original unavailable'}</span></div>
		<div class="toolbar" aria-label="Viewer controls">
			<button class:active={measureMode} type="button" title="Measure line (M)" aria-pressed={measureMode} disabled={!imageUrl} onclick={() => measureMode = !measureMode}>Measure</button>
			<button class:active={transformMode === 'fit'} type="button" title="Fit image (0)" aria-pressed={transformMode === 'fit'} disabled={!imageUrl} onclick={() => selectPreset('fit')}>Fit</button>
			<button class:active={displayingActualPixels} type="button" title="Actual pixels (1)" aria-pressed={displayingActualPixels} disabled={!imageUrl} onclick={() => selectPreset('actual')}>1:1</button>
			<button type="button" title="Zoom out (-)" aria-label="Zoom out" disabled={!imageUrl} onclick={() => zoomAt(1 / 1.2)}>−</button>
			<button type="button" title="Zoom in (+)" aria-label="Zoom in" disabled={!imageUrl} onclick={() => zoomAt(1.2)}>+</button>
			{#if !embedded || previous || next}
				<button type="button" title="Previous image (←)" disabled={!previous} onclick={previous}>Previous</button>
				<button type="button" title="Next image (→)" disabled={!next} onclick={next}>Next</button>
			{/if}
			{#if embedded}<button type="button" disabled={!original} onclick={() => download('roi')}>PNG</button>{:else}<button class="close" type="button" aria-label="Close viewer" onclick={close}>Close</button>{/if}
		</div>
	</header>

	<section class="viewer-body">
		<div class:measuring={measureMode} class="stage" bind:this={stage} role="application" aria-label="Scientific image stage. Drag to pan. Mouse wheel zooms. Press M to measure." onwheel={wheel} onpointerdown={panStart} onpointermove={move} onpointerup={endPointer} onpointercancel={endPointer} onpointerleave={() => { if (!drag && !drawingStart) pointer = null; }}>
			{#if imageResources.length}
				<div class="viewport-window" style={viewportWindowStyle} data-source-x={sharedViewport?.bounds.x} data-source-y={sharedViewport?.bounds.y} data-source-width={sharedViewport?.bounds.width} data-source-height={sharedViewport?.bounds.height}>
					<div class="image-plane" style={imageStyle}>
						{#each imageResources as resource (resource.url)}
							<img class="source-image" class:pending={!resource.accepted} src={resource.url}
								alt={resource.accepted ? (acceptedTitle ?? `Original ROI ${observationId}`) : ''}
								aria-hidden={!resource.accepted} style:filter={displayInverted ? 'invert(1)' : undefined}
								draggable="false" onload={(event) => imageLoaded(event, resource.url)} onerror={() => imageFailed(resource.url)} />
						{/each}
						{#if maskUrl && maskVisible}
							<img class="mask" src={maskUrl} alt="" aria-hidden="true" draggable="false" style:opacity={maskOpacity} />
						{/if}
						{#if measurement || (acceptedRegion && showBounds) || acceptedOverlays.length}
							<svg class="overlay" viewBox={`0 0 ${sourceWidth} ${sourceHeight}`} aria-hidden="true"
								style:--overlay-stroke={`${1.5 / scale}px`} style:--overlay-dash={`${5 / scale}px ${3 / scale}px`}>
								{#if acceptedRegion && showBounds}<rect class="region" x={acceptedRegion.x} y={acceptedRegion.y} width={acceptedRegion.width} height={acceptedRegion.height} />{/if}
								{#each acceptedOverlays as box}<rect class="region" class:solid={box.lineStyle === 'solid'} x={box.x} y={box.y} width={box.width} height={box.height} style:stroke={box.color ?? '#50bec5'}><title>{box.label ?? 'Scientific region'}</title></rect>{/each}
								{#if measurement}<line x1={measurement.start.x} y1={measurement.start.y} x2={measurement.end.x} y2={measurement.end.y} />{/if}
							</svg>
						{/if}
					</div>
				</div>
				{#if loading && !imageUrl}<p class="stage-message">Loading original image…</p>{/if}
			{:else if loading}
				<p class="stage-message">Loading original image…</p>
			{:else}
				<div class="stage-message error"><p role="alert">{failure ?? 'Original image unavailable.'}</p><button type="button" onclick={() => requestVersion += 1}>Retry original image</button></div>
			{/if}
			{#if showScaleBar && sourceWidth}
				<div class="scale-bar"><i style:width={`${scaleBar.screen}px`}></i><span>{scaleBar.source.toLocaleString()} px{#if validCalibration} · {(scaleBar.source * validCalibration.xPerPixel).toLocaleString()} {validCalibration.unit}{/if}</span></div>
			{/if}
			{#if embedded && pointer}<p class="inline-readout">{sourceReadout}</p>{/if}
			{#if embedded && failure && imageUrl}<p class="inline-readout" role="alert">{failure} Previous pixels retained.</p>{/if}
			{#if embedded && maskTint === 'red' && imageUrl && !maskUrl}<p class="inline-readout" role="status">{maskStatus ?? 'Loading threshold overlay…'}</p>{/if}
			{#if embedded && measurement}<p class="inline-measurement">Line {measurementLength.toFixed(1)} px{#if physicalLength != null && validCalibration} · {physicalLength.toFixed(2)} {validCalibration.unit}{/if}</p>{/if}
		</div>

		{#if showInspector}
		<aside aria-label="Image layers and readout">
			<h2>Source pixels</h2>
			{#if acceptedMetadata?.scientificContext}<p class="scientific-context">{acceptedMetadata.scientificContext}</p>{/if}
			<p class="readout">{sourceReadout}</p>
			{#if measurement}<p class="measurement">Line {measurementLength.toFixed(1)} px{#if physicalLength != null && validCalibration} · {physicalLength.toFixed(2)} {validCalibration.unit}{/if} <button type="button" class="text-button" onclick={() => measurement = null}>Clear</button></p>{/if}
			<fieldset>
				<legend>Display layers</legend>
				<label><input type="checkbox" bind:checked={displayInverted} /> Invert image display</label>
				<label><input type="checkbox" bind:checked={showBounds} disabled={!acceptedRegion} /> Detection bounds</label>
				<label><input type="checkbox" bind:checked={maskVisible} disabled={!maskUrl} /> {acceptedMetadata?.maskRendering === 'rgba' ? 'Refinement changes' : 'ROI mask'}</label>
				<label><input type="checkbox" bind:checked={showScaleBar} /> Pixel scale bar</label>
				<label class="mask-opacity">Overlay opacity <input type="range" min="0" max="1" step="0.05" bind:value={maskOpacity} disabled={!maskUrl} /></label>
			</fieldset>
			{#if maskStatus}<p class="note">{maskStatus}</p>{/if}
			<p class="note">{#if validCalibration}Calibration: {validCalibration.xPerPixel} × {validCalibration.yPerPixel} {validCalibration.unit}/px. Source: {validCalibration.source}.{:else}Scale and measurements are source pixels. No physical calibration is available for this image.{/if}</p>
			<div class="downloads" aria-label="PNG downloads">
				<button type="button" disabled={!original} onclick={() => download('roi')}>Download original-size PNG</button>
				<button type="button" disabled={!maskImage} onclick={() => download('mask')}>{acceptedMetadata?.maskRendering === 'rgba' ? 'Download change overlay' : 'Download mask'}</button>
				<button type="button" disabled={!maskUrl || acceptedMetadata?.maskRendering === 'rgba'} onclick={() => download('masked')}>Download masked ROI</button>
				<button type="button" disabled={!original} onclick={() => download('annotated')}>Download annotated ROI</button>
			</div>
			{#if downloadError}<p class="download-error" role="status">{downloadError}</p>{/if}
		</aside>
		{/if}
	</section>
</svelte:element>

<style>
	dialog { width: min(96vw, 112rem); height: min(93dvh, 66rem); max-width: none; max-height: none; padding: 0; overflow: hidden; border: 1px solid var(--wb-divider-strong); border-radius: var(--wb-radius-overlay); background: var(--wb-surface); color: var(--wb-text); box-shadow: 0 1.5rem 4rem rgb(0 0 0 / .38); }
	.scientific-viewer:global([open]) { display: grid; grid-template-rows: auto minmax(0, 1fr); }
	dialog::backdrop { background: rgb(6 15 17 / .64); }
	.embedded { display: grid; grid-template-rows: auto minmax(0, 1fr); width: 100%; height: 100%; min-height: 12rem; min-width: 0; overflow: hidden; background: var(--wb-surface); color: var(--wb-text); }
	.embedded.compact .viewer-body { grid-template-columns: minmax(0, 1fr); grid-template-rows: minmax(0, 1fr); }
	.embedded header { min-height: 2.25rem; padding: .25rem .4rem; gap: .4rem; }
	.embedded .identity { min-width: 0; overflow: hidden; }.embedded .identity strong { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
	.inline-measurement { position: absolute; bottom: .4rem; right: .4rem; margin: 0; padding: .25rem .4rem; color: white; background: rgb(8 14 13 / 85%); font-size: var(--wb-font-caption); }
	.inline-readout { position: absolute; top: .4rem; right: .4rem; margin: 0; padding: .25rem .4rem; color: white; background: rgb(8 14 13 / 85%); font-size: var(--wb-font-caption); }
	header { display: flex; align-items: center; justify-content: space-between; gap: .75rem; min-height: 3.1rem; padding: .4rem .55rem .4rem .85rem; border-bottom: 1px solid var(--wb-divider); background: var(--wb-surface-subtle); }
	.identity { display: grid; min-width: 9rem; line-height: 1.15; }.identity strong { font-size: var(--wb-font-small); }.identity span { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); font-variant-numeric: tabular-nums; }
	.toolbar { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: .3rem; }.toolbar button, .downloads button { min-height: var(--wb-control-compact); padding: .25rem .5rem; font-size: var(--wb-font-caption); }.toolbar button { border-color: var(--wb-divider-strong); background: var(--wb-surface-raised); color: var(--wb-text); }.toolbar button:hover, .toolbar button.active { border-color: var(--wb-accent); background: var(--wb-accent-soft); color: var(--wb-accent-strong); }.toolbar .close { border-color: var(--wb-accent-strong); background: var(--wb-accent-strong); color: var(--wb-button-text); }
	.viewer-body { display: grid; grid-template-columns: minmax(0, 1fr) 16.75rem; min-height: 0; }
	.stage { position: relative; min-width: 0; min-height: 0; overflow: hidden; outline: none; background: var(--wb-stage); cursor: grab; touch-action: none; }.stage:focus-visible { box-shadow: inset var(--wb-focus); }.stage.measuring { cursor: crosshair; }
	.viewport-window { position: absolute; overflow: hidden; }
	.image-plane { position: absolute; transform-origin: 0 0; will-change: transform; }.source-image { display: block; width: 100%; height: 100%; object-fit: fill; user-select: none; }.source-image.pending { position: absolute; inset: 0; visibility: hidden; pointer-events: none; }.mask { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; }
	.overlay { position: absolute; inset: 0; width: 100%; height: 100%; overflow: visible; pointer-events: none; }
	.overlay line, .overlay .region { fill: none; stroke: #ffbe3d; stroke-width: var(--overlay-stroke); }
	.overlay .region { stroke-dasharray: var(--overlay-dash); }
	.overlay .region.solid { stroke-dasharray: none; }
	.scientific-context { white-space: pre-wrap; overflow-wrap: anywhere; font-size: var(--wb-font-caption); }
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
