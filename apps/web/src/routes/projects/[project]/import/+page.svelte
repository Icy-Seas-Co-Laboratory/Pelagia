<script lang="ts">
	import type { Schema } from '@pelagia/api-client';
	import { untrack } from 'svelte';
	import { getWorkspace } from '#lib/workspace.svelte';
	import WorkbenchPanes from '../../../../lib/workbench/WorkbenchPanes.svelte';

	type SourceKind = NonNullable<Schema['SourcePreviewRequest']['kind']>;
	type PreviewInput = { sourcePath: string; kind: SourceKind };
	type Preview = Schema['SourcePreview'];
	type Registration = Schema['SourceRegistration'];
	type SourceBrowsePage = Schema['SourceBrowsePage'];

	const workspace = getWorkspace();
	let sourcePath = $state('');
	let kind = $state<SourceKind>('auto');
	let preview = $state<Preview | null>(null);
	let previewInput = $state<PreviewInput | null>(null);
	let result = $state<Registration | null>(null);
	let requestId = $state<string | null>(null);
	let loadingPreview = $state(false);
	let registering = $state(false);
	let error = $state<string | null>(null);
	let browser = $state<SourceBrowsePage | null>(null);
	let browserLoading = $state(false);
	let browserError = $state<string | null>(null);
	let scopeVersion = 0;
	let browserVersion = 0;
	let inspectorOpen = $state(true);
	const mayRegister = $derived(['editor', 'manager', 'admin'].includes(workspace.project?.role ?? ''));

	const previewMatchesForm = $derived(
		previewInput?.sourcePath === sourcePath.trim() && previewInput.kind === kind
	);

	function errorMessage(error: unknown): string {
		return error instanceof Error ? error.message : 'The server source could not be inspected.';
	}

	function newRequestId(): string {
		return crypto.randomUUID();
	}

	function formatBytes(bytes: number): string {
		if (bytes < 1024) return `${bytes} B`;
		if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
		return `${(bytes / 1024 / 1024).toFixed(1)} MiB`;
	}

	function clearPreview(): void {
		preview = null;
		previewInput = null;
		requestId = null;
		result = null;
	}

	async function browse(directory?: string): Promise<void> {
		const client = workspace.client;
		const signal = workspace.signal;
		if (!client || !mayRegister) return;
		const version = ++browserVersion;
		browserLoading = true;
		browserError = null;
		try {
			const query = directory ? `?${new URLSearchParams({ directory }).toString()}` : '';
			const page = await client.request<SourceBrowsePage>(`/v2/imports/browse${query}`, { signal });
			if (version !== browserVersion || signal.aborted) return;
			browser = page;
		} catch (caught) {
			if (version === browserVersion && !signal.aborted) browserError = errorMessage(caught);
		} finally {
			if (version === browserVersion) browserLoading = false;
		}
	}

	function chooseSource(path: string): void {
		if (registering) return;
		sourcePath = path;
		clearPreview();
		inspectorOpen = true;
	}

	async function inspect(): Promise<void> {
		const client = workspace.client;
		if (!client || !sourcePath.trim()) return;
		const input = { sourcePath: sourcePath.trim(), kind };
		const signal = workspace.signal;
		const version = ++scopeVersion;
		loadingPreview = true;
		error = null;
		clearPreview();
		try {
			const inspected = await client.request<Preview>('/v2/imports/preview', {
				method: 'POST', signal,
				body: JSON.stringify({ source_path: input.sourcePath, kind: input.kind })
			});
			if (version !== scopeVersion || signal.aborted) return;
			preview = inspected;
			previewInput = input;
			requestId = newRequestId();
		} catch (caught) {
			if (version === scopeVersion && !signal.aborted) error = errorMessage(caught);
		} finally {
			if (version === scopeVersion) loadingPreview = false;
		}
	}

	async function register(): Promise<void> {
		const client = workspace.client;
		if (!client || !preview || !previewInput || !previewMatchesForm || !requestId) return;
		const signal = workspace.signal;
		const version = ++scopeVersion;
		registering = true;
		error = null;
		try {
			const registered = await client.request<Registration>('/v2/imports', {
				method: 'POST', signal,
				body: JSON.stringify({
					source_path: previewInput.sourcePath, kind: previewInput.kind,
					checksum: preview.checksum, request_id: requestId
				})
			});
			if (version !== scopeVersion || signal.aborted) return;
			result = registered;
		} catch (caught) {
			if (version === scopeVersion && !signal.aborted) error = errorMessage(caught);
		} finally {
			if (version === scopeVersion) registering = false;
		}
	}

	$effect(() => {
		if (previewInput && !previewMatchesForm) {
			clearPreview();
		}
	});

	$effect(() => {
		const client = workspace.client;
		scopeVersion++;
		sourcePath = '';
		kind = 'auto';
		loadingPreview = false;
		registering = false;
		error = null;
		clearPreview();
		browserVersion++;
		browser = null;
		browserLoading = false;
		browserError = null;
		if (client && mayRegister) untrack(() => void browse());
	});
