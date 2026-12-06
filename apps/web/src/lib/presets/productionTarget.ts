import type { PelagiaClient } from '@pelagia/api-client';

export type ProductionPresetTarget = {
	target_key: 'production';
	revision: number;
	preset_id: string | null;
	preset_revision_id: string | null;
	preset_name: string | null;
	preset_revision_number: number | null;
	pipeline_version: string | null;
	config_hash: string | null;
	preset_current_revision_id: string | null;
	preset_current_revision_number: number | null;
	update_available: boolean;
	updated_by_username: string | null;
	updated_at: string | null;
};

export const productionTargetPath = '/v2/project-preset-targets/production' as const;

export function loadProductionTarget(client: PelagiaClient, signal: AbortSignal): Promise<ProductionPresetTarget> {
	return client.request<ProductionPresetTarget>(productionTargetPath, { signal, cache: 'no-store' });
}

export function updateProductionTarget(
	client: PelagiaClient,
	signal: AbortSignal,
	presetRevisionId: string | null,
	expectedRevision: number,
): Promise<ProductionPresetTarget> {
	return client.request<ProductionPresetTarget>(productionTargetPath, {
		method: 'PATCH', signal, body: JSON.stringify({ preset_revision_id: presetRevisionId, expected_revision: expectedRevision }),
	});
}
