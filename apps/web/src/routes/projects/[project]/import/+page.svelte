<script lang="ts">
	import type { Schema } from '@pelagia/api-client';
	import { untrack } from 'svelte';
	import { getWorkspace } from '#lib/workspace.svelte';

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

<main>
	<header><p class="eyebrow">Source registration</p><h1>Register a server-side source</h1><p>Preview calculates a checksum. Registration records the acquisition source only; frame extraction is a separate later action.</p></header>
	{#if !workspace.client || !workspace.project}
		<p class="state">Sign in and select a project to register a source.</p>
	{:else if !mayRegister}
		<p class="state">An editor or manager can register sources for this project.</p>
	{:else}
		<div class="import-layout">
			<section class="panel source-browser" aria-labelledby="browser-title">
				<div class="section-heading"><div><p class="eyebrow">Configured locations</p><h2 id="browser-title">Choose a source</h2></div><button class="quiet" type="button" disabled={browserLoading} onclick={() => void browse(browser?.directory ?? undefined)}>Refresh</button></div>
				{#if browserLoading}<p class="state">Reading configured import locations…</p>{/if}
				{#if browserError}<p class="error" role="alert">{browserError}</p>{/if}
				{#if browser?.directory}
					<div class="browser-path"><code>{browser.directory}</code>{#if browser.parent_directory}<button class="quiet" type="button" onclick={() => void browse(browser?.parent_directory ?? undefined)}>Up one folder</button>{/if}<button class="quiet" type="button" onclick={() => chooseSource(browser?.directory ?? '')}>Use this folder</button></div>
				{/if}
				{#if browser?.roots.length}
					<div class="roots" aria-label="Configured import roots">{#each browser.roots as root}<button class:chosen={browser.directory === root.path} type="button" onclick={() => void browse(root.path)}>{root.label}</button>{/each}</div>
				{/if}
				{#if browser?.directory && !browser.entries.length && !browserLoading}<p class="state">No visible sources or folders are available here.</p>{/if}
				{#if browser?.entries.length}<ul class="browser-entries">{#each browser.entries as entry (entry.name)}<li><button type="button" onclick={() => entry.is_directory ? void browse(entry.path) : chooseSource(entry.path)}><span class="entry-icon" aria-hidden="true">{entry.is_directory ? '▸' : '•'}</span><span>{entry.name}</span><small>{entry.is_directory ? 'Folder' : entry.size_bytes == null ? 'File' : formatBytes(entry.size_bytes)}</small></button>{#if entry.is_directory}<button class="use-folder quiet" type="button" aria-label={`Use ${entry.name}`} onclick={() => chooseSource(entry.path)}>Use</button>{/if}</li>{/each}</ul>{/if}
				{#if browser?.truncated}<p class="state">This directory list is limited. Open a folder to narrow it or enter a known path.</p>{/if}
			</section>

			<section class="panel source-form" aria-labelledby="source-title">
				<p class="eyebrow">Source registration</p><h2 id="source-title">Verify before registering</h2>
				<label>Server path <input bind:value={sourcePath} disabled={registering} placeholder="Choose a configured source or enter a path" autocomplete="off" /></label>
				<label>Known source type <select bind:value={kind} disabled={registering}><option value="auto">Detect automatically</option><option value="video">Video</option><option value="image_sequence">Image sequence</option></select></label>
				<button class="primary" type="button" disabled={!sourcePath.trim() || loadingPreview} onclick={() => void inspect()}>{loadingPreview ? 'Inspecting…' : 'Preview source'}</button>
			</section>
		</div>
	{/if}

	{#if error}<p class="error" role="alert">{error}</p>{/if}
	{#if preview}
		<section class="panel preview" aria-live="polite"><h2>Verified preview</h2>
			<dl><div><dt>File</dt><dd>{preview.filename}</dd></div><div><dt>Type</dt><dd>{preview.kind}</dd></div><div><dt>Size</dt><dd>{formatBytes(preview.size_bytes)}</dd></div><div><dt>Checksum</dt><dd><code>{preview.checksum}</code></dd></div><div><dt>Items</dt><dd>{preview.media_count}</dd></div></dl>
			{#if preview.warnings.length}<ul>{#each preview.warnings as warning}<li>{warning}</li>{/each}</ul>{/if}
			<button class="primary" type="button" disabled={registering || !previewMatchesForm} onclick={() => void register()}>{registering ? 'Registering…' : 'Confirm registration'}</button>
		</section>
	{/if}
	{#if result}
		<section class="panel success" aria-live="polite"><h2>Source registered</h2><dl><div><dt>Acquisition run</dt><dd><code>{result.run_id}</code></dd></div><div><dt>Asset</dt><dd><code>{result.asset_id}</code></dd></div><div><dt>Extraction jobs</dt><dd>{result.job_count}</dd></div></dl></section>
	{/if}
</main>

<style>
	main { max-width: 1180px; margin: 0 auto; padding: clamp(1rem, 3vw, 2rem); color: var(--wb-text, #182329); }
	header > p { max-width: 48rem; color: var(--wb-text-secondary, #52636a); } h1, h2, p { margin-top: 0; } h1 { margin-bottom: .35rem; } h2 { font-size: 1.05rem; }
	.eyebrow { color: var(--wb-accent, #197997); font-size: .78rem; font-weight: 700; letter-spacing: .08em; text-transform: uppercase; margin-bottom: .4rem; }
	.import-layout { display: grid; grid-template-columns: minmax(0, 1.3fr) minmax(18rem, .7fr); gap: 1rem; margin-top: 1.25rem; }
	.panel, .state, .error { padding: 1rem; border: 1px solid var(--wb-divider-strong, #ced8da); border-radius: var(--wb-radius-overlay, .5rem); background: var(--wb-surface, #fff); }
	.panel label { display: grid; gap: .4rem; margin: .9rem 0; font-size: .9rem; font-weight: 600; }
	.section-heading { display: flex; justify-content: space-between; gap: 1rem; align-items: start; } .section-heading h2 { margin-bottom: 0; }
	.quiet { color: var(--wb-accent-strong, #125f77); background: transparent; border: 0; padding: .35rem; font-weight: 650; }
	.browser-path { display: flex; align-items: center; flex-wrap: wrap; gap: .45rem; padding: .65rem 0; border-bottom: 1px solid var(--wb-divider, #d9e3e6); } .browser-path code { flex: 1 1 14rem; overflow-wrap: anywhere; }
	.roots { display: flex; flex-wrap: wrap; gap: .45rem; margin: .75rem 0; } .roots button { color: var(--wb-text, #182329); border-color: var(--wb-divider-strong, #bdcdd1); background: var(--wb-surface-subtle, #f7fafb); } .roots button.chosen { color: var(--wb-accent-strong, #125f77); border-color: var(--wb-accent, #197997); background: var(--wb-accent-soft, #e4f2f5); }
	.browser-entries { max-height: 27rem; margin: .5rem 0 0; padding: 0; overflow: auto; list-style: none; border-top: 1px solid var(--wb-divider, #d9e3e6); } .browser-entries li { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; border-bottom: 1px solid var(--wb-divider, #d9e3e6); } .browser-entries li > button:first-child { display: grid; grid-template-columns: 1.25rem minmax(0, 1fr) auto; align-items: center; gap: .45rem; width: 100%; color: var(--wb-text, #182329); border: 0; border-radius: 0; background: transparent; text-align: left; } .browser-entries li > button:first-child:hover { background: var(--wb-accent-soft, #e4f2f5); } .browser-entries span:nth-child(2) { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; } .browser-entries small { color: var(--wb-text-muted, #76898f); } .entry-icon { color: var(--wb-accent, #197997); }
	dl { display: grid; gap: .55rem; } dl div { display: grid; grid-template-columns: 8rem minmax(0, 1fr); gap: .75rem; } dt { color: var(--wb-text-secondary, #52636a); } dd { margin: 0; overflow-wrap: anywhere; } code { font-size: .82em; overflow-wrap: anywhere; }
	.preview, .success, .error { margin-top: 1.25rem; } .preview ul { color: var(--wb-warn, #9a681c); padding-left: 1.25rem; } .success { border-color: var(--wb-good, #267a5c); } .error { color: var(--wb-bad, #a4433b); border-color: var(--wb-bad, #a4433b); }
	@media (max-width: 800px) { .import-layout { grid-template-columns: 1fr; } } @media (max-width: 600px) { main { padding: 1rem; } dl div { grid-template-columns: 1fr; gap: .15rem; } .browser-entries li > button:first-child { grid-template-columns: 1.25rem minmax(0, 1fr); } .browser-entries small { grid-column: 2; } }
</style>
