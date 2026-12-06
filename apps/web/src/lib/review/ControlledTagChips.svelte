<script lang="ts">
	import { PelagiaApiError, type PelagiaClient } from '@pelagia/api-client';
	import { conceptName, type VocabularyConcept } from './vocabulary';
	type DescriptorKind = 'target_tag' | 'image_tag';
	export type Tag = { id: string; concept_id: string; stable_concept_id?: string; kind: DescriptorKind; name: string; display_name?: string | null };
	type Pending = { kind: DescriptorKind; names?: string[]; conceptIds?: string[]; remove?: Tag; restore?: string[] };
	let { client, signal, observationId, concepts, editable = false, settingsHref, onchanged, onconcepts }: { client: PelagiaClient | null; signal: AbortSignal; observationId: string; concepts: VocabularyConcept[]; editable?: boolean; settingsHref: string; onchanged?: (tags: Tag[]) => void; onconcepts?: (concepts: VocabularyConcept[]) => void } = $props();
	const pickerId = $props.id();
	let tags = $state<Tag[]>([]), drafts = $state<Record<DescriptorKind, string>>({ target_tag: '', image_tag: '' });
	let loading = $state(false), busy = $state(false), error = $state(''), activeKind = $state<DescriptorKind | null>(null), highlighted = $state<Record<DescriptorKind, number>>({ target_tag: -1, image_tag: -1 });
	let request: AbortController | null = null, queue: Pending[] = [];
	$effect(() => {
		const id = observationId, source = client, abort = new AbortController(), combined = AbortSignal.any([signal, abort.signal]);
		request?.abort(); request = null; queue = []; tags = []; drafts = { target_tag: '', image_tag: '' }; highlighted = { target_tag: -1, image_tag: -1 }; error = ''; busy = false; loading = Boolean(source); activeKind = null;
		if (source) void source.request<{ tags: Tag[] }>(`/v2/observations/${encodeURIComponent(id)}/tags`, { signal: combined }).then((result) => { if (!combined.aborted && source === client && id === observationId) tags = result.tags; }).catch((reason: unknown) => { if (!combined.aborted && source === client && id === observationId) error = reason instanceof Error ? reason.message : 'Tags unavailable.'; }).finally(() => { if (!combined.aborted && source === client && id === observationId) loading = false; });
		return () => abort.abort();
	});
	function options(kind: DescriptorKind, text = ''): VocabularyConcept[] { const needle = text.trim().toLocaleLowerCase(); return concepts.filter((concept) => { const aliases = Array.isArray(concept.metadata?.aliases) ? concept.metadata.aliases.filter((value): value is string => typeof value === 'string') : []; const searchable = [conceptName(concept), concept.name, concept.stable_concept_id, ...aliases].join(' ').toLocaleLowerCase(); return concept.kind === kind && concept.selectable && !concept.deprecated_at && !tags.some((tag) => tag.concept_id === concept.id || (tag.stable_concept_id === concept.stable_concept_id && tag.kind === concept.kind)) && searchable.includes(needle); }).slice(0, 30); }
	function enqueue(item: Pending): void { if (!editable || loading) return; queue = [...queue, item]; if (!busy) void drain(); }
	async function drain(): Promise<void> {
		if (busy) return; busy = true;
		while (queue.length) {
			const item = queue[0], source = client, observation = observationId; if (!source) break;
			const abort = new AbortController(); request = abort; const combined = AbortSignal.any([signal, abort.signal]);
			try {
				const result: { tags: Tag[]; concepts?: VocabularyConcept[] } = item.remove || item.conceptIds
					? await source.request<{ tags: Tag[] }>(`/v2/observations/${encodeURIComponent(observation)}/tags`, { method: 'PUT', signal: combined, body: JSON.stringify({ action: item.remove ? 'remove' : 'add', concept_ids: item.remove ? [item.remove.concept_id] : item.conceptIds, expected_assertion_ids: tags.map((tag) => tag.id) }) })
					: await source.request<{ tags: Tag[]; concepts?: VocabularyConcept[] }>(`/v2/observations/${encodeURIComponent(observation)}/descriptors`, { method: 'POST', signal: combined, body: JSON.stringify({ kind: item.kind, names: item.names, expected_assertion_ids: tags.map((tag) => tag.id) }) });
				if (combined.aborted || source !== client || observation !== observationId) return;
				tags = result.tags; if (result.concepts) onconcepts?.(result.concepts); onchanged?.(result.tags); queue = queue.slice(1);
			} catch (reason) {
				if (!combined.aborted && source === client && observation === observationId) {
					if (reason instanceof PelagiaApiError && reason.status === 409) {
						for (const pending of queue) if (pending.restore?.length) drafts[pending.kind] = [...pending.restore, drafts[pending.kind]].filter(Boolean).join(', ');
						queue = []; error = 'Descriptors changed; review chips and retry.';
						const latest = await source.request<{ tags: Tag[] }>(`/v2/observations/${encodeURIComponent(observation)}/tags`, { signal: combined }).catch(() => null);
						if (!combined.aborted && source === client && observation === observationId && latest) tags = latest.tags;
					} else { if (item.restore?.length) drafts[item.kind] = [...item.restore, drafts[item.kind]].filter(Boolean).join(', '); error = reason instanceof Error ? reason.message : 'Descriptors could not be saved.'; queue = queue.slice(1); }
				}
				else return;
			} finally { if (request === abort) request = null; }
		}
		busy = false;
	}
	function commit(kind: DescriptorKind, includeTrailing: boolean): void {
		const pieces = (drafts[kind] ?? '').split(','), trailing = pieces.pop() ?? '', names = (includeTrailing ? [...pieces, trailing] : pieces).map((value) => value.trim()).filter(Boolean), remaining = includeTrailing ? '' : trailing;
		if (!names.length) return; drafts[kind] = remaining; enqueue({ kind, names, restore: names });
	}
	function input(event: Event, kind: DescriptorKind): void { drafts[kind] = (event.currentTarget as HTMLInputElement).value; activeKind = kind; highlighted[kind] = -1; }
	function keydown(event: KeyboardEvent, kind: DescriptorKind): void { const candidates = options(kind, drafts[kind]); if (event.key === 'ArrowDown' || event.key === 'ArrowUp') { event.preventDefault(); highlighted[kind] = candidates.length ? (highlighted[kind] + (event.key === 'ArrowDown' ? 1 : highlighted[kind] < 0 ? 0 : -1) + candidates.length) % candidates.length : -1; return; } if (event.key === 'Enter' && highlighted[kind] >= 0 && candidates[highlighted[kind]]) { event.preventDefault(); const concept = candidates[highlighted[kind]]; enqueue({ kind, conceptIds: [concept.id], restore: [conceptName(concept)] }); drafts[kind] = ''; highlighted[kind] = -1; return; } if (event.key === 'Enter') { event.preventDefault(); commit(kind, true); } else if (event.key === ',') { event.preventDefault(); commit(kind, true); } else if (event.key === 'Escape') activeKind = null; }
