<script lang="ts">
	import type { PelagiaClient, Schema } from '@pelagia/api-client';

	type Axis = Schema['AxisDescriptor'];
	type Analysis = Schema['ScatterAnalysis'];
	type Point = Analysis['points'][number];
	type Coordinate = { x: number; y: number };
	type Bounds = { minX: number; maxX: number; minY: number; maxY: number };
	type Drag = { id: number; start: Coordinate; end: Coordinate; bounds: Bounds };

	let { client, signal, scope, active, refresh, selectedIds, focusedId, onfocus, oninspect, onselect, onbrush }: {
		client: PelagiaClient | null;
		signal: AbortSignal;
		scope: Schema['ObservationScope'];
		active: boolean;
		refresh: number;
		selectedIds: ReadonlySet<string>;
		focusedId: string | null;
		onfocus: (id: string) => void;
		oninspect: (id: string) => void;
		onselect: (id: string) => void;
		onbrush: (ids: string[]) => void;
	} = $props();

	const colors = ['#298db0', '#de8067', '#5a9f5c', '#af78c3', '#cf9b39', '#51aaa1', '#c96f98', '#8d98cc', '#ac905a', '#9c795b', '#719fbb', '#98a754'];
	const decimal = new Intl.NumberFormat(undefined, { maximumSignificantDigits: 4 });
	let axes = $state<Axis[]>([]);
	let xAxis = $state<Axis['key']>('area_px2');
	let yAxis = $state<Axis['key']>('perimeter_px');
	let clusterCount = $state(3);
	let colorBy = $state<'none' | 'source' | 'cluster'>('source');
	let tool = $state<'brush' | 'pan'>('brush');
	let analysis = $state<Analysis | null>(null);
	let loading = $state(false);
	let error = $state('');
	let axesError = $state('');
	let svg = $state<SVGSVGElement>();
	let stage = $state<HTMLDivElement>();
	let stageWidth = $state(0);
	let view = $state<Bounds | null>(null);
	let drag = $state<Drag | null>(null);
	let hovered = $state<string | null>(null);
	let selectedCount = $state<number | null>(null);
	let loaded: { client: PelagiaClient; key: string } | null = null;

	const chartWidth = $derived(Math.max(300, stageWidth - 18 || 760));
	const chartHeight = $derived(Math.min(470, Math.max(290, Math.round(chartWidth * .62))));
	const plot = $derived({ left: chartWidth < 520 ? 58 : 68, right: chartWidth - 24, top: 18, bottom: chartHeight - 60 });
	const ticks = $derived(chartWidth < 520 ? [0, .25, .5, .75, 1] : [0, .2, .4, .6, .8, 1]);
	const width = $derived(plot.right - plot.left);
	const height = $derived(plot.bottom - plot.top);
	const domain = $derived(extents(analysis?.points ?? []));
	const bounds = $derived(view ?? domain);
	const sources = $derived.by(() => {
		const counts = new Map<string, { label: string; count: number }>();
		for (const point of analysis?.points ?? []) {
			const entry = counts.get(point.asset_id);
			if (entry) entry.count++;
			else counts.set(point.asset_id, { label: point.asset_filename, count: 1 });
		}
		return [...counts].sort(([first, a], [second, b]) => b.count - a.count || first.localeCompare(second));
	});
	const sourceList = $derived(sources.slice(0, colors.length));
	const sourceIndex = $derived(new Map(sourceList.map(([id], index) => [id, index])));
	const activePoint = $derived(analysis?.points.find((point) => point.observation_id === (hovered ?? focusedId)));
	const shownSelection = $derived(analysis?.points.filter((point) => selectedIds.has(point.observation_id)).length ?? 0);
	const brushArea = $derived(drag && tool === 'brush' ? {
		x: Math.min(drag.start.x, drag.end.x), y: Math.min(drag.start.y, drag.end.y),
		width: Math.abs(drag.end.x - drag.start.x), height: Math.abs(drag.end.y - drag.start.y),
	} : null);

	$effect(() => {
		const container = stage;
		if (!container) return;
		let frame = 0;
		const observer = new ResizeObserver(() => {
			cancelAnimationFrame(frame);
			frame = requestAnimationFrame(() => { stageWidth = container.clientWidth; });
		});
		observer.observe(container);
		return () => { observer.disconnect(); cancelAnimationFrame(frame); };
	});

	$effect(() => {
		if (!client) return;
		const request = new AbortController();
		axesError = '';
		void client.scatterAxes(AbortSignal.any([signal, request.signal])).then((result) => {
			if (!request.signal.aborted) axes = result;
		}).catch((reason: unknown) => {
			if (!request.signal.aborted && !signal.aborted) axesError = reason instanceof Error ? reason.message : 'Plot fields unavailable.';
		});
		return () => request.abort();
	});

	$effect(() => {
		if (!client || !active) return;
		const query = { scope, x: xAxis, y: yAxis, cluster_count: colorBy === 'cluster' ? clusterCount : 0, max_points: 1000, seed: 0 };
		const key = JSON.stringify({ query, refresh });
		if (loaded?.client === client && loaded.key === key) {
			loading = false;
			return;
		}
		const request = new AbortController();
		const combined = AbortSignal.any([signal, request.signal]);
		const source = client;
		loaded = null;
		loading = true;
		error = '';
		analysis = null;
		view = null;
		hovered = null;
		selectedCount = null;
		void source.scatter(query, combined).then((result) => {
			if (combined.aborted) return;
			loaded = { client: source, key };
			analysis = result;
		}).catch((reason: unknown) => {
			if (!combined.aborted) error = reason instanceof Error ? reason.message : 'The scatter plot could not be loaded.';
		}).finally(() => {
			if (!combined.aborted) loading = false;
		});
		return () => request.abort();
	});

	function extents(points: Point[]): Bounds {
		if (!points.length) return { minX: 0, maxX: 1, minY: 0, maxY: 1 };
		let minX = points[0].x, maxX = points[0].x, minY = points[0].y, maxY = points[0].y;
		for (const point of points) {
			minX = Math.min(minX, point.x);
			maxX = Math.max(maxX, point.x);
			minY = Math.min(minY, point.y);
			maxY = Math.max(maxY, point.y);
		}
		const padX = (maxX - minX || Math.max(Math.abs(maxX) * .05, 1)) * .07;
		const padY = (maxY - minY || Math.max(Math.abs(maxY) * .05, 1)) * .07;
		return { minX: minX - padX, maxX: maxX + padX, minY: minY - padY, maxY: maxY + padY };
	}

	function xPixel(value: number): number {
		return plot.left + width * (value - bounds.minX) / (bounds.maxX - bounds.minX);
	}

	function yPixel(value: number): number {
		return plot.bottom - height * (value - bounds.minY) / (bounds.maxY - bounds.minY);
	}

	function coordinate(event: MouseEvent): Coordinate | null {
		const matrix = svg?.getScreenCTM();
		return matrix ? new DOMPoint(event.clientX, event.clientY).matrixTransform(matrix.inverse()) : null;
	}

	function inside({ x, y }: Coordinate): boolean {
		return x >= plot.left && x <= plot.right && y >= plot.top && y <= plot.bottom;
	}

	function hit(coordinate: Coordinate): Point | undefined {
		let closest: Point | undefined;
		let min = 9 ** 2;
		for (const point of analysis?.points ?? []) {
			const position = { x: xPixel(point.x), y: yPixel(point.y) };
			const distance = (position.x - coordinate.x) ** 2 + (position.y - coordinate.y) ** 2;
			if (distance < min && inside(position)) {
				min = distance;
				closest = point;
			}
		}
		return closest;
	}

	function pointerStart(event: PointerEvent): void {
		const start = coordinate(event);
		if (event.button !== 0 || !start || !inside(start)) return;
		drag = { id: event.pointerId, start, end: start, bounds };
	}

	function pointerMove(event: PointerEvent): void {
		const end = coordinate(event);
		if (!end) return;
		if (!drag) { hovered = inside(end) ? hit(end)?.observation_id ?? null : null; return; }
		if (drag.id !== event.pointerId) return;
		// Capture after a drag starts so ordinary clicks keep their native click count.
		if (event.buttons && svg && !svg.hasPointerCapture(event.pointerId)
			&& Math.hypot(drag.start.x - end.x, drag.start.y - end.y) >= 5) svg.setPointerCapture(event.pointerId);
		drag.end = { x: Math.max(plot.left, Math.min(plot.right, end.x)), y: Math.max(plot.top, Math.min(plot.bottom, end.y)) };
		if (tool === 'pan') {
			const original = drag.bounds;
			const dx = (drag.start.x - end.x) / width * (original.maxX - original.minX);
			const dy = (end.y - drag.start.y) / height * (original.maxY - original.minY);
			view = { minX: original.minX + dx, maxX: original.maxX + dx, minY: original.minY + dy, maxY: original.maxY + dy };
		}
	}

	function pointerEnd(event: PointerEvent): void {
		if (!drag || drag.id !== event.pointerId) return;
		const end = coordinate(event);
		if (!end) { drag = null; return; }
		const short = Math.hypot(drag.start.x - end.x, drag.start.y - end.y) < 5;
		if (short && inside(end)) {
			const point = hit(end);
			if (point) onfocus(point.observation_id);
		} else if (tool === 'brush') {
			pointerMove(event);
			const area = brushArea;
			if (!area) { drag = null; return; }
			const ids = (analysis?.points ?? []).filter((point) => {
				const x = xPixel(point.x), y = yPixel(point.y);
				return x >= area.x && x <= area.x + area.width && y >= area.y && y <= area.y + area.height;
			}).map((point) => point.observation_id);
			selectedCount = ids.length;
			if (ids.length) { onbrush(ids); onfocus(ids[0]); }
		}
		drag = null;
	}

	function zoom(factor: number): void {
		const midX = (bounds.minX + bounds.maxX) / 2;
		const midY = (bounds.minY + bounds.maxY) / 2;
		const rangeX = (bounds.maxX - bounds.minX) * factor;
		const rangeY = (bounds.maxY - bounds.minY) * factor;
		if (rangeX < (domain.maxX - domain.minX) / 256 || rangeX > (domain.maxX - domain.minX) * 64) return;
		view = { minX: midX - rangeX / 2, maxX: midX + rangeX / 2, minY: midY - rangeY / 2, maxY: midY + rangeY / 2 };
	}

	function keyPlot(event: KeyboardEvent): void {
		const points = analysis?.points ?? [];
		if (!points.length) return;
		const index = points.findIndex((point) => point.observation_id === focusedId);
		const current = points[Math.max(0, index)];
		let keyHandled = true;
		if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') {
			const next = index < 0 ? 0 : (index + (event.key === 'ArrowRight' ? 1 : points.length - 1)) % points.length;
			hovered = null;
			onfocus(points[next].observation_id);
		} else if (event.key === 'Home' || event.key === 'End') {
			hovered = null;
			onfocus(points[event.key === 'Home' ? 0 : points.length - 1].observation_id);
		} else if (event.key === 'Enter') oninspect(current.observation_id);
		else if (event.key === ' ') { onfocus(current.observation_id); onselect(current.observation_id); }
		else keyHandled = false;
		if (keyHandled) event.preventDefault();
	}

	function pointColor(point: Point): string {
		if (colorBy === 'none') return 'var(--wb-accent)';
		const index = colorBy === 'source' ? sourceIndex.get(point.asset_id) : point.cluster;
		return index == null ? 'var(--wb-text-muted)' : colors[index % colors.length];
	}

	function axisTitle(axis: Axis): string { return axis.unit ? `${axis.label} (${axis.unit})` : axis.label; }
