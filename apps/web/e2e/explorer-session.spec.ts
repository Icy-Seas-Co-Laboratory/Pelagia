import { expect, test } from '@playwright/test';
import { readExplorerRamState, saveExplorerRamState } from '../src/lib/explorer/session';
import type { CapabilityBundle, PresetSettings } from '../src/lib/presets/types';

function augmentationCapabilities(): CapabilityBundle {
	const morphologyParameters = [
		{ key: 'kernel_w', label: 'Kernel width', type: 'integer' as const, min: 1, default: 3 },
		{ key: 'kernel_h', label: 'Kernel height', type: 'integer' as const, min: 1, default: 3 },
		{ key: 'iterations', label: 'Iterations', type: 'integer' as const, min: 1, default: 1 },
	];
	return {
		preprocessing: null,
		roi_refinement: null,
		segmentation: { fields: { mask_augmentation: [{
			key: 'mask_augmentation_layers', label: 'Mask augmentation layers', type: 'ordered-layer-list',
			operations: [
				{ operation: 'dilate', label: 'Dilate', parameters: morphologyParameters },
				{ operation: 'erode', label: 'Erode', parameters: morphologyParameters },
				{ operation: 'fill_holes', label: 'Fill holes', parameters: [] },
				{ operation: 'remove_small_components', label: 'Remove small components', parameters: [
					{ key: 'min_component_area', label: 'Minimum component area', type: 'number', min: 0, default: 1 },
				] },
				{ operation: 'clear_border', label: 'Clear border components', parameters: [] },
			],
		}] } },
	};
}

test('Explorer RAM state preserves mode returns and isolates authentication lifetimes', () => {
	const globals = globalThis as unknown as { window?: object };
	const previousWindow = globals.window;
	globals.window = {};
	try {
		const client = {}, otherClient = {};
		const lifetime = new AbortController();
		const result = { pixels: 'ram-only', exactInput: 'frame-7' };
		saveExplorerRamState(client, 'project-a', lifetime.signal, result);
		expect(readExplorerRamState(client, 'project-a')).toBe(result);
		expect(readExplorerRamState(client, 'project-b')).toBeUndefined();
		expect(readExplorerRamState(otherClient, 'project-a')).toBeUndefined();
		lifetime.abort();
		expect(readExplorerRamState(client, 'project-a')).toBeUndefined();
		saveExplorerRamState(client, 'project-a', lifetime.signal, result);
		expect(readExplorerRamState(client, 'project-a')).toBeUndefined();
	} finally {
		if (previousWindow === undefined) delete globals.window;
		else globals.window = previousWindow;
	}
});

test('Explorer input identity survives PostgreSQL object ordering without losing exact values', async () => {
	const { canonicalExplorerJson, explorerArtifactToken } = await import('../src/lib/explorer/identity');
	const input = { source_revision: { stat: { mtime_ns: '9007199254740993', inode: '17' } }, settings: { allow_frame_expansion: false, expansion_pixels: null } };
	const reordered = { settings: { expansion_pixels: null, allow_frame_expansion: false }, source_revision: { stat: { inode: '17', mtime_ns: '9007199254740993' } } };
	expect(canonicalExplorerJson(input)).toBe(canonicalExplorerJson(reordered));
	expect(canonicalExplorerJson(input)).not.toBe(canonicalExplorerJson({ ...input, settings: { allow_frame_expansion: false } }));
	expect(canonicalExplorerJson(input)).not.toBe(canonicalExplorerJson({ ...input, source_revision: { stat: { mtime_ns: '9007199254740992', inode: '17' } } }));
	expect(explorerArtifactToken(input, { source_array_hash: 'array-a' })).not.toBe(explorerArtifactToken(input, { source_array_hash: 'array-b' }));
});

test('Explorer authority and latest-selection guards reject cross-project and stale commits', async () => {
	const { explorerAuthorityKey, explorerSelectionCommitIsCurrent, sameExplorerAuthority } = await import('../src/lib/explorer/identity');
	const projectA = { server: 'https://science.example', userId: 'user-1', projectId: 'project-a' };
	const projectB = { ...projectA, projectId: 'project-b' };
	expect(explorerAuthorityKey(projectA)).not.toBe(explorerAuthorityKey(projectB));
	expect(sameExplorerAuthority(projectA, projectB)).toBe(false);
	expect(explorerSelectionCommitIsCurrent(projectA, projectB, 1, 1, 'experiment-a', 'experiment-a')).toBe(false);
	expect(explorerSelectionCommitIsCurrent(projectA, projectA, 1, 2, 'experiment-a', 'experiment-a')).toBe(false);
	expect(explorerSelectionCommitIsCurrent(projectA, projectA, 2, 2, 'experiment-a', 'experiment-b')).toBe(false);
	expect(explorerSelectionCommitIsCurrent(projectA, projectA, 2, 2, 'experiment-b', 'experiment-b')).toBe(true);
});

