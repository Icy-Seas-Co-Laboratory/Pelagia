export type Scalar = string | number | boolean | null;

export type AugmentationOperation = {
	operation: string;
	label: string;
	parameters: OptionField[];
};

export type OptionField = {
	key: string;
	label: string;
	type: 'boolean' | 'enum' | 'multi-enum' | 'number' | 'integer' | 'nullable-number' | 'nullable-integer' | 'string' | 'nullable-string' | 'string-list' | 'ordered-layer-list';
	options?: Scalar[];
	operations?: AugmentationOperation[];
	min?: number;
	max?: number;
	step?: number;
	default?: unknown;
	nullable?: boolean;
	/** Threshold algorithms for which this control has scientific effect. */
	threshold_methods?: string[];
	/** ROI refinement algorithms for which this control has scientific effect. */
	refinement_methods?: string[];
};

export type OptionCapabilities = {
	defaults?: Record<string, unknown>;
	fields?: Record<string, OptionField[]>;
};

export type PresetSettings = {
	preprocessing?: Record<string, unknown>;
	segmentation?: Record<string, unknown>;
	roi_refinement?: Record<string, unknown>;
	/**
	 * Optional sealed-model stage. Its absence is the backwards-compatible
	 * representation of a preset that does not request production evidence.
	 */
	ml_evidence?: MlEvidenceSettings;
};

export type MlEvidenceSettings = {
	enabled: boolean;
	model_ref?: string | null;
	model_fingerprint_sha256?: string | null;
};

export function normalizedMlEvidenceSettings(settings: PresetSettings): MlEvidenceSettings {
	const candidate = settings.ml_evidence;
	if (!candidate || candidate.enabled !== true || typeof candidate.model_ref !== 'string' || !candidate.model_ref.trim()) {
		return { enabled: false, model_ref: null, model_fingerprint_sha256: null };
	}
	return {
		enabled: true,
		model_ref: candidate.model_ref,
		model_fingerprint_sha256: typeof candidate.model_fingerprint_sha256 === 'string' && candidate.model_fingerprint_sha256.trim()
			? candidate.model_fingerprint_sha256
			: null,
	};
}

export type PresetCompatibility = {
	scan_modes: ('area_scan' | 'line_scan')[];
	foreground_polarities: ('dark' | 'bright')[];
};

export const anyCompatibility = (): PresetCompatibility => ({ scan_modes: [], foreground_polarities: [] });

export type PresetRevision = {
	id: string;
	revision_number: number;
	pipeline_version: string;
	config_hash: string;
	settings: PresetSettings;
	compatibility?: PresetCompatibility;
	created_at: string;
	created_by_username?: string | null;
};

export type ProcessingPreset = {
	id: string;
	name: string;
	description?: string | null;
	archived_at?: string | null;
	current_revision: PresetRevision;
};

export type ResolvedPreset = {
	preset_revision_id: string;
	preset_id: string;
	revision_number: number;
	pipeline_version: string;
	config_hash: string;
	resolved_settings: PresetSettings;
	storage?: Record<string, unknown>;
	compatibility?: { compatible?: boolean; issues?: { message: string; [key: string]: unknown }[] };
	execution?: { supported?: boolean; stages?: { stage: string; supported: boolean; reason?: string | null }[] };
	modeling?: { unmodeled_stages?: { stage: string; reason?: string }[] };
};

export type CapabilityBundle = {
	preprocessing: OptionCapabilities | null;
	segmentation: OptionCapabilities | null;
	roi_refinement: OptionCapabilities | null;
};

export const emptyCapabilities: CapabilityBundle = { preprocessing: null, segmentation: null, roi_refinement: null };

const legacyMaskAugmentationKeys = [
	'mask_augmentation_enabled', 'mask_augmentation_steps',
	'dilate_kernel_w', 'dilate_kernel_h', 'dilate_iterations',
	'erode_kernel_w', 'erode_kernel_h', 'erode_iterations',
	'open_kernel_w', 'open_kernel_h', 'open_iterations',
	'close_kernel_w', 'close_kernel_h', 'close_iterations',
	'fill_holes', 'remove_small_components', 'min_component_area', 'clear_border',
] as const;

