import type { PelagiaClient } from '@pelagia/api-client';
import type { ExplorerCorrectionInput } from './types';

/** A registered source identity, never a preview image or decoded array. */
export type ExperimentInput = {
	registered_asset_id: string;
	frame_index: number;
	source_checksum: string;
	source_revision?: SourceRevision | null;
	source_array_hash?: string | null;
};

/** Cheap observed filesystem revision; it is not a content verification claim. */
export type SourceRevision = {
	registered_asset_id: string;
	registered_checksum: string;
	registered_size_bytes: number;
	frame_index: number;
	selected_member: string | null;
	source_scan_mode: 'area_scan' | 'line_scan' | null;
	source_foreground_polarity: 'dark' | 'bright' | null;
	line_scan_geometry: Record<string, unknown> | null;
	/** Decimal strings preserve nanosecond values beyond JavaScript's safe integer range. */
	stat: { device: string; inode: string; size: string; mtime_ns: string; ctime_ns: string };
};

export type ExperimentConfiguration = {
	id: string;
	name: string;
	settings: Record<string, unknown>;
	compatibility: { scan_modes: ('area_scan' | 'line_scan')[]; foreground_polarities: ('dark' | 'bright')[] };
	base_preset_revision_id: string | null;
	locked: boolean;
	is_baseline: boolean;
	correction_input?: ExplorerCorrectionInput | null;
};

export type ExperimentDefinition = {
	configurations: ExperimentConfiguration[];
	active_configuration_id: string;
	focused_input: ExperimentInput | null;
	sample: { method: 'manual'; inputs: ExperimentInput[] };
	notes: string | null;
	view_state: Record<string, unknown>;
};

export type ExperimentSummary = {
	id: string;
	name: string;
	currentRevisionId: string;
	notes: string | null;
};

/** The common result returned from create, reopen, and successful CAS save. */
export type SavedExperiment = {
	id: string;
	name: string;
	currentRevisionId: string;
	definition: ExperimentDefinition;
};

export type SaveExperimentInput = {
	/** Omit id to create a named container; pass it to append a CAS revision. */
	id?: string;
	name?: string;
	expectedRevisionId?: string;
	/** Caller-owned stable nonce: retain it until the save has a definite result. */
	requestId: string;
	definition: ExperimentDefinition;
};

type ExperimentClient = Pick<PelagiaClient, 'request'>;

type ApiSummary = {
	id: string;
	name: string;
	current_revision_id: string;
	notes?: string | null;
};

type ApiRevision = {
	id: string;
	experiment_id: string;
	experiment_name?: string | null;
	definition: ExperimentDefinition;
};

type ApiExperiment = ApiSummary & {
	current_revision: ApiRevision;
};

function savedFromExperiment(value: ApiExperiment): SavedExperiment {
	return {
		id: value.id,
		name: value.name,
		currentRevisionId: value.current_revision_id,
		definition: value.current_revision.definition,
	};
}

/** Lists only server-provided container summaries; use loadExperiment before editing. */
export async function listExperimentSummaries(client: ExperimentClient, signal?: AbortSignal): Promise<ExperimentSummary[]> {
	const response = await client.request<{ experiments: ApiSummary[] }>('/v2/explorer/experiments', { signal });
	return response.experiments.map((experiment) => ({
		id: experiment.id,
		name: experiment.name,
		currentRevisionId: experiment.current_revision_id,
		notes: experiment.notes ?? null,
	}));
}

export async function loadExperiment(client: ExperimentClient, id: string, signal?: AbortSignal): Promise<SavedExperiment> {
	const response = await client.request<ApiExperiment>(
		`/v2/explorer/experiments/${encodeURIComponent(id)}`,
		{ signal },
	);
	return savedFromExperiment(response);
}

/**
 * Creates a named experiment or appends a revision using the exact opened
 * revision as its CAS precondition. HTTP conflicts deliberately propagate to
 * the caller; no client-side retry can safely overwrite another scientist.
 */
export async function saveExperiment(
	client: ExperimentClient,
	input: SaveExperimentInput,
	signal?: AbortSignal,
): Promise<SavedExperiment> {
	if (!input.requestId.trim()) throw new Error('A stable requestId is required to save an experiment.');
	if (!input.id) {
		if (!input.name?.trim()) throw new Error('A name is required when creating an experiment.');
		const response = await client.request<ApiExperiment>('/v2/explorer/experiments', {
			method: 'POST', signal,
			body: JSON.stringify({ name: input.name.trim(), request_id: input.requestId, definition: input.definition }),
		});
		return savedFromExperiment(response);
	}
	if (!input.expectedRevisionId) throw new Error('expectedRevisionId is required when saving an existing experiment.');
	const revision = await client.request<ApiRevision>(
		`/v2/explorer/experiments/${encodeURIComponent(input.id)}/revisions`,
		{
			method: 'POST', signal,
			body: JSON.stringify({
				expected_current_revision_id: input.expectedRevisionId,
				request_id: input.requestId,
				definition: input.definition,
			}),
		},
	);
	if (!input.name?.trim() && !revision.experiment_name) {
		// Revision responses may omit container metadata. Read the current saved
		// container instead of inventing a display name for the normalized result.
		return loadExperiment(client, input.id, signal);
	}
	return {
		id: revision.experiment_id,
		name: input.name?.trim() || revision.experiment_name!,
		currentRevisionId: revision.id,
		definition: revision.definition,
	};
}
