<script lang="ts">
	import type { Snippet } from 'svelte';
	import type { CapabilityBundle, OptionField, PresetSettings, Scalar } from './types';
	import { editableFields } from './types';
	import AugmentationStack from './AugmentationStack.svelte';
	import HelpChip from '../help/HelpChip.svelte';

	type ParameterStage = Exclude<keyof PresetSettings, 'ml_evidence'>;

	let { capabilities, settings = $bindable<PresetSettings>(), disabled = false, stages: visibleStages, correctionTools, sourceForegroundPolarity, onchange, onvaliditychange }: {
		capabilities: CapabilityBundle;
		settings: PresetSettings;
		disabled?: boolean;
		stages?: (ParameterStage)[];
		correctionTools?: Snippet;
		sourceForegroundPolarity?: string | null;
		onchange?: (settings: PresetSettings) => void;
		onvaliditychange?: (valid: boolean) => void;
	} = $props();

	const labels: Record<ParameterStage, string> = {
		preprocessing: 'Preprocessing', segmentation: 'Segmentation', roi_refinement: 'ROI refinement',
	};
	const optionLabels: Record<string, string> = {
		manual: 'Manual', auto: 'Automatic (Otsu)', otsu: 'Otsu',
		bounded_otsu: 'Bounded Otsu', bounded_otsu_canny: 'Bounded Otsu + Canny',
		canny: 'Canny edges', adaptive_mean: 'Adaptive mean',
		adaptive_gaussian: 'Adaptive Gaussian', percentile_background: 'Percentile background',
		hysteresis: 'Hysteresis', sobel_edges: 'Sobel edges',
		heuristic_edge_v1: 'Heuristic edge v1', heuristic_v2: 'Heuristic v2 (historical)',
		heuristic_v2b: 'Heuristic v2b (optimized)', heuristic_v3: 'Heuristic v3 (graph cut)',
		oracle: 'Oracle model', identity: 'Keep candidate mask',
		connected_components: 'Connected components', contours: 'Contours',
		zstd: 'Zstandard (lossless)', png: 'PNG (lossless)', jpg: 'JPEG (lossy)',
		jxl: 'JPEG XL', jxs: 'JPEG XS', raw: 'Raw (lossless)',
	};
	const groupLabels: Record<string, string> = {
		model_selection: 'Method', heuristic_edge: 'Edge heuristic parameters',
		heuristic_v2: 'v2 parameters', heuristic_v2b: 'v2b parameters',
		heuristic_v3: 'Graph-cut parameters', residual_discovery: 'Residual discovery',
		roi_assembly: 'ROI assembly', roi_filter: 'Candidate filters',
		mask_augmentation: 'Mask augmentation',
	};
	const knownSourcePolarity = $derived(sourceForegroundPolarity === 'dark' || sourceForegroundPolarity === 'bright');

	function valueFor(stage: ParameterStage, field: OptionField): unknown {
		return settings[stage] && Object.hasOwn(settings[stage], field.key) ? settings[stage][field.key] : undefined;
	}
	function setValue(stage: ParameterStage, key: string, value: unknown): void {
		settings = { ...settings, [stage]: { ...(settings[stage] ?? {}), [key]: value } };
		onchange?.(settings);
	}
	function setCorrectionMode(value: string): void {
		const preprocessing: Record<string, unknown> = { ...(settings.preprocessing ?? {}), correction_mode: value };
		if (value === 'none' || value === '') {
			delete preprocessing.min_field_value;
			delete preprocessing.max_field_value;
		} else {
			// New correction choices should be immediately runnable. Do not replace
			// bounds already saved in an existing configuration.
			if (preprocessing.min_field_value == null) preprocessing.min_field_value = 0;
			if (preprocessing.max_field_value == null) preprocessing.max_field_value = 255;
		}
		settings = { ...settings, preprocessing };
		onchange?.(settings);
		onvaliditychange?.(true);
	}
	function scalar(event: Event, stage: ParameterStage, field: OptionField): void {
		const input = event.currentTarget as HTMLInputElement | HTMLSelectElement;
		if (field.type === 'boolean') { setValue(stage, field.key, (input as HTMLInputElement).checked); onvaliditychange?.(true); }
		else if (field.type === 'number' || field.type === 'integer' || field.type === 'nullable-number' || field.type === 'nullable-integer') {
			const nullable = field.type.startsWith('nullable-');
			const valid = input.value !== '' || nullable;
			onvaliditychange?.(valid && input.validity.valid);
			setValue(stage, field.key, input.value === '' ? null : Number(input.value));
		} else if (field.type === 'enum') {
			if (input.value === '' && field.nullable) { setValue(stage, field.key, null); onvaliditychange?.(true); return; }
			const option = field.options?.find((item) => String(item) === input.value);
			setValue(stage, field.key, option ?? input.value); onvaliditychange?.(input.value !== '');
		} else { setValue(stage, field.key, input.value); onvaliditychange?.(true); }
	}
	function multi(event: Event, stage: ParameterStage, field: OptionField): void {
		const selected = [...(event.currentTarget as HTMLSelectElement).selectedOptions].map((option) => option.value);
		setValue(stage, field.key, selected); onvaliditychange?.(true);
	}
	function optionValue(option: Scalar): string { return String(option); }
	function optionLabel(option: Scalar): string {
		const value = String(option);
		return optionLabels[value] ?? value.replaceAll('_', ' ');
	}
	function groupLabel(group: string): string {
		return groupLabels[group] ?? group.replaceAll('_', ' ');
	}
	function correctionMode(): string { return String(settings.preprocessing?.correction_mode ?? ''); }
	function selectedThresholdMethod(): string { return String(settings.segmentation?.threshold_method ?? 'manual'); }
	function selectedRefinementMethod(): string { return String(settings.roi_refinement?.method ?? ''); }
	function applies(stage: ParameterStage, field: OptionField): boolean {
		if (stage === 'segmentation' && field.threshold_methods?.length) return field.threshold_methods.includes(selectedThresholdMethod());
		if (stage === 'roi_refinement' && field.refinement_methods?.length) return field.refinement_methods.includes(selectedRefinementMethod());
		if (stage === 'preprocessing' && ['min_field_value', 'max_field_value', 'correction_window_size'].includes(field.key)) return correctionMode() !== 'none';
		if (stage === 'preprocessing' && ['crop_x', 'crop_y', 'crop_w', 'crop_h'].includes(field.key)) return settings.preprocessing?.crop_enabled === true;
		return true;
	}
	function augmentationField(): OptionField | null {
		const fields = capabilities.segmentation?.fields?.mask_augmentation ?? [];
		return fields.find((field) => field.key === 'mask_augmentation_layers' && field.type === 'ordered-layer-list') ?? null;
	}