/**
 * Upgrade an Explorer configuration saved before ordered augmentation layers.
 *
 * This runs only when a persisted configuration is restored. The API remains
 * strict for newly submitted mixed schemas. If an old configuration already
 * has an explicit layer array (including an empty one), it is authoritative
 * and the obsolete flat fields are discarded. Otherwise the legacy steps are
 * translated without changing their order, enabled state, or parameters.
 * An incomplete/unknown legacy recipe is returned unchanged so it cannot be
 * silently reinterpreted.
 */
export function migrateLegacyMaskAugmentationSettings(
	settings: PresetSettings,
	capabilities: CapabilityBundle,
): PresetSettings {
	const segmentation = settings.segmentation;
	if (!segmentation || !legacyMaskAugmentationKeys.some((key) => Object.hasOwn(segmentation, key))) return settings;

	let layers = segmentation.mask_augmentation_layers;
	// Presence is authoritative, including an intentionally empty stack. A
	// malformed non-array remains untouched so normal validation reports it.
	if (layers !== undefined && !Array.isArray(layers)) return settings;
	if (layers === undefined) {
		const field = capabilities.segmentation?.fields?.mask_augmentation?.find(
			(item) => item.key === 'mask_augmentation_layers' && item.type === 'ordered-layer-list',
		);
		if (!field?.operations) return settings;
		const operations = new Map(field.operations.map((operation) => [operation.operation, operation]));
		const rawSteps = segmentation.mask_augmentation_steps;
		const enabled = segmentation.mask_augmentation_enabled;
		if (!Array.isArray(rawSteps) || !rawSteps.every((step) => typeof step === 'string')) return settings;
		if (typeof enabled !== 'boolean') return settings;
		const tailFlags = ['fill_holes', 'remove_small_components', 'clear_border'] as const;
		if (!tailFlags.every((flag) => typeof segmentation[flag] === 'boolean')) return settings;
		const steps = rawSteps.flatMap((step) => {
			if (!step.trim()) return [];
			return [step.trim().replaceAll('-', '_').toLowerCase()];
		});
		for (const [flag, operation] of [
			['fill_holes', 'fill_holes'],
			['remove_small_components', 'remove_small_components'],
			['clear_border', 'clear_border'],
		] as const) {
			if (segmentation[flag] === true && !steps.includes(operation)) steps.push(operation);
		}
		const translated: Record<string, unknown>[] = [];
		for (const step of steps) {
			if (step === 'none' || step === 'identity') continue;
			const operation = operations.get(step);
			if (!operation) return settings;
			const parameters: Record<string, unknown> = {};
			for (const parameter of operation.parameters) {
				const legacyKey = step === 'remove_small_components'
					? 'min_component_area'
					: `${step}_${parameter.key}`;
				if (!Object.hasOwn(segmentation, legacyKey)) return settings;
				const value = segmentation[legacyKey];
				parameters[parameter.key] = value;
			}
			translated.push({
				id: `legacy-${String(translated.length + 1).padStart(3, '0')}-${step}`,
				operation: step,
				enabled,
				parameters,
			});
		}
		layers = translated;
	}

	const migrated: Record<string, unknown> = { ...segmentation, mask_augmentation_layers: layers };
	for (const key of legacyMaskAugmentationKeys) delete migrated[key];
	return { ...settings, segmentation: migrated };
}

export function editableFields(capabilities: OptionCapabilities | null): [string, OptionField[]][] {
	if (!capabilities?.fields) return [];
	return Object.entries(capabilities.fields)
		.filter(([group]) => group !== 'source')
		.map(([group, fields]) => [group, fields.filter((field) => !/encoding|quality|large_roi_min_pixels/i.test(field.key))]);
}