</script>
<section class="descriptor-tags" aria-label="Controlled descriptor tags"><header><h3>Descriptors</h3><a href={settingsHref}>Vocabulary</a></header>
	{#each [['target_tag', 'Target'], ['image_tag', 'Image']] as [rawKind, title]}{@const kind = rawKind as DescriptorKind}<div class="tag-group"><strong>{title}</strong><div class="chips">{#each tags.filter((tag) => tag.kind === kind) as tag (tag.id)}<button class="chosen" type="button" aria-label={`Remove ${tag.display_name || tag.name}`} disabled={!editable || loading} onclick={() => enqueue({ kind, remove: tag })}>{tag.display_name || tag.name} ×</button>{/each}</div>{#if editable}<div class="picker"><input aria-label={`${title} descriptors`} value={drafts[kind]} role="combobox" aria-autocomplete="list" aria-expanded={activeKind === kind} aria-activedescendant={highlighted[kind] >= 0 ? `${pickerId}-${kind}-${highlighted[kind]}` : undefined} aria-controls={`${pickerId}-${kind}`} onfocus={() => { activeKind = kind; highlighted[kind] = -1; }} onblur={() => window.setTimeout(() => { if (activeKind === kind) activeKind = null; }, 120)} oninput={(event) => input(event, kind)} onkeydown={(event) => keydown(event, kind)} onpaste={() => window.setTimeout(() => commit(kind, true))} placeholder="Type or paste descriptors" disabled={loading} />{#if activeKind === kind}<div id={`${pickerId}-${kind}`} role="listbox" aria-label={`${title} descriptor options`}>{#each options(kind, drafts[kind]) as concept, index (concept.id)}<button id={`${pickerId}-${kind}-${index}`} type="button" role="option" aria-selected={highlighted[kind] === index} onclick={() => { enqueue({ kind, conceptIds: [concept.id], restore: [conceptName(concept)] }); drafts[kind] = ''; }} disabled={loading}>{conceptName(concept)}</button>{:else}<p>No matching controlled descriptors. Type a project term or <a href={settingsHref}>manage vocabulary</a>.</p>{/each}</div>{/if}</div>{/if}</div>{/each}
	{#if error}<p role="alert">{error}</p>{/if}
</section>
<style>.descriptor-tags{display:grid;gap:.45rem;border-top:1px solid var(--wb-divider);margin-top:.75rem;padding-top:.65rem;font-size:var(--wb-font-caption)}header{display:flex;justify-content:space-between}h3,p{margin:0}h3{font-size:var(--wb-font-small)}.tag-group strong{display:block;margin-bottom:.25rem}.chips{display:flex;flex-wrap:wrap;gap:.25rem}.chips:empty{display:none}button{min-height:28px;padding:.15rem .4rem;border:1px solid var(--wb-divider-strong);border-radius:4px;color:var(--wb-text-secondary);background:var(--wb-surface)}button.chosen{color:var(--wb-accent-strong);background:var(--wb-accent-soft);border-color:var(--wb-accent)}.picker{position:relative;margin-top:.3rem}.picker input{width:100%;min-width:0}.picker [role=listbox]{position:absolute;z-index:3;left:0;right:0;display:grid;gap:.2rem;max-height:10rem;overflow:auto;padding:.3rem;border:1px solid var(--wb-divider-strong);background:var(--wb-surface-raised)}.picker [role=option]{text-align:left}p{color:var(--wb-text-secondary)}</style>
