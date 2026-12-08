<script lang="ts">
	import type { PelagiaClient, Schema } from '@pelagia/api-client';
	import { transformed, type PlotDefinition, type PlotBounds, type PlotTransform } from './plotFilters';
	let { client, signal, scope, plot, active, refresh, onupdate, onfocus, umap }: {
		client: PelagiaClient | null; signal: AbortSignal; scope: Schema['ObservationScope']; plot: PlotDefinition;
		active: boolean; refresh: number; onupdate: (next: PlotDefinition) => void; onfocus: (id: string) => void; umap: boolean;
	} = $props();
	const clusterColors = ['#3688c7', '#d47c34', '#329678', '#af71c3', '#c95877', '#7b8c3c'];
	let analysis = $state<Schema['ScatterAnalysis'] | null>(null);
	let axes = $state<Schema['AxisDescriptor'][]>([]);
	let busy = $state(false), error = $state('');
	let loaded: { client: PelagiaClient; key: string } | null = null;
	let svg = $state<SVGSVGElement>();
	let draft = $state<PlotBounds | null>(null);
	type Drag = { id: number; mode: 'draw' | 'move' | 'start' | 'end'; x: number; y: number; initial: PlotBounds | null };
	let drag = $state<Drag | null>(null);
	const points = $derived((analysis?.points ?? []).flatMap((point) => {
		const x = transformed(point.x, plot.xTransform), y = transformed(point.y, plot.yTransform);
		return x === null || y === null ? [] : [{ ...point, x, y }];
	}));
	const domain = $derived.by(() => {
		if (!points.length) return { minX: 0, maxX: 1, minY: 0, maxY: 1 };
		const xs = points.map((point) => point.x), ys = points.map((point) => point.y);
		const minX = Math.min(...xs), maxX = Math.max(...xs), minY = Math.min(...ys), maxY = Math.max(...ys);
		const px = (maxX - minX || 1) * .05, py = (maxY - minY || 1) * .05;
		return { minX: minX - px, maxX: maxX + px, minY: minY - py, maxY: maxY + py };
	});
	const bounds = $derived(draft ?? plot.bounds);
	const px = (x: number) => 58 + (x - domain.minX) / (domain.maxX - domain.minX) * 520;
	const py = (y: number) => 170 - (y - domain.minY) / (domain.maxY - domain.minY) * 150;
	const axisLabel = (key: string, fallback: string) => umap && key.startsWith('analysis_component_') ? `UMAP ${key.split('_').at(-1)}` : fallback;
	const title = (key: string, transform: PlotTransform) => {
		const axis = axes.find((axis) => axis.key === key);
		const name = axisLabel(key, `${axis?.label ?? key}${axis?.unit ? ` (${axis.unit})` : ''}`);
		return transform === 'linear' ? name : `${transform === 'reciprocal' ? '1/x' : transform} · ${name}`;
	};
	$effect(() => {
		if (!client) return;
		const abort = new AbortController(), combined = AbortSignal.any([signal, abort.signal]);
		void client.scatterAxes(combined).then((result) => { if (!combined.aborted) axes = result; }).catch(() => {});
		return () => abort.abort();
	});
	$effect(() => {
		if (!client || !active) return;
		const request = { scope, x: plot.x, y: plot.y, max_points: 1000, cluster_count: 0, seed: 0 };
		const key = JSON.stringify({ request, refresh });
		if (loaded?.client === client && loaded.key === key) { busy = false; return; }
		const source = client;
		const abort = new AbortController(), combined = AbortSignal.any([signal, abort.signal]);
		busy = true; error = '';
		void client.scatter(request, combined).then((result) => { if (!combined.aborted) { analysis = result; loaded = { client: source, key }; } })
			.catch((reason: unknown) => { if (!combined.aborted) { analysis = null; loaded = null; error = reason instanceof Error ? reason.message : 'Plot unavailable.'; } })
			.finally(() => { if (!combined.aborted) busy = false; });
		return () => abort.abort();
	});
	function coordinate(event: PointerEvent): { x: number; y: number } {
		const matrix = svg?.getScreenCTM();
		const value = matrix ? new DOMPoint(event.clientX, event.clientY).matrixTransform(matrix.inverse()) : new DOMPoint();
		return { x: domain.minX + (Math.max(58, Math.min(578, value.x)) - 58) / 520 * (domain.maxX - domain.minX),
			y: domain.minY + (170 - Math.max(20, Math.min(170, value.y))) / 150 * (domain.maxY - domain.minY) };
	}
	function start(event: PointerEvent, mode: Drag['mode'] = 'draw') {
		if (!analysis || busy || event.button !== 0) return;
		event.preventDefault(); event.stopPropagation();
		const value = coordinate(event);
		drag = { id: event.pointerId, mode, ...value, initial: plot.bounds ? { ...plot.bounds } : null };
		draft = mode === 'draw' ? { minX: value.x, maxX: value.x, minY: value.y, maxY: value.y } : plot.bounds;
		svg?.setPointerCapture(event.pointerId);
	}
	function move(event: PointerEvent) {
		if (!drag || drag.id !== event.pointerId) return;
		const value = coordinate(event), initial = drag.initial;
		if (drag.mode === 'move' && initial) {
			const dx = value.x - drag.x, dy = value.y - drag.y;
			draft = { minX: initial.minX + dx, maxX: initial.maxX + dx, minY: initial.minY + dy, maxY: initial.maxY + dy };
		} else {
			const anchor = initial && drag.mode !== 'draw' ? (drag.mode === 'start' ? { x: initial.maxX, y: initial.minY } : { x: initial.minX, y: initial.maxY }) : { x: drag.x, y: drag.y };
			draft = { minX: Math.min(anchor.x, value.x), maxX: Math.max(anchor.x, value.x), minY: Math.min(anchor.y, value.y), maxY: Math.max(anchor.y, value.y) };
		}
	}
	function end(event: PointerEvent) {
		if (!drag || drag.id !== event.pointerId) return;
		const next = draft;
		const pointer = coordinate(event);
		const moved = Math.hypot(px(pointer.x) - px(drag.x), py(pointer.y) - py(drag.y));
		if (svg?.hasPointerCapture(event.pointerId)) svg.releasePointerCapture(event.pointerId);
		drag = null; draft = null;
		if (moved >= 4 && next && next.maxX > next.minX && next.maxY > next.minY) onupdate({ ...plot, bounds: next });
		else { const value = coordinate(event); const closest = points.reduce<(typeof points)[number] | undefined>((best, point) => !best || Math.hypot(px(point.x) - px(value.x), py(point.y) - py(value.y)) < Math.hypot(px(best.x) - px(value.x), py(best.y) - py(value.y)) ? point : best, undefined); if (closest && Math.hypot(px(closest.x) - px(value.x), py(closest.y) - py(value.y)) < 10) onfocus(closest.observation_id); }
	}
	function axisChange(axis: 'x' | 'y', key: string, transform: PlotTransform) {
		onupdate({ ...plot, [axis]: key, [`${axis}Transform`]: transform, bounds: null });
	}
	function numericBounds(key: keyof PlotBounds, value: string) {
		if (!plot.bounds || !value.trim() || !Number.isFinite(Number(value))) return;
		const next = { ...plot.bounds, [key]: Number(value) };
		if (next.maxX >= next.minX && next.maxY >= next.minY) onupdate({ ...plot, bounds: next });
	}