test('Explorer save retries retain only an identical durable intent nonce', async () => {
	const { explorerSaveRequestId } = await import('../src/lib/explorer/identity');
	const intent = { targetExperimentId: 'experiment-1', expectedRevisionId: 'revision-1', name: 'Survey', payload: '{"settings":1}' };
	const pending = { ...intent, requestId: 'request-original' };
	let next = 0;
	const create = () => `request-new-${++next}`;
	expect(explorerSaveRequestId(pending, intent, create)).toBe('request-original');
	expect(explorerSaveRequestId(pending, { ...intent, payload: '{"settings":2}' }, create)).toBe('request-new-1');
	expect(explorerSaveRequestId(pending, { ...intent, expectedRevisionId: 'revision-2' }, create)).toBe('request-new-2');
	expect(explorerSaveRequestId(pending, { ...intent, targetExperimentId: 'experiment-2' }, create)).toBe('request-new-3');
	expect(explorerSaveRequestId(pending, { ...intent, name: 'Renamed survey' }, create)).toBe('request-new-4');
});

test('Explorer numeric validation checks hidden stages and restored snapshots', async () => {
	const { presetSettingsValidationError } = await import('../src/lib/presets/types');
	const capabilities = {
		preprocessing: null, roi_refinement: null,
		segmentation: { fields: { geometry: [{ key: 'padding', label: 'ROI Padding', type: 'integer' as const, min: 0 }] } },
	};
	const settings = { preprocessing: { correction_mode: 'none' }, segmentation: { padding: null as number | null } };
	expect(presetSettingsValidationError(settings, capabilities)).toMatch(/ROI Padding requires a number/);
	expect(presetSettingsValidationError(JSON.parse(JSON.stringify(settings)), capabilities)).toMatch(/ROI Padding requires a number/);
	settings.segmentation.padding = -1;
	expect(presetSettingsValidationError(settings, capabilities)).toMatch(/ROI Padding must be at least 0/);
	settings.segmentation.padding = 1;
	expect(presetSettingsValidationError(settings, capabilities)).toBeNull();
});

test('Explorer validates saved ordered augmentation layers, including disabled layers', async () => {
	const { presetSettingsValidationError } = await import('../src/lib/presets/types');
	const capabilities = {
		preprocessing: null, roi_refinement: null,
		segmentation: { fields: { mask_augmentation: [{
			key: 'mask_augmentation_layers', label: 'Mask augmentation layers', type: 'ordered-layer-list' as const,
			operations: [{
				operation: 'dilate', label: 'Dilate', parameters: [
					{ key: 'kernel_w', label: 'Kernel width', type: 'integer' as const, min: 1, default: 3 },
					{ key: 'kernel_h', label: 'Kernel height', type: 'integer' as const, min: 1, default: 3 },
					{ key: 'iterations', label: 'Iterations', type: 'integer' as const, min: 1, default: 1 },
				],
			}],
		}] } },
	};
	const layer = { id: 'saved-layer-1', operation: 'dilate', enabled: false, parameters: {} as Record<string, unknown> };
	const settings = { preprocessing: { correction_mode: 'none' }, segmentation: { mask_augmentation_layers: [layer] } };
	// Missing values use the explicit server capability defaults, including while disabled.
	expect(presetSettingsValidationError(JSON.parse(JSON.stringify(settings)), capabilities)).toBeNull();
	layer.parameters.kernel_w = null;
	expect(presetSettingsValidationError(settings, capabilities)).toMatch(/Kernel width requires a number/);
	layer.parameters.kernel_w = 3;
	layer.parameters.unexpected = 1;
	expect(presetSettingsValidationError(settings, capabilities)).toMatch(/unsupported parameter/);
	delete layer.parameters.unexpected;
	settings.segmentation.mask_augmentation_layers.push({ ...layer, parameters: {} });
	expect(presetSettingsValidationError(settings, capabilities)).toMatch(/IDs must be unique/);
});

test('Explorer deterministically migrates a legacy augmentation recipe without changing its science', async () => {
	const { migrateLegacyMaskAugmentationSettings } = await import('../src/lib/presets/types');
	const settings: PresetSettings = {
		preprocessing: { correction_mode: 'none' },
		segmentation: {
			mask_augmentation_enabled: false,
			mask_augmentation_steps: ['dilate', 'erode', 'dilate'],
			dilate_kernel_w: 5, dilate_kernel_h: 3, dilate_iterations: 2,
			erode_kernel_w: 7, erode_kernel_h: 5, erode_iterations: 1,
			fill_holes: true,
			remove_small_components: true, min_component_area: 19,
			clear_border: true,
		},
	};
	const original = structuredClone(settings);
	const migrated = migrateLegacyMaskAugmentationSettings(settings, augmentationCapabilities());
	const layers = migrated.segmentation?.mask_augmentation_layers as Record<string, unknown>[];

	expect(layers.map((layer) => layer.operation)).toEqual([
		'dilate', 'erode', 'dilate', 'fill_holes', 'remove_small_components', 'clear_border',
	]);
	expect(layers.map((layer) => layer.id)).toEqual([
		'legacy-001-dilate', 'legacy-002-erode', 'legacy-003-dilate',
		'legacy-004-fill_holes', 'legacy-005-remove_small_components', 'legacy-006-clear_border',
	]);
	expect(layers.every((layer) => layer.enabled === false)).toBe(true);
	expect(layers[0].parameters).toEqual({ kernel_w: 5, kernel_h: 3, iterations: 2 });
	expect(layers[1].parameters).toEqual({ kernel_w: 7, kernel_h: 5, iterations: 1 });
	expect(layers[2].parameters).toEqual({ kernel_w: 5, kernel_h: 3, iterations: 2 });
	expect(layers[4].parameters).toEqual({ min_component_area: 19 });
	expect(migrated.segmentation).not.toHaveProperty('mask_augmentation_enabled');
	expect(migrated.segmentation).not.toHaveProperty('mask_augmentation_steps');
	expect(settings).toEqual(original);
	expect(migrateLegacyMaskAugmentationSettings(migrated, augmentationCapabilities())).toEqual(migrated);
});

