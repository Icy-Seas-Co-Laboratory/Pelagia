import type { PresetCompatibility, PresetSettings } from '../presets/types';

export type ExplorerPresentation = 'develop' | 'compare' | 'overview';
export type ExplorerStage = 'source' | 'preprocessing' | 'segmentation' | 'roi_refinement' | 'ml_evidence';
export type ExplorerProduct = 'source' | 'preprocessed' | 'threshold_mask' | 'threshold_overlay' | 'segmentation' | 'augmented_mask' | 'candidates' | 'refined_mask' | 'refinements';

export type ExplorerConfiguration = {
	id: string;
	name: string;
	settings: PresetSettings;
	compatibility: PresetCompatibility;
	base_preset_revision_id?: string | null;
	locked: boolean;
	is_baseline: boolean;
	correction_input?: ExplorerCorrectionInput | null;
};

export type ExplorerCorrectionInput = {
	method: 'mean_background' | 'flatfield_profile';
	/** The centered source-frame window used by the simplified correction workflow. */
	window_size?: number;
	/** Legacy explicit support references remain readable for saved experiments. */
	support_frames?: {
		registered_asset_id: string;
		frame_index: number;
		source_checksum?: string;
		expected_source_array_hash?: string | null;
		expected_source_revision?: Record<string, unknown> | null;
	}[];
	/** Legacy flatfield direction remains readable for saved experiments. */
	flatfield_axis?: 0 | 1;
};

export type ExplorerInput = {
	registered_asset_id: string;
	frame_index: number;
	source_checksum?: string;
	source_revision?: Record<string, unknown> | null;
	source_array_hash?: string | null;
};

export type ExplorerViewState = {
	presentation: ExplorerPresentation;
	selected_stage_id: ExplorerStage;
	selected_product: ExplorerProduct;
	comparison_configuration_ids: string[];
	active_configuration_id: string;
};

export type ExplorerDefinition = {
	configurations: ExplorerConfiguration[];
	active_configuration_id: string;
	focused_input?: ExplorerInput | null;
	sample: ExplorerInput[];
	notes?: string | null;
	view_state: ExplorerViewState;
};

export type PreviewStage = { id: string; label: string; image_data_url: string | null; available: boolean; coordinate_space?: string; width_px?: number; height_px?: number; reason?: string | null };
export type PreviewCandidate = { candidate_id?: string; roi_index?: number; bbox: { x: number; y: number; w: number; h: number }; crop_bbox: { x: number; y: number; w: number; h: number }; area: number; perimeter: number; roi_data_url?: string | null; mask_data_url?: string | null; coordinate_space: string };
export type PreviewRefinement = PreviewCandidate & {
	method: string; refinement_id?: string;
	candidate_mask_data_url?: string | null; change_overlay_data_url?: string | null;
	mask_change?: { candidate_pixels: number; refined_pixels: number; added_pixels: number; removed_pixels: number; unchanged_foreground_pixels: number };
	relationships?: { split_parent_candidate_id?: string | null; split_child_candidate_ids: string[]; merged_candidate_ids: string[]; candidate_component_count?: number; refined_component_count?: number; component_evidence_kind?: string };
	major_axis_length?: number; minor_axis_length?: number; centroid_x?: number; centroid_y?: number;
};
export type RoiOverlay = 'changes' | 'mask' | 'candidate' | 'image';
export type ExplorerPreview = {
	source: { registered_asset_id: string; filename: string; kind: string; width_px: number; height_px: number; frame_index: number; frame_count: number | null; source_foreground_polarity?: string | null };
	preview: { coordinate_system: { origin_in_source_pixels: { x: number; y: number } }; stages: PreviewStage[]; candidates: PreviewCandidate[]; refinements: PreviewRefinement[]; refinement_population?: { candidate_count: number; returned_refinement_count: number; synthetic_refinement_count: number; recorded_consumed_candidate_count: number; unresolved_candidate_count: number; unresolved_candidate_ids: string[]; status: string }; counts: Record<string, number>; timings_ms: Record<string, number>; effective_preprocessing: Record<string, unknown> };
	provenance: { preset_revision_id?: string | null; settings_hash: string; draft: boolean; [key: string]: unknown };
	reuse?: { session_id?: string; runtime_id?: string; worker_id?: string; cache_status?: string; topology?: string; reasons?: string[]; source?: boolean; preprocessing?: boolean; segmentation?: boolean; roi_refinement?: boolean; cache_lost?: boolean; operation_keys?: Record<string, string> };
	warnings?: { code: string; field?: string | null; message: string; actual?: unknown; allowed?: unknown }[];
};

