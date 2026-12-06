import { expect, test } from '@playwright/test';
import { rangesForPlots, transformed, type PlotDefinition } from '../src/lib/review/plotFilters';

test('plot filter transforms preserve valid negative log coordinates and reciprocal domains', () => {
	expect(transformed(.1, 'log10')).toBeCloseTo(-1);
	expect(transformed(0, 'log10')).toBeNull();
	expect(transformed(-1, 'log10')).toBeNull();
	expect(transformed(0, 'sqrt')).toBe(0);
	expect(transformed(-1, 'sqrt')).toBeNull();
	expect(transformed(-2, 'reciprocal')).toBe(-.5);
	expect(transformed(0, 'reciprocal')).toBeNull();
	expect(transformed(Infinity, 'linear')).toBeNull();
});

test('plot filter ranges retain each rectangle and exclude only a plot own facet', () => {
	const plot: PlotDefinition = { id: 'a', x: 'area_px2', y: 'perimeter_px', xTransform: 'log10', yTransform: 'linear', bounds: { minX: -2, maxX: 3, minY: 0, maxY: 5 } };
	const second: PlotDefinition = { ...plot, id: 'b', x: 'mean_gray_value', bounds: { minX: 0, maxX: 2, minY: 0, maxY: 4 } };
	expect(rangesForPlots([plot, second])).toHaveLength(4);
	expect(rangesForPlots([plot, second], 'a')).toEqual([
		{ axis: 'mean_gray_value', transform: 'log10', minimum: 0, maximum: 2 },
		{ axis: 'perimeter_px', transform: 'linear', minimum: 0, maximum: 4 },
	]);
	expect(rangesForPlots([{ ...plot, bounds: null }])).toEqual([]);
});
