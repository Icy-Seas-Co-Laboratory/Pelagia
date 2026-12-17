<script lang="ts">
	import { appPath } from '#lib/app-path';
	import { goto } from '$app/navigation';
	import type { Schema } from '@pelagia/api-client';
	import UserMenu from '../../lib/account/UserMenu.svelte';
	import { getWorkspace } from '#lib/workspace.svelte';

	type Match = Schema['ProjectSearchMatch'];
	type Lookup = Schema['ProjectSearchResults'];

	const workspace = getWorkspace();
	let recordId = $state('');
	let result = $state<Lookup | null>(null);
	let loading = $state(false);
	let error = $state('');
	let opening = $state<string | null>(null);

	$effect(() => {
		// A browser route can outlive a session or selected-server change. Do not
		// leave results from the preceding authorization scope on screen.
		void workspace.client;
		result = null;
		error = '';
		loading = false;
	});

	function message(reason: unknown): string {
		return reason instanceof Error ? reason.message : 'Unable to look up that UUID.';
	}

	async function lookup(): Promise<void> {
		const client = workspace.client;
		const signal = workspace.signal;
		const id = recordId.trim();
		if (!client || !id || loading) return;
		loading = true;
		error = '';
		result = null;
		try {
			const response = await client.request<Lookup>(`/v2/search/uuid/${encodeURIComponent(id)}`, {
				signal,
				cache: 'no-store'
			});
			if (!signal.aborted && client === workspace.client) result = response;
		} catch (reason) {
			if (!signal.aborted && client === workspace.client) error = message(reason);
		} finally {
			if (!signal.aborted && client === workspace.client) loading = false;
		}
	}

	function targetFor(match: Match): string {
		const project = `/projects/${encodeURIComponent(match.project_key)}` as `/${string}`;
		if (match.kind === 'observation' || match.kind === 'roi') {
			return appPath(`${project}/review?observation_id=${encodeURIComponent(match.id)}` as `/${string}`);
		}
		return appPath(project);
	}

	async function openMatch(match: Match): Promise<void> {
		if (match.state !== 'online' || opening) return;
		opening = match.id;
		error = '';
		try {
			if (workspace.project?.project_key !== match.project_key) await workspace.switchProject(match.project_key);
			await goto(targetFor(match));
		} catch (reason) {
			error = message(reason);
		} finally {
			opening = null;
		}
	}

	function stateLabel(match: Match): string {
		return match.state === 'online' ? 'Online' : match.state === 'inactive' ? 'Inactive' : 'Archived';
	}

	const kindLabels: Record<string, string> = {
		project: 'Project',
		asset: 'Source asset',
		frame: 'Frame',
		acquisition_run: 'Acquisition run',
		processing_run: 'Processing run',
		generation: 'Refinement generation',
		observation: 'ROI observation',
		candidate_roi: 'Candidate ROI',
		legacy_refined_roi: 'Legacy refined ROI'
	};
</script>

<svelte:head><title>Find record · Pelagia</title></svelte:head>

