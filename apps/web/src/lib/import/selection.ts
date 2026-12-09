import type { PelagiaClient, Schema } from '@pelagia/api-client';

export type ImportPath = { path: string; name: string; is_directory: boolean };
export type SourceContext = { collections: string[] | null; scan_mode: 'area_scan' | 'line_scan' | null; line_scan_axis: 'x' | 'y' | null; source_foreground_polarity: 'dark' | 'bright' | null };
export type QueuedImportPath = ImportPath & { context: SourceContext; recursive: boolean };
export type SourceDuplicate = { asset_id: string; run_id: string; filename: string; path: string };
export type ImportPreview = Schema['SourcePreview'] & { duplicate_of?: SourceDuplicate | null };
export type ImportResult = Schema['SourceRegistration'] & { status?: 'registered' | 'skipped_duplicate'; duplicate_of?: SourceDuplicate | null };
export const emptySourceContext = (): SourceContext => ({ collections: null, scan_mode: null, line_scan_axis: null, source_foreground_polarity: null });
export function sourceContextSignature(context: SourceContext): string {
	const collections = [...new Set((context.collections ?? []).map((value) => value.trim()).filter(Boolean))];
	return JSON.stringify({ collections: collections.length ? collections : ['none'], scan_mode: context.scan_mode ?? null, line_scan_axis: context.line_scan_axis ?? null, source_foreground_polarity: context.source_foreground_polarity ?? null });
}
export function importLedgerKey(kind: string, sourcePath: string, context: SourceContext): string { return `${kind}:${sourcePath}:${sourceContextSignature(context)}`; }
export type ImportItem = {
	source_path: string;
	filename: string;
	kind: NonNullable<Schema['SourcePreviewRequest']['kind']>;
	preview: (ImportPreview & Partial<SourceContext>) | null;
	request_id: string;
	context: SourceContext;
	result: ImportResult | null;
	error: string;
};

export function completeSourceContext(context: SourceContext): boolean {
	return Boolean(context.scan_mode && context.source_foreground_polarity &&
		(context.scan_mode !== 'line_scan' || context.line_scan_axis));
}

function imageSettingsKey(server: string, user: string): string {
	return `pelagia.import.image-settings.v1:${JSON.stringify([server, user])}`;
}

export function importImageDefaults(server: string, user: string): SourceContext {
	const empty = emptySourceContext();
	try {
		const saved = JSON.parse(localStorage.getItem(imageSettingsKey(server, user)) ?? 'null');
		if (!saved) return empty;
		const context: SourceContext = {
			...empty,
			scan_mode: saved.scan_mode === 'area_scan' || saved.scan_mode === 'line_scan' ? saved.scan_mode : null,
			line_scan_axis: saved.scan_mode === 'line_scan' && (saved.line_scan_axis === 'x' || saved.line_scan_axis === 'y') ? saved.line_scan_axis : null,
			source_foreground_polarity: saved.source_foreground_polarity === 'dark' || saved.source_foreground_polarity === 'bright' ? saved.source_foreground_polarity : null,
		};
		return completeSourceContext(context) ? context : empty;
	} catch { return empty; }
}

export function saveImportImageDefaults(server: string, user: string, context: SourceContext): void {
	const { scan_mode, line_scan_axis, source_foreground_polarity } = context;
	try {
		localStorage.setItem(imageSettingsKey(server, user), JSON.stringify({ scan_mode, line_scan_axis, source_foreground_polarity }));
	} catch { /* Browser storage may be unavailable. */ }
}

export const importQueueLimit = 100;
export const defaultImportConcurrency = 4;

export async function runImportWorkers<T>(
	work: T[], concurrency: number, signal: AbortSignal, run: (entry: T) => Promise<void>,
): Promise<void> {
	let next = 0;
	async function worker() {
		while (!signal.aborted && next < work.length) await run(work[next++]);
	}
	await Promise.all(Array.from({ length: Math.min(concurrency, work.length) }, worker));
}
export type DiscoveryIntent = { signature: string; requestId: string; jobId?: string };
type ImportState = {
	paths: QueuedImportPath[];
	items: ImportItem[];
	signature: string;
	warnings: string[];
	discovery: DiscoveryIntent | null;
	concurrency: number;
	ledger: Map<string, ImportItem>;
};

const states = new WeakMap<PelagiaClient, ImportState>();
const storageKeys = new WeakMap<PelagiaClient, string>();
const queueStoragePrefix = 'pelagia.import.queue.v1:';

function accountQueuePrefix(server: string, user: string): string {
	return `${queueStoragePrefix}${encodeURIComponent(server)}:${encodeURIComponent(user)}:`;
}

export function clearImportQueues(server: string, user: string): void {
	const prefix = accountQueuePrefix(server, user);
	try {
		for (let index = sessionStorage.length - 1; index >= 0; index--) {
			const key = sessionStorage.key(index);
			if (key?.startsWith(prefix)) sessionStorage.removeItem(key);
		}
	} catch { /* The browser may block tab storage. */ }
}

export function restoreImportQueue(client: PelagiaClient, server: string, user: string, project: string): void {
	if (storageKeys.has(client)) return;
	const key = accountQueuePrefix(server, user) + encodeURIComponent(project);
	storageKeys.set(client, key);
	try {
		const saved = JSON.parse(sessionStorage.getItem(key) ?? 'null');
		if (saved && Array.isArray(saved.paths)) {
			states.set(client, { ...importState(client), paths: saved.paths, discovery: saved.discovery ?? null });
		}
	} catch { /* The queue remains available in memory when tab storage is unavailable. */ }
}

export function importState(client: PelagiaClient): ImportState {
	return states.get(client) ?? { paths: [], items: [], signature: '', warnings: [], discovery: null, concurrency: defaultImportConcurrency, ledger: new Map() };
}

export function saveImportState(client: PelagiaClient, state: ImportState): void {
	const previous = states.get(client);
	states.set(client, state);
	const key = storageKeys.get(client);
	if (!key || (previous?.paths === state.paths && previous.discovery === state.discovery)) return;
	try {
		if (state.paths.length) sessionStorage.setItem(key, JSON.stringify({ paths: state.paths, discovery: state.discovery }));
		else sessionStorage.removeItem(key);
	} catch { /* Preserve the in-memory queue. */ }
}

export function pathSignature(paths: QueuedImportPath[]): string {
	return JSON.stringify(paths.map((entry) => [entry.path, entry.recursive, sourceContextSignature(entry.context)]));
}
