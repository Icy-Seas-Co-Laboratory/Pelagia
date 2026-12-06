<script lang="ts">
	import type { PelagiaClient } from '@pelagia/api-client';
	import type { Snippet } from 'svelte';
	import { untrack } from 'svelte';
	import ProjectFinalization from '../review/ProjectFinalization.svelte';
	import HelpChip from '../help/HelpChip.svelte';

	let { client, signal, mayManage, projectName, allowReadOnly = false, onstate = () => {}, children }: {
		client: PelagiaClient | null; signal: AbortSignal; mayManage: boolean; projectName: string;
		allowReadOnly?: boolean; onstate?: (state: string) => void;
		children: Snippet;
	} = $props();
	let lifecycleState: string = $state('');
	let lifecycleError = $state('');
	let finalization: ProjectFinalization | undefined = $state();
	let overlay = $state<HTMLElement>();
	const blocked = $derived(!allowReadOnly && (Boolean(lifecycleError) || !lifecycleState || ['sealing', 'postprocessing', 'finalized', 'thawing'].includes(lifecycleState)));
	const message = $derived(lifecycleError ? 'Project finalization status could not be read. New processing remains unavailable until the status can be confirmed.'
		: !lifecycleState ? 'Checking whether this project is open for processing…'
		: lifecycleState === 'sealing' ? 'Project assets are being finalized. New processing is unavailable until this completes or the project returns to processing.'
		: lifecycleState === 'postprocessing' ? 'Project assets are finalized while postprocessing completes. Choose Revert to Processing to run new processing steps.'
		: lifecycleState === 'thawing' ? 'Project assets are returning to processing. Processing will become available when the project reopens.'
		: 'This project is finalized. Choose Revert to Processing to run new processing steps.');
	$effect(() => { if (blocked) queueMicrotask(() => overlay?.focus()); });
	$effect(() => {
		client; signal;
		untrack(() => { lifecycleState = ''; lifecycleError = ''; onstate(''); });
	});
</script>

<ProjectFinalization bind:this={finalization} {client} {signal} {mayManage} {projectName} showSummary={false}
	onchanged={() => {}} onstate={(value) => { lifecycleState = value; lifecycleError = ''; onstate(value); }} onerror={(message) => { lifecycleError = message; lifecycleState = ''; onstate(''); }} />
<div class="guarded" aria-busy={!lifecycleState && !lifecycleError}>
	<div class="guarded-content" inert={blocked}>{@render children()}</div>
	{#if blocked}
		<section bind:this={overlay} class="finalized-overlay" aria-label="Processing unavailable" aria-live="polite" tabindex="-1">
			<div>
				<div class="guard-title"><h2>Processing is unavailable</h2><HelpChip topic="project-finalization" /></div>
				<p>{message}</p>
				{#if lifecycleError}<p role="alert">{lifecycleError}</p><button type="button" onclick={() => finalization?.refreshStatus()}>Retry status</button>
				{:else if !lifecycleState}<p class="permission">Loading project lifecycle…</p>
				{:else if mayManage}<button type="button" disabled={lifecycleState === 'thawing'} onclick={() => void finalization?.showProjectAction()}>{lifecycleState === 'thawing' ? 'Returning to processing…' : 'Revert to Processing'}</button>
				{:else}<p class="permission">A project manager can revert this project to processing.</p>{/if}
			</div>
		</section>
	{/if}
</div>

<style>
	.guarded, .guarded-content { position: relative; min-height: 0; height: 100%; }
	.finalized-overlay { position: absolute; inset: 0; z-index: 25; display: grid; place-items: center; padding: 1rem; background: rgb(12 27 31 / .62); backdrop-filter: blur(2px); }
	.finalized-overlay > div { width: min(31rem, 100%); padding: 1rem; border: 1px solid var(--wb-divider-strong); border-radius: var(--wb-radius-overlay); color: var(--wb-text); background: var(--wb-surface-raised); box-shadow: 0 .4rem 1.5rem rgb(0 0 0 / .3); }
	.guard-title { display: flex; align-items: center; gap: .5rem; flex-wrap: wrap; }
	h2, p { margin: 0; } h2 { font-size: var(--wb-font-heading); } p { margin-top: .55rem; line-height: 1.45; color: var(--wb-text-secondary); } button { margin-top: .85rem; } .permission { font-size: var(--wb-font-caption); }
</style>
