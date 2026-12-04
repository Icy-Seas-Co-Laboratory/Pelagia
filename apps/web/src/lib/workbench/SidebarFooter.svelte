<script lang="ts">
	import { getWorkspace } from '#lib/workspace.svelte';
	const workspace = getWorkspace();
	const connected = $derived(workspace.connection === 'available');
	const projectProcess = $derived(workspace.project ? `/projects/${encodeURIComponent(workspace.project.project_key)}/process` : '/');
</script>

<footer class="sidebar-footer" aria-label="Scientific workspace status">
	<div class:connected class:unavailable={workspace.jobStatus === 'unavailable'} class="health"><span>{connected ? 'API connected' : 'Checking API'}</span>{#if workspace.jobStatus === 'current' && workspace.jobSummary}<span>{(workspace.jobSummary.working ?? 0) + (workspace.jobSummary.leased ?? 0)} active · {workspace.jobSummary.queued ?? 0} queued</span>{:else if workspace.jobStatus === 'unavailable'}<span>Queue unavailable</span>{/if}</div>
	{#if workspace.canAdminSystem}<a href="/administration">Detailed status</a>{:else if workspace.project}<a href={projectProcess}>Processing runs</a>{/if}
</footer>

<style>
	.sidebar-footer { flex: 0 0 auto; display: grid; gap: .35rem; padding: .5rem .65rem; border-top: 1px solid var(--wb-divider); background: var(--wb-surface); color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }.health { display: flex; flex-wrap: wrap; gap: .45rem; }.health::before { width: .5rem; height: .5rem; align-self: center; border-radius: 50%; background: var(--wb-text-muted); content: ''; }.health.connected::before { background: var(--wb-good); }.health.unavailable::before { background: var(--wb-bad); }.sidebar-footer a { color: var(--wb-accent-strong); }
</style>
