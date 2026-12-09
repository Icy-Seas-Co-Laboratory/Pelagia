import type { PresetSettings } from '../presets/types';
import type { ExplorerStage } from './types';

const scientificStages = ['preprocessing', 'segmentation', 'roi_refinement'] as const;

/** Each preview depends only on the scientific stages needed to produce it. */
export function explorerSettingsThrough(settings: PresetSettings, stage: ExplorerStage): PresetSettings {
	if (stage === 'source') return {};
	const last = stage === 'ml_evidence' ? scientificStages.length - 1 : scientificStages.indexOf(stage);
	return Object.fromEntries(scientificStages.slice(0, last + 1)
		.flatMap((name) => settings[name] ? [[name, settings[name]]] : []));
}

/** JSON object ordering is not scientific identity (PostgreSQL jsonb reorders keys). */
export function canonicalExplorerJson(value: unknown): string {
	function ordered(item: unknown): unknown {
		if (Array.isArray(item)) return item.map(ordered);
		if (item && typeof item === 'object') {
			return Object.fromEntries(Object.entries(item).sort(([a], [b]) => a.localeCompare(b)).map(([key, nested]) => [key, ordered(nested)]));
		}
		return item;
	}
	return JSON.stringify(ordered(value));
}

export type ExplorerAuthorityIdentity = {
	server: string;
	userId: string;
	projectId: string;
};

export type ExplorerSaveIntent = {
	targetExperimentId: string | null;
	expectedRevisionId: string | null;
	name: string;
	payload: string;
};

export type PendingExplorerSave = ExplorerSaveIntent & { requestId: string };

/** Authority keys contain no credentials and are safe for tab-local storage names. */
export function explorerAuthorityKey(authority: ExplorerAuthorityIdentity): string {
	return `pelagia.explorer.v2:${canonicalExplorerJson(authority)}`;
}

export function sameExplorerAuthority(left: ExplorerAuthorityIdentity, right: ExplorerAuthorityIdentity): boolean {
	return left.server === right.server && left.userId === right.userId && left.projectId === right.projectId;
}

/**
 * A displayed artifact token binds the pixels to the complete request identity
 * and observed response provenance. It is intentionally not just a settings
 * hash: the same recipe can be rerun against a changed source revision.
 */
export function explorerArtifactToken(identity: unknown, provenance: unknown): string {
	return canonicalExplorerJson({ identity, provenance });
}

export function sameExplorerSaveIntent(pending: PendingExplorerSave | null, next: ExplorerSaveIntent): boolean {
	return Boolean(pending &&
		pending.targetExperimentId === next.targetExperimentId &&
		pending.expectedRevisionId === next.expectedRevisionId &&
		pending.name === next.name &&
		pending.payload === next.payload);
}

/** Reuse a nonce only for a byte-for-byte identical durable save intent. */
export function explorerSaveRequestId(
	pending: PendingExplorerSave | null,
	next: ExplorerSaveIntent,
	createRequestId: () => string,
): string {
	return sameExplorerSaveIntent(pending, next) ? pending!.requestId : createRequestId();
}

/** Shared latest-wins predicate for selection-driven asynchronous commits. */
export function explorerSelectionCommitIsCurrent(
	expectedAuthority: ExplorerAuthorityIdentity,
	currentAuthority: ExplorerAuthorityIdentity | null,
	expectedVersion: number,
	currentVersion: number,
	requestedId: string,
	selectedId: string,
): boolean {
	return Boolean(currentAuthority &&
		sameExplorerAuthority(expectedAuthority, currentAuthority) &&
		expectedVersion === currentVersion && requestedId === selectedId);
}
