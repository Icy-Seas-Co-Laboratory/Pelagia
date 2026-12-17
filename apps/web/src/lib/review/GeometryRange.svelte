<script lang="ts">
	import type { GeometryDomains, GeometryField, GeometryKey, GeometryRange } from './geometryFilters';

	let { field, domain, range, onchange }: {
		field: GeometryField;
		domain?: GeometryDomains[GeometryKey];
		range?: GeometryRange;
		onchange: (range: GeometryRange) => void;
	} = $props();

	const bounds = ['minimum', 'maximum'] as const;
	type Bound = typeof bounds[number];
	let draft = $state<{ bound: Bound; value: number } | null>(null);
	const active = $derived(range?.minimum !== undefined || range?.maximum !== undefined);
	const hasDomain = $derived(
		domain?.minimum != null && domain.maximum != null && domain.maximum > domain.minimum,
	);
	const lower = $derived(toSlider(domain?.minimum ?? 0, field.scale));
	const upper = $derived(toSlider(domain?.maximum ?? 1, field.scale));
	const low = $derived(position('minimum', range?.minimum, draft, lower, upper, field.scale));
	const high = $derived(position('maximum', range?.maximum, draft, lower, upper, field.scale));

	function toSlider(value: number, scale: GeometryField['scale']): number {
		return scale === 'sqrt' ? Math.sqrt(value) : value;
	}
	function fromSlider(value: number): number {
		return Number((field.scale === 'sqrt' ? value ** 2 : value).toPrecision(8));
	}
	function position(bound: Bound, value: number | undefined, drag: typeof draft,
		minimum: number, maximum: number, scale: GeometryField['scale']): number {
		if (drag?.bound === bound) return drag.value;
		if (value === undefined) return bound === 'minimum' ? minimum : maximum;
		return Math.min(maximum, Math.max(minimum, toSlider(value, scale)));
	}
	function percent(value: number): number {
		return upper > lower ? 100 * (value - lower) / (upper - lower) : 0;
	}
	function selectValue(bound: Bound, value?: number): number | undefined {
		const next = { ...range };
		const other = next[bound === 'minimum' ? 'maximum' : 'minimum'];
		if (value !== undefined && other !== undefined) {
			value = bound === 'minimum' ? Math.min(value, other) : Math.max(value, other);
		}
		next[bound] = value;
		onchange(next);
		return value;
	}
	function slide(bound: Bound, input: HTMLInputElement): number {
		const value = Math.max(bound === 'minimum' ? lower : low, Math.min(bound === 'minimum' ? high : upper, input.valueAsNumber));
		input.valueAsNumber = value;
		return value;
	}
	function finishSlide(bound: Bound, input: HTMLInputElement): void {
		const value = slide(bound, input);
		draft = null;
		if (value === (bound === 'minimum' ? lower : upper)) {
			selectValue(bound);
			return;
		}
		const endpoint = value === lower ? domain?.minimum : value === upper ? domain?.maximum : undefined;
		selectValue(bound, endpoint ?? fromSlider(value));
	}
	function numberChanged(bound: Bound, input: HTMLInputElement): void {
		if (!input.validity.valid) {
			input.value = range?.[bound]?.toString() ?? '';
			return;
		}
		input.value = selectValue(bound, input.value === '' ? undefined : input.valueAsNumber)?.toString() ?? '';
	}
</script>

<fieldset>
	<legend title={field.scale === 'sqrt' ? 'Slider positions use square-root spacing. Values are in square pixels.' : 'Bounding-box width divided by height.'}>{field.label} <span>({field.unit})</span></legend>
	{#if hasDomain}
		<div class="track" style:--low={`${percent(low)}%`} style:--high={`${percent(high)}%`}>
			{#each bounds as bound}
				{@const position = bound === 'minimum' ? low : high}
				<input type="range" aria-label={`${field.label} ${bound} slider`}
					aria-valuetext={`${fromSlider(position)} ${field.unit}`}
					min={lower} max={upper} step="any" value={position}
					oninput={(event) => draft = { bound, value: slide(bound, event.currentTarget) }}
					onchange={(event) => finishSlide(bound, event.currentTarget)}
					onblur={() => draft = null} />
			{/each}
		</div>
	{/if}
	<div class="values">
		{#each bounds as bound}
			<label>
				<span>{bound === 'minimum' ? 'Min' : 'Max'}</span>
				<input type="number" aria-label={`${field.label} ${bound} value`} min="0" step="any"
					value={range?.[bound] ?? ''} placeholder={domain?.[bound] == null ? 'Any' : String(Number(domain[bound].toPrecision(6)))}
					onchange={(event) => numberChanged(bound, event.currentTarget)} />
			</label>
		{/each}
		{#if active}<button type="button" aria-label={`Clear ${field.label.toLowerCase()} filter`} onclick={() => onchange({})}>×</button>{/if}
	</div>
</fieldset>

<style>
	fieldset { margin: 0; padding: .25rem 0 .45rem; min-width: 0; border: 0; border-bottom: 1px solid var(--wb-divider); }
	legend { padding: 0; font-size: var(--wb-font-caption); font-weight: 700; }
	legend span { font-weight: 400; color: var(--wb-text-secondary); }
	.track { position: relative; height: 1.5rem; margin-inline: 2px; background: linear-gradient(to right, var(--wb-divider-strong) 0 var(--low), var(--wb-accent-strong) var(--low) var(--high), var(--wb-divider-strong) var(--high) 100%) center / calc(100% - 14px) 3px no-repeat; }
	.track input { appearance: none; position: absolute; inset: 0; width: 100%; min-height: 0; margin: 0; padding: 0; border: 0; background: transparent; pointer-events: none; }
	.track input:focus { z-index: 1; }
	.track input::-webkit-slider-thumb { appearance: none; width: 15px; height: 15px; border: 2px solid var(--wb-accent-strong); border-radius: 50%; background: var(--wb-surface); cursor: grab; pointer-events: auto; }
	.track input::-moz-range-thumb { width: 12px; height: 12px; border: 2px solid var(--wb-accent-strong); border-radius: 50%; background: var(--wb-surface); cursor: grab; pointer-events: auto; }
	.values { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)) auto; align-items: center; gap: .25rem; }
	.values label { display: flex; align-items: center; gap: .25rem; min-width: 0; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }
	.values input { width: 100%; min-width: 0; min-height: 1.65rem; padding: .15rem .2rem; }
	.values button { min-height: 1.65rem; padding: 0 .3rem; }
</style>