test('Explorer treats explicit empty and non-empty augmentation layer arrays as authoritative', async () => {
	const { migrateLegacyMaskAugmentationSettings } = await import('../src/lib/presets/types');
	const staleLegacy = {
		mask_augmentation_enabled: true,
		mask_augmentation_steps: ['dilate'],
		dilate_kernel_w: 9, dilate_kernel_h: 9, dilate_iterations: 4,
	};
	const explicitLayer = {
		id: 'explicit-layer', operation: 'fill_holes', enabled: false, parameters: {},
	};
	const empty: PresetSettings = {
		preprocessing: { correction_mode: 'none' },
		segmentation: { ...staleLegacy, mask_augmentation_layers: [] },
	};
	const nonempty: PresetSettings = {
		preprocessing: { correction_mode: 'none' },
		segmentation: { ...staleLegacy, mask_augmentation_layers: [explicitLayer] },
	};

	const migratedEmpty = migrateLegacyMaskAugmentationSettings(empty, augmentationCapabilities());
	const migratedNonempty = migrateLegacyMaskAugmentationSettings(nonempty, augmentationCapabilities());
	expect(migratedEmpty.segmentation?.mask_augmentation_layers).toEqual([]);
	expect(migratedNonempty.segmentation?.mask_augmentation_layers).toEqual([explicitLayer]);
	expect(migratedEmpty.segmentation).not.toHaveProperty('mask_augmentation_steps');
	expect(migratedNonempty.segmentation).not.toHaveProperty('dilate_kernel_w');
	expect(empty.segmentation).toHaveProperty('mask_augmentation_steps');
	expect(nonempty.segmentation).toHaveProperty('dilate_kernel_w');
});

test('Explorer leaves malformed legacy augmentation state untouched for validation', async () => {
	const { migrateLegacyMaskAugmentationSettings, presetSettingsValidationError } = await import('../src/lib/presets/types');
	const malformedLayers: PresetSettings = {
		preprocessing: { correction_mode: 'none' },
		segmentation: {
			mask_augmentation_layers: { operation: 'dilate' },
			mask_augmentation_enabled: true,
			mask_augmentation_steps: ['dilate'],
		},
	};
	const malformedLegacy: PresetSettings = {
		preprocessing: { correction_mode: 'none' },
		segmentation: { mask_augmentation_steps: 'dilate' },
	};
	const malformedStepMember: PresetSettings = {
		preprocessing: { correction_mode: 'none' },
		segmentation: {
			mask_augmentation_enabled: true,
			mask_augmentation_steps: [42, 'dilate'],
			fill_holes: false, remove_small_components: false, clear_border: false,
			dilate_kernel_w: 3, dilate_kernel_h: 3, dilate_iterations: 1,
		},
	};
	const malformedTailFlag: PresetSettings = {
		preprocessing: { correction_mode: 'none' },
		segmentation: {
			mask_augmentation_enabled: true,
			mask_augmentation_steps: ['dilate'],
			fill_holes: 'false', remove_small_components: false, clear_border: false,
			dilate_kernel_w: 3, dilate_kernel_h: 3, dilate_iterations: 1,
		},
	};
	const missingEnabled: PresetSettings = {
		preprocessing: { correction_mode: 'none' },
		segmentation: {
			mask_augmentation_steps: ['dilate'],
			fill_holes: false, remove_small_components: false, clear_border: false,
			dilate_kernel_w: 3, dilate_kernel_h: 3, dilate_iterations: 1,
		},
	};

	expect(migrateLegacyMaskAugmentationSettings(malformedLayers, augmentationCapabilities())).toBe(malformedLayers);
	expect(presetSettingsValidationError(malformedLayers, augmentationCapabilities())).toMatch(/ordered list/);
	expect(migrateLegacyMaskAugmentationSettings(malformedLegacy, augmentationCapabilities())).toBe(malformedLegacy);
	expect(migrateLegacyMaskAugmentationSettings(malformedStepMember, augmentationCapabilities())).toBe(malformedStepMember);
	expect(migrateLegacyMaskAugmentationSettings(malformedTailFlag, augmentationCapabilities())).toBe(malformedTailFlag);
	expect(migrateLegacyMaskAugmentationSettings(missingEnabled, augmentationCapabilities())).toBe(missingEnabled);
});
