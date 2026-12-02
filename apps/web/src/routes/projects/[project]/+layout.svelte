<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { getWorkspace } from '$lib/workspace.svelte';

	let { children } = $props();
	const workspace = getWorkspace();
	let menuOpen = $state(false);
	const modes = ['import', 'process', 'review', 'export'];

	$effect(() => {
		if (!workspace.client || !workspace.project) {
			void goto(`/?next=${encodeURIComponent(page.url.pathname + page.url.search)}`);
		} else if (page.params.project !== workspace.project.project_key) {
			void goto(`/projects/${encodeURIComponent(workspace.project.project_key)}/process`);
		}
	});
	function active(mode: string) { return page.url.pathname.includes(`/${mode}`); }
	async function chooseProject(event: Event) {
		const key = (event.currentTarget as HTMLSelectElement).value;
		if (key === workspace.project?.project_key) return;
		await workspace.switchProject(key);
		if (workspace.project) await goto(`/projects/${encodeURIComponent(workspace.project.project_key)}/process`);
	}
</script>

<div class="workspace-shell">
	<header class="workspace-header">
		<a class="wordmark" href="/">Pelagia</a>
		<div class="workspace-tools">
			<select aria-label="Active project" value={workspace.project?.project_key ?? ''} onchange={chooseProject}>
				{#each workspace.projects as item}<option value={item.project_key}>{item.project_name}</option>{/each}
			</select>
			<select aria-label="Color theme" value={workspace.theme} onchange={(event) => workspace.setTheme((event.currentTarget as HTMLSelectElement).value as 'system' | 'light' | 'dark')}>
				<option value="system">System</option><option value="light">Light</option><option value="dark">Dark</option>
			</select>
			<button class="quiet" onclick={() => workspace.logout().then(() => goto('/'))}>Log out</button>
			<button class="nav-toggle" aria-expanded={menuOpen} onclick={() => menuOpen = !menuOpen}>Menu</button>
		</div>
	</header>
	<nav class:open={menuOpen} aria-label="Workspace modes">
		{#each modes as mode}<a class:active={active(mode)} href={`/projects/${encodeURIComponent(page.params.project ?? '')}/${mode}`} onclick={() => menuOpen = false}>{mode}</a>{/each}
	</nav>
	<main class="workspace-main">
		{#if workspace.project?.project_key === page.params.project}{@render children()}{/if}
	</main>
</div>
