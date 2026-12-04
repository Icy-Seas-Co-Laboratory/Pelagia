export type SourcePoint = { x: number; y: number };
export type SourceBounds = SourcePoint & { width: number; height: number };
export type ScientificViewportMode = 'fit' | 'actual' | 'manual';

/** A display-only view expressed as one exact rectangle in source-frame pixels. */
export type ScientificImageViewport = {
	contextKey: string;
	mode: ScientificViewportMode;
	bounds: SourceBounds;
	revision: number;
};

export function validScientificViewport(value: ScientificImageViewport | null | undefined, contextKey: string): value is ScientificImageViewport {
	const bounds = (value as { bounds?: SourceBounds } | null | undefined)?.bounds;
	return Boolean(
		value && bounds && typeof bounds === 'object' && contextKey && value.contextKey === contextKey &&
		(value.mode === 'fit' || value.mode === 'actual' || value.mode === 'manual') &&
		finite(bounds.x) && finite(bounds.y) &&
		finite(bounds.width) && bounds.width > 0 &&
		finite(bounds.height) && bounds.height > 0 &&
		Number.isInteger(value.revision) && value.revision >= 0
	);
}

function finite(value: number): boolean {
	return Number.isFinite(value);
}
