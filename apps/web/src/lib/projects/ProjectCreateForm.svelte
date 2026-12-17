<script lang="ts">
	import type { StoragePolicyOptions } from '#lib/workspace.svelte';

	export type ProjectCreationRequest = {
		project_key: string;
		project_name?: string;
		description?: string;
		metadata: Record<string, unknown>;
		storage_settings?: StoragePolicyOptions;
	};

	let {
		onsubmit,
		oncancel,
		busy = false,
		error = '',
		storageEncodings = []
	}: {
		onsubmit: (request: ProjectCreationRequest) => void | Promise<void>;
		oncancel?: () => void;
		busy?: boolean;
		error?: string;
		/** Values already filtered by the server's enabled and available codec capabilities. */
		storageEncodings?: string[];
	} = $props();

	let projectKey = $state('');
	let projectName = $state('');
	let description = $state('');
	let metadataText = $state('');
	let frameEncoding = $state('');
	let frameQuality = $state('');
	let validationError = $state('');
	let submitting = $state(false);

	const disabled = $derived(busy || submitting);

	function optionalText(value: string): string | undefined {
		const trimmed = value.trim();
		return trimmed || undefined;
	}

	function optionalInteger(input: string | number | undefined, label: string, minimum: number, maximum = Number.MAX_SAFE_INTEGER): number | undefined {
		const value = String(input ?? '').trim();
		if (!value) return undefined;
		const parsed = Number(value);
		if (!Number.isInteger(parsed) || parsed < minimum || parsed > maximum) {
			throw new Error(`${label} must be a whole number from ${minimum} to ${maximum}.`);
		}
		return parsed;
	}

	function buildRequest(): ProjectCreationRequest {
		const metadataValue = optionalText(metadataText);
		let metadata: Record<string, unknown> = {};
		if (metadataValue) {
			let parsed: unknown;
			try { parsed = JSON.parse(metadataValue); }
			catch { throw new Error('Scientific metadata must be valid JSON object syntax.'); }
			if (!parsed || Array.isArray(parsed) || typeof parsed !== 'object') {
				throw new Error('Scientific metadata must be a JSON object.');
			}
			metadata = parsed as Record<string, unknown>;
		}

		const storage_settings: StoragePolicyOptions = {};
		if (frameEncoding && storageEncodings.includes(frameEncoding)) storage_settings.frame_encoding = frameEncoding;
		const frameQualityValue = optionalInteger(frameQuality, 'Frame quality', 0, 100);
		if (frameQualityValue !== undefined) storage_settings.frame_quality = frameQualityValue;

		return {
			project_key: projectKey.trim(),
			...(optionalText(projectName) ? { project_name: optionalText(projectName) } : {}),
			...(optionalText(description) ? { description: optionalText(description) } : {}),
			metadata,
			...(Object.keys(storage_settings).length ? { storage_settings } : {})
		};
	}

	async function submit() {
		validationError = '';
		let request: ProjectCreationRequest;
		try { request = buildRequest(); }
		catch (reason) { validationError = reason instanceof Error ? reason.message : 'Check the advanced project options.'; return; }
		submitting = true;
		try { await onsubmit(request); }
		finally { submitting = false; }
	}
</script>

<form aria-label="Create a project" onsubmit={(event) => { event.preventDefault(); void submit(); }}>
	<label>Project key <input bind:value={projectKey} autocomplete="off" required disabled={disabled} /></label>
	<label>Project name <span class="optional">optional</span><input bind:value={projectName} disabled={disabled} /></label>

	<details class="advanced-project-options">
		<summary>Advanced options</summary>
		<div class="advanced-fields">
			<label>Description <span class="optional">optional</span><textarea bind:value={description} rows="3" disabled={disabled}></textarea></label>
			<label>Scientific metadata <span class="optional">JSON object</span><textarea bind:value={metadataText} rows="5" spellcheck="false" placeholder={'{"instrument": "..."}'} disabled={disabled}></textarea></label>
			{#if storageEncodings.length}
				<fieldset>
					<legend>Frame storage overrides <span class="optional">optional</span></legend>
					<p class="hint">Leave blank to inherit the server’s frame storage policy. ROI storage is managed by the server.</p>
					<div class="storage-grid">
						<label>Frame encoding <select aria-label="Frame encoding" bind:value={frameEncoding} disabled={disabled}><option value="">Inherit server policy</option>{#each storageEncodings as encoding}<option value={encoding}>{encoding.toUpperCase()}</option>{/each}</select></label>
						<label>Frame quality <input bind:value={frameQuality} type="number" min="0" max="100" step="1" placeholder="Server default" disabled={disabled} /></label>
					</div>
				</fieldset>
			{:else}
				<p class="hint">Storage codec overrides are unavailable until this server reports its capabilities.</p>
			{/if}
		</div>
	</details>
	{#if validationError}<p class="form-error" role="alert">{validationError}</p>{/if}
	{#if error}<p class="form-error" role="alert">{error}</p>{/if}
	<div class="actions"><button disabled={disabled}>{disabled ? 'Creating…' : 'Create project'}</button>{#if oncancel}<button type="button" class="quiet" disabled={disabled} onclick={oncancel}>Cancel</button>{/if}</div>
</form>

<style>
	.advanced-project-options { margin-top: var(--wb-space-3); border-top: 1px solid var(--wb-divider); }
	summary { padding: var(--wb-space-2) 0; cursor: pointer; color: var(--wb-text-secondary); font-weight: 600; }
	.advanced-fields { display: grid; gap: var(--wb-space-3); padding: 0 0 var(--wb-space-2); }
	textarea { width: 100%; resize: vertical; padding: .45rem .65rem; border: 1px solid var(--wb-divider-strong); border-radius: var(--wb-radius-control); background: var(--wb-surface-raised); color: var(--wb-text); font: inherit; }
	fieldset { display: grid; gap: var(--wb-space-2); min-width: 0; margin: 0; padding: var(--wb-space-3); border: 1px solid var(--wb-divider); border-radius: var(--wb-radius-control); }
	legend { padding: 0 .25rem; font-size: var(--wb-font-small); font-weight: 600; }
	.hint { margin: 0; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); line-height: 1.4; }
	.storage-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--wb-space-2); }
	.actions { display: flex; flex-wrap: wrap; gap: var(--wb-space-2); margin-top: var(--wb-space-3); }
	@media (max-width: 36rem) { .storage-grid { grid-template-columns: 1fr; } }
</style>