function flatten(value: unknown): Record<string, unknown> {
	if (!value || typeof value !== 'object' || Array.isArray(value)) return {};
	return Object.entries(value as Record<string, unknown>).reduce<Record<string, unknown>>((result, [key, nested]) => {
		if (nested && typeof nested === 'object' && !Array.isArray(nested)) Object.assign(result, flatten(nested));
		else result[key] = nested;
		return result;
	}, {});
}

export function defaultsFor(capabilities: OptionCapabilities | null): Record<string, unknown> {
	const available = new Set(editableFields(capabilities).flatMap(([, fields]) => fields.map((field) => field.key)));
	const defaults = flatten(capabilities?.defaults);
	return Object.fromEntries(Object.entries(defaults).filter(([key]) => available.has(key)));
}

export function initialPresetSettings(capabilities: CapabilityBundle): PresetSettings {
	const preprocessing = defaultsFor(capabilities.preprocessing);
	// A correction is a scientific choice, not an inherited transport default.
	// The server requires the user to make it explicit before creating revision 1.
	delete preprocessing.min_field_value;
	delete preprocessing.max_field_value;
	return {
		preprocessing,
		segmentation: defaultsFor(capabilities.segmentation),
		roi_refinement: defaultsFor(capabilities.roi_refinement),
	};
}

export function flattenedSettings(settings: PresetSettings): Record<string, string | number | boolean | string[]> {
	return Object.fromEntries(Object.entries(settings)
		.flatMap(([, values]) => Object.entries(values ?? {}))
		.filter(([, value]) => value !== null && value !== undefined)
	) as Record<string, string | number | boolean | string[]>;
}

function validationValueError(label: string, field: OptionField, value: unknown): string | null {
	if (value === null || value === undefined) {
		if (field.type.startsWith('nullable-') || field.nullable) return null;
		return field.type.includes('number') || field.type.includes('integer') ? `${label} requires a number.` : `${label} is required.`;
	}
	if (field.type === 'boolean') return typeof value === 'boolean' ? null : `${label} must be a boolean.`;
	if (field.type.includes('number') || field.type.includes('integer')) {
		if (typeof value !== 'number' || !Number.isFinite(value)) return `${label} requires a number.`;
		if (field.type.includes('integer') && !Number.isInteger(value)) return `${label} requires a whole number.`;
		if (field.min != null && value < field.min) return `${label} must be at least ${field.min}.`;
		if (field.max != null && value > field.max) return `${label} must not exceed ${field.max}.`;
	}
	if (field.type === 'enum' && field.options?.length && !field.options.includes(value as Scalar)) return `${label} has an unsupported value.`;
	return null;
}

function augmentationLayersValidationError(settings: PresetSettings, capabilities?: CapabilityBundle): string | null {
	const field = capabilities?.segmentation?.fields?.mask_augmentation?.find((item) => item.key === 'mask_augmentation_layers' && item.type === 'ordered-layer-list');
	if (!field || settings.segmentation?.mask_augmentation_layers === undefined) return null;
	const layers = settings.segmentation.mask_augmentation_layers;
	if (!Array.isArray(layers)) return 'Segmentation: Mask augmentation layers must be an ordered list.';
	const operations = new Map((field.operations ?? []).map((operation) => [operation.operation, operation]));
	const ids = new Set<string>();
	for (const [index, raw] of layers.entries()) {
		const label = `Segmentation: mask augmentation layer ${index + 1}`;
		if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return `${label} must be an object.`;
		const layer = raw as Record<string, unknown>;
		const allowed = new Set(['id', 'operation', 'enabled', 'parameters']);
		const unknown = Object.keys(layer).filter((key) => !allowed.has(key));
		if (unknown.length) return `${label} has unsupported field(s): ${unknown.join(', ')}.`;
		if (typeof layer.id !== 'string' || !/^[A-Za-z0-9._:-]{1,120}$/.test(layer.id)) return `${label} needs an ID using letters, numbers, dot, underscore, colon, or hyphen.`;
		if (ids.has(layer.id)) return `Segmentation: mask augmentation layer IDs must be unique.`;
		ids.add(layer.id);
		if (typeof layer.operation !== 'string' || !operations.has(layer.operation)) return `${label} has an unsupported operation.`;
		if (typeof layer.enabled !== 'boolean') return `${label} enabled must be a boolean.`;
		if (!layer.parameters || typeof layer.parameters !== 'object' || Array.isArray(layer.parameters)) return `${label} parameters must be an object.`;
		const operation = operations.get(layer.operation)!;
		const parameters = layer.parameters as Record<string, unknown>;
		const definitions = new Map(operation.parameters.map((parameter) => [parameter.key, parameter]));
		const extra = Object.keys(parameters).filter((key) => !definitions.has(key));
		if (extra.length) return `${label} has unsupported parameter(s): ${extra.join(', ')}.`;
		for (const parameter of operation.parameters) {
			const value = parameters[parameter.key];
			if (value === undefined && parameter.default !== undefined) continue;
			const error = validationValueError(`${label}: ${parameter.label}`, parameter, value);
			if (error) return error;
		}
	}
	return null;
}

