import type { Schema } from '@pelagia/api-client';

export const geometryFields = [
	{ key: 'bbox_area', axis: 'bbox_area_px2', label: 'Bounding box area', unit: 'px²', scale: 'sqrt' },
	{ key: 'aspect_ratio', axis: 'aspect_ratio', label: 'Aspect ratio', unit: 'W/H', scale: 'linear' },
	{ key: 'contour_area', axis: 'contour_area_px2', label: 'Contour area', unit: 'px²', scale: 'sqrt' },
] as const;

export type GeometryField = typeof geometryFields[number];
export type GeometryKey = GeometryField['key'];
export type GeometryRange = { minimum?: number; maximum?: number };
export type GeometryRanges = Partial<Record<GeometryKey, GeometryRange>>;
export type GeometryDomains = Schema['GeometryBounds'];

export function geometryPlotRanges(ranges: GeometryRanges) {
	return geometryFields.flatMap(({ key, axis }) => {
		const range = ranges[key];
		return range && (range.minimum !== undefined || range.maximum !== undefined)
			? [{ axis, transform: 'linear' as const, ...range }] : [];
	});
}

export function geometryRangeLabel(range: GeometryRange): string {
	const number = new Intl.NumberFormat(undefined, { maximumSignificantDigits: 6 });
	if (range.minimum !== undefined && range.maximum !== undefined) {
		return `${number.format(range.minimum)}–${number.format(range.maximum)}`;
	}
	if (range.minimum !== undefined) return `≥ ${number.format(range.minimum)}`;
	return range.maximum === undefined ? '' : `≤ ${number.format(range.maximum)}`;
}