</script>

<section class="filter-plot" aria-label="Plot filter" aria-busy={busy}>
	<header>
		{#each ['x', 'y'] as side}
			{@const axis = side as 'x' | 'y'}
			<button type="button" popovertarget={`axis-${plot.id}-${axis}`} aria-label={`Edit ${axis.toUpperCase()} axis`}>{axis.toUpperCase()}: {title(plot[axis], axis === 'x' ? plot.xTransform : plot.yTransform)}</button>
			<div class="axis-menu" id={`axis-${plot.id}-${axis}`} popover="auto">
				<label>{axis.toUpperCase()} parameter<select aria-label={`${axis.toUpperCase()} axis`} value={plot[axis]} onchange={(event) => axisChange(axis, event.currentTarget.value, axis === 'x' ? plot.xTransform : plot.yTransform)}>{#each axes.filter((field) => scope.analysis_product_id || !field.key.startsWith('analysis_component_')) as field}<option value={field.key}>{axisLabel(field.key, `${field.label}${field.unit ? ` (${field.unit})` : ''}`)}</option>{/each}</select></label>
				<label>Transform<select aria-label={`${axis.toUpperCase()} transform`} value={axis === 'x' ? plot.xTransform : plot.yTransform} onchange={(event) => axisChange(axis, plot[axis], event.currentTarget.value as PlotTransform)}><option value="linear">Linear</option><option value="log10">Log10 · positive values</option><option value="sqrt">Square root · nonnegative</option><option value="reciprocal">Reciprocal (1/x) · nonzero</option></select></label>
			</div>
		{/each}
		{#if plot.bounds}<button type="button" onclick={() => onupdate({ ...plot, bounds: null })}>Clear rectangle</button>{/if}
	</header>
	{#if error}<p role="alert">{error}</p>{/if}
	<!-- Pointer interaction has the equivalent numeric bounds controls below. -->
	<!-- svelte-ignore a11y_no_static_element_interactions -->
	<svg bind:this={svg} viewBox="0 0 600 200" aria-label="Scatter filter plot" onpointerdown={(event) => start(event)} onpointermove={move} onpointerup={end} onpointercancel={() => { drag = null; draft = null; }}>
		<defs><clipPath id={`clip-${plot.id}`}><rect x="58" y="20" width="520" height="150" /></clipPath></defs>
		<rect class="frame" x="58" y="20" width="520" height="150" />
		{#each [0, .5, 1] as tick}
			<text x={58 + tick * 520} y="188" text-anchor="middle">{(domain.minX + tick * (domain.maxX - domain.minX)).toPrecision(3)}</text>
			<text x="52" y={174 - tick * 150} text-anchor="end">{(domain.minY + tick * (domain.maxY - domain.minY)).toPrecision(3)}</text>
		{/each}
		<g clip-path={`url(#clip-${plot.id})`}>
			{#each points as point (point.observation_id)}
				{@const cluster = umap ? point.cluster : null}
				<circle data-plot-point={point.observation_id} cx={px(point.x)} cy={py(point.y)} r="2.3"
					style:fill={cluster == null ? undefined : cluster < 0 ? 'var(--wb-text-secondary)' : clusterColors[cluster % clusterColors.length]}>
					<title>{point.asset_filename} · {point.observation_id}{cluster == null ? '' : cluster < 0 ? ' · Noise' : ` · Cluster ${cluster + 1}`}</title>
				</circle>
			{/each}
			{#if bounds}<rect class="inclusion" x={px(bounds.minX)} y={py(bounds.maxY)} width={px(bounds.maxX) - px(bounds.minX)} height={py(bounds.minY) - py(bounds.maxY)} onpointerdown={(event) => start(event, 'move')} />
				{#each ['start', 'end'] as mode}<rect class="handle" x={px(mode === 'start' ? bounds.minX : bounds.maxX) - 4} y={py(mode === 'start' ? bounds.maxY : bounds.minY) - 4} width="8" height="8" onpointerdown={(event) => start(event, mode as 'start' | 'end')} />{/each}
			{/if}
		</g>
	</svg>
	<footer><span role="status">{busy ? 'Updating…' : `${points.length.toLocaleString()} displayed${analysis?.sampling && analysis.sampling !== 'full_scope' ? ' · sampled' : ''}`}</span><span>{(analysis?.points.length ?? 0) - points.length} displayed values outside transform domain</span></footer>
	<details><summary>{plot.bounds ? 'Rectangle bounds · full dataset filter' : 'Set rectangle bounds'}</summary>
		{#if bounds}<div class="bounds">{#each ['minX', 'maxX', 'minY', 'maxY'] as key}<label>{key}<input aria-label={`Rectangle ${key}`} type="number" step="any" value={bounds[key as keyof PlotBounds]} onchange={(event) => numericBounds(key as keyof PlotBounds, event.currentTarget.value)} /></label>{/each}</div>
		{:else}<button type="button" disabled={busy || !points.length} onclick={() => onupdate({ ...plot, bounds: { ...domain } })}>Start with displayed bounds</button>{/if}
		<p>Each rectangle includes matching ROIs across every page. Plots combine with AND; this plot shows the other plots' filters.</p>
	</details>
</section>

<style>
	.filter-plot { min-width: 0; background: var(--wb-surface); color: var(--wb-text); }.filter-plot header, footer { display: flex; flex-wrap: wrap; gap: .25rem .5rem; align-items: center; padding: .3rem .5rem; font-size: var(--wb-font-caption); }header button { min-height: var(--wb-control-compact); max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }svg { display: block; width: 100%; max-height: 200px; touch-action: none; cursor: crosshair; }text { fill: var(--wb-text-secondary); font-size: 10px; }.frame { fill: var(--wb-surface-subtle); stroke: var(--wb-divider); }circle { fill: var(--wb-accent); opacity: .6; }.inclusion { fill: var(--wb-accent); fill-opacity: .14; stroke: var(--wb-accent-strong); cursor: move; }.handle { fill: var(--wb-accent-strong); cursor: nwse-resize; }.axis-menu { max-width: min(24rem, 90vw); padding: .6rem; border: 1px solid var(--wb-divider-strong); color: var(--wb-text); background: var(--wb-surface); }label { display: grid; gap: .2rem; font-size: var(--wb-font-caption); }select, input { min-width: 0; width: 100%; }details { padding: .2rem .5rem; font-size: var(--wb-font-caption); color: var(--wb-text-secondary); }summary { cursor: pointer; }.bounds { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .3rem; }p { margin: .3rem 0; }
</style>
