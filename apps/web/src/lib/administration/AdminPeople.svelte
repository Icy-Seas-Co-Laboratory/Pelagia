<script lang="ts">
	import { getWorkspace } from '#lib/workspace.svelte';
	import TableControls from '../workbench/TableControls.svelte';
	import TableSortButton from '../workbench/TableSortButton.svelte';
	import { isRowFocusClick } from '../workbench/tableRows';
	import type { TableColumn, TableSettings, TableSortOption } from '../workbench/tablePreferences';

	type Person = { id: string; username: string; display_name?: string | null; is_admin: boolean; is_active: boolean; project_role?: string | null };
	type Membership = { project_id: string; project_key: string; project_name?: string | null; role: string };
	type Project = { id: string; project_key: string; project_name: string; role: string };

	const workspace = getWorkspace();
	const columns: TableColumn[] = [
		{ id: 'person', label: 'Person', required: true },
		{ id: 'role', label: 'Project role' },
		{ id: 'account', label: 'Account status' },
	];
	const sortOptions: TableSortOption[] = [
		{ id: 'person', label: 'Name' }, { id: 'role', label: 'Project role' }, { id: 'account', label: 'Account status' },
	];
	let table = $state<TableSettings>({ columns: ['person', 'role', 'account'], sort: 'person', direction: 'asc' });
	let people = $state<Person[]>([]);
	let offset = $state(0);
	let loading = $state(false);
	let error = $state('');
	let search = $state('');
	let selectedId = $state<string | null>(null);
	let memberships = $state<Membership[]>([]);
	let membershipLoading = $state(false);
	let membershipError = $state('');
	let targetProjectId = $state('');
	let targetRole = $state('viewer');
	let changeSaving = $state(false);
	let changeMessage = $state('');
	let password = $state('');
	let passwordSaving = $state(false);
	let passwordMessage = $state('');
	let newUsername = $state('');
	let newDisplayName = $state('');
	let newPassword = $state('');
	let newProjectId = $state('');
	let newRole = $state('viewer');
	let creating = $state(false);
	let createMessage = $state('');
	let sequence = 0;
	let membershipSequence = 0;

	const isGlobalAdmin = $derived(workspace.canAdminSystem);
	const activeProject = $derived(workspace.project);
	const projects = $derived(workspace.projects as Project[]);
	const targetProjects = $derived(isGlobalAdmin ? projects : activeProject ? [activeProject] : []);
	const selectedPerson = $derived(people.find((person) => person.id === selectedId) ?? null);
	const permittedRoles = $derived(isGlobalAdmin ? ['viewer', 'editor', 'manager', 'admin'] : ['viewer', 'editor']);
	const membershipRoleOptions = $derived(!isGlobalAdmin && selectedPerson?.project_role && !permittedRoles.includes(selectedPerson.project_role)
		? [selectedPerson.project_role, ...permittedRoles] : permittedRoles);
	const loadedPeople = $derived(people.filter((person) => {
		const query = search.trim().toLocaleLowerCase();
		return !query || [person.username, person.display_name ?? '', person.project_role ?? ''].some((value) => value.toLocaleLowerCase().includes(query));
	}));
	const displayedPeople = $derived(loadedPeople);
	function setSort(column: string): void { table = { ...table, sort: column, direction: table.sort === column && table.direction === 'asc' ? 'desc' : 'asc' }; offset = 0; }

	function failure(reason: unknown): string { return reason instanceof Error ? reason.message : 'The request could not be completed.'; }
	function currentProjectId(): string { return targetProjects[0]?.id ?? ''; }
	function selectProject(projectId: string): void {
		targetProjectId = projectId;
		const existing = memberships.find((membership) => membership.project_id === projectId);
		targetRole = existing?.role && permittedRoles.includes(existing.role) ? existing.role : 'viewer';
	}

	$effect(() => {
		const scope = workspace.signal;
		sequence += 1;
		membershipSequence += 1;
		people = [];
		selectedId = null;
		memberships = [];
		error = '';
		membershipError = '';
		changeMessage = '';
		password = '';
		passwordMessage = '';
		newUsername = '';
		newDisplayName = '';
		newPassword = '';
		createMessage = '';
		loading = false;
		membershipLoading = false;
		changeSaving = false;
		passwordSaving = false;
		creating = false;
		return () => {
			if (!scope.aborted) return;
			sequence += 1;
			membershipSequence += 1;
			loading = false;
			membershipLoading = false;
			changeSaving = false;
			passwordSaving = false;
			creating = false;
		};
	});

	async function loadPeople(): Promise<void> {
		const client = workspace.client;
		const scope = workspace.signal;
		const request = ++sequence;
		if (!client || (!activeProject && !isGlobalAdmin)) { people = []; return; }
		loading = true;
		error = '';
		try {
			const sort = table.sort === 'person' ? 'display_name' : table.sort === 'account' ? 'is_active' : isGlobalAdmin ? 'is_admin' : 'role';
			const params = new URLSearchParams({ limit: '100', offset: String(offset), sort, direction: table.direction });
			if (isGlobalAdmin) params.set('include_all_projects', 'true');
			const result = await client.request<{ users: Person[] }>(`/users?${params}`, { signal: scope });
			if (scope.aborted || request !== sequence) return;
			people = result.users;
			if (selectedId && !result.users.some((person) => person.id === selectedId)) selectedId = null;
		} catch (reason) {
			if (!scope.aborted && request === sequence) error = failure(reason);
		} finally {
			if (!scope.aborted && request === sequence) loading = false;
		}
	}

	$effect(() => {
		void workspace.client;
		void workspace.signal;
		void activeProject?.id;
		void isGlobalAdmin;
		void offset;
		void table.sort;
		void table.direction;
		void loadPeople();
	});

	$effect(() => {
		const first = currentProjectId();
		if (!targetProjectId || !targetProjects.some((project) => project.id === targetProjectId)) targetProjectId = first;
		if (!newProjectId || !targetProjects.some((project) => project.id === newProjectId)) newProjectId = first;
		const existingHigherRole = !isGlobalAdmin && selectedPerson?.project_role === targetRole && !permittedRoles.includes(targetRole);
		if (!permittedRoles.includes(targetRole) && !existingHigherRole) targetRole = 'viewer';
		if (!permittedRoles.includes(newRole)) newRole = 'viewer';
	});

	async function focusPerson(person: Person): Promise<void> {
		selectedId = person.id;
		memberships = [];
		membershipError = '';
		changeMessage = '';
		password = '';
		passwordMessage = '';
		selectProject(targetProjectId || currentProjectId());
		if (!isGlobalAdmin) {
			targetRole = person.project_role || 'viewer';
			return;
		}
		const client = workspace.client;
		const scope = workspace.signal;
		const request = ++membershipSequence;
		if (!client) return;
		membershipLoading = true;
		try {
			const result = await client.request<{ memberships: Membership[] }>(`/users/${encodeURIComponent(person.id)}/project-memberships`, { signal: scope });
			if (scope.aborted || request !== membershipSequence || selectedId !== person.id) return;
			memberships = result.memberships;
			selectProject(targetProjectId || currentProjectId());
		} catch (reason) {
			if (!scope.aborted && request === membershipSequence) membershipError = failure(reason);
		} finally {
			if (!scope.aborted && request === membershipSequence) membershipLoading = false;
		}
	}

	async function saveMembership(): Promise<void> {
		const person = selectedPerson;
		const client = workspace.client;
		const scope = workspace.signal;
		if (!person || !client || !targetProjectId || !permittedRoles.includes(targetRole) || (!isGlobalAdmin && person.is_admin)) return;
		changeSaving = true;
		changeMessage = '';
		try {
			await client.request(`/users/${encodeURIComponent(person.id)}/project-memberships/${encodeURIComponent(targetProjectId)}`, {
				method: 'PUT', signal: scope, body: JSON.stringify({ role: targetRole }),
			});
			if (scope.aborted || selectedId !== person.id) return;
			await loadPeople();
			if (scope.aborted || selectedId !== person.id) return;
			if (isGlobalAdmin) await focusPerson(person);
			if (!scope.aborted && selectedId === person.id) changeMessage = 'Membership saved.';
		} catch (reason) {
			if (!scope.aborted && selectedId === person.id) changeMessage = failure(reason);
		} finally { if (!scope.aborted && selectedId === person.id) changeSaving = false; }
	}

	async function resetPassword(): Promise<void> {
		const person = selectedPerson;
		const client = workspace.client;
		const scope = workspace.signal;
		if (!person || !client || !password.trim() || (!isGlobalAdmin && person.is_admin)) return;
		passwordSaving = true;
		passwordMessage = '';
		try {
			await client.request(`/users/${encodeURIComponent(person.id)}/reset-password`, { method: 'POST', signal: scope, body: JSON.stringify({ password }) });
			if (scope.aborted || selectedId !== person.id) return;
			password = '';
			passwordMessage = 'Password reset recorded.';
		} catch (reason) {
			if (!scope.aborted && selectedId === person.id) passwordMessage = failure(reason);
		} finally { if (!scope.aborted && selectedId === person.id) passwordSaving = false; }
	}

	async function createPerson(): Promise<void> {
		const client = workspace.client;
		const scope = workspace.signal;
		if (!client || !newUsername.trim() || !newPassword || !newProjectId || !permittedRoles.includes(newRole)) return;
		creating = true;
		createMessage = '';
		try {
			const result = await client.request<{ user: Person }>('/users', { method: 'POST', signal: scope, body: JSON.stringify({ username: newUsername.trim(), display_name: newDisplayName.trim() || undefined, password: newPassword, project_id: newProjectId, role: newRole }) });
			if (scope.aborted) return;
			newUsername = ''; newDisplayName = ''; newPassword = '';
			createMessage = `Created ${result.user.username}.`;
			await loadPeople();
			if (people.some((person) => person.id === result.user.id)) await focusPerson(result.user);
		} catch (reason) {
			if (!scope.aborted) createMessage = failure(reason);
		} finally { if (!scope.aborted) creating = false; }
	}