</script>

<svelte:head><title>Import source · Pelagia</title></svelte:head>

<section class="import-workbench" aria-label="Import">
	{#if !workspace.client || !workspace.project}
		<p class="state">Sign in and select a project to register a source.</p>
	{:else if !mayRegister}
		<p class="state">An editor or manager can register sources for this project.</p>
	{:else}
		<WorkbenchPanes mode="import" bind:inspectorOpen>
			{#snippet inspector()}
				<section class="inspector" aria-label="Source registration">
					<div class="section-heading"><h2>Registration</h2><button class="quiet" type="button" aria-label="Close registration" onclick={() => inspectorOpen = false}>×</button></div>
					<label>Server path <input bind:value={sourcePath} disabled={registering} placeholder="Choose a source or enter a path" autocomplete="off" /></label>
					<label>Known source type <select bind:value={kind} disabled={registering}><option value="auto">Detect automatically</option><option value="video">Video</option><option value="image_sequence">Image sequence</option></select></label>
					<button class="primary" type="button" disabled={!sourcePath.trim() || loadingPreview} onclick={() => void inspect()}>{loadingPreview ? 'Inspecting…' : 'Preview source'}</button>
					{#if error}<p class="error" role="alert">{error}</p>{/if}
					{#if preview}
						<section class="preview" aria-live="polite">
							<h2>Verified preview</h2>
							<dl><div><dt>File</dt><dd>{preview.filename}</dd></div><div><dt>Type</dt><dd>{preview.kind}</dd></div><div><dt>Size</dt><dd>{formatBytes(preview.size_bytes)}</dd></div><div><dt>Checksum</dt><dd><code>{preview.checksum}</code></dd></div><div><dt>Items</dt><dd>{preview.media_count}</dd></div></dl>
							{#if preview.warnings.length}<ul>{#each preview.warnings as warning}<li>{warning}</li>{/each}</ul>{/if}
							<button class="primary" type="button" disabled={registering || !previewMatchesForm} onclick={() => void register()}>{registering ? 'Registering…' : 'Confirm registration'}</button>
						</section>
					{/if}
					{#if result}
						<section class="preview"><h2>Source registered</h2><dl><div><dt>Acquisition run</dt><dd><code>{result.run_id}</code></dd></div><div><dt>Asset</dt><dd><code>{result.asset_id}</code></dd></div><div><dt>Extraction jobs</dt><dd>{result.job_count}</dd></div></dl></section>
					{/if}
				</section>
			{/snippet}
			<section class="source-browser" aria-labelledby="source-title">
				<header class="section-heading">
					<h1 id="source-title">Import sources</h1>
					<div class="pane-actions">
						<button class="quiet" type="button" disabled={browserLoading} onclick={() => void browse(browser?.directory ?? undefined)}>Refresh</button>
						{#if !inspectorOpen}<button class="quiet" type="button" onclick={() => inspectorOpen = true}>Open registration</button>{/if}
					</div>
				</header>
				{#if browser?.roots.length}
					<div class="roots" aria-label="Configured import roots">{#each browser.roots as root}<button class:chosen={browser.directory === root.path} type="button" onclick={() => void browse(root.path)}>{root.label}</button>{/each}</div>
				{/if}
				{#if browserLoading}<p class="state">Reading configured import locations…</p>{/if}
				{#if browserError}<p class="error" role="alert">{browserError}</p>{/if}
				{#if browser?.directory}
					<div class="browser-path"><code>{browser.directory}</code>{#if browser.parent_directory}<button class="quiet" type="button" onclick={() => void browse(browser?.parent_directory ?? undefined)}>Up one folder</button>{/if}<button class="quiet" type="button" onclick={() => chooseSource(browser?.directory ?? '')}>Use this folder</button></div>
					{#if !browser.entries.length && !browserLoading}<p class="state">No visible sources or folders are available here.</p>{/if}
				{/if}
				{#if browser?.entries.length}
					<ul class="browser-entries">
						{#each browser.entries as entry (entry.name)}
							<li><button type="button" onclick={() => entry.is_directory ? void browse(entry.path) : chooseSource(entry.path)}><span class="entry-icon" aria-hidden="true">{entry.is_directory ? '▸' : '•'}</span><span>{entry.name}</span><small>{entry.is_directory ? 'Folder' : entry.size_bytes == null ? 'File' : formatBytes(entry.size_bytes)}</small></button>{#if entry.is_directory}<button class="use-folder quiet" type="button" aria-label={`Use ${entry.name}`} onclick={() => chooseSource(entry.path)}>Use</button>{/if}</li>
						{/each}
					</ul>
				{/if}
				{#if browser?.truncated}<p class="state">This directory list is limited. Open a folder to narrow it or enter a known path.</p>{/if}
			</section>
		</WorkbenchPanes>
	{/if}
</section>

<style>
	.import-workbench { height: 100%; min-height: 0; }
	.source-browser { height: 100%; overflow: auto; }
	.section-heading, .pane-actions { display: flex; align-items: center; gap: .5rem; }
	.section-heading { justify-content: space-between; }
	header { padding: .5rem .75rem; border-bottom: 1px solid var(--wb-divider); background: var(--wb-surface); }
	h1, h2 { margin: 0; font-size: var(--wb-font-heading); }
	.inspector { padding: .65rem .8rem; }
	.inspector label { min-width: 0; margin: .75rem 0; }
	.inspector :is(input, select) { width: 100%; min-width: 0; }
	.preview { margin-top: 1rem; padding-top: .75rem; border-top: 1px solid var(--wb-divider); }
	.state, .error { margin: .75rem; }
	.inspector .error { margin-inline: 0; }
	.error { color: var(--wb-bad); }
	.quiet { color: var(--wb-accent-strong); background: transparent; border-color: var(--wb-divider-strong); }
	.browser-path, .roots { display: flex; align-items: center; flex-wrap: wrap; gap: .45rem; padding: .55rem .75rem; }
	.browser-path { border-bottom: 1px solid var(--wb-divider); }
	.browser-path code { flex: 1 1 12rem; overflow-wrap: anywhere; }
	.roots button { color: var(--wb-text); border-color: var(--wb-divider-strong); background: var(--wb-surface-subtle); }
	.roots button.chosen { color: var(--wb-accent-strong); border-color: var(--wb-accent); background: var(--wb-accent-soft); }
	.browser-entries { margin: 0; padding: 0; list-style: none; }
	.browser-entries li { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; border-bottom: 1px solid var(--wb-divider); }
	.browser-entries li > button:first-child { display: grid; grid-template-columns: 1rem minmax(0, 1fr) auto; align-items: center; gap: .45rem; color: var(--wb-text); border: 0; border-radius: 0; background: transparent; text-align: left; }
	.browser-entries li > button:first-child:hover { background: var(--wb-accent-soft); }
	.browser-entries span:nth-child(2) { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
	.browser-entries small { color: var(--wb-text-muted); }
	.browser-entries .use-folder { margin: .2rem .75rem .2rem 0; }
	.entry-icon { color: var(--wb-accent); }
	dl { display: grid; gap: .45rem; }
	dl div { display: grid; grid-template-columns: 4.75rem minmax(0, 1fr); gap: .5rem; }
	dt { color: var(--wb-text-secondary); }
	dd { margin: 0; overflow-wrap: anywhere; }
	code { font-size: .82em; }
	.inspector ul { color: var(--wb-warn); padding-left: 1.25rem; }
</style>
