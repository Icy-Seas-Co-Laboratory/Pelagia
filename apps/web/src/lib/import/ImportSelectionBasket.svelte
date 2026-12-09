<script lang="ts">
	import { onDestroy, untrack } from 'svelte';
	import { PelagiaApiError, type Schema } from '@pelagia/api-client';
	import { newRequestId } from '@pelagia/desktop-ui/request-id';
	import { getWorkspace } from '#lib/workspace.svelte';
	import { importState, saveImportState, pathSignature, completeSourceContext, importLedgerKey, defaultImportConcurrency, runImportWorkers, type QueuedImportPath, type ImportItem, type SourceContext, type ImportPreview, type ImportResult, type SourceDuplicate } from './selection';
	import { formatSourcePolarity } from '../source-polarity';
	import SourceContextFields from './SourceContextFields.svelte';

	let { paths, onremove, onedit, onclear, busy = $bindable(false), onclose }: {
		paths: QueuedImportPath[]; onremove: (path: string) => void; onedit: (entry: QueuedImportPath) => void;
		onclear: () => void; busy?: boolean; onclose: () => void;
	} = $props();
	const workspace = getWorkspace();
	let items = $state<ImportItem[]>([]);
	let warnings = $state<string[]>([]);
	let signature = $state('');
	let concurrency = $state(defaultImportConcurrency);
	let phase = $state<'discover' | 'preview' | 'register' | null>(null);
	let progress = $state('');
	let error = $state('');
	let editingSource = $state<string | null>(null);
	let duplicateWarningDismissed = $state(false);
	let operation: AbortController | undefined;
	let autoStartedFor = '';
	const currentSignature = $derived(pathSignature(paths));
	const matches = $derived(signature === currentSignature);
	const ready = $derived(items.filter((item) => item.preview && !item.result));
	const registered = $derived(items.filter((item) => item.result).length);
	const skipped = $derived(items.filter((item) => item.result?.status === 'skipped_duplicate').length);
	const errors = $derived(items.filter((item) => item.error).length);
	const duplicateRows = $derived.by(() => {
		const firstByChecksum = new Map<string, ImportItem>();
		return items.map((item) => {
			const existing = item.preview?.duplicate_of ?? item.result?.duplicate_of ?? null;
			const checksum = item.preview?.checksum ?? item.result?.preview?.checksum;
			const selected = !existing && checksum ? firstByChecksum.get(checksum) ?? null : null;
			if (checksum && !firstByChecksum.has(checksum)) firstByChecksum.set(checksum, item);
			return { existing, selected };
		});
	});
	const duplicateCount = $derived(duplicateRows.filter((row) => row.existing || row.selected).length);
	function message(reason: unknown) { return reason instanceof Error ? reason.message : 'Source operation failed.'; }
	function duplicateText(item: ImportItem, index: number): string | null {
		const duplicate = duplicateRows[index];
		if (!duplicate) return null;
		if (item.result?.status === 'skipped_duplicate') return `Skipped duplicate of ${item.result.duplicate_of?.filename ?? 'registered source'}`;
		if (duplicate.existing) return `Duplicate of registered asset ${duplicate.existing.filename}`;
		if (duplicate.selected) return `Duplicates ${duplicate.selected.filename} in this selection`;
		return null;
	}
	function save(client = workspace.client, changed?: ImportItem) {
		if (client && workspace.client === client) {
			const state = importState(client);
			for (const item of changed ? [changed] : items) {
				state.ledger.set(importLedgerKey(item.kind, item.source_path, item.context), item);
			}
			saveImportState(client, { ...state, items, signature, warnings, concurrency });
		}
	}

	$effect(() => {
		const client = workspace.client;
		operation?.abort(); phase = null; busy = false; progress = ''; error = '';
		const state = client ? untrack(() => importState(client)) : null;
		items = state?.items ?? []; warnings = state?.warnings ?? []; signature = state?.signature ?? '';
		concurrency = state?.concurrency ?? defaultImportConcurrency;
		autoStartedFor = '';
	});
	$effect(() => {
		const client = workspace.client;
		const next = currentSignature;
		if (!client) return;
		untrack(() => {
			if (autoStartedFor === next || !paths.length) return;
			autoStartedFor = next;
			if (busy) cancel();
			if (!matches || items.some((item) => !item.preview && !item.result && !item.error)) {
				void previewSelected();
			}
		});
	});
	onDestroy(cancel);

	async function waitToPoll(signal: AbortSignal): Promise<void> {
		if (signal.aborted) return;
		await new Promise<void>((resolve) => {
			function done() {
				window.clearTimeout(timer);
				signal.removeEventListener('abort', done);
				resolve();
			}
			const timer = window.setTimeout(done, 1250);
			signal.addEventListener('abort', done, { once: true });
		});
	}

	async function importRequest<T>(
		client: NonNullable<typeof workspace.client>, endpoint: '/v2/imports/preview' | '/v2/imports',
		body: object, signal: AbortSignal,
	): Promise<T> {
		while (!signal.aborted) {
			try {
				return await client.request<T>(endpoint, { method: 'POST', signal, body: JSON.stringify(body) });
			} catch (reason) {
				if (!(reason instanceof PelagiaApiError) || reason.status !== 503 || reason.message !== 'Import workers are busy.') throw reason;
				await waitToPoll(signal);
			}
		}
		throw signal.reason;
	}

	async function previewSelected(refresh = false) {
		const client = workspace.client;
		if (!client || !paths.length || busy) return;
		operation?.abort(); operation = new AbortController();
		const signal = AbortSignal.any([operation.signal, workspace.signal]);
		const current = () => !signal.aborted && workspace.client === client;
		const intent = currentSignature;
		const queued = $state.snapshot(paths);
		const refreshCompleted = refresh && matches;
		if (refreshCompleted) signature = '';
		busy = true; phase = 'discover'; progress = 'Queuing source discovery…'; error = '';
		try {
			let discovery = importState(client).discovery;
			if (discovery?.signature !== intent || (refreshCompleted && discovery.jobId)) {
				discovery = { signature: intent, requestId: newRequestId() };
				saveImportState(client, { ...importState(client), discovery });
			}
			let job: Schema['SourceDiscoveryJob'];
			if (discovery.jobId) {
				job = await client.request(`/v2/imports/discovery-jobs/${discovery.jobId}`, { signal, cache: 'no-store' });
			} else {
				job = await client.request('/v2/imports/discovery-jobs', {
					method: 'POST', signal, body: JSON.stringify({
						request_id: discovery.requestId,
						entries: queued.map((entry) => ({ source_path: entry.path, recursive: entry.recursive })),
					}),
				});
				if (!current()) return;
				saveImportState(client, { ...importState(client), discovery: { ...discovery, jobId: job.id } });
			}
			while (['queued', 'leased', 'working', 'paused'].includes(job.status)) {
				if (!current()) return;
				progress = job.status === 'queued' ? 'Discovery is waiting for a server worker…'
					: job.status === 'paused' ? 'Source discovery is paused on the server.'
					: 'The server is discovering sources…';
				await waitToPoll(signal);
				if (!current()) return;
				job = await client.request(`/v2/imports/discovery-jobs/${job.id}`, { signal, cache: 'no-store' });
			}
			if (!current()) return;
			if (job.status !== 'succeeded' || !job.groups) {
				saveImportState(client, { ...importState(client), discovery: null });
				throw new Error(job.error || `Source discovery ended with status ${job.status}.`);
			}

			if (Number.isInteger(job.concurrency) && job.concurrency >= 1 && job.concurrency <= 32) concurrency = job.concurrency;
			const previous = new Map(importState(client).ledger);
			for (const item of items) previous.set(importLedgerKey(item.kind, item.source_path, item.context), item);
			const found = new Map<string, { queueIndex: number; item: ImportItem }>();
			warnings = job.groups.flatMap((group) => group.warnings);
			// Prefer a more specific queued path when a parent also discovers the same source.
			const groups = [...job.groups].sort((a, b) => queued[b.index].path.length - queued[a.index].path.length);
			for (const group of groups) {
				const entry = queued[group.index];
				for (const source of group.sources) {
					const key = JSON.stringify([source.kind, source.source_path]);
					if (found.has(key)) {
						warnings.push(`${source.filename} was also discovered through ${entry.name}. One preview uses the more specific queued path's settings.`);
						continue;
					}
					const old = previous.get(importLedgerKey(source.kind, source.source_path, entry.context));
					found.set(key, { queueIndex: group.index, item: {
						...source, context: entry.context, preview: old?.preview ?? null,
						request_id: old?.request_id ?? newRequestId(), result: old?.result ?? null, error: '',
					} });
				}
			}
			items = [...found.values()].sort((a, b) => a.queueIndex - b.queueIndex).map(({ item }) => item);
			duplicateWarningDismissed = false;
			signature = intent; phase = 'preview';
			if (!items.length) error = 'No supported sources were found in the selected paths.';
			let finished = 0;
			progress = `Verifying sources · ${finished} / ${items.length} complete`;
			await runImportWorkers(items, concurrency, signal, async (item) => {
				try {
					const preview = await importRequest<ImportPreview>(client, '/v2/imports/preview', {
						source_path: item.source_path, kind: item.kind, ...item.context,
					}, signal);
					if (!current()) return;
					const previousChecksum = item.preview?.checksum ?? item.result?.preview.checksum;
					if (previousChecksum && previousChecksum !== preview.checksum) { item.request_id = newRequestId(); item.result = null; }
					item.preview = preview; item.error = '';
				} catch (reason) {
					if (!current()) return;
					item.preview = null; item.error = message(reason);
				}
				progress = `Verifying sources · ${++finished} / ${items.length} complete`;
				save(client, item);
			});
		} catch (reason) {
			if (current()) {
				if (reason instanceof PelagiaApiError && reason.status === 404) {
					saveImportState(client, { ...importState(client), discovery: null });
				}
				error = message(reason);
			}
		}
		finally { if (current()) { phase = null; busy = false; progress = ''; save(client); } }
	}

	async function registerReady() {
		const client = workspace.client;
		if (!client || !matches || !ready.length || busy) return;
		operation?.abort(); operation = new AbortController();
		const signal = AbortSignal.any([operation.signal, workspace.signal]);
		const current = () => !signal.aborted && workspace.client === client;
		busy = true; phase = 'register'; error = '';
		const targets = [...ready];
		const sameIdentity = new Map<string, ImportItem[]>();
		for (const item of targets) {
			const checksum = item.preview!.checksum;
			const group = sameIdentity.get(checksum) ?? [];
			group.push(item);
			sameIdentity.set(checksum, group);
		}
		let finished = 0;
		progress = `Registering sources · ${finished} / ${targets.length} complete`;
		await runImportWorkers([...sameIdentity.values()], concurrency, signal, async (group) => {
			// Preserve queue order for duplicates even while different identities
			// register concurrently. The API still fences cross-batch duplicates.
			for (const item of group) {
				if (!current()) return;
				try {
					const result = await importRequest<ImportResult>(client, '/v2/imports', {
						source_path: item.source_path, kind: item.kind, checksum: item.preview!.checksum, request_id: item.request_id, ...item.context,
					}, signal);
					if (!current()) return;
					item.result = result; item.error = '';
				} catch (reason) {
					if (!current()) return;
					item.error = message(reason);
				}
				progress = `Registering sources · ${++finished} / ${targets.length} complete`;
				save(client, item);
			}
		});
		if (current()) { phase = null; busy = false; progress = ''; save(client); }
	}
	function updateItemContext(index: number, next: SourceContext) {
		const item = items[index];
		if (!item || item.result) return;
		const key = importLedgerKey(item.kind, item.source_path, next);
		const client = workspace.client;
		const prior = client ? importState(client).ledger.get(key) : undefined;
		const requestId = key === importLedgerKey(item.kind, item.source_path, item.context)
			? item.request_id : prior?.request_id ?? newRequestId();
		items[index] = { ...item, context: { ...next, collections: next.collections ? [...next.collections] : null }, request_id: requestId, preview: null, error: '' };
		editingSource = requestId;
		save(workspace.client, items[index]);
	}
	async function previewItem(index: number) {
		const client = workspace.client;
		const item = items[index];
		if (!client || !item || busy || !matches || !completeSourceContext(item.context)) return;
		operation?.abort(); operation = new AbortController();
		const signal = AbortSignal.any([operation.signal, workspace.signal]);
		const current = () => !signal.aborted && workspace.client === client;
		busy = true; phase = 'preview'; progress = `Verifying ${item.filename}…`; error = '';
		try {
			const preview = await importRequest<ImportPreview>(client, '/v2/imports/preview', {
				source_path: item.source_path, kind: item.kind, ...item.context,
			}, signal);
			if (!current()) return;
			const previousChecksum = item.preview?.checksum ?? item.result?.preview.checksum;
			if (previousChecksum && previousChecksum !== preview.checksum) { item.request_id = newRequestId(); item.result = null; }
			items[index] = { ...item, preview, error: '' }; items = [...items]; save(client);
		} catch (reason) { if (current()) { items[index] = { ...item, preview: null, error: message(reason) }; items = [...items]; save(client); } }
		finally { if (current()) { phase = null; busy = false; progress = ''; } }
	}
	function cancel() { operation?.abort(); phase = null; busy = false; progress = ''; }
