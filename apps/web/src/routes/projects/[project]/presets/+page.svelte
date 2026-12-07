<script lang="ts">
	import { appPath } from '#lib/app-path';
	import { onDestroy, untrack } from 'svelte';
	import { getWorkspace } from '#lib/workspace.svelte';
	import WorkbenchPanes from '../../../../lib/workbench/WorkbenchPanes.svelte';
	import WorkspaceRail from '../../../../lib/workbench/WorkspaceRail.svelte';
	import PresetSettingsEditor from '../../../../lib/presets/PresetSettingsEditor.svelte';
	import PresetCompatibilityEditor from '../../../../lib/presets/PresetCompatibilityEditor.svelte';
	import HelpChip from '../../../../lib/help/HelpChip.svelte';
	import { emptyCapabilities, loadPresetCapabilities } from '../../../../lib/presets/capabilities';
	import { anyCompatibility, initialPresetSettings, presetSettingsValidationError, type CapabilityBundle, type PresetCompatibility, type PresetSettings, type ProcessingPreset } from '../../../../lib/presets/types';

	const workspace = getWorkspace();
	let presets = $state<ProcessingPreset[]>([]);
	let capabilities = $state<CapabilityBundle>(emptyCapabilities);
	let settings = $state<PresetSettings>({});
	let compatibility = $state<PresetCompatibility>(anyCompatibility());
	let name = $state('');
	let description = $state('');
	let loading = $state(false);
	let saving = $state(false);
	let error = $state('');
	let capabilityError = $state('');
	let createOpen = $state(false);
	let railOpen = $state(true);
	const lifetime = new AbortController();
	const mayWrite = $derived(['editor', 'manager', 'admin'].includes(workspace.project?.role ?? ''));
	const settingsError = $derived(presetSettingsValidationError(settings, capabilities));

	function message(reason: unknown): string { return reason instanceof Error ? reason.message : 'The preset library could not be loaded.'; }
	async function load(): Promise<void> {
		const client = workspace.client;
		if (!client) return;
		loading = true; error = ''; capabilityError = '';
		try {
			const [library, options] = await Promise.all([
				client.request<{ presets: ProcessingPreset[] }>('/v2/presets', { signal: AbortSignal.any([workspace.signal, lifetime.signal]) }),
				loadPresetCapabilities(client, AbortSignal.any([workspace.signal, lifetime.signal])),
			]);
			if (workspace.signal.aborted || lifetime.signal.aborted) return;
			presets = library.presets;
			capabilities = options;
			if (!createOpen) settings = initialPresetSettings(options);
		} catch (reason) {
			if (!workspace.signal.aborted && !lifetime.signal.aborted) error = message(reason);
		} finally { loading = false; }
	}
	async function create(): Promise<void> {
		const client = workspace.client;
		if (!client || !name.trim() || saving) return;
		saving = true; error = '';
		try {
			await client.request<ProcessingPreset>('/v2/presets', { method: 'POST', signal: AbortSignal.any([workspace.signal, lifetime.signal]), body: JSON.stringify({ name: name.trim(), description: description.trim() || null, settings, compatibility }) });
			name = ''; description = ''; compatibility = anyCompatibility(); createOpen = false;
			await load();
		} catch (reason) { if (!workspace.signal.aborted) error = message(reason); }
		finally { saving = false; }
	}
	$effect(() => { workspace.client; workspace.project?.id; untrack(() => void load()); });
	onDestroy(() => lifetime.abort());
</script>

<svelte:head><title>Processing presets · Pelagia</title></svelte:head>