<div class="search-shell">
	<header class="search-header">
		<a class="wordmark" href={appPath(workspace.project ? `/projects/${encodeURIComponent(workspace.project.project_key)}` : '/')} aria-label="Pelagia workspace home">
			<img src={appPath('/brand/pelagia_icon.png')} alt="" aria-hidden="true" />
			<strong>Pelagia</strong>
		</a>
		<span>Record lookup</span>
		{#if workspace.client}<UserMenu />{/if}
	</header>

	{#if !workspace.client}
		<main class="access-state"><h1>Sign in required</h1><p>Sign in to look up records in projects you are authorized to access.</p><a href={appPath('/?next=/search')}>Sign in</a></main>
	{:else}
		<main class="search-main">
			<div class="intro"><h1>Find by UUID</h1><p>Search an exact record identifier across your active, inactive, and archived projects.</p></div>
			<form onsubmit={(event) => { event.preventDefault(); void lookup(); }}>
				<label for="record-id">Record UUID</label>
				<div class="lookup-form"><input id="record-id" bind:value={recordId} required spellcheck="false" autocomplete="off" placeholder="e.g. 123e4567-e89b-12d3-a456-426614174000" /><button class="primary" disabled={loading || !recordId.trim()}>{loading ? 'Searching…' : 'Search'}</button></div>
			</form>
			{#if error}<p class="error" role="alert">{error}</p>{/if}
			{#if result}
				{#if result.archive_index === 'unavailable'}<p class="notice">Archive index is unavailable. Results include records still available from the production catalog.</p>{/if}
				<section aria-label="UUID search results">
					<h2>Results</h2>
					{#each result.matches as match (match.id + match.kind + match.project_id + match.state + (match.archive?.copy_id ?? match.archive?.locator ?? match.archive?.id ?? ''))}
						<article class="result-card">
							<div class="result-heading"><div><h3>{kindLabels[match.kind] ?? match.kind}</h3><p>{match.project_name} <span>·</span> {match.project_key}</p></div><span class:online={match.state === 'online'} class:inactive={match.state === 'inactive'} class:archived={match.state === 'archived'} class="state">{stateLabel(match)}</span></div>
							<code>{match.id}</code>
							{#if match.state === 'online'}
								<button type="button" class="secondary" disabled={opening !== null} onclick={() => void openMatch(match)}>{opening === match.id ? 'Opening…' : 'Open in project'}</button>
							{:else if match.state === 'inactive'}
								<p class="availability">This project is inactive. Reactivate it to open the record.</p>
							{:else if match.archive}
								<p class="availability">Exported {new Date(match.archive.exported_at).toLocaleDateString()} as {match.archive.artifact_name}. Archive availability: {match.archive.availability}.{#if match.archive.checked_at} Last checked {new Date(match.archive.checked_at).toLocaleString()}.{/if}</p>
								<details><summary>Archive reference</summary><code>{match.archive.locator}</code></details>
							{:else}<p class="availability">This record is archived. Its archive catalog has no available location reference.</p>{/if}
						</article>
					{:else}<p class="empty">{result.archive_index === 'unavailable' ? 'No match was found in the available catalogs.' : 'No authorized record matches that UUID.'}</p>{/each}
				</section>
			{/if}
		</main>
	{/if}
</div>

<style>
	.search-shell { min-height: 100dvh; background: var(--wb-surface); color: var(--wb-text); }
	.search-header { display: flex; align-items: center; gap: 1rem; min-height: 3rem; padding: .4rem 1rem; border-bottom: 1px solid var(--wb-divider); }
	.search-header > span { flex: 1; color: var(--wb-text-secondary); font-size: var(--wb-font-small); }
	.wordmark { display: inline-flex; align-items: center; gap: .45rem; color: var(--wb-text); text-decoration: none; }
	.wordmark img { width: 1.55rem; height: 1.55rem; }
	.search-main, .access-state { width: min(100% - 2rem, 48rem); margin: 0 auto; padding: clamp(1.25rem, 4vw, 3rem) 0; }
	.intro p { max-width: 42rem; margin: .45rem 0 1.4rem; color: var(--wb-text-secondary); }
	h1 { margin: .3rem 0 0; font-size: clamp(1.5rem, 3vw, 2rem); }
	form { margin-block: 1rem; }
	label { display: block; color: var(--wb-text-secondary); font-size: var(--wb-font-small); font-weight: 700; }
	.lookup-form { display: flex; gap: .5rem; margin-top: .35rem; }
	input { flex: 1; min-width: 0; min-height: var(--wb-control); padding: .45rem .6rem; border: 1px solid var(--wb-divider-strong); border-radius: var(--wb-radius-control); background: var(--wb-surface-raised); color: var(--wb-text); font: inherit; }
	button { min-height: var(--wb-control-compact); padding: .35rem .65rem; }
	.error { color: var(--wb-danger); }
	.notice, .availability { color: var(--wb-text-secondary); font-size: var(--wb-font-small); }
	section { margin-top: 1.5rem; }
	h2 { margin: 0 0 .65rem; font-size: var(--wb-font-heading); }
	.result-card { display: grid; gap: .65rem; padding: 1rem; border: 1px solid var(--wb-divider); background: var(--wb-surface-raised); }
	.result-card + .result-card { border-top: 0; }
	.result-heading { display: flex; align-items: start; justify-content: space-between; gap: 1rem; }
	h3 { margin: 0; font-size: 1rem; text-transform: capitalize; }
	.result-heading p { margin: .2rem 0 0; color: var(--wb-text-secondary); font-size: var(--wb-font-small); }
	.state { padding: .15rem .45rem; border-radius: 999px; background: var(--wb-surface-subtle); color: var(--wb-text-secondary); font-size: var(--wb-font-caption); font-weight: 700; }
	.state.online { background: color-mix(in srgb, var(--wb-good) 18%, var(--wb-surface-raised)); color: var(--wb-good); }
	.state.inactive { background: var(--wb-accent-soft); color: var(--wb-accent-strong); }
	.state.archived { color: var(--wb-text-secondary); }
	code { overflow-wrap: anywhere; font-size: var(--wb-font-small); }
	details code { display: block; margin-top: .5rem; }
	.empty { padding: 1rem; border: 1px solid var(--wb-divider); color: var(--wb-text-secondary); }
	@media (max-width: 600px) { .search-header { padding-inline: .75rem; } .search-main, .access-state { width: min(100% - 1.5rem, 48rem); } .lookup-form { align-items: stretch; flex-direction: column; } }
</style>
