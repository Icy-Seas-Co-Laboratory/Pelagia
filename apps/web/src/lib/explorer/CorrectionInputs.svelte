<script lang="ts">
	import type { ExplorerCorrectionInput } from './types';

	let { mode, binding, windowSize, disabled = false, onchange, onvaliditychange }: {
		mode: string;
		binding: ExplorerCorrectionInput | null;
		/** The normalized preprocessing setting, used for a new binding. */
		windowSize?: number;
		disabled: boolean;
		onchange: (input: ExplorerCorrectionInput | null) => void;
		onvaliditychange?: (valid: boolean) => void;
	} = $props();

	function validWindow(value: unknown): value is number {
		return typeof value === 'number' && Number.isSafeInteger(value) && value >= 1;
	}
	function correctionMethod(value: string): value is ExplorerCorrectionInput['method'] {
		return value === 'mean_background' || value === 'flatfield_profile';
	}

	const matchingBinding = $derived(binding?.method === mode ? binding : null);
	const legacyBinding = $derived(Boolean(matchingBinding?.support_frames?.length) && !validWindow(matchingBinding?.window_size));
	const configuredWindow = $derived(validWindow(windowSize) ? windowSize : 1);
	const selectedWindow = $derived(legacyBinding ? null : validWindow(matchingBinding?.window_size) ? matchingBinding.window_size : configuredWindow);
	let invalidWindow = $state(false);

	// New correction modes must be immediately previewable. A persisted support
	// population has different semantics, so it is deliberately left intact
	// until the scientist explicitly chooses a replacement window.
	$effect(() => {
		if (!correctionMethod(mode) || legacyBinding || validWindow(matchingBinding?.window_size)) {
			return;
		}
		if (disabled) {
			return;
		}
		onchange({ method: mode, window_size: configuredWindow });
		onvaliditychange?.(true);
	});

	function setWindow(event: Event): void {
		const next = Number((event.currentTarget as HTMLInputElement).value);
		if (!Number.isSafeInteger(next) || next < 1 || !correctionMethod(mode)) {
			invalidWindow = true;
			onvaliditychange?.(false);
			return;
		}
		invalidWindow = false;
		onvaliditychange?.(true);
		onchange({ method: mode, window_size: next });
	}
</script>

<fieldset class="correction-inputs" aria-label="Correction window">
	<legend>Correction window</legend>
	<label><span>Centered source frames</span><input aria-label="Correction window" type="number" min="1" step="1" inputmode="numeric" value={selectedWindow == null ? '' : String(selectedWindow)} placeholder={legacyBinding ? 'Choose window' : '1'} disabled={disabled} oninput={setWindow} /></label>
	<p class="help">1 uses the current frame. 3 averages the previous, current and next frames: pixelwise for background, or by line-scan intensity for flatfield. At an asset boundary, the window shifts to keep its requested width; sources with fewer frames are refused. Even windows include one extra following frame.</p>
	{#if legacyBinding}<p class="state" role="status">This saved experiment uses explicit correction support frames. Choose a correction window to replace it; the saved reference remains unchanged until then.</p>{/if}
	{#if invalidWindow}<p class="state error" role="alert">Correction window must be a whole number of at least 1.</p>{/if}
</fieldset>

<style>
	.correction-inputs { display: grid; grid-template-columns: repeat(auto-fit, minmax(12rem, 1fr)); gap: .45rem .75rem; min-width: 0; margin: .5rem 0; padding: .5rem; border: 1px solid var(--wb-divider); }
	legend { padding: 0 .25rem; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); font-weight: 700; }
	label { display: grid; gap: .2rem; min-width: 0; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }
	input { min-width: 0; width: 100%; box-sizing: border-box; background: var(--wb-surface); color: var(--wb-text); }
	.help, .state { grid-column: 1 / -1; margin: 0; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }
	.error { color: var(--wb-bad); }
</style>
