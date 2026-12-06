/** Shared presentation preference for ROI tile renderers.
 *
 * This is deliberately display-only: source-pixel packing never changes image
 * payloads, calibration, measurements, or derived products. Other workspaces
 * may opt in without coupling to Review query state.
 */
export type GalleryDisplayMode = 'fit' | 'original';
export type GalleryDisplayPreferences = { mode: GalleryDisplayMode; scale: number };

const key = 'pelagia.review.gallery.v2';
const legacyKey = 'pelagia.review.gallery.v1';
const defaults: GalleryDisplayPreferences = { mode: 'fit', scale: 1 };

export function loadGalleryDisplayPreferences(storage: Storage | null = typeof localStorage === 'undefined' ? null : localStorage): GalleryDisplayPreferences {
	try {
		const parsed = JSON.parse(storage?.getItem(key) ?? storage?.getItem(legacyKey) ?? '{}') as { mode?: GalleryDisplayMode | 'normalize'; scale?: number };
		return {
			// Normalize height was display-only legacy behavior. Fit is the closest
			// replacement because it does not claim a source-pixel scale.
			mode: parsed.mode === 'original' ? 'original' : 'fit',
			scale: typeof parsed.scale === 'number' && parsed.scale >= .5 && parsed.scale <= 3 ? parsed.scale : defaults.scale,
		};
	} catch { return { ...defaults }; }
}

export function saveGalleryDisplayPreferences(preferences: GalleryDisplayPreferences, storage: Storage | null = typeof localStorage === 'undefined' ? null : localStorage): void {
	try { storage?.setItem(key, JSON.stringify(preferences)); } catch { /* Presentation preferences are optional. */ }
}
