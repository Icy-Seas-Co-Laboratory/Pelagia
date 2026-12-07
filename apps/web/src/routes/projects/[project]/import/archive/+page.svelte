<script lang="ts">
	import { appPath } from '#lib/app-path';
	import { goto } from '$app/navigation';
	import { getWorkspace } from '#lib/workspace.svelte';
	import RoiArchiveImport from '../../../../../lib/review/RoiArchiveImport.svelte';
	import FinalizedProcessingGuard from '../../../../../lib/projects/FinalizedProcessingGuard.svelte';
	import WorkbenchPanes from '../../../../../lib/workbench/WorkbenchPanes.svelte';
	import WorkspaceRail from '../../../../../lib/workbench/WorkspaceRail.svelte';
	import HelpChip from '../../../../../lib/help/HelpChip.svelte';
	const workspace = getWorkspace();
	let filtersOpen = $state(true), lifecycleState = $state('');
	const base = $derived(appPath(`/projects/${encodeURIComponent(workspace.project?.project_key ?? '')}/import`));
	const mayImport = $derived(workspace.canManageProject || workspace.project?.role === 'editor');
</script>

<svelte:head><title>Import image archive · Pelagia</title></svelte:head>
<div class="archive-workspace">
<WorkbenchPanes mode="import" bind:filtersOpen inspectorOpen={false} lowerOpen={false}>
	{#snippet filters()}
		<WorkspaceRail title="Import workspace" onclose={() => filtersOpen = false}>
			<h3>Browser</h3><nav aria-label="Import views"><a href={base}>Assets</a><a href={`${base}/collections`}>Collections</a></nav>
			<h3>Add</h3><nav aria-label="Add imagery"><a href={`${base}?view=sources`}>Add Raw Sources</a><a aria-current="page" href={`${base}/archive`}>Import Image Archive</a></nav>
		</WorkspaceRail>
	{/snippet}
	<section class="archive-page">
		<header><div><h1>Import Image Archive</h1><HelpChip topic="imports-and-collections" /></div>{#if !filtersOpen}<button class="secondary" type="button" onclick={() => filtersOpen = true}>Open sidebar</button>{/if}</header>
		{#if workspace.client && workspace.project}
			{#if mayImport}
				<div class="guard-area"><FinalizedProcessingGuard client={workspace.client} signal={workspace.signal} mayManage={workspace.canManageProject} projectName={workspace.project.project_name} onstate={(value) => lifecycleState = value}>
					<RoiArchiveImport client={workspace.client} signal={workspace.signal} scopeKey={`${workspace.user?.id ?? ''}:${workspace.project.project_key}`} inline editable={mayImport} assetsOpen={lifecycleState === 'open'} onimported={(collectionId: string | null) => { if (collectionId) void goto(appPath(`/projects/${encodeURIComponent(workspace.project!.project_key)}/review?collection_id=${encodeURIComponent(collectionId)}`)); }} />
				</FinalizedProcessingGuard></div>
			{:else}<p class="notice">An editor or project manager can import image archives.</p>{/if}
		{:else}<p class="notice">Select a project to import an image archive.</p>{/if}
	</section>
</WorkbenchPanes>
</div>
<style>
	.archive-workspace,.archive-page{height:100%;min-height:0}.archive-page{display:flex;flex-direction:column;background:var(--wb-bg)}header{display:flex;justify-content:space-between;align-items:center;gap:.5rem;padding:.55rem .75rem;border-bottom:1px solid var(--wb-divider);background:var(--wb-surface)}header>div{display:flex;align-items:center;gap:.5rem}h1{margin:0;font-size:var(--wb-font-heading)}h3{font-size:var(--wb-font-caption);color:var(--wb-text-secondary);text-transform:uppercase;letter-spacing:.04em;margin:.75rem 0 .3rem}nav{display:grid;gap:.15rem}nav a{padding:.4rem .55rem;color:var(--wb-text);text-decoration:none;border-radius:var(--wb-radius-control)}nav a[aria-current=page]{color:var(--wb-accent-strong);background:var(--wb-focused-bg)}.guard-area{flex:1;min-height:0;overflow:auto}.notice{padding:.75rem;color:var(--wb-text-secondary)}
</style>