export function presetSettingsValidationError(settings: PresetSettings, capabilities?: CapabilityBundle): string | null {
	const mlEvidence = settings.ml_evidence;
	if (mlEvidence) {
		if (mlEvidence.enabled !== true && mlEvidence.enabled !== false) return 'ML evidence must explicitly be enabled or disabled.';
		if (!mlEvidence.enabled && (mlEvidence.model_ref != null || mlEvidence.model_fingerprint_sha256 != null)) return 'Disabled ML evidence cannot retain a model pin.';
		if (mlEvidence.enabled) {
			if (typeof mlEvidence.model_ref !== 'string' || !mlEvidence.model_ref.trim() || mlEvidence.model_ref.length > 512) return 'Enabled ML evidence needs a sealed Oracle model artifact.';
			if (typeof mlEvidence.model_fingerprint_sha256 !== 'string' || !/^[a-f0-9]{64}$/.test(mlEvidence.model_fingerprint_sha256)) return 'Enabled ML evidence needs a lowercase 64-character artifact fingerprint.';
		}
	}
	const preprocessing = settings.preprocessing;
	if (!preprocessing) return 'A preprocessing stage is required so correction intent is explicit.';
	const correction = preprocessing.correction_mode;
	if (!['none', 'mean_background', 'flatfield_profile'].includes(String(correction))) return 'Choose an explicit preprocessing correction mode.';
	const hasBounds = preprocessing.min_field_value !== null && preprocessing.min_field_value !== undefined;
	if (correction === 'none' && (preprocessing.min_field_value != null || preprocessing.max_field_value != null)) return 'No correction cannot include correction bounds.';
	if (correction !== 'none' && !hasBounds) return 'A correction mode requires an explicit minimum field value.';
	if (preprocessing.min_field_value != null && preprocessing.max_field_value != null && Number(preprocessing.min_field_value) > Number(preprocessing.max_field_value)) return 'Minimum field value must not exceed maximum field value.';
	if (preprocessing.apply_mask === true) return 'Mask application needs an immutable mask-artifact binding, which is not yet modeled by presets.';
	const augmentationError = augmentationLayersValidationError(settings, capabilities);
	if (augmentationError) return augmentationError;
	// Validate the full snapshot, including fields in a different stage or a
	// reopened experiment. Switching the visible stage cannot make it valid.
	for (const stage of ['preprocessing', 'segmentation', 'roi_refinement'] as const) {
		for (const [, fields] of editableFields(capabilities?.[stage] ?? null)) {
			for (const field of fields) {
				if (!field.type.includes('number') && !field.type.includes('integer')) continue;
				const value = settings[stage]?.[field.key];
				if (value === undefined || (value === null && field.type.startsWith('nullable-'))) continue;
				const error = validationValueError(`${stage.replaceAll('_', ' ')}: ${field.label}`, field, value);
				if (error) return error;
			}
		}
	}
	return null;
}
