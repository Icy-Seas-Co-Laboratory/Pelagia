<script lang="ts">
	import type { PresetCompatibility } from './types';
	import { formatSourcePolarity } from '../source-polarity';
	let { value = $bindable<PresetCompatibility>(), disabled = false }: { value: PresetCompatibility; disabled?: boolean } = $props();
	function toggle(field: keyof PresetCompatibility, item: PresetCompatibility[typeof field][number], checked: boolean): void {
		const current = value[field];
		value = { ...value, [field]: checked ? [...current, item] : current.filter((entry) => entry !== item) };
	}
</script>

<fieldset class="compatibility"><legend>Scientific compatibility</legend><p>Leave all choices clear to allow any registered source. These constraints validate a preset against asset facts; they never alter those facts.</p>
	<div><strong>Scan type</strong>{#each ['area_scan', 'line_scan'] as mode}<label><input type="checkbox" checked={value.scan_modes.includes(mode as 'area_scan' | 'line_scan')} disabled={disabled} onchange={(event) => toggle('scan_modes', mode as 'area_scan' | 'line_scan', (event.currentTarget as HTMLInputElement).checked)} /> {mode === 'area_scan' ? 'Area scan' : 'Line scan'}</label>{/each}<small>{value.scan_modes.length ? `Limited to ${value.scan_modes.join(', ').replaceAll('_', ' ')}` : 'Any scan type'}</small></div>
	<div><strong>Acquisition field polarity</strong>{#each ['dark', 'bright'] as polarity}<label><input type="checkbox" checked={value.foreground_polarities.includes(polarity as 'dark' | 'bright')} disabled={disabled} onchange={(event) => toggle('foreground_polarities', polarity as 'dark' | 'bright', (event.currentTarget as HTMLInputElement).checked)} /> {formatSourcePolarity(polarity)}</label>{/each}<small>{value.foreground_polarities.length ? `Limited to ${value.foreground_polarities.map(formatSourcePolarity).join(', ')}` : 'Any acquisition field polarity'}</small></div>
</fieldset>

<style>
	.compatibility { margin: .75rem 0; border: 1px solid var(--wb-divider); }.compatibility > div { display: grid; gap: .3rem; margin: .6rem 0; }.compatibility p, small { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); } label { display: flex; gap: .35rem; align-items: center; }
</style>
