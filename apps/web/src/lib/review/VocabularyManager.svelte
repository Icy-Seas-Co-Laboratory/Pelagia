<script lang="ts">
	import { untrack } from 'svelte';
	import { getWorkspace } from '#lib/workspace.svelte';
	import { conceptName, type VocabularyRevision, type VocabularyConcept } from './vocabulary';
	let { backHref, embedded = false, onchanged }: { backHref?: string; embedded?: boolean; onchanged?: () => void } = $props();
	const workspace = getWorkspace();
	let revisions = $state<VocabularyRevision[]>([]), selected = $state<VocabularyRevision | null>(null);
	let busy = $state(false), error = $state(''), status = $state(''), refresh = $state(0), search = $state('');
	let name = $state('Project vocabulary'), mode = $state<'custom' | 'builtin' | 'import'>('builtin'), importText = $state('');
	let conceptNameInput = $state(''), conceptStableId = $state(''), conceptKind = $state<'taxonomy' | 'target_tag' | 'image_tag'>('target_tag');
	let displayName = $state(''), aliases = $state(''), selectable = $state(true), deprecated = $state(false);
	let conceptMetadata = $state<Record<string, unknown>>({});
	let parentId = $state(''), exclusive = $state(false), editingId = $state<string | null>(null);
	const mayManage = $derived(workspace.canManageProject || workspace.canAdminSystem);
	$effect(() => { workspace.client; untrack(() => { revisions = []; selected = null; error = ''; status = ''; busy = false; }); });
	$effect(() => {
		const client = workspace.client, abort = new AbortController(), signal = AbortSignal.any([workspace.signal, abort.signal]);
		refresh;
		if (client) void client.request<VocabularyRevision[]>('/v2/vocabularies', { signal }).then((result) => { if (!signal.aborted) revisions = result; }).catch((reason: unknown) => { if (!signal.aborted) error = reason instanceof Error ? reason.message : 'Vocabulary unavailable.'; });
		return () => abort.abort();
	});
	async function load(id: string) {
		const client = workspace.client, signal = workspace.signal;
		if (!client || busy) return;
		busy = true; error = '';
		try { const result = await client.request<VocabularyRevision>(`/v2/vocabularies/${id}`, { signal }); if (!signal.aborted) { selected = result; editingId = null; } }
		catch (reason) { if (!signal.aborted) error = reason instanceof Error ? reason.message : 'Vocabulary unavailable.'; }
		finally { if (!signal.aborted) busy = false; }
	}
	async function create() {
		const client = workspace.client, signal = workspace.signal;
		if (!client || busy || !mayManage) return;
		busy = true; error = ''; status = '';
		try {
			const imported: unknown = mode === 'import' ? JSON.parse(importText) : [];
			const concepts = Array.isArray(imported) ? imported : typeof imported === 'object' && imported !== null && 'concepts' in imported ? imported.concepts : null;
			if (mode === 'import' && !Array.isArray(concepts)) throw new Error('Import a JSON array of concepts or an object with a concepts array.');
			const result = await client.request<VocabularyRevision>('/v2/vocabularies', { method: 'POST', signal, body: JSON.stringify({ name, use_builtin: mode === 'builtin', ...(mode === 'import' ? { concepts } : {}) }) });
			if (!signal.aborted) { selected = result; refresh++; status = 'Draft created. Review concepts before publishing.'; onchanged?.(); }
		} catch (reason) { if (!signal.aborted) error = reason instanceof Error ? reason.message : 'Draft could not be created.'; }
		finally { if (!signal.aborted) busy = false; }
		if (selected && !signal.aborted) await load(selected.id);
	}
	async function action(action: 'publish' | 'fork') {
		const client = workspace.client, signal = workspace.signal, revision = selected;
		if (!client || !revision || busy) return;
		busy = true; error = ''; status = '';
		try {
			const result = await client.request<VocabularyRevision>(`/v2/vocabularies/${revision.id}/${action}`, { method: 'POST', signal, body: JSON.stringify(action === 'fork' ? { name: `${revision.name} (revision)` } : {}) });
			if (!signal.aborted) { selected = result; refresh++; status = action === 'publish' ? 'Vocabulary published. Historical revisions remain available.' : 'Editable draft created from this revision.'; onchanged?.(); }
		} catch (reason) { if (!signal.aborted) error = reason instanceof Error ? reason.message : 'Vocabulary action failed.'; }
		finally { if (!signal.aborted) busy = false; }
		if (selected && !signal.aborted) await load(selected.id);
	}
	function edit(concept: VocabularyConcept) {
		editingId = concept.id; conceptNameInput = concept.name; conceptStableId = concept.stable_concept_id;
		conceptKind = concept.kind; parentId = concept.parent_concept_id ?? ''; exclusive = concept.exclusive_within_parent ?? false;
		displayName = concept.display_name ?? ''; selectable = concept.selectable; deprecated = Boolean(concept.deprecated_at); conceptMetadata = { ...concept.metadata }; aliases = Array.isArray(concept.metadata?.aliases) ? concept.metadata.aliases.join(', ') : '';
	}
	async function saveConcept() {
		const client = workspace.client, signal = workspace.signal, revision = selected;
		if (!client || !revision || busy) return;
		busy = true; error = '';
		try {
			await client.request(`/v2/vocabularies/${revision.id}/concepts${editingId ? `/${editingId}` : ''}`, { method: editingId ? 'PATCH' : 'POST', signal, body: JSON.stringify({ name: conceptNameInput, ...(editingId ? { deprecated_at: deprecated ? selected?.concepts?.find((concept) => concept.id === editingId)?.deprecated_at ?? new Date().toISOString() : null } : { stable_concept_id: conceptStableId, kind: conceptKind }), display_name: displayName || null, parent_concept_id: parentId || null, exclusive_within_parent: exclusive, selectable, metadata: { ...conceptMetadata, aliases: aliases.split(',').map((value) => value.trim()).filter(Boolean) } }) });
			if (!signal.aborted) { conceptNameInput = ''; conceptStableId = ''; displayName = ''; aliases = ''; selectable = true; deprecated = false; conceptMetadata = {}; editingId = null; status = 'Draft concept saved.'; onchanged?.(); }
		} catch (reason) { if (!signal.aborted) error = reason instanceof Error ? reason.message : 'Concept could not be saved.'; }
		finally { if (!signal.aborted) busy = false; }
		if (!signal.aborted) await load(revision.id);
	}
