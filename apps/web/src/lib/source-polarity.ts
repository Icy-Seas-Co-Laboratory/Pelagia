/**
 * Registered polarity values describe the expected foreground after the
 * acquisition field is normalized. They are immutable source facts, not a
 * display preference or a request to rewrite source pixels.
 */
export type SourceForegroundPolarity = 'dark' | 'bright';

export function formatSourcePolarity(value: SourceForegroundPolarity | string | null | undefined): string {
	if (value === 'dark') return 'Light-field (light background · invert)';
	if (value === 'bright') return 'Dark-field (dark background · keep)';
	return 'Unspecified';
}
