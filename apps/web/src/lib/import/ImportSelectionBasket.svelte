<script lang="ts">
	import { onDestroy, untrack } from 'svelte';
	import type { Schema } from '@pelagia/api-client';
	import { getWorkspace } from '#lib/workspace.svelte';
	import { importState, saveImportState, pathSignature, sourceContextSignature, importLedgerKey, type ImportPath, type ImportItem, type SourceContext, type ImportPreview, type ImportResult, type SourceDuplicate } from './selection';
	import { formatSourcePolarity } from '../source-polarity';
	import SourceContextFields from './SourceContextFields.svelte';

	let { paths, context = $bindable<SourceContext>(), singleBusy = false, autostart = false, onremove, onfocus, onclear, busy = $bindable(false), onclose }: {
		paths: ImportPath[]; onremove: (path: string) => void; onfocus: (entry: ImportPath) => void;
		context: SourceContext; singleBusy?: boolean; autostart?: boolean; onclear: () => void; busy?: boolean; onclose: () => void;
	} = $props();
	const workspace = getWorkspace();
	let items = $state<ImportItem[]>([]);
	let warnings = $state<string[]>([]);
	let signature = $state('');
	let phase = $state<'discover' | 'preview' | 'register' | null>(null);
	let progress = $state('');
	let error = $state('');
	let recursive = $state(true);
	let editingSource = $state<string | null>(null);
	let duplicateWarningDismissed = $state(false);
	let operation: AbortController | undefined;
	let autoStartedFor = '';
	const currentSignature = $derived(JSON.stringify({ paths: pathSignature(paths), recursive, context: sourceContextSignature(context) }));
	const matches = $derived(signature === currentSignature);
	const ready = $derived(items.filter((item) => item.preview && !item.result));
	const registered = $derived(items.filter((item) => item.result).length);
	const skipped = $derived(items.filter((item) => item.result?.status === 'skipped_duplicate').length);
	const errors = $derived(items.filter((item) => item.error).length);
	const contextComplete = $derived(Boolean(context.scan_mode && context.source_foreground_polarity));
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
	function save(client = workspace.client) {
		// The parent owns working membership. A newly mounted lower pane must
		// not replace it with its pre-restoration empty props.
		if (client && workspace.client === client) {
			const state = importState(client);
			const ledger = new Map(state.ledger);
			for (const item of items) ledger.set(importLedgerKey(item.kind, item.source_path, item.context), item);
			saveImportState(client, { ...state, items, signature, warnings, recursive, context, ledger });
		}
	}

	$effect(() => {
		const client = workspace.client;
		operation?.abort(); phase = null; busy = false; progress = ''; error = '';
		const state = client ? untrack(() => importState(client)) : null;
		items = state?.items ?? []; warnings = state?.warnings ?? []; signature = state?.signature ?? '';
		recursive = state?.recursive ?? true; context = state?.context ?? context;
	});
	$effect(() => {
		currentSignature; recursive;
		untrack(() => { if (phase !== 'register') { operation?.abort(); phase = null; busy = false; progress = ''; } });
	});
	$effect(() => { paths; items; signature; warnings; recursive; untrack(save); });
	// A valid acquisition context is part of the immutable verified preview.
	// Autostart only after it exists, and key it by the full signature so changing
	// either required fact automatically replaces a stale preview.
	$effect(() => {
		const next = autostart && contextComplete ? currentSignature : '';
		if (!next || next === autoStartedFor || busy || singleBusy) return;
		autoStartedFor = next;
		queueMicrotask(() => void previewSelected());
	});
	onDestroy(() => operation?.abort());

	async function previewSelected() {
		const client = workspace.client;
		if (!client || !paths.length || busy || singleBusy) return;
		operation?.abort(); operation = new AbortController();
		const signal = AbortSignal.any([operation.signal, workspace.signal]);
		const current = () => !signal.aborted && workspace.client === client;
		const intent = currentSignature;
		const requestedRecursive = recursive;
		const contextSnapshot: SourceContext = { ...context, collections: context.collections ? [...context.collections] : null };
		busy = true; phase = 'discover'; progress = 'Discovering selected sources…'; error = '';
		try {
			const discovery = await client.request<Schema['SourceDiscovery']>('/v2/imports/discover', {
				method: 'POST', signal, body: JSON.stringify({ source_paths: paths.map((entry) => entry.path), recursive: requestedRecursive }),
			});
			if (!current()) return;
			const previous = new Map(importState(client).ledger);
			for (const item of items) previous.set(importLedgerKey(item.kind, item.source_path, item.context), item);
			items = discovery.sources.map((source) => {
				const old = previous.get(importLedgerKey(source.kind, source.source_path, contextSnapshot));
				return { ...source, context: contextSnapshot, preview: old?.preview ?? null, request_id: old?.request_id ?? crypto.randomUUID(), result: old?.result ?? null, error: '' };
			});
			warnings = discovery.warnings;
			duplicateWarningDismissed = false;
			signature = intent; phase = 'preview';
			if (!items.length) error = 'No supported sources were found in the selected paths.';
			for (let index = 0; index < items.length; index++) {
				const item = items[index];
				if (!current()) break;
				progress = `Verifying ${index + 1} / ${items.length}: ${item.filename}`;
				try {
					const preview = await client.request<ImportPreview & Partial<SourceContext>>('/v2/imports/preview', {
					method: 'POST', signal, body: JSON.stringify({ source_path: item.source_path, kind: item.kind, ...item.context }),
					});
					if (!current()) break;
					const previousChecksum = item.preview?.checksum ?? item.result?.preview.checksum;
					if (previousChecksum && previousChecksum !== preview.checksum) { item.request_id = crypto.randomUUID(); item.result = null; }
					item.preview = preview; item.error = '';
				} catch (reason) {
					if (!current()) break;
					item.preview = null; item.error = message(reason);
				}
				items = [...items]; save(client);
			}
		} catch (reason) { if (current()) error = message(reason); }
		finally { if (current()) { phase = null; busy = false; progress = ''; save(client); } }
	}

	async function registerReady() {
		const client = workspace.client;
		if (!client || !matches || !ready.length || busy || singleBusy || !contextComplete) return;
		operation?.abort(); operation = new AbortController();
		const signal = AbortSignal.any([operation.signal, workspace.signal]);
		const current = () => !signal.aborted && workspace.client === client;
		busy = true; phase = 'register'; error = '';
		const targets = [...ready];
		for (let index = 0; index < targets.length; index++) {
			const item = targets[index];
			if (!current()) break;
			progress = `Registering ${index + 1} / ${targets.length}: ${item.filename}`;
			try {
				const result = await client.request<ImportResult>('/v2/imports', {
					method: 'POST', signal,
					body: JSON.stringify({ source_path: item.source_path, kind: item.kind, checksum: item.preview!.checksum, request_id: item.request_id, ...item.context }),
				});
				if (!current()) break;
				item.result = result; item.error = '';
			} catch (reason) {
				if (!current()) break;
				item.error = message(reason);
			}
			items = [...items]; save(client);
		}
		if (current()) { phase = null; busy = false; progress = ''; save(client); }
	}
	function updateItemContext(index: number, next: SourceContext) {
		const item = items[index];
		if (!item || item.result) return;
		items[index] = { ...item, context: { ...next, collections: next.collections ? [...next.collections] : null }, preview: null, error: '' };
		items = [...items];
		save();
	}
	async function previewItem(index: number) {
		const client = workspace.client;
		const item = items[index];
		if (!client || !item || busy || singleBusy || !matches) return;
		operation?.abort(); operation = new AbortController();
		const signal = AbortSignal.any([operation.signal, workspace.signal]);
		const current = () => !signal.aborted && workspace.client === client;
		busy = true; phase = 'preview'; progress = `Verifying ${item.filename}…`; error = '';
		try {
			const preview = await client.request<ImportPreview>('/v2/imports/preview', {
				method: 'POST', signal, body: JSON.stringify({ source_path: item.source_path, kind: item.kind, ...item.context }),
			});
			if (!current()) return;
			const previousChecksum = item.preview?.checksum ?? item.result?.preview.checksum;
			if (previousChecksum && previousChecksum !== preview.checksum) { item.request_id = crypto.randomUUID(); item.result = null; }
			items[index] = { ...item, preview, error: '' }; items = [...items]; save(client);
		} catch (reason) { if (current()) { items[index] = { ...item, preview: null, error: message(reason) }; items = [...items]; save(client); } }
		finally { if (current()) { phase = null; busy = false; progress = ''; } }
	}
	function cancel() { operation?.abort(); phase = null; busy = false; progress = ''; }