</script>
<section class:embedded class="vocabulary-manager" aria-label="Project vocabulary settings">
	{#if !embedded}<header><div>{#if backHref}<a href={backHref}>← Return to Review</a>{/if}<h1>Project vocabulary</h1><p>Controlled taxonomy and target/image descriptors · {workspace.project?.project_name}</p></div></header>{:else}<h3 class="embedded-title">Project vocabulary</h3>{/if}
	{#if error}<p role="alert" class="error">{error}</p>{/if}{#if status}<p role="status">{status}</p>{/if}
	<div class="workspace"><aside><h2>Revisions</h2>{#each revisions as revision}<button type="button" class:active={selected?.id === revision.id} disabled={busy} onclick={() => void load(revision.id)}>{revision.name}<small>Revision {revision.revision} · {revision.state}</small></button>{:else}<p>No vocabulary yet.</p>{/each}</aside>
	<main>{#if selected}<header><div><h2>{selected.name}</h2><p>Revision {selected.revision} · {selected.state} · {selected.source_key ?? 'Project catalog'}</p></div>{#if mayManage}<button type="button" disabled={busy} onclick={() => void action('fork')}>Create editable revision</button>{#if selected.state === 'draft'}<button type="button" disabled={busy} onclick={() => void action('publish')}>Validate and publish</button>{/if}{/if}</header>
		<label>Find concepts<input type="search" bind:value={search} /></label>
		<div class="concepts"><table><thead><tr><th>Name / concept</th><th>Kind</th><th>Rules</th>{#if mayManage && selected.state === 'draft'}<th>Edit</th>{/if}</tr></thead><tbody>{#each (selected.concepts ?? []).filter((concept) => `${conceptName(concept)} ${concept.stable_concept_id}`.toLocaleLowerCase().includes(search.toLocaleLowerCase())) as concept}<tr><td>{conceptName(concept)}<small>{concept.stable_concept_id}</small></td><td>{concept.kind.replaceAll('_', ' ')}</td><td>{concept.deprecated_at ? 'Deprecated' : concept.exclusive_within_parent ? 'Exclusive within parent' : concept.selectable ? 'Selectable' : 'Group'}</td>{#if mayManage && selected.state === 'draft'}<td><button type="button" disabled={busy} onclick={() => edit(concept)}>Edit</button></td>{/if}</tr>{/each}</tbody></table></div>
		{#if mayManage && selected.state === 'draft'}<form onsubmit={(event) => { event.preventDefault(); void saveConcept(); }}><h3>{editingId ? 'Edit concept' : 'Add concept'}</h3><div class="fields"><label>Name<input required maxlength="200" bind:value={conceptNameInput} /></label><label>Stable concept ID<input required maxlength="200" disabled={Boolean(editingId)} bind:value={conceptStableId} /></label><label>Kind<select aria-label="Kind" disabled={Boolean(editingId)} bind:value={conceptKind}><option value="taxonomy">Taxonomy label</option><option value="target_tag">Target descriptor</option><option value="image_tag">Image descriptor</option></select></label><label>Parent<select aria-label="Parent" bind:value={parentId}><option value="">Root</option>{#each (selected.concepts ?? []).filter((concept) => concept.kind === conceptKind && concept.id !== editingId) as concept}<option value={concept.id}>{conceptName(concept)}</option>{/each}</select></label></div><div class="fields"><label>Display name<input maxlength="200" bind:value={displayName} /></label><label>Aliases (comma separated)<input bind:value={aliases} /></label></div><label class="check"><input type="checkbox" bind:checked={selectable} /> Selectable term</label>{#if editingId}<label class="check"><input type="checkbox" bind:checked={deprecated} /> Deprecate in this revision</label>{/if}<label class="check"><input type="checkbox" bind:checked={exclusive} /> Mutually exclusive within parent</label><button disabled={busy} type="submit">Save draft concept</button></form>{/if}
	{:else}<p>Choose a revision or start a project vocabulary.</p>{/if}
	{#if mayManage}<form onsubmit={(event) => { event.preventDefault(); void create(); }}><h2>Start a vocabulary</h2><div class="fields"><label>Name<input required maxlength="200" bind:value={name} /></label><label>Source<select aria-label="Source" bind:value={mode}><option value="builtin">Built-in catalog</option><option value="custom">Empty project catalog</option><option value="import">Import JSON catalog</option></select></label></div>{#if mode === 'import'}<label>Concepts JSON<textarea required bind:value={importText} placeholder={'[{"stable_concept_id":"image:blurred","kind":"image_tag","name":"Blurred"}]'}></textarea></label>{/if}<button type="submit" disabled={busy}>Create vocabulary draft</button></form>{/if}</main></div>
</section>
<style>
	.vocabulary-manager { display: flex; flex-direction: column; height: 100%; min-height: 0; color: var(--wb-text); background: var(--wb-surface); }header { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: .5rem; padding: .75rem; border-bottom: 1px solid var(--wb-divider); }h1 { font-size: var(--wb-font-heading); }h2,h3 { font-size: var(--wb-font-small); }h1,h2,h3,p { margin: .25rem 0; }p,small { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }.workspace { display: grid; grid-template-columns: minmax(180px, 240px) minmax(0, 1fr); min-height: 0; flex: 1; }aside { padding: .75rem; overflow: auto; border-right: 1px solid var(--wb-divider); }aside button { display: block; width: 100%; text-align: left; margin: .3rem 0; }small { display: block; }main { overflow: auto; min-width: 0; padding: .75rem; }main header { padding: .35rem 0 .6rem; }.active { background: var(--wb-accent-soft); color: var(--wb-accent-strong); }.concepts { max-height: 45vh; overflow: auto; }table { width: 100%; border-collapse: collapse; font-size: var(--wb-font-small); }th,td { text-align: left; border-bottom: 1px solid var(--wb-divider); padding: .4rem; }form { border-top: 1px solid var(--wb-divider); margin-top: .75rem; padding-top: .6rem; }.fields { display: grid; grid-template-columns: repeat(auto-fit,minmax(160px,1fr)); gap: .5rem; }label { display: grid; gap: .25rem; font-size: var(--wb-font-caption); margin: .4rem 0; }input,select,textarea { width: 100%; min-width: 0; }textarea { min-height: 8rem; }.check { display: flex; align-items: center; }.check input { width: auto; }.error { color: var(--wb-bad); }.embedded { background: transparent; }.embedded-title { padding: .7rem .75rem 0; }@media(max-width:700px) { .workspace { grid-template-columns: minmax(0,1fr); overflow: auto; }aside { max-height: 10rem; border-bottom: 1px solid var(--wb-divider); }main { overflow: visible; } }
</style>
