import { expect, test } from '@playwright/test';

import {
	listExperimentSummaries,
	loadExperiment,
	saveExperiment,
	type ExperimentDefinition,
} from '../src/lib/explorer/experiments';

const definition: ExperimentDefinition = {
	configurations: [{
		id: 'A', name: 'Baseline', settings: { preprocessing: { correction_mode: 'none' } },
		compatibility: { scan_modes: [], foreground_polarities: [] }, base_preset_revision_id: null,
		locked: false, is_baseline: true,
	}],
	active_configuration_id: 'A',
	focused_input: {
		registered_asset_id: 'asset-1', frame_index: 0, source_checksum: 'registered-checksum',
		source_revision: {
			registered_asset_id: 'asset-1', registered_checksum: 'registered-checksum', registered_size_bytes: 10,
			frame_index: 0, selected_member: null, source_scan_mode: null, source_foreground_polarity: null,
			line_scan_geometry: null,
			stat: { device: '1', inode: '2', size: '10', mtime_ns: '9007199254740993', ctime_ns: '9007199254740994' },
		},
	},
	sample: { method: 'manual', inputs: [] }, notes: null, view_state: { presentation: 'develop' },
};

test('experiment helper uses summary, reopen, create, and CAS DTOs', async () => {
	const calls: { path: string; init?: RequestInit }[] = [];
	const client = {
		async request<T>(path: `/${string}`, init?: RequestInit): Promise<T> {
			calls.push({ path, init });
			if (path === '/v2/explorer/experiments' && init?.method !== 'POST') {
				return { experiments: [{ id: 'experiment-1', name: 'Survey', current_revision_id: 'revision-1', notes: null }] } as T;
			}
			if (init?.method === 'POST' && path.endsWith('/revisions')) {
				return { id: 'revision-2', experiment_id: 'experiment-1', definition } as T;
			}
			return {
				id: 'experiment-1', name: 'Survey', current_revision_id: 'revision-1',
				current_revision: { id: 'revision-1', experiment_id: 'experiment-1', definition },
			} as T;
		},
	};

	await expect(listExperimentSummaries(client)).resolves.toEqual([
		{ id: 'experiment-1', name: 'Survey', currentRevisionId: 'revision-1', notes: null },
	]);
	await expect(loadExperiment(client, 'experiment-1')).resolves.toMatchObject({ currentRevisionId: 'revision-1', definition });
	await expect(saveExperiment(client, {
		id: 'experiment-1', name: 'Survey', expectedRevisionId: 'revision-1', requestId: 'save-nonce', definition,
	})).resolves.toMatchObject({ id: 'experiment-1', currentRevisionId: 'revision-2', definition });
	expect(calls.at(-1)).toMatchObject({ path: '/v2/explorer/experiments/experiment-1/revisions' });
	expect(JSON.parse(String(calls.at(-1)?.init?.body))).toEqual({
		expected_current_revision_id: 'revision-1', request_id: 'save-nonce', definition,
	});
});
