import { newRequestId } from '@pelagia/desktop-ui/request-id';
import type { Schema } from '@pelagia/api-client';

export type PlotTransform = 'linear' | 'log10' | 'sqrt' | 'reciprocal';
export type PlotBounds = { minX: number; maxX: number; minY: number; maxY: number };
export type PlotDefinition = {
	id: string; x: Schema['AxisDescriptor']['key']; y: Schema['AxisDescriptor']['key'];
	xTransform: PlotTransform; yTransform: PlotTransform; bounds: PlotBounds | null;
};
export type PlotRange = { axis: string; transform: PlotTransform; minimum: number; maximum: number };

export function transformed(value: number, transform: PlotTransform): number | null {
	if (!Number.isFinite(value)) return null;
	const result = transform === 'log10' ? (value > 0 ? Math.log10(value) : NaN)
		: transform === 'sqrt' ? (value >= 0 ? Math.sqrt(value) : NaN)
			: transform === 'reciprocal' ? (value !== 0 ? 1 / value : NaN) : value;
	return Number.isFinite(result) ? result : null;
}

export function rangesForPlots(plots: PlotDefinition[], excludingId?: string): PlotRange[] {
	return plots.flatMap((plot) => !plot.bounds || plot.id === excludingId ? [] : [
		{ axis: plot.x, transform: plot.xTransform, minimum: plot.bounds.minX, maximum: plot.bounds.maxX },
		{ axis: plot.y, transform: plot.yTransform, minimum: plot.bounds.minY, maximum: plot.bounds.maxY },
	]);
}

export function newPlot(): PlotDefinition {
	return { id: newRequestId(), x: 'area_px2', y: 'perimeter_px', xTransform: 'linear', yTransform: 'linear', bounds: null };
}
