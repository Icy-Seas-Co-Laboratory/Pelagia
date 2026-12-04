<script lang="ts">
	import { untrack } from 'svelte';
	import type { Schema } from '@pelagia/api-client';
	import { getWorkspace } from '#lib/workspace.svelte';

	let { scope, selectedIds, projectKey, ready = true, onfocus, open = $bindable(false), active = $bindable(null) }: {
		scope: Schema['ObservationScope']; selectedIds: ReadonlySet<string>; projectKey: string;
		ready?: boolean; onfocus: (id: string) => void; open?: boolean; active?: Schema['FrozenObservationSelection'] | null;
	} = $props();
	const workspace = getWorkspace();
	let selections = $state<Schema['FrozenObservationSelection'][]>([]);
	let nextAfterId = $state<string | null>(null);
	let members = $state<Schema['FrozenObservationSelectionItem'][]>([]);
	let nextPosition = $state<number | null>(null);
	let loading = $state(false);
	let saving = $state(false);
	let paging = $state(false);
	let error = $state('');
	let memberError = $state('');
	let memberRevision = $state(0);
	let excludeSelected = $state(false);
	let retryIntent: { key: string; body: Schema['FreezeObservationSelection'] } | null = null;

	function message(reason: unknown) { return reason instanceof Error ? reason.message : 'The selection could not be loaded.'; }

	async function loadSelections(afterId?: string) {
		const client = workspace.client;
		const signal = workspace.signal;
		if (!client) return;
		loading = true;
		error = '';
		try {
			const result = await client.frozenSelections(afterId, signal);
			if (signal.aborted) return;
			const previous = afterId ? selections : [];
			const known = new Set(previous.map((item) => item.id));
			selections = [...previous, ...result.selections.filter((item) => !known.has(item.id))];
			nextAfterId = result.next_after_id;
		} catch (reason) { if (!signal.aborted) error = message(reason); }
		finally { if (!signal.aborted) loading = false; }
	}

	$effect(() => {
		const client = workspace.client;
		selections = []; members = []; nextPosition = null; nextAfterId = null;
		error = ''; memberError = ''; saving = false; loading = false; paging = false; retryIntent = null;
		if (client) untrack(() => void loadSelections());
	});

	async function freeze(mode: 'matching' | 'explicit') {
		const client = workspace.client;
		const signal = workspace.signal;
		if (!client || saving) return;
		const ids = [...selectedIds].sort();
		const specification = { ...(mode === 'matching' ? scope : { annotation_state: 'any' as const }), observation_ids: mode === 'explicit' ? ids : null, exclude_ids: mode === 'matching' && excludeSelected ? ids : [] };
		const key = JSON.stringify(specification);
		// A retry after a lost response must resolve the original snapshot.
		if (retryIntent?.key !== key) retryIntent = { key, body: { ...specification, request_id: crypto.randomUUID() } };
		const intent = retryIntent;
		saving = true; error = '';
		try {
			const result = await client.freezeObservations(intent.body, signal);
			if (signal.aborted) return;
			retryIntent = null;
			selections = [result, ...selections.filter((item) => item.id !== result.id)];
			active = result;
		} catch (reason) { if (!signal.aborted) error = message(reason); }
		finally { if (!signal.aborted) saving = false; }
	}

	$effect(() => {
		const id = active?.id;
		memberRevision;
		const client = workspace.client;
		members = []; nextPosition = null; memberError = ''; paging = false;
		if (!id || !client) return;
		const controller = new AbortController();
		const signal = AbortSignal.any([controller.signal, workspace.signal]);
		paging = true;
		void client.frozenSelectionItems(id, undefined, signal).then((result) => {
			if (!signal.aborted) { members = result.items; nextPosition = result.next_after_position; }
		}).catch((reason) => { if (!signal.aborted) memberError = message(reason); })
			.finally(() => { if (!signal.aborted) paging = false; });
		return () => controller.abort();
	});

	async function nextMembers() {
		const client = workspace.client;
		const target = active;
		const signal = workspace.signal;
		if (!client || !target || nextPosition === null || paging) return;
		paging = true; memberError = '';
		try {
			const result = await client.frozenSelectionItems(target.id, nextPosition, signal);
			if (!signal.aborted && active?.id === target.id) { members = result.items; nextPosition = result.next_after_position; }
		} catch (reason) { if (!signal.aborted && active?.id === target.id) memberError = message(reason); }
		finally { if (!signal.aborted && active?.id === target.id) paging = false; }
	}
</script>