<WorkbenchPanes mode="presets" bind:filtersOpen={railOpen}>
	{#snippet filters()}<WorkspaceRail title="Preset library" onclose={() => railOpen = false}><section class="rail-section"><h3>Browse</h3><a href={appPath(`/projects/${encodeURIComponent(workspace.project?.project_key ?? '')}/presets`)}>Preset revisions</a><a href={appPath(`/projects/${encodeURIComponent(workspace.project?.project_key ?? '')}/explorer`)}>Explorer</a></section></WorkspaceRail>{/snippet}
<section class="preset-library" aria-labelledby="preset-library-title">
	<header><div><p class="eyebrow">Processing</p><div class="title-row"><h1 id="preset-library-title">Preset library</h1><HelpChip topic="storage-codecs" label="Storage codec help" /></div><p>Saved presets create immutable scientific revisions.</p></div><div class="actions"><button class="quiet" type="button" disabled={loading} onclick={() => void load()}>Refresh</button>{#if mayWrite}<button class="primary" type="button" disabled={loading || !capabilities.preprocessing} onclick={() => { if (!createOpen) settings = initialPresetSettings(capabilities); createOpen = !createOpen; }}>{createOpen ? 'Close new preset' : 'New preset'}</button>{/if}</div></header>
	{#if error}<p class="error" role="alert">{error}</p>{/if}
	{#if createOpen}
		<form class="editor" onsubmit={(event) => { event.preventDefault(); void create(); }}>
			<h2>Create preset revision 1</h2>
			<label>Name <input bind:value={name} required maxlength="160" /></label>
			<label>Description <textarea bind:value={description} rows="2"></textarea></label>
			<PresetSettingsEditor {capabilities} bind:settings disabled={saving} />
			<PresetCompatibilityEditor bind:value={compatibility} disabled={saving} />
			{#if settingsError}<p class="error" role="alert">{settingsError}</p>{/if}
			<div class="scope-note"><span>Storage is configured for the project, not this preset.</span><HelpChip topic="storage-codecs" label="Storage codec help" /></div>
			<div class="actions"><button class="quiet" type="button" onclick={() => createOpen = false}>Cancel</button><button class="primary" disabled={saving || !name.trim() || Boolean(settingsError)}>{saving ? 'Creating…' : 'Create immutable revision'}</button></div>
		</form>
	{/if}
	{#if loading}<p class="state">Loading processing presets and supported parameters…</p>{:else if !presets.length}<p class="state">No processing presets exist for this project. Create a recipe before launching Explorer or applying it in Process.</p>{:else}
		<div class="preset-grid" aria-label="Processing preset revisions">
			{#each presets as preset (preset.id)}
				<article class:archived={Boolean(preset.archived_at)}><div><h2>{preset.name}</h2><p>{preset.description || 'No description.'}</p></div><dl><div><dt>Current revision</dt><dd>v{preset.current_revision.revision_number}</dd></div><div><dt>Pipeline</dt><dd>{preset.current_revision.pipeline_version}</dd></div><div><dt>Created</dt><dd>{new Date(preset.current_revision.created_at).toLocaleString()}</dd></div></dl><div class="actions"><a class="primary" href={appPath(`/projects/${encodeURIComponent(workspace.project?.project_key ?? '')}/explorer?preset_revision_id=${encodeURIComponent(preset.current_revision.id)}`)}>Open Explorer</a><a class="quiet" href={appPath(`/projects/${encodeURIComponent(workspace.project?.project_key ?? '')}/explorer?preset_revision_id=${encodeURIComponent(preset.current_revision.id)}#revision`)}>Inspect revision</a></div></article>
			{/each}
		</div>
	{/if}
</section>
</WorkbenchPanes>

<style>
	.preset-library { height: 100%; overflow: auto; padding: 1rem; box-sizing: border-box; }
	header, .actions, .title-row, .scope-note { display: flex; align-items: center; gap: .75rem; flex-wrap: wrap; }
	header { align-items: start; justify-content: space-between; }
	h1, h2, p { margin-top: 0; } h1 { margin: 0; font-size: var(--wb-font-heading); } h2 { font-size: var(--wb-font-heading); }
	.title-row { gap: .4rem; margin-bottom: .2rem; }
	header > div:first-child > p:not(.eyebrow) { color: var(--wb-text-secondary); max-width: 48rem; }
	.eyebrow { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); font-weight: 700; letter-spacing: .06em; text-transform: uppercase; }
	.editor { max-width: 68rem; margin: 1rem 0; padding: .9rem; border: 1px solid var(--wb-divider-strong); background: var(--wb-surface-raised); }
	.editor > label { display: grid; gap: .25rem; margin: .65rem 0; max-width: 42rem; } input, textarea { min-width: 0; box-sizing: border-box; background: var(--wb-surface); color: var(--wb-text); }
	.scope-note, .state { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); } .error { color: var(--wb-bad); }
	.preset-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(18rem, 1fr)); gap: .75rem; }
	article { display: grid; gap: .7rem; padding: .8rem; border: 1px solid var(--wb-divider); background: var(--wb-surface); } article.archived { opacity: .65; }
	dl { display: grid; gap: .25rem; margin: 0; font-size: var(--wb-font-caption); } dl div { display: grid; grid-template-columns: 7rem 1fr; gap: .5rem; } dt { color: var(--wb-text-secondary); } dd { margin: 0; overflow-wrap: anywhere; }
	.primary, .quiet { display: inline-flex; align-items: center; min-height: var(--wb-control-height); text-decoration: none; } .quiet { color: var(--wb-accent-strong); background: transparent; }
	.rail-section { display: grid; gap: .45rem; margin-bottom: 1rem; }.rail-section h3 { margin: 0; font-size: var(--wb-font-caption); color: var(--wb-text-secondary); text-transform: uppercase; letter-spacing: .05em; }.rail-section a { color: var(--wb-accent-strong); }
</style>