</script>

<div class="preset-settings" aria-label="Preset scientific parameters">
	{#each (visibleStages ?? Object.keys(labels) as (ParameterStage)[]) as stage}
		{@const augmentation = stage === 'segmentation' ? augmentationField() : null}
		{@const groups = editableFields(capabilities[stage]).map(([group, fields]) => [group, fields.filter((field) => field.key !== 'mask_augmentation_layers' && !(augmentation && stage === 'segmentation' && group === 'mask_augmentation') && (stage !== 'preprocessing' || (field.key !== 'correction_mode' && (!correctionTools || field.key !== 'correction_window_size') && (!knownSourcePolarity || field.key !== 'invert_intensity'))))] as [string, OptionField[]])}
		<section class="stage">
			<div class="stage-heading"><h3>{labels[stage]}</h3>{#if stage === 'segmentation'}<HelpChip topic="thresholding" label="Thresholding help" />{:else if stage === 'roi_refinement'}<HelpChip topic="heuristic-refinement" label="ROI refinement help" />{/if}</div>
			{#if stage === 'preprocessing'}
				{#if knownSourcePolarity}<p class="help" role="status">{sourceForegroundPolarity === 'dark' ? 'Light-field: inversion follows correction, before thresholding.' : 'Dark-field: no inversion; the bright foreground is already standardized.'}</p>{/if}
				<fieldset><legend>Correction decision</legend><label><span>Correction mode</span><select aria-label="Correction mode" value={correctionMode()} disabled={disabled} onchange={(event) => setCorrectionMode((event.currentTarget as HTMLSelectElement).value)}><option value="">Choose explicitly</option><option value="none">No correction</option><option value="mean_background">Mean background</option><option value="flatfield_profile">Flatfield profile</option></select></label>{#if correctionMode() && correctionMode() !== 'none'}<p class="help">The field limits below define the intensity range used by this correction.</p>{/if}</fieldset>
			{/if}
			{#if stage === 'preprocessing' && correctionMode() !== 'none'}{@render correctionTools?.()}{/if}
			{#if augmentation}<AugmentationStack field={augmentation} value={valueFor('segmentation', augmentation)} {disabled} onchange={(layers) => setValue('segmentation', augmentation.key, layers)} />{/if}
			{#if !groups.length}<p class="state">Capabilities are unavailable for this stage.</p>{/if}
			{#each groups as [group, fields]}
				{@const applicableFields = fields.filter((field) => applies(stage, field))}
				{#if applicableFields.length}<fieldset><legend>{groupLabel(group)}</legend>
					{#each applicableFields as field (field.key)}
						{@const value = valueFor(stage, field)}
						<label class:toggle={field.type === 'boolean'}>
							<span>{field.label}</span>
							{#if field.type === 'boolean'}
								<input type="checkbox" checked={Boolean(value)} disabled={disabled} onchange={(event) => scalar(event, stage, field)} />
							{:else if field.type === 'enum'}
								<select value={value == null ? '' : String(value)} disabled={disabled} onchange={(event) => scalar(event, stage, field)}>{#if field.nullable}<option value="">Unset</option>{:else if value === undefined}<option value="" disabled>Choose explicitly</option>{/if}{#each field.options ?? [] as option}<option value={optionValue(option)}>{optionLabel(option)}</option>{/each}</select>
							{:else if field.type === 'multi-enum'}
								<select multiple value={Array.isArray(value) ? value.map(String) : []} disabled={disabled} onchange={(event) => multi(event, stage, field)}>{#each field.options ?? [] as option}<option value={optionValue(option)}>{optionLabel(option)}</option>{/each}</select>
							{:else if field.type === 'string-list'}
								<input value={Array.isArray(value) ? value.join(', ') : ''} disabled={disabled} placeholder="Comma-separated values" oninput={(event) => { setValue(stage, field.key, (event.currentTarget as HTMLInputElement).value.split(',').map((item) => item.trim()).filter(Boolean)); onvaliditychange?.(true); }} />
							{:else}
								<input type={field.type.includes('number') || field.type.includes('integer') ? 'number' : 'text'} value={value == null ? '' : String(value)} min={field.min} max={field.max} step={field.step ?? (field.type.includes('integer') ? 1 : 'any')} disabled={disabled} required={stage === 'preprocessing' && field.key === 'min_field_value' && correctionMode() !== '' && correctionMode() !== 'none'} oninput={(event) => scalar(event, stage, field)} />
							{/if}
						</label>
					{/each}
				</fieldset>{/if}
			{/each}
			{#if groups.some(([, fields]) => fields.some((field) => !applies(stage, field)))}<p class="inactive">Inactive method settings are retained but do not affect this preview.</p>{/if}
		</section>
	{/each}
</div>

<style>
	.preset-settings { display: grid; gap: .75rem; }
	.stage { border-top: 1px solid var(--wb-divider); padding-top: .65rem; }
	.stage-heading { display: flex; align-items: center; justify-content: space-between; gap: .4rem; margin-bottom: .5rem; }
	h3 { margin: 0; font-size: var(--wb-font-small); }
	fieldset { display: grid; grid-template-columns: repeat(auto-fit, minmax(12rem, 1fr)); gap: .45rem .75rem; min-width: 0; margin: .5rem 0; padding: .5rem; border: 1px solid var(--wb-divider); }
	legend { padding: 0 .25rem; text-transform: capitalize; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }
	label { display: grid; gap: .2rem; min-width: 0; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }
	label.toggle { grid-template-columns: minmax(0, 1fr) auto; align-items: center; }
	input, select { min-width: 0; width: 100%; box-sizing: border-box; background: var(--wb-surface); color: var(--wb-text); }
	select[multiple] { min-height: 4.8rem; }
	.toggle input { width: auto; }
	.state, .inactive { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }
	.inactive { grid-column: 1 / -1; margin: 0; }
	.help { grid-column: 1 / -1; margin: 0; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }
</style>