<details class="frozen-selections" bind:open>
	<summary>Frozen selections</summary>
	<p>Save exact ROIs and annotation revisions. All matching includes unloaded pages.</p>
	<div class="actions">
		<button type="button" disabled={!ready || saving} onclick={() => void freeze('matching')}>{saving ? 'Freezing…' : 'Freeze all matching'}</button>
		<button type="button" disabled={!selectedIds.size || saving} onclick={() => void freeze('explicit')}>Freeze selected ({selectedIds.size})</button>
	</div>
	<label class="exclusion"><input type="checkbox" bind:checked={excludeSelected} disabled={!selectedIds.size || saving} /> Exclude selected from all matching</label>
	{#if error}<p role="alert">{error}</p>{/if}
	{#if selections.length}
		<label>Saved population
			<select aria-label="Saved frozen selection" value={active?.id ?? ''} onchange={(event) => active = selections.find((item) => item.id === event.currentTarget.value) ?? null}>
				<option value="">Choose a frozen selection</option>
				{#if active && !selections.some((item) => item.id === active?.id)}<option value={active.id}>{active.member_count.toLocaleString()} ROIs · {active.id.slice(0, 8)}</option>{/if}
				{#each selections as item (item.id)}<option value={item.id}>{item.member_count.toLocaleString()} ROIs · {new Date(item.created_at).toLocaleString()} · {item.id.slice(0, 8)}</option>{/each}
			</select>
		</label>
	{:else if !loading && !error}<p>No saved populations for your account in this project.</p>{/if}
	{#if loading}<p role="status">Loading saved populations…</p>{/if}
	{#if nextAfterId}<button type="button" disabled={loading} onclick={() => void loadSelections(nextAfterId ?? undefined)}>More saved populations</button>{/if}
	{#if active}
		<section aria-label="Frozen population">
			<p role="status"><strong>{active.member_count.toLocaleString()} frozen ROIs</strong> · {active.selection_mode === 'matching' ? 'filter-defined' : 'explicit membership'}</p>
			<a href={`/projects/${encodeURIComponent(projectKey)}/export?selection=${encodeURIComponent(active.id)}`}>Export frozen geometry</a>
			<details><summary>Snapshot scope and identity</summary><code>{active.id}</code><pre>{JSON.stringify(active.scope, null, 2)}</pre><p>{active.requested_exclusion_count} requested exclusions; only matching members are removed.</p></details>
			<p>Member preview · inspection shows current labels; exports retain frozen revisions.</p>
			<ul aria-label="Frozen members">
				{#each members as member (member.observation_id)}
					<li><button type="button" title={member.observation_id} onclick={() => onfocus(member.observation_id)}>ROI {member.observation_id.slice(0, 8)}</button><span>{member.annotation_snapshot?.label_name ?? 'Unannotated at freeze'}</span></li>
				{/each}
			</ul>
			{#if paging}<p role="status">Loading member preview…</p>{/if}
			{#if memberError}<p role="alert">{memberError}</p><button type="button" onclick={() => memberRevision++}>Retry member preview</button>{/if}
			{#if members[0]?.position > 0}<button type="button" disabled={paging} onclick={() => memberRevision++}>First members</button>{/if}
			{#if nextPosition !== null}<button type="button" disabled={paging} onclick={() => void nextMembers()}>Next members</button>{/if}
		</section>
	{/if}
</details>

<style>
	.frozen-selections { border-top: 1px solid var(--wb-divider); margin-top: .65rem; padding-top: .6rem; font-size: var(--wb-font-small); }
	summary { cursor: pointer; font-weight: 650; }
	p { color: var(--wb-text-secondary); margin: .45rem 0; line-height: 1.4; }
	.actions { display: flex; flex-wrap: wrap; gap: .35rem; }
	button { font-size: inherit; padding: .3rem .45rem; }
	.exclusion { display: flex; align-items: center; gap: .35rem; margin: .5rem 0; }
	.exclusion input { width: 1rem; height: 1rem; min-height: 0; }
	section { margin-top: .5rem; }
	pre { overflow: auto; max-height: 12rem; font-size: .7rem; }
	code { overflow-wrap: anywhere; }
	ul { list-style: none; padding: 0; margin: .4rem 0; max-height: 13rem; overflow: auto; }
	li { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: .4rem; align-items: center; border-bottom: 1px solid var(--wb-divider); padding: .25rem 0; }
	li span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--wb-text-secondary); }
	li button { background: transparent; color: var(--wb-accent-strong); border: 0; padding: .2rem 0; text-align: left; }
</style>