export const stages: { id: ExplorerStage; label: string; products: ExplorerProduct[] }[] = [
	{ id: 'source', label: 'Source', products: ['source'] },
	{ id: 'preprocessing', label: 'Preprocessing', products: ['preprocessed'] },
	{ id: 'segmentation', label: 'Segmentation', products: ['segmentation', 'threshold_mask', 'threshold_overlay', 'augmented_mask', 'candidates'] },
	{ id: 'roi_refinement', label: 'ROI refinement', products: ['refinements', 'refined_mask'] },
	{ id: 'ml_evidence', label: 'ML evidence', products: [] },
];

export function cloneSettings(settings: PresetSettings): PresetSettings {
	return JSON.parse(JSON.stringify(settings)) as PresetSettings;
}

export function diffSettings(reference: PresetSettings, candidate: PresetSettings): { path: string; before: unknown; after: unknown }[] {
	const result: { path: string; before: unknown; after: unknown }[] = [];
	for (const stage of new Set([...Object.keys(reference), ...Object.keys(candidate)])) {
		const before = (reference[stage as keyof PresetSettings] ?? {}) as Record<string, unknown>;
		const after = (candidate[stage as keyof PresetSettings] ?? {}) as Record<string, unknown>;
		for (const key of new Set([...Object.keys(before), ...Object.keys(after)])) {
			if (JSON.stringify(before[key]) !== JSON.stringify(after[key])) result.push({ path: `${stage}.${key}`, before: before[key], after: after[key] });
		}
	}
	return result;
}

export function availableProduct(preview: ExplorerPreview | null | undefined, product: ExplorerProduct): PreviewStage | null {
	if (!preview) return null;
	const aliases: Record<ExplorerProduct, string[]> = {
		source: ['source'], preprocessed: ['preprocessed'], threshold_mask: ['threshold_mask'], threshold_overlay: ['preprocessed'], segmentation: ['preprocessed'], augmented_mask: ['augmented_mask'],
		candidates: ['candidates', 'augmented_mask'], refined_mask: ['refined_mask'], refinements: ['refinements', 'refined_mask'],
	};
	return preview.preview.stages.find((stage) => aliases[product].includes(stage.id) && stage.available) ?? null;
}

/** These views share one accepted segmentation result, without a science request. */
export function isSegmentationFrame(product: ExplorerProduct): boolean {
	return ['segmentation', 'threshold_mask', 'threshold_overlay', 'augmented_mask'].includes(product);
}
export function isBinaryProduct(product: ExplorerProduct): boolean {
	return ['threshold_mask', 'augmented_mask', 'refined_mask'].includes(product);
}
export function requestProduct(product: ExplorerProduct): string {
	return isSegmentationFrame(product) ? 'segmentation_frame' : product;
}
export const productLabels: Partial<Record<ExplorerProduct, string>> = {
	segmentation: 'Segmentation · bounding boxes', threshold_mask: 'Threshold · binary',
	threshold_overlay: 'Threshold · red overlay', augmented_mask: 'Augmented mask · binary',
	candidates: 'Candidate ROI gallery',
	refinements: 'Refined ROI gallery', refined_mask: 'Refined mask · binary',
};