</script>

<section class="scatter" aria-label="Scientific scatter plot">
	<div class="plot-controls" class:has-clusters={colorBy === 'cluster'}>
		<label>X axis <select aria-label="X axis" bind:value={xAxis} disabled={!axes.length}>{#each axes as axis (axis.key)}<option value={axis.key}>{axisTitle(axis)}</option>{/each}</select></label>
		<label>Y axis <select aria-label="Y axis" bind:value={yAxis} disabled={!axes.length}>{#each axes as axis (axis.key)}<option value={axis.key}>{axisTitle(axis)}</option>{/each}</select></label>
		<label>Color <select aria-label="Plot color" bind:value={colorBy}><option value="source">Source</option><option value="cluster">K-means cluster</option><option value="none">None</option></select></label>
		{#if colorBy === 'cluster'}<label>Clusters <select aria-label="Cluster count" bind:value={clusterCount}>{#each [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12] as count}<option value={count}>{count}</option>{/each}</select></label>{/if}
	</div>
	{#if axesError}<p class="plot-message error" role="alert">{axesError}</p>{/if}
	{#if loading}
		<p class="plot-message" role="status">Loading scatter plot…</p>
	{:else if error}
		<p class="plot-message error" role="alert">{error}</p>
	{:else if analysis}
		<p class="plot-summary">
			<strong>{analysis.displayed_observations.toLocaleString()} points</strong> from {analysis.total_observations.toLocaleString()} matching observations
			{#if analysis.sampling !== 'full_scope'} · Deterministic sample of {analysis.evaluated_observations.toLocaleString()}{/if}
			{#if analysis.missing_observations} · {analysis.missing_observations.toLocaleString()} missing plotted values{analysis.sampling !== 'full_scope' ? ' in sample' : ''}{/if}
			{#if analysis.clustering?.clusters}
				· K-means on standardized axes · Seed {analysis.clustering.seed}
				{#if analysis.clustering.clusters < analysis.clustering.requested_clusters} · {analysis.clustering.clusters} clusters from {analysis.clustering.requested_clusters} requested{/if}
			{:else if colorBy === 'cluster' && analysis.points.length}
				· Clustering requires distinct plotted coordinates
			{/if}
		</p>
		{#if analysis.points.length}
			<div class="plot-tools" aria-label="Plot tools">
				<button type="button" aria-pressed={tool === 'brush'} onclick={() => tool = 'brush'}>Brush</button>
				<button type="button" aria-pressed={tool === 'pan'} onclick={() => tool = 'pan'}>Pan</button>
				<button type="button" aria-label="Zoom plot in" onclick={() => zoom(.75)}>+</button>
				<button type="button" aria-label="Zoom plot out" onclick={() => zoom(1.25)}>−</button>
				<button type="button" onclick={() => view = null} disabled={!view}>Reset view</button>
				<span>{#if shownSelection}{shownSelection} plotted points selected{/if}</span>
			</div>
			<!-- svelte-ignore a11y_no_noninteractive_element_interactions, a11y_no_noninteractive_tabindex (keyboard navigation for the focusable plot surface) -->
			<div class="plot-stage" bind:this={stage} role="group" tabindex="0" aria-label="Plot points. Use Left and Right to focus a point, Space to select, Enter to inspect." onkeydown={keyPlot}>
				<svg bind:this={svg} viewBox={`0 0 ${chartWidth} ${chartHeight}`} aria-hidden="true" class:pan={tool === 'pan'} onpointerdown={pointerStart} onpointermove={pointerMove} onpointerup={pointerEnd} onpointercancel={() => drag = null} onpointerleave={() => hovered = null} ondblclick={(event) => { const position = coordinate(event); const point = position && hit(position); if (point) onselect(point.observation_id); }}>
					<clipPath id="review-scatter-bounds"><rect x={plot.left} y={plot.top} {width} {height} /></clipPath>
					<rect class="grid-frame" x={plot.left} y={plot.top} {width} {height} />
					{#each ticks as tick (tick)}
						{@const tx = plot.left + tick * width}
						{@const ty = plot.bottom - tick * height}
						<line x1={tx} y1={plot.top} x2={tx} y2={plot.bottom} />
						<line x1={plot.left} y1={ty} x2={plot.right} y2={ty} />
						<text x={tx} y={plot.bottom + 19} text-anchor="middle">{decimal.format(bounds.minX + (bounds.maxX - bounds.minX) * tick)}</text>
						<text x={plot.left - 8} y={ty + 4} text-anchor="end">{decimal.format(bounds.minY + (bounds.maxY - bounds.minY) * tick)}</text>
					{/each}
					<text class="axis-title" x={plot.left + width / 2} y={plot.bottom + 45} text-anchor="middle">{axisTitle(analysis.x)}</text>
					<text class="axis-title" transform={`translate(18 ${plot.top + height / 2}) rotate(-90)`} text-anchor="middle">{axisTitle(analysis.y)}</text>
					<g clip-path="url(#review-scatter-bounds)">
						{#each analysis.points as point (point.observation_id)}
							<circle data-plot-point={point.observation_id} cx={xPixel(point.x)} cy={yPixel(point.y)} r={selectedIds.has(point.observation_id) ? 5 : 3.4} fill={pointColor(point)} class:selected={selectedIds.has(point.observation_id)} />
						{/each}
						{#if activePoint}<circle class="focused" cx={xPixel(activePoint.x)} cy={yPixel(activePoint.y)} r="7" />{/if}
						{#if brushArea}<rect class="brush" {...brushArea} />{/if}
					</g>
				</svg>
			</div>
			{#if colorBy === 'source' || (colorBy === 'cluster' && analysis.clustering?.clusters)}
				<ul class="legend" aria-label="Plot legend">
					{#if colorBy === 'source'}
						{#each sourceList as [id, source], index (id)}<li><span style:background={colors[index]}></span>{source.label}</li>{/each}
						{#if sources.length > sourceList.length}<li><span style:background="var(--wb-text-muted)"></span>{sources.length - sourceList.length} other sources</li>{/if}
					{:else if analysis.clustering}
						{#each Array(analysis.clustering.clusters) as _, index (index)}<li><span style:background={colors[index]}></span>Cluster {index + 1}</li>{/each}
					{/if}
				</ul>
			{/if}
			<div class="point-detail" aria-live="polite">
				{#if activePoint}
					<strong>{activePoint.asset_filename}</strong> · X {decimal.format(activePoint.x)} {analysis.x.unit} · Y {decimal.format(activePoint.y)} {analysis.y.unit}
					{#if activePoint.cluster != null} · Cluster {activePoint.cluster + 1}{/if}
				{:else}Click a point to inspect it. Drag with Brush to add displayed points to the selection.{/if}
			</div>
			{#if selectedCount !== null}<span class="screen-reader" role="status">{selectedCount} displayed points inside brush</span>{/if}
		{:else}
			<p class="plot-message">No observations in this scope have both plotted values.</p>
		{/if}
	{/if}
</section>

<style>
	.scatter { height: 100%; min-height: 0; overflow: auto; color: var(--wb-text); background: var(--wb-surface); container-type: inline-size; }
	.plot-tools, .legend { display: flex; flex-wrap: wrap; align-items: end; gap: .45rem .65rem; }
	.plot-controls { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)) minmax(0, .58fr); gap: .45rem .65rem; padding: .5rem .7rem; border-bottom: 1px solid var(--wb-divider); background: var(--wb-surface-subtle); }
	.plot-controls.has-clusters { grid-template-columns: repeat(2, minmax(0, 1fr)) minmax(0, .68fr) minmax(0, .35fr); }
	label { display: grid; gap: .2rem; min-width: 0; }
	select { min-height: var(--wb-control-compact); width: 100%; }
	@container (max-width: 550px) { .plot-controls, .plot-controls.has-clusters { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
	.plot-summary, .plot-message, .point-detail { margin: 0; padding: .55rem .7rem; color: var(--wb-text-secondary); font-size: var(--wb-font-small); }
	.plot-summary strong, .point-detail strong { color: var(--wb-text); }
	.plot-message.error { color: var(--wb-bad); }
	.plot-tools { gap: .3rem; align-items: center; padding: 0 .7rem .35rem; }
	.plot-tools button { padding: .2rem .55rem; min-height: var(--wb-control-compact); color: var(--wb-text); border: 1px solid var(--wb-divider-strong); background: var(--wb-surface-raised); }
	button[aria-pressed='true'] { color: var(--wb-accent-strong); background: var(--wb-accent-soft); }
	.plot-tools span { margin-left: .4rem; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }
	.plot-stage { width: 100%; min-height: 15rem; padding: 0 .55rem; }
	.plot-stage:focus-visible { outline: 2px solid var(--wb-accent); outline-offset: -2px; }
	svg { width: 100%; display: block; max-height: 53vh; min-height: 15rem; cursor: crosshair; touch-action: none; }
	/* The hover ring can appear between clicks. Keep the SVG as their common target. */
	svg > * { pointer-events: none; }
	svg.pan { cursor: grab; }
	svg.pan:active { cursor: grabbing; }
	.grid-frame { fill: var(--wb-bg); stroke: var(--wb-divider-strong); }
	line { stroke: var(--wb-divider); stroke-width: .75; }
	text { fill: var(--wb-text-secondary); font-size: 12px; font-variant-numeric: tabular-nums; }
	.axis-title { fill: var(--wb-text); font-size: 14px; font-weight: 700; }
	circle { opacity: .82; }
	circle.selected, circle.focused { opacity: 1; stroke: var(--wb-text); stroke-width: 1.65; }
	circle.focused { fill: none; }
	.brush { fill: var(--wb-accent); fill-opacity: .16; stroke: var(--wb-accent); }
	.legend { align-items: center; margin: 0; padding: .4rem .7rem; list-style: none; max-height: 5rem; overflow: auto; }
	.legend li { display: flex; align-items: center; gap: .3rem; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }
	.legend span { width: .55rem; height: .55rem; border-radius: 50%; }
	.point-detail { border-top: 1px solid var(--wb-divider); }
	.screen-reader { position: absolute; width: 1px; height: 1px; padding: 0; overflow: hidden; clip-path: inset(50%); }
</style>