</script>

<section class="import-basket" aria-label="Import queue">
	<header>
		<strong>Import queue · {paths.length} paths</strong>
		<div class="actions">
			<button type="button" disabled={!paths.length || busy} onclick={() => void previewSelected(true)}>{error ? 'Retry preview' : 'Refresh preview'}</button>
			{#if items.length}<button type="button" disabled={!matches || !ready.length || busy} onclick={() => void registerReady()}>Register {ready.length} ready sources</button>{/if}
			{#if phase === 'register'}<button type="button" onclick={cancel}>Stop remaining</button>{/if}
			<button class="quiet" type="button" disabled={busy || !paths.length} onclick={onclear}>Clear queue</button>
			<button class="quiet" type="button" onclick={onclose}>Back to source browser</button>
		</div>
	</header>
	<div class="contents">
		<ul class="selected-paths" aria-label="Queued import paths">
			{#each paths as entry (entry.path)}
				<li>
					<div>
						<button class="quiet path" type="button" title={entry.path} disabled={busy} onclick={() => onedit(entry)}>{entry.name}</button>
						<small>{entry.context.scan_mode === 'line_scan' ? `Line scan (${entry.context.line_scan_axis})` : 'Area scan'} · {formatSourcePolarity(entry.context.source_foreground_polarity)} · {entry.context.collections?.join(', ') || 'No collections'}{entry.recursive ? ' · Includes subfolders' : ''}</small>
					</div>
					<button class="quiet" type="button" disabled={busy} aria-label={`Remove ${entry.name} from import queue`} onclick={() => onremove(entry.path)}>×</button>
				</li>
			{/each}
		</ul>
		<div class="preview-results">
			{#if progress}<p role="status">{progress}</p>{/if}
			{#if error}<p role="alert">{error}</p>{/if}
			{#if items.length}
				<p role="status">{registered - skipped} registered · {skipped} duplicates skipped · {ready.length} ready · {errors} errors.</p>
				{#if duplicateCount && !duplicateWarningDismissed}<p class="warning" role="status">{duplicateCount} exact source identity duplicate{duplicateCount === 1 ? '' : 's'} {ready.length ? 'will be' : duplicateCount === 1 ? 'was' : 'were'} skipped; existing project sources are preserved. <button class="quiet warning-dismiss" type="button" onclick={() => duplicateWarningDismissed = true}>Dismiss</button></p>{/if}
				{#if !matches}<p>Selection changed — preview again before registering.</p>{/if}
				<ul aria-label="Import preview results">{#each items as item, index (`${item.kind}:${item.source_path}`)}<li><span title={item.source_path}>{item.filename}</span><span>{item.kind} · {item.preview?.media_count ?? '—'} {item.preview?.media_count === 1 ? 'item' : 'items'}</span><span>{item.error || duplicateText(item, index) || (item.result ? 'Registered' : item.preview ? 'Ready' : 'Waiting for preview')}</span><div class="item-actions">{#if !item.result}<button class="quiet" type="button" disabled={busy || !matches} onclick={() => editingSource = editingSource === item.request_id ? null : item.request_id}>{editingSource === item.request_id ? 'Close details' : 'Edit details'}</button><button class="quiet" type="button" disabled={busy || !matches || !completeSourceContext(item.context)} onclick={() => void previewItem(index)}>Verify source</button>{/if}</div>{#if item.preview}<small>Frozen context · Collections: {item.preview.collections?.join(', ') || 'none'} · Scan: {item.preview.scan_mode ?? 'unspecified'}{#if item.preview.line_scan_axis} ({item.preview.line_scan_axis}){/if} · Acquisition field: {formatSourcePolarity(item.preview.source_foreground_polarity)}</small>{/if}{#if editingSource === item.request_id}<div class="item-context"><SourceContextFields value={item.context} disabled={busy || Boolean(item.result)} onchange={(next) => updateItemContext(index, next)} /><p>Changing this source’s details requires verification before it can be registered.</p></div>{/if}</li>{/each}</ul>
			{:else}<p>Discovered sources will appear here.</p>{/if}
			{#each warnings as warning}<p class="warning">{warning}</p>{/each}
		</div>
	</div>
</section>

<style>
	.import-basket { height: 100%; display: flex; flex-direction: column; min-height: 0; font-size: var(--wb-font-small); }
	header, .actions { display: flex; align-items: center; flex-wrap: wrap; gap: .4rem; }
	header { padding: .4rem .65rem; border-bottom: 1px solid var(--wb-divider); background: var(--wb-surface); justify-content: space-between; }
	button { font-size: var(--wb-font-caption); padding: .25rem .45rem; min-height: var(--wb-control-compact); }
	.contents { flex: 1; min-height: 0; overflow: auto; display: grid; grid-template-columns: minmax(11rem, 30%) minmax(0, 1fr); }
	ul { list-style: none; margin: 0; padding: .3rem .65rem; }
	.selected-paths { border-right: 1px solid var(--wb-divider); }
	.selected-paths li { display: flex; align-items: center; justify-content: space-between; gap: .25rem; }
	.selected-paths li > div { min-width: 0; }
	.selected-paths small { display: block; white-space: normal; overflow-wrap: anywhere; color: var(--wb-text-secondary); }
	.path { max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; text-align: left; }
	.quiet { background: transparent; color: var(--wb-accent-strong); border-color: transparent; }
	.preview-results { min-width: 0; padding: .35rem .65rem; }
	.preview-results ul { padding: 0; }.preview-results li > small { grid-column: 1 / -1; color: var(--wb-text-secondary); }
	.preview-results li { display: grid; grid-template-columns: minmax(6rem, 1fr) minmax(7rem, 1fr) minmax(7rem, 1.5fr) auto; gap: .5rem; padding: .3rem 0; border-bottom: 1px solid var(--wb-divider); }
	.item-actions { display: flex; align-items: start; gap: .2rem; } .item-context { grid-column: 1 / -1; } .item-context :global(.source-context) { margin: .35rem 0; }
	.preview-results span { overflow-wrap: anywhere; }
	p { margin: .25rem 0 .45rem; color: var(--wb-text-secondary); }
	[role='alert'] { color: var(--wb-bad); } .warning { color: var(--wb-warn); } .warning-dismiss { padding: 0; min-height: 0; text-decoration: underline; }
	@media(max-width: 600px) { .contents { grid-template-columns: 1fr; } .selected-paths { border-right: 0; } .preview-results li { grid-template-columns: 1fr; gap: .15rem; } }
</style>
