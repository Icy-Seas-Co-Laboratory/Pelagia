<script lang="ts">
	import type { Schema } from '@pelagia/api-client';
	import { getWorkspace } from '#lib/workspace.svelte';

	type SourceKind = NonNullable<Schema['SourcePreviewRequest']['kind']>;
	type PreviewInput = { sourcePath: string; kind: SourceKind };
	type Preview = Schema['SourcePreview'];
	type Registration = Schema['SourceRegistration'];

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
	let scopeVersion = 0;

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

	async function inspect(): Promise<void> {
		const client = workspace.client;
		if (!client || !sourcePath.trim()) return;
		const input = { sourcePath: sourcePath.trim(), kind };
		const signal = workspace.signal;
		const version = ++scopeVersion;
		loadingPreview = true;
		error = null;
		result = null;
		preview = null;
		previewInput = null;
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
			preview = null;
			previewInput = null;
			requestId = null;
			result = null;
		}
	});
</script>

<svelte:head><title>Import source · Pelagia</title></svelte:head>

<main>
	<header><p class="eyebrow">Source registration</p><h1>Register a server-side source</h1><p>Preview calculates a checksum. Registration records the acquisition source only; frame extraction is a separate later action.</p></header>
	{#if !workspace.client || !workspace.project}
		<p class="state">Sign in and select a project to register a source.</p>
	{:else}
		<section class="panel" aria-labelledby="source-title">
			<h2 id="source-title">Source location</h2>
			<label>Server path <input bind:value={sourcePath} placeholder="/configured/import/root/source" autocomplete="off" /></label>
			<label>Known source type <select bind:value={kind}><option value="auto">Detect automatically</option><option value="video">Video</option><option value="image_sequence">Image sequence</option></select></label>
			<button class="primary" type="button" disabled={!sourcePath.trim() || loadingPreview} onclick={() => void inspect()}>{loadingPreview ? 'Inspecting…' : 'Preview source'}</button>
		</section>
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
	main { max-width: 760px; margin: 0 auto; padding: 2rem; color: #182329; }
	h1, h2, p { margin-top: 0; } h1 { margin-bottom: .35rem; } h2 { font-size: 1.05rem; }
	.eyebrow { color: #3a6975; font-size: .78rem; font-weight: 700; letter-spacing: .08em; text-transform: uppercase; margin-bottom: .4rem; }
	.panel, .state, .error { margin-top: 1.25rem; padding: 1.1rem; border: 1px solid #ced8da; border-radius: .6rem; background: #fff; }
	.panel label { display: grid; gap: .4rem; margin: .9rem 0; font-size: .9rem; font-weight: 600; }
	input, select, button { font: inherit; padding: .55rem .7rem; border: 1px solid #9aaeb2; border-radius: .35rem; }
	input { min-width: 0; } button { cursor: pointer; } button:disabled { opacity: .55; cursor: not-allowed; }
	.primary { background: #0d5968; color: white; border-color: #0d5968; }
	dl { display: grid; gap: .55rem; } dl div { display: grid; grid-template-columns: 8rem minmax(0, 1fr); gap: .75rem; } dt { color: #52636a; } dd { margin: 0; overflow-wrap: anywhere; } code { font-size: .82em; overflow-wrap: anywhere; }
	.preview ul { color: #805217; padding-left: 1.25rem; } .success { border-color: #61a579; } .error { color: #9a3d12; border-color: #b66b49; }
	@media (max-width: 600px) { main { padding: 1rem; } dl div { grid-template-columns: 1fr; gap: .15rem; } }
</style>
