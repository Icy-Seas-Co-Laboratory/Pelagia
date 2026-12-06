<script lang="ts">
	import { getWorkspace } from '#lib/workspace.svelte';

	const workspace = getWorkspace();
	let { open = false, onclose = () => {} }: { open?: boolean; onclose?: () => void } = $props();

	type Settings = {
		enabled: boolean;
		base_url: string;
		has_api_token: boolean;
		revision: string;
		connect_timeout_seconds?: number;
		read_timeout_seconds?: number;
		max_items_per_request?: number;
		max_payload_bytes?: number;
		source?: string;
		applies_to?: string;
		configuration_warning?: string;
	};

	let dialog = $state<HTMLDialogElement>();
	let current = $state<Settings | null>(null);
	let baseUrl = $state('');
	let token = $state('');
	let tokenAction = $state<'keep' | 'replace' | 'clear'>('keep');
	let busy = $state(false);
	let error = $state('');
	let status = $state('');

	$effect(() => {
		if (!open) {
			dialog?.close();
			return;
		}
		const client = workspace.client;
		const scope = new AbortController();
		current = null;
		baseUrl = '';
		token = '';
		tokenAction = 'keep';
		error = '';
		status = '';
		if (dialog && !dialog.open) dialog.showModal();
		if (!client) return () => scope.abort();
		busy = true;
		void client
			.request<Settings>('/v2/administration/oracle-builder', {
				signal: AbortSignal.any([workspace.signal, scope.signal]),
				cache: 'no-store'
			})
			.then((value) => {
				if (scope.signal.aborted) return;
				current = value;
				baseUrl = value.base_url ?? '';
			})
			.catch((reason) => {
				if (!scope.signal.aborted) error = reason instanceof Error ? reason.message : 'Unable to load Oracle Builder settings.';
			})
			.finally(() => {
				if (!scope.signal.aborted) busy = false;
			});
		return () => scope.abort();
	});

	function close() {
		if (!busy) dialog?.close();
	}

	function requestBody() {
		if (!current) return null;
		return {
			revision: current.revision,
			enabled: current.enabled,
			base_url: baseUrl.trim(),
			api_token_action: tokenAction,
			...(tokenAction === 'replace' ? { api_token: token } : {}),
			connect_timeout_seconds: current.connect_timeout_seconds,
			read_timeout_seconds: current.read_timeout_seconds,
			max_items_per_request: current.max_items_per_request,
			max_payload_bytes: current.max_payload_bytes
		};
	}

	async function submit(test = false) {
		const client = workspace.client;
		const body = requestBody();
		if (!client || !body) return;
		busy = true;
		error = '';
		status = '';
		try {
			if (test) {
				const result = await client.request<{ status?: string; message?: string }>('/v2/administration/oracle-builder/test', {
					method: 'POST', signal: workspace.signal, body: JSON.stringify(body)
				});
				status = result.message ?? result.status ?? 'Connection succeeded.';
			} else {
				current = await client.request<Settings>('/v2/administration/oracle-builder', {
					method: 'PUT', signal: workspace.signal, body: JSON.stringify(body)
				});
				baseUrl = current.base_url;
				token = '';
				tokenAction = 'keep';
				status = 'Saved.';
			}
		} catch (reason) {
			error = reason instanceof Error ? reason.message : 'Oracle Builder settings were not accepted.';
		} finally {
			busy = false;
		}
	}
</script>

<dialog bind:this={dialog} aria-labelledby="oracle-builder-title" onclose={onclose}>
	<header><h2 id="oracle-builder-title">Oracle Builder</h2><button class="quiet" disabled={busy} onclick={close}>Close</button></header>
	{#if error}<p role="alert" class="error">{error}</p>{/if}
	{#if current}
		<label class="check"><input type="checkbox" bind:checked={current.enabled} disabled={busy} /> Enabled</label>
		<label>Base URL<input type="url" bind:value={baseUrl} disabled={busy} /></label>
		<label>API token<input type="password" placeholder={current.has_api_token ? 'Saved token' : 'No token'} bind:value={token} disabled={busy} oninput={() => (tokenAction = token ? 'replace' : 'keep')} /></label>
		{#if current.has_api_token}<button class="quiet token-action" disabled={busy} onclick={() => (tokenAction = tokenAction === 'clear' ? 'keep' : 'clear')}>{tokenAction === 'clear' ? 'Token will be cleared · Undo' : 'Clear saved token'}</button>{/if}
		{#if current.configuration_warning}<p class="warning">{current.configuration_warning}</p>{/if}
		<details><summary>Request limits <span title="Optional request limits. Leave these unchanged unless you have a specific operational need.">?</span></summary><label>Connect timeout (seconds)<input type="number" min="1" max="300" bind:value={current.connect_timeout_seconds} disabled={busy} /></label><label>Read timeout (seconds)<input type="number" min="1" max="3600" bind:value={current.read_timeout_seconds} disabled={busy} /></label><label>Max items per request<input type="number" min="1" max="1024" bind:value={current.max_items_per_request} disabled={busy} /></label><label>Max payload (bytes)<input type="number" min="1024" max={268435456} bind:value={current.max_payload_bytes} disabled={busy} /><small>{current.max_payload_bytes ? `${(current.max_payload_bytes / 1024 / 1024).toFixed(1)} MiB` : ''}</small></label></details>
		<footer><button class="quiet" disabled={busy} onclick={() => void submit(true)}>Test connection</button><button class="primary" disabled={busy || !baseUrl.trim()} onclick={() => void submit(false)}>{busy ? 'Working…' : 'Save'}</button></footer>
		{#if status}<p role="status">{status}</p>{/if}
	{:else}<p role="status">Loading settings…</p>{/if}
</dialog>

<style>
	dialog { width: min(32rem, calc(100vw - 2rem)); border: 1px solid var(--wb-divider-strong); border-radius: var(--wb-radius-overlay); background: var(--wb-surface); color: var(--wb-text); }
	dialog::backdrop { background: #0018; }
	header, footer { display: flex; justify-content: space-between; gap: .5rem; align-items: center; }
	h2 { margin: 0; }
	label { display: grid; gap: .25rem; margin: .55rem 0; }
	input { min-width: 0; width: 100%; }
	.check { display: flex; align-items: center; gap: .45rem; }
	.check input { width: auto; }
	.token-action { margin-block: .1rem .45rem; }
	.error { color: var(--wb-bad); }
	.warning { color: var(--wb-warn, var(--wb-text-secondary)); }
</style>
