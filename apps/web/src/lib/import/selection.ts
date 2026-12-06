import type { PelagiaClient, Schema } from '@pelagia/api-client';

export type ImportPath = { path: string; name: string; is_directory: boolean };
export type SourceContext = { collections: string[] | null; scan_mode: 'area_scan' | 'line_scan' | null; line_scan_axis: 'x' | 'y' | null; source_foreground_polarity: 'dark' | 'bright' | null };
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

type ImportState = { paths: ImportPath[]; items: ImportItem[]; signature: string; warnings: string[]; recursive: boolean; context: SourceContext; ledger: Map<string, ImportItem> };

// The authenticated client scopes paths and pending request IDs to this exact
// server/user/project. They survive mode navigation, never another login.
const states = new WeakMap<PelagiaClient, ImportState>();
export function importState(client: PelagiaClient): ImportState {
	return states.get(client) ?? { paths: [], items: [], signature: '', warnings: [], recursive: true, context: emptySourceContext(), ledger: new Map() };
}
export function saveImportState(client: PelagiaClient, state: ImportState): void { states.set(client, state); }
export function pathSignature(paths: ImportPath[]): string { return JSON.stringify(paths.map((entry) => entry.path).sort()); }