</script>

<section class="people" aria-label="People and access">
	<div class="people-grid">
		<div class="people-list">
			{#if search.trim()}<div class="view-filter-chips" aria-label="Active view filters"><button type="button" onclick={() => search = ''}>Loaded people: {search} ×</button></div>{/if}
			<div class="list-toolbar"><label>Search loaded people <input type="search" bind:value={search} placeholder="Name or role" /></label><TableControls {columns} preferenceKey="administration.people" bind:settings={table} {sortOptions} scopeLabel={`${people.length} loaded`} showSort={false} /></div>
			{#if loading}<p class="state">Loading people…</p>{:else if error}<p class="error" role="alert">{error}</p>{:else if !displayedPeople.length}<p class="state">No people match this loaded page.</p>{:else}
				<div class="table-wrap"><table aria-label="People"><thead><tr>{#each table.columns as column (column)}<th scope="col" aria-sort={table.sort === column ? (table.direction === 'asc' ? 'ascending' : 'descending') : 'none'}><TableSortButton label={columns.find((item) => item.id === column)?.label ?? column} {column} sort={table.sort} direction={table.direction} onsort={setSort} /></th>{/each}</tr></thead><tbody>{#each displayedPeople as person (person.id)}
					<!-- svelte-ignore a11y_click_events_have_key_events a11y_no_noninteractive_element_interactions (the person button provides keyboard activation) -->
					<tr data-focusable-row class:selected={selectedId === person.id} onclick={(event) => { if (isRowFocusClick(event)) void focusPerson(person); }}>{#each table.columns as column (column)}{#if column === 'person'}<td><button class="person" type="button" onclick={() => void focusPerson(person)}>{person.display_name || person.username}<small>@{person.username}</small></button></td>{:else if column === 'role'}<td>{person.project_role ?? (isGlobalAdmin ? 'Multiple projects' : '—')}</td>{:else}<td>{person.is_active ? 'Active' : 'Inactive'}</td>{/if}{/each}</tr>{/each}</tbody></table></div>
			{/if}
			<div class="pagination"><button class="secondary" type="button" disabled={loading || offset === 0} onclick={() => offset = Math.max(0, offset - 100)}>Previous</button><span>Rows {people.length ? offset + 1 : 0}–{offset + people.length}</span><button class="secondary" type="button" disabled={loading || people.length < 100} onclick={() => offset += 100}>Next</button></div>
		</div>
		<aside class="person-detail" aria-live="polite">
			{#if selectedPerson}
				<h3>{selectedPerson.display_name || selectedPerson.username}</h3><p class="state">@{selectedPerson.username}{#if selectedPerson.is_admin} · User admin{/if}</p>
				{#if isGlobalAdmin && membershipLoading}<p class="state">Loading memberships…</p>{:else if membershipError}<p class="error" role="alert">{membershipError}</p>{/if}
				<fieldset aria-label="Project membership" disabled={changeSaving || (isGlobalAdmin && (membershipLoading || !!membershipError)) || (!isGlobalAdmin && selectedPerson.is_admin)}><legend>Project membership</legend><label for="selected-membership-project">Project</label><select id="selected-membership-project" aria-label="Project" value={targetProjectId} onchange={(event) => selectProject(event.currentTarget.value)}>{#each targetProjects as project (project.id)}<option value={project.id}>{project.project_name}</option>{/each}</select><label for="selected-membership-role">Role</label><select id="selected-membership-role" aria-label="Role" bind:value={targetRole}>{#each membershipRoleOptions as role}<option value={role} disabled={!isGlobalAdmin && !permittedRoles.includes(role)}>{!isGlobalAdmin && !permittedRoles.includes(role) ? `${role} (current)` : role}</option>{/each}</select><button class="secondary" type="button" disabled={!permittedRoles.includes(targetRole)} onclick={() => void saveMembership()}>{changeSaving ? 'Saving…' : 'Save membership'}</button></fieldset>
				{#if changeMessage}<p class:success={changeMessage === 'Membership saved.'} class="message" role="status">{changeMessage}</p>{/if}
				<fieldset aria-label="Reset password" disabled={passwordSaving || (!isGlobalAdmin && selectedPerson.is_admin)}><legend>Reset password</legend><label for="selected-person-password">New password</label><input id="selected-person-password" aria-label="New password" type="password" bind:value={password} autocomplete="new-password" /><button class="secondary" type="button" disabled={!password.trim()} onclick={() => void resetPassword()}>{passwordSaving ? 'Resetting…' : 'Reset password'}</button></fieldset>
				{#if passwordMessage}<p class:success={passwordMessage === 'Password reset recorded.'} class="message" role="status">{passwordMessage}</p>{/if}
			{:else}<p class="state">Choose a person to inspect access or make an allowed update.</p>{/if}
		</aside>
	</div>
	<form class="new-person" aria-label="Create user" onsubmit={(event) => { event.preventDefault(); void createPerson(); }}><h2>Create user</h2><label for="new-person-username">Username <input id="new-person-username" required bind:value={newUsername} autocomplete="username" /></label><label for="new-person-display-name">Display name <input id="new-person-display-name" bind:value={newDisplayName} autocomplete="name" /></label><label for="new-person-password">Initial password <input id="new-person-password" required type="password" bind:value={newPassword} autocomplete="new-password" /></label><label for="new-person-project">Project <select id="new-person-project" aria-label="Project" bind:value={newProjectId}>{#each targetProjects as project (project.id)}<option value={project.id}>{project.project_name}</option>{/each}</select></label><label for="new-person-role">Role <select id="new-person-role" aria-label="Role" bind:value={newRole}>{#each permittedRoles as role}<option value={role}>{role}</option>{/each}</select></label><button type="submit" disabled={creating || !targetProjects.length}>{creating ? 'Creating…' : 'Create user'}</button>{#if createMessage}<p class:success={createMessage.startsWith('Created ')} class="message" role="status">{createMessage}</p>{/if}</form>
</section>

<style>
	.people { display: grid; min-width: 0; gap: 1rem; }
	.people h2, h3 { margin: .15rem 0; }.state { margin: .2rem 0; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }.error { color: var(--wb-bad); }.success { color: var(--wb-good); }
	.people-grid { display: grid; grid-template-columns: minmax(0, 1.5fr) minmax(16rem, .8fr); gap: 1rem; }.people-list, .person-detail, .new-person { min-width: 0; padding: .8rem; border: 1px solid var(--wb-divider); background: var(--wb-surface); }
	.list-toolbar { display: flex; align-items: end; justify-content: space-between; flex-wrap: wrap; gap: .6rem; margin-bottom: .6rem; }.list-toolbar label { display: grid; gap: .25rem; }.list-toolbar input { min-height: var(--wb-control-compact); padding: .25rem .4rem; }
	.table-wrap { overflow: auto; border: 1px solid var(--wb-divider); } table { width: 100%; border-collapse: collapse; font-size: var(--wb-font-small); } th, td { padding: .35rem .45rem; border-bottom: 1px solid var(--wb-divider); text-align: left; vertical-align: top; } th { color: var(--wb-text-secondary); font-size: var(--wb-font-micro); letter-spacing: .05em; text-transform: uppercase; } tr.selected { background: var(--wb-accent-soft); }.person { min-height: 0; padding: 0; border: 0; background: transparent; color: var(--wb-accent-strong); text-align: left; }.person small { display: block; color: var(--wb-text-secondary); font-weight: 400; }
	.pagination { display: flex; align-items: center; justify-content: space-between; gap: .5rem; margin-top: .6rem; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }.pagination button { min-height: var(--wb-control-compact); }
	.person-detail { align-self: start; }.person-detail fieldset { display: grid; min-width: 0; gap: .55rem; margin: .85rem 0; padding: .65rem; border: 1px solid var(--wb-divider); }.person-detail label { display: grid; min-width: 0; gap: .25rem; }.person-detail input, .person-detail select { width: 100%; min-width: 0; min-height: var(--wb-control-compact); padding: .25rem .4rem; }.message { margin: -.45rem 0 .6rem; font-size: var(--wb-font-caption); }
	.new-person { display: grid; grid-template-columns: repeat(auto-fit, minmax(9rem, 1fr)); align-items: end; gap: .65rem; }.new-person > h2 { grid-column: 1 / -1; }.new-person label { display: grid; min-width: 0; gap: .25rem; }.new-person input, .new-person select { width: 100%; min-width: 0; min-height: var(--wb-control-compact); padding: .25rem .4rem; }.new-person button { min-height: var(--wb-control-compact); }.new-person .message { grid-column: 1 / -1; margin: 0; }
	@media (max-width: 850px) { .people-grid { grid-template-columns: minmax(0, 1fr); } }
	@media (max-width: 430px) { .people-list, .person-detail, .new-person { padding: .6rem; }.list-toolbar { align-items: stretch; }.new-person { grid-template-columns: 1fr; }.pagination span { text-align: center; } }
</style>
