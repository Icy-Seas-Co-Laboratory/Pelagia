<script lang="ts">
	import { appPath } from '#lib/app-path';
	import { openHelp } from '#lib/help/topics';
	import { getWorkspace } from '#lib/workspace.svelte';
	import type { Schema } from '@pelagia/api-client';
	import TableControls from '../workbench/TableControls.svelte';
	import TableSortButton from '../workbench/TableSortButton.svelte';
	import { isRowFocusClick } from '../workbench/tableRows';
	import type { TableSettings } from '#lib/workbench/tablePreferences';
	const workspace = getWorkspace();
	type Project = Schema['Project'] & { description?: string; is_active: boolean };
	type Estimate = { source_count: number; source_bytes: number; roi_bytes: number; mask_bytes: number; kvstore_file_bytes: number | null; queued_jobs: number; in_flight_jobs: number; storage_status?: string; dedicated_storage?: { used_bytes: number | null; stats_stale: boolean } };
	type Volume = { free_bytes?: number; total_bytes?: number; resolved_path?: string; path_exists?: boolean };
	type Capacity = { raw_assets_default?: Volume; artifacts?: Volume; skerrykv?: Schema['DashboardStorageHealth'] };
	type ArchiveLocation = Schema['ArchiveLocation'];
	type ArchivePreview = {
		tables: { known_row_count: number; unknown_ownership: { table: string }[] };
		payloads: { distinct_object_count: number };
		external_dependencies: { reference_count: number };
	};
	let projects = $state<Project[]>([]);
	let selected = $state<Project | null>(null);
	let name = $state('');
	let description = $state('');
	let search = $state('');
	let offset = $state(0);
	let hasMore = $state(false);
	let loading = $state(false);
	let saving = $state(false);
	let changingAvailability = $state(false);
	let confirming = $state(false);
	let estimate = $state<Estimate | null>(null);
	let estimateError = $state('');
	let estimateRefresh = $state(0);
	let archives = $state<ArchiveLocation[] | null>(null);
	let archiveError = $state('');
	let archivePreview = $state<ArchivePreview | null>(null);
	let previewError = $state('');
	let previewRequest: AbortController | null = $state(null);
	let volumes = $state<Capacity | null>(null);
	let capacityError = $state(false);
	let error = $state('');
	let message = $state('');
	let refresh = $state(0);
	let settings = $state<TableSettings>({ columns: ['project_key', 'project_name', 'state'], sort: 'project_key', direction: 'asc' });
	const columns = [{ id: 'project_key', label: 'Project key', required: true }, { id: 'project_name', label: 'Name' }, { id: 'state', label: 'State' }];
	const visible = $derived(projects.filter((item) => `${item.project_key} ${item.project_name}`.toLowerCase().includes(search.toLowerCase())));
	function value(item: Project, key: string) { return key === 'state' ? (item.is_active ? 'Active' : 'Inactive') : item[key as 'project_key' | 'project_name']; }
	function setSort(column: string): void { settings = { ...settings, sort: column, direction: settings.sort === column && settings.direction === 'asc' ? 'desc' : 'asc' }; offset = 0; }
	const busy = $derived(saving || changingAvailability);

	function formatBytes(bytes: number): string {
		const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB', 'PiB'];
		let index = 0;
		while (bytes >= 1024 && index < units.length - 1) {
			bytes /= 1024;
			index++;
		}
		return `${bytes.toLocaleString(undefined, { maximumFractionDigits: 1 })} ${units[index]}`;
	}

	function focus(item: Project) {
		if (busy || selected?.id === item.id) return;
		selected = item; name = item.project_name; description = item.description ?? '';
		confirming = false; error = ''; message = '';
	}

	$effect(() => {
		const id = selected?.id, client = workspace.client;
		if (!client || !id) return;
		return () => {
			previewRequest?.abort();
			previewRequest = null;
			archivePreview = null;
			previewError = '';
		};
	});

	async function previewArchive() {
		const item = selected, client = workspace.client;
		if (!item || !client || previewRequest) return;
		const control = new AbortController();
		previewRequest = control;
		const signal = AbortSignal.any([workspace.signal, control.signal]);
		archivePreview = null;
		previewError = '';
		try {
			const preview = await client.request<ArchivePreview>(`/v2/administration/projects/${encodeURIComponent(item.id)}/archive-preview`, { signal, cache: 'no-store' });
			if (!signal.aborted) archivePreview = preview;
		} catch (reason) {
			if (!signal.aborted) previewError = reason instanceof Error ? reason.message : 'Unable to preview archive scope.';
		} finally {
			if (previewRequest === control) previewRequest = null;
		}
	}

	$effect(() => {
		const client = workspace.client, global = workspace.canAdminSystem, signal = workspace.signal;
		const pageOffset = offset; refresh;
		const scope = new AbortController();
		loading = true;
		if (!client) return;
		void (global
			? client.request<{ projects: Project[]; has_more?: boolean }>(`/v2/administration/projects?${new URLSearchParams({ limit: '100', offset: String(pageOffset), sort: settings.sort === 'state' ? 'is_active' : settings.sort, direction: settings.direction })}`, { signal: AbortSignal.any([signal, scope.signal]), cache: 'no-store' })
			: client.request<{ project: Project | null }>('/auth/me', { signal: AbortSignal.any([signal, scope.signal]), cache: 'no-store' }).then((body) => ({ projects: body.project ? [body.project] : [], has_more: false })))
			.then((response) => {
				if (scope.signal.aborted || signal.aborted) return;
				projects = response.projects; hasMore = response.has_more ?? projects.length === 100;
				if (selected && !changingAvailability) {
					selected = projects.find((item) => item.id === selected?.id) ?? null;
				}
			})
			.catch((reason) => { if (!scope.signal.aborted && !signal.aborted) error = reason instanceof Error ? reason.message : 'Unable to load projects.'; })
			.finally(() => { if (!scope.signal.aborted && !signal.aborted) loading = false; });
		return () => scope.abort();
	});

	$effect(() => {
		const client = workspace.client, id = selected?.id;
		estimateRefresh;
		estimate = null; estimateError = '';
		if (!client || !id) return;
		const scope = new AbortController();
		const signal = AbortSignal.any([workspace.signal, scope.signal]);
		void client.request<Estimate>(`/projects/${encodeURIComponent(id)}/storage-usage?estimate=true`, { signal, cache: 'no-store' })
			.then((result) => { if (!signal.aborted) estimate = result; })
			.catch((reason) => { if (!signal.aborted) estimateError = reason instanceof Error ? reason.message : 'Storage estimate unavailable.'; });
		return () => scope.abort();
	});

	$effect(() => {
		const client = workspace.client, global = workspace.canAdminSystem;
		refresh;
		volumes = null; capacityError = false;
		if (!client || !global) return;
		const scope = new AbortController();
		const signal = AbortSignal.any([workspace.signal, scope.signal]);
		void client.request<{ storage: Capacity }>('/system/usage?include_store_metrics=true', { signal, cache: 'no-store' })
			.then((result) => { if (!signal.aborted) volumes = result.storage; })
			.catch(() => { if (!signal.aborted) capacityError = true; });
		return () => scope.abort();
	});

	$effect(() => {
		const client = workspace.client, id = selected?.id, global = workspace.canAdminSystem;
		refresh;
		archives = null; archiveError = '';
		if (!client || !id || !global) return;
		const scope = new AbortController();
		const signal = AbortSignal.any([workspace.signal, scope.signal]);
		void client.request<ArchiveLocation[]>(`/v2/administration/projects/${encodeURIComponent(id)}/archive-locations`, { signal, cache: 'no-store' })
			.then((result) => { if (!signal.aborted) archives = result; })
			.catch((reason) => { if (!signal.aborted) archiveError = reason instanceof Error ? reason.message : 'Archive locations unavailable.'; });
		return () => scope.abort();
	});

	async function changeAvailability() {
		const originalServer = workspace.server, originalUser = workspace.user?.id, item = selected;
		if (!workspace.client || !item || !workspace.canAdminSystem || busy) return;
		changingAvailability = true; error = ''; message = ''; confirming = false;
		try {
			if (item.is_active && workspace.project?.id === item.id) await workspace.switchProject(null);
			const client = workspace.client, signal = workspace.signal;
			if (!client || originalServer !== workspace.server || originalUser !== workspace.user?.id) return;
			if (item.is_active && workspace.project?.id === item.id) throw new Error('Leave this project before deactivating it.');
			const result = await client.request<{ project: Project }>(`/projects/${encodeURIComponent(item.id)}`, {
				method: 'PATCH', signal, body: JSON.stringify({ is_active: !item.is_active })
			});
			if (signal.aborted || workspace.client !== client) return;
			workspace.updateProjectAvailability(result.project);
			projects = projects.map((project) => project.id === item.id ? result.project : project);
			selected = result.project;
			message = result.project.is_active ? 'Project activated.' : 'Project deactivated.';
			estimateRefresh++;
			if (settings.sort === 'state') refresh++;
		} catch (reason) {
			if (originalServer === workspace.server && originalUser === workspace.user?.id) {
				error = reason instanceof Error ? reason.message : 'Unable to change project availability.';
			}
		} finally {
			changingAvailability = false;
		}
	}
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
	{#if workspace.canAdminSystem}
		<section class="capacity" aria-label="Server disk space">
			<h2>Server disk space</h2>
			{#if volumes}
				<dl>
					{#each [{ label: 'Default import filesystem', volume: volumes.raw_assets_default }, { label: 'Artifact filesystem', volume: volumes.artifacts }] as { label, volume }}
						<div>
							<dt>{label}</dt>
							<dd title={volume?.resolved_path}>
								{#if volume?.free_bytes != null && volume.total_bytes != null}
									{formatBytes(volume.free_bytes)} free of {formatBytes(volume.total_bytes)}{#if volume.path_exists === false} (parent volume){/if}
								{:else}Unavailable{/if}
							</dd>
						</div>
					{/each}
					<div>
						<dt>Shared SkerryKV disk use</dt>
						<dd>
							{#if volumes.skerrykv?.total_disk_used_bytes != null}
								{formatBytes(volumes.skerrykv.total_disk_used_bytes)} used{#if volumes.skerrykv.instances.some((instance) => instance.stats_stale)} (stale){/if}
							{:else}Unavailable{/if}
						</dd>
					</div>
				</dl>
			{:else}<p class="muted" role="status">{capacityError ? 'Server disk space is unavailable.' : 'Checking disk space…'}</p>{/if}
			<p class="muted">Import and artifact paths can share a volume. SkerryKV reports used space for the shared stores.</p>
		</section>
	{/if}
	<div class="section-toolbar"><label>Find in this page<input type="search" bind:value={search} /></label><button class="quiet" onclick={() => { error = ''; message = ''; refresh++; estimateRefresh++; }} disabled={loading || busy}>Refresh projects</button>{#if workspace.canCreateProject}<a class="action-link" href={appPath('/?create=project')}>New project</a>{/if}</div>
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
		<aside aria-label="Project details">
			{#if selected}
				<h2>{selected.project_name}</h2>
				<p class="muted">{selected.project_key} · {selected.is_active ? 'Active' : 'Inactive'}</p>
				{#if message}<p role="status">{message}</p>{/if}
				<section class="project-section" aria-label="Project availability">
					<h3>Availability</h3>
					{#if estimate}<p>{estimate.queued_jobs.toLocaleString()} queued · {estimate.in_flight_jobs.toLocaleString()} in flight</p>{/if}
					{#if workspace.canAdminSystem}
						{#if confirming}
							<p>Deactivate <strong>{selected.project_key}</strong>? Project access and new worker leases will be suspended. Already leased work can finish.</p>
							{#if workspace.project?.id === selected.id}<p>You’ll return to project selection scope and stay in Administration.</p>{/if}
							<div class="availability-actions">
								<button type="button" onclick={() => void changeAvailability()}>Confirm deactivation</button>
								<button type="button" class="quiet" onclick={() => confirming = false}>Cancel</button>
							</div>
						{:else}
							<button type="button" class="quiet" disabled={busy} onclick={() => { if (selected?.is_active) confirming = true; else void changeAvailability(); }}>
								{changingAvailability ? 'Updating…' : selected.is_active ? 'Deactivate project' : 'Activate project'}
							</button>
						{/if}
					{/if}
				</section>
				<section class="project-section" aria-label="Storage estimate">
					<h3>Storage estimate</h3>
					{#if estimateError}<p class="form-error" role="alert">{estimateError}</p><button class="quiet" type="button" onclick={() => estimateRefresh++}>Retry estimate</button>
					{:else if estimate}
						<dl>
							{#if estimate.dedicated_storage}
								<div><dt>Dedicated SkerryKV disk use</dt><dd>{estimate.dedicated_storage.used_bytes == null ? 'Unavailable' : formatBytes(estimate.dedicated_storage.used_bytes)}{estimate.dedicated_storage.stats_stale ? ' (stale)' : ''}</dd></div>
							{/if}
							<div><dt>Registered source files</dt><dd>{formatBytes(estimate.source_bytes)} · {estimate.source_count.toLocaleString()} registrations</dd></div>
							<div><dt>Recorded ROI and mask payloads</dt><dd>{formatBytes(estimate.roi_bytes + estimate.mask_bytes)}</dd></div>
							{#if estimate.kvstore_file_bytes != null}<div><dt>Legacy frame store files</dt><dd>{formatBytes(estimate.kvstore_file_bytes)}</dd></div>{/if}
						</dl>
						{#if estimate.storage_status}<p class="form-error">{estimate.storage_status}</p>{/if}
						{#if estimate.dedicated_storage}
							<p class="muted">Dedicated disk use covers stored payload segments and indexes. Externally registered sources and PostgreSQL use separate storage.</p>
						{:else}
							<p class="muted">Recorded bytes can include shared data and omit frame objects, database overhead, and other artifacts. Reclaimable disk space is unknown.</p>
						{/if}
					{:else}<p class="muted" role="status">Estimating storage…</p>{/if}
				</section>
				{#if workspace.canAdminSystem}
					<section class="project-section" aria-label="Project archives">
						<h3>Project archives</h3>
						{#if archiveError}<p class="form-error" role="alert">{archiveError}</p>
						{:else if archives === null}<p class="muted" role="status">Loading archive locations…</p>
						{:else if archives.length === 0}<p class="muted">No archive copies registered.</p>
						{:else}
							<dl class="archive-locations">
								{#each archives as archive (archive.copy_id)}
									<div>
										<dt>{archive.locator}</dt>
										<dd>Exported {new Date(archive.exported_at).toLocaleDateString()}</dd>
										<dd>{archive.checked_at ? `Last checked ${archive.availability} · ${new Date(archive.checked_at).toLocaleString()}` : 'Availability unknown'}</dd>
									</div>
								{/each}
							</dl>
						{/if}
						<button class="quiet" type="button" disabled={previewRequest !== null} onclick={() => void previewArchive()}>
							{previewRequest ? 'Checking archive scope…' : 'Preview archive scope'}
						</button>
						{#if previewError}<p class="form-error" role="alert">{previewError}</p>{/if}
						{#if archivePreview}
							<dl aria-label="Archive scope">
								<div><dt>Known database rows</dt><dd>{archivePreview.tables.known_row_count.toLocaleString()}</dd></div>
								<div><dt>Distinct payload references</dt><dd>{archivePreview.payloads.distinct_object_count.toLocaleString()}</dd></div>
								<div><dt>External file and artifact references</dt><dd>{archivePreview.external_dependencies.reference_count.toLocaleString()}</dd></div>
							</dl>
							{#if archivePreview.tables.unknown_ownership.length}
								<p class="muted">{archivePreview.tables.unknown_ownership.length.toLocaleString()} database tables need an ownership rule.</p>
							{/if}
							<p class="muted">Archive and restore verification are required before local removal.</p>
						{/if}
						<button class="quiet" type="button" onclick={(event) => openHelp('administration', event.currentTarget)}>Project storage help</button>
					</section>
				{/if}
				<form class="project-section" onsubmit={(event) => { event.preventDefault(); void save(); }}>
					<h3>Details</h3>
					<label>Project name<input required bind:value={name} disabled={busy} /></label>
					<label>Description<textarea rows="4" bind:value={description} disabled={busy}></textarea></label>
					<button disabled={busy || !name.trim()}>{saving ? 'Saving…' : 'Save project details'}</button>
				</form>
			{:else}<p class="muted">Choose a project to manage availability, inspect storage, or edit details.</p>{/if}
		</aside>
	</div>
</section>

<style>
	.capacity, .project-section { display: grid; gap: .5rem; }
	.capacity { background: var(--wb-surface); border: 1px solid var(--wb-divider); margin-bottom: .9rem; padding: .75rem; }
	.capacity dl { display: flex; flex-wrap: wrap; gap: .5rem 1.5rem; }
	.project-section { border-top: 1px solid var(--wb-divider); padding-top: .75rem; margin-top: .75rem; }
	.project-section h3 { font-size: var(--wb-font-small); }
	.capacity h2, .project-section h3, p, dl, dd { margin: 0; }
	dl { display: grid; gap: .4rem; }
	dt, .project-section .muted, .capacity .muted { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }
	dd { font-variant-numeric: tabular-nums; }
	.archive-locations dt { overflow-wrap: anywhere; }
	.project-section button { justify-self: start; }
	.availability-actions { display: flex; gap: .5rem; flex-wrap: wrap; }
</style>