</script>

<section class="import-basket" aria-label="Import selection">
	<header>
		<strong>Import selection · {paths.length} paths</strong>
		<div class="actions">
			<label><input type="checkbox" bind:checked={recursive} disabled={busy} /> Include subfolders</label>
			<button type="button" disabled={!paths.length || busy || singleBusy} onclick={() => void previewSelected()}>Refresh preview</button>
			{#if items.length}<button type="button" disabled={!matches || !ready.length || busy || singleBusy || !contextComplete} onclick={() => void registerReady()}>Register {ready.length} ready sources</button>{/if}
			{#if busy}<button type="button" onclick={cancel}>Stop remaining</button>{/if}
			<button class="quiet" type="button" disabled={busy || !paths.length} onclick={onclear}>Clear selection</button>
			<button class="quiet" type="button" aria-label="Collapse import selection" onclick={onclose}>×</button>
		</div>
	</header>
	<div class="contents">
		<ul class="selected-paths" aria-label="Selected import paths">
			{#each paths as entry (entry.path)}<li><button class="quiet path" type="button" title={entry.path} onclick={() => onfocus(entry)}>{entry.is_directory ? '▸ ' : ''}{entry.name}</button><button class="quiet" type="button" disabled={busy} aria-label={`Remove ${entry.name} from import selection`} onclick={() => onremove(entry.path)}>×</button></li>{/each}
		</ul>
		<div class="preview-results">
			<SourceContextFields bind:value={context} disabled={busy || singleBusy} />
			{#if !contextComplete}<p class="context-note">Required before registration.</p>{/if}
			{#if progress}<p role="status">{progress}</p>{/if}
			{#if error}<p role="alert">{error}</p>{/if}
			{#if items.length}
				<p role="status">{registered - skipped} registered · {skipped} duplicates skipped · {ready.length} ready · {errors} errors.</p>
				{#if duplicateCount && !duplicateWarningDismissed}<p class="warning" role="status">{duplicateCount} exact source identity duplicate{duplicateCount === 1 ? '' : 's'} {ready.length ? 'will be' : duplicateCount === 1 ? 'was' : 'were'} skipped; existing project sources are preserved. <button class="quiet warning-dismiss" type="button" onclick={() => duplicateWarningDismissed = true}>Dismiss</button></p>{/if}
				{#if !matches}<p>Selection changed — preview again before registering.</p>{/if}{#if !contextComplete}<p class="warning">Choose scan type and polarity to register.</p>{/if}
				<ul aria-label="Import preview results">{#each items as item, index (`${item.kind}:${item.source_path}:${sourceContextSignature(item.context)}`)}<li><span title={item.source_path}>{item.filename}</span><span>{item.kind} · {item.preview?.media_count ?? '—'} items</span><span>{item.error || duplicateText(item, index) || (item.result ? 'Registered' : item.preview ? 'Ready' : 'Waiting for preview')}</span><div class="item-actions">{#if !item.result}<button class="quiet" type="button" disabled={busy || singleBusy || !matches} onclick={() => editingSource = editingSource === item.source_path ? null : item.source_path}>{editingSource === item.source_path ? 'Close details' : 'Edit details'}</button><button class="quiet" type="button" disabled={busy || singleBusy || !matches} onclick={() => void previewItem(index)}>Verify source</button>{/if}</div>{#if item.preview}<small>Frozen context · Collections: {item.preview.collections?.join(', ') || 'none'} · Scan: {item.preview.scan_mode ?? 'unspecified'}{#if item.preview.line_scan_axis} ({item.preview.line_scan_axis}){/if} · Acquisition field: {formatSourcePolarity(item.preview.source_foreground_polarity)}</small>{/if}{#if editingSource === item.source_path}<div class="item-context"><SourceContextFields value={item.context} disabled={busy || singleBusy || Boolean(item.result)} onchange={(next) => updateItemContext(index, next)} /><p>Changing this source’s details requires verification before it can be registered.</p></div>{/if}</li>{/each}</ul>
			{:else}<p>Select files or folders, then preview the sources found inside.</p>{/if}
			{#each warnings as warning}<p class="warning">{warning}</p>{/each}
		</div>
	</div>
</section>

<style>
	.import-basket { height: 100%; display: flex; flex-direction: column; min-height: 0; font-size: var(--wb-font-small); }
	header, .actions { display: flex; align-items: center; flex-wrap: wrap; gap: .4rem; }
	header { padding: .4rem .65rem; border-bottom: 1px solid var(--wb-divider); background: var(--wb-surface); justify-content: space-between; }
	button { font-size: var(--wb-font-caption); padding: .25rem .45rem; min-height: var(--wb-control-compact); }
	label { display: flex; align-items: center; gap: .35rem; font-size: var(--wb-font-caption); }
	input { width: 1rem; min-height: 0; height: 1rem; margin: 0; }
	.contents { flex: 1; min-height: 0; overflow: auto; display: grid; grid-template-columns: minmax(11rem, 30%) minmax(0, 1fr); }
	ul { list-style: none; margin: 0; padding: .3rem .65rem; }
	.selected-paths { border-right: 1px solid var(--wb-divider); }
	.selected-paths li { display: flex; align-items: center; justify-content: space-between; gap: .25rem; }
	.path { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; text-align: left; }
	.quiet { background: transparent; color: var(--wb-accent-strong); border-color: transparent; }
	.preview-results { min-width: 0; padding: .35rem .65rem; }.context-note { font-size: var(--wb-font-caption); }
	.preview-results ul { padding: 0; }.preview-results li > small { grid-column: 1 / -1; color: var(--wb-text-secondary); }
	.preview-results li { display: grid; grid-template-columns: minmax(6rem, 1fr) minmax(7rem, 1fr) minmax(7rem, 1.5fr) auto; gap: .5rem; padding: .3rem 0; border-bottom: 1px solid var(--wb-divider); }
	.item-actions { display: flex; align-items: start; gap: .2rem; } .item-context { grid-column: 1 / -1; } .item-context :global(.source-context) { margin: .35rem 0; }
	.preview-results span { overflow-wrap: anywhere; }
	p { margin: .25rem 0 .45rem; color: var(--wb-text-secondary); }
	[role='alert'] { color: var(--wb-bad); } .warning { color: var(--wb-warn); } .warning-dismiss { padding: 0; min-height: 0; text-decoration: underline; }
	@media(max-width: 600px) { .contents { grid-template-columns: 1fr; } .selected-paths { border-right: 0; } .preview-results li { grid-template-columns: 1fr; gap: .15rem; } }
</style>
