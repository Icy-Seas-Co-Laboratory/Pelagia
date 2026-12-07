<script lang="ts">
	import { appPath } from '#lib/app-path';
	import { getWorkspace } from '#lib/workspace.svelte';
	import TableControls from '../workbench/TableControls.svelte';
	import TableSortButton from '../workbench/TableSortButton.svelte';
	import { isRowFocusClick } from '../workbench/tableRows';
	import type { TableSettings } from '#lib/workbench/tablePreferences';
	const workspace = getWorkspace();
	type Project = { id: string; project_key: string; project_name: string; description?: string; is_active: boolean };
	let projects = $state<Project[]>([]);
	let selected = $state<Project | null>(null);
	let name = $state('');
	let description = $state('');
	let search = $state('');
	let offset = $state(0);
	let hasMore = $state(false);
	let loading = $state(false);
	let saving = $state(false);
	let error = $state('');
	let message = $state('');
	let refresh = $state(0);
	let settings = $state<TableSettings>({ columns: ['project_key', 'project_name', 'state'], sort: 'project_key', direction: 'asc' });
	const columns = [{ id: 'project_key', label: 'Project key', required: true }, { id: 'project_name', label: 'Name' }, { id: 'state', label: 'State' }];
	const visible = $derived(projects.filter((item) => `${item.project_key} ${item.project_name}`.toLowerCase().includes(search.toLowerCase())));
	function value(item: Project, key: string) { return key === 'state' ? (item.is_active ? 'Active' : 'Inactive') : item[key as 'project_key' | 'project_name']; }
	function setSort(column: string): void { settings = { ...settings, sort: column, direction: settings.sort === column && settings.direction === 'asc' ? 'desc' : 'asc' }; offset = 0; }
	function focus(item: Project) { selected = item; name = item.project_name; description = item.description ?? ''; error = ''; message = ''; }
	$effect(() => {
		const client = workspace.client, global = workspace.canAdminSystem, signal = workspace.signal;
		const pageOffset = offset; refresh;
		const scope = new AbortController();
		selected = null; error = ''; message = ''; loading = true; saving = false; projects = [];
		if (!client) return;
		void (global
			? client.request<{ projects: Project[]; has_more?: boolean }>(`/v2/administration/projects?${new URLSearchParams({ limit: '100', offset: String(pageOffset), sort: settings.sort === 'state' ? 'is_active' : settings.sort, direction: settings.direction })}`, { signal: AbortSignal.any([signal, scope.signal]), cache: 'no-store' })
			: client.request<{ project: Project | null }>('/auth/me', { signal: AbortSignal.any([signal, scope.signal]), cache: 'no-store' }).then((body) => ({ projects: body.project ? [body.project] : [], has_more: false })))
			.then((response) => { if (scope.signal.aborted || signal.aborted) return; projects = response.projects; hasMore = response.has_more ?? projects.length === 100; })
			.catch((reason) => { if (!scope.signal.aborted && !signal.aborted) error = reason instanceof Error ? reason.message : 'Unable to load projects.'; })
			.finally(() => { if (!scope.signal.aborted && !signal.aborted) loading = false; });
		return () => scope.abort();
	});
	async function save() {
		const client = workspace.client, signal = workspace.signal, item = selected;
		if (!client || !item) return;
		saving = true; error = ''; message = '';
		try {
			const result = await client.request<{ project: Project }>(`/projects/${encodeURIComponent(item.id)}`, { method: 'PATCH', signal, body: JSON.stringify({ project_name: name.trim(), description }) });
			if (signal.aborted || workspace.client !== client || selected?.id !== item.id) return;
			projects = projects.map((p) => p.id === item.id ? result.project : p); selected = result.project; message = 'Project details saved.';
		} catch (reason) { if (!signal.aborted) error = reason instanceof Error ? reason.message : 'Unable to save project.'; }
		finally { if (!signal.aborted) saving = false; }
	}
</script>

<section class="admin-section" aria-label="Project administration">
	<div class="section-toolbar"><label>Find in this page<input type="search" bind:value={search} /></label><button class="quiet" onclick={() => refresh++} disabled={loading}>Refresh projects</button>{#if workspace.canCreateProject}<a class="action-link" href={appPath('/?create=project')}>New project</a>{/if}</div>
	{#if search.trim()}<div class="view-filter-chips" aria-label="Active view filters"><button type="button" onclick={() => search = ''}>This page: {search} ×</button></div>{/if}
	<TableControls {columns} preferenceKey="admin-projects" bind:settings sortOptions={columns.map(({id,label}) => ({id,label}))} showSort={false} />
	{#if error}<p class="form-error" role="alert">{error}</p>{/if}
	<div class="admin-split">
		<div class="admin-list">
			{#if loading}<p class="muted" role="status">Loading projects…</p>{:else}
			<div class="table-scroll"><table><thead><tr>{#each settings.columns as column}<th scope="col" aria-sort={settings.sort === column ? (settings.direction === 'asc' ? 'ascending' : 'descending') : 'none'}><TableSortButton label={columns.find((item) => item.id === column)?.label ?? column} {column} sort={settings.sort} direction={settings.direction} onsort={setSort} /></th>{/each}</tr></thead><tbody>{#each visible as item (item.id)}
				<!-- svelte-ignore a11y_click_events_have_key_events a11y_no_noninteractive_element_interactions (the project-key button provides keyboard activation) -->
				<tr data-focusable-row class:focused={selected?.id === item.id} onclick={(event) => { if (isRowFocusClick(event)) focus(item); }}>{#each settings.columns as column}<td>{#if column === 'project_key'}<button class="record-button" aria-pressed={selected?.id === item.id} onclick={() => focus(item)}>{item.project_key}</button>{:else}{value(item, column)}{/if}</td>{/each}</tr>{:else}<tr><td colspan={settings.columns.length}>No projects on this page.</td></tr>{/each}</tbody></table></div>
			{/if}
			{#if workspace.canAdminSystem}<div class="pagination"><button class="quiet" disabled={!offset || loading} onclick={() => offset = Math.max(0, offset - 100)}>Previous projects</button><span>Page {Math.floor(offset / 100) + 1} · {projects.length} loaded</span><button class="quiet" disabled={!hasMore || loading} onclick={() => offset += 100}>Next projects</button></div>{/if}
		</div>
		<aside aria-label="Project details">{#if selected}<h2>{selected.project_name}</h2><p class="muted">{selected.project_key} · {selected.is_active ? 'Active' : 'Inactive'}</p><form onsubmit={(event) => { event.preventDefault(); void save(); }}><label>Project name<input required bind:value={name} disabled={saving} /></label><label>Description<textarea rows="4" bind:value={description} disabled={saving}></textarea></label><button disabled={saving || !name.trim()}>{saving ? 'Saving…' : 'Save project details'}</button>{#if message}<p role="status">{message}</p>{/if}</form>{:else}<p class="muted">Choose a project to edit its details.</p>{/if}</aside>
	</div>
</section>
