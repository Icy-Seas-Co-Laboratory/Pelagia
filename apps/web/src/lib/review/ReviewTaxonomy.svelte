<script lang="ts">
	export type TaxonomyLabel = {
		id: string;
		name: string;
		display_name?: string | null;
		stable_concept_id?: string | null;
		searchText?: string;
		parent_label_id?: string | null;
		deprecated_at?: string | null;
	};

	type TaxonomyRow = {
		label: TaxonomyLabel;
		depth: number;
		hasChildren: boolean;
	};

	let {
		labels,
		activeId = null,
		onfilter,
		onpick,
		facets = [],
		countStatus = 'exact',
	}: {
		labels: TaxonomyLabel[];
		activeId?: string | null;
		onfilter: (id: string) => void;
		onpick?: (id: string) => void;
		facets?: { label_id: string; verified_count: number; unverified_count: number; ml_count: number }[];
		countStatus?: string;
	} = $props();

	let search = $state('');
	let expanded = $state<ReadonlySet<string>>(new Set());

	function labelName(label: TaxonomyLabel): string {
		return label.display_name?.trim() || label.name;
	}

	function sorted(items: TaxonomyLabel[]): TaxonomyLabel[] {
		return [...items].sort((a, b) => labelName(a).localeCompare(labelName(b), undefined, { sensitivity: 'base' }));
	}

	function isUsableParent(label: TaxonomyLabel, byId: Map<string, TaxonomyLabel>): boolean {
		let parentId = label.parent_label_id;
		if (!parentId || parentId === label.id || !byId.has(parentId)) return false;

		const seen = new Set([label.id]);
		while (parentId) {
			if (seen.has(parentId)) return false;
			seen.add(parentId);
			parentId = byId.get(parentId)?.parent_label_id ?? null;
		}
		return true;
	}

	function buildRows(source: TaxonomyLabel[]): TaxonomyRow[] {
		// A project may contain old orphaned labels or a malformed parent cycle. Treat
		// those records as roots so every label stays available to the reviewer.
		const byId = new Map<string, TaxonomyLabel>();
		for (const label of source) {
			if (!byId.has(label.id)) byId.set(label.id, label);
		}

		const children = new Map<string, TaxonomyLabel[]>();
		const roots: TaxonomyLabel[] = [];
		for (const label of byId.values()) {
			if (!isUsableParent(label, byId)) {
				roots.push(label);
				continue;
			}
			const parentId = label.parent_label_id!;
			const siblings = children.get(parentId) ?? [];
			siblings.push(label);
			children.set(parentId, siblings);
		}
		// Keep an active descendant in view even when its ancestors were collapsed.
		const visibleExpansion = new Set(expanded);
		let ancestorId = activeId;
		while (ancestorId && byId.has(ancestorId)) {
			const current = byId.get(ancestorId)!;
			if (!isUsableParent(current, byId)) break;
			const parentId = current.parent_label_id!;
			visibleExpansion.add(parentId);
			ancestorId = parentId;
		}

		const rows: TaxonomyRow[] = [];
		function visit(label: TaxonomyLabel, depth: number): void {
			const descendants = sorted(children.get(label.id) ?? []);
			rows.push({ label, depth, hasChildren: descendants.length > 0 });
			if (!visibleExpansion.has(label.id)) return;
			for (const child of descendants) visit(child, depth + 1);
		}
		for (const root of sorted(roots)) visit(root, 1);
		return rows;
	}

	let rows = $derived(buildRows(search.trim() ? labels.filter((label) => `${labelName(label)} ${label.name} ${label.stable_concept_id ?? ''} ${label.searchText ?? ''}`.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase())) : labels));

	function toggle(labelId: string): void {
		const next = new Set(expanded);
		if (next.has(labelId)) next.delete(labelId);
		else next.add(labelId);
		expanded = next;
	}
</script>

<section class="taxonomy" aria-labelledby="taxonomy-heading">
	<header>
		<div>
			<h3 id="taxonomy-heading">Taxonomy</h3>
		</div>
		{#if activeId}
			<button class="clear" type="button" onclick={() => onfilter('')}>Clear</button>
		{/if}
	</header>

	<label class="taxonomy-search">Find label<input type="search" aria-label="Search taxonomy" bind:value={search} /></label>
	<div class="count-key" title={countStatus === 'exact' ? 'Verified / unverified human labels / ML predictions' : 'Counts are lower bounds'}><span>Label</span><span>V</span><span>U</span><span>ML</span><span></span></div>
	<button class:active={!activeId} class="all-labels" type="button" aria-pressed={!activeId} onclick={() => onfilter('')}>All labels</button>

	{#if rows.length}
		<ul class="tree" role="tree" aria-label="Project label taxonomy">
			{#each rows as row (row.label.id)}
				{@const active = activeId === row.label.id}
				{@const counts = facets.find((facet) => facet.label_id === row.label.id) ?? { verified_count: 0, unverified_count: 0, ml_count: 0 }}
				{@const isExpanded = expanded.has(row.label.id)}
				<li role="treeitem" aria-level={row.depth} aria-selected={active} aria-expanded={row.hasChildren ? isExpanded : undefined}>
					<div class:active class:deprecated={Boolean(row.label.deprecated_at)} class="label-row" style={`--depth: ${row.depth - 1}`}>
						{#if row.hasChildren}
							<button class="disclosure" type="button" aria-label={`${isExpanded ? 'Collapse' : 'Expand'} ${labelName(row.label)}`} aria-expanded={isExpanded} onclick={() => toggle(row.label.id)}>
								<span aria-hidden="true">{isExpanded ? '▾' : '▸'}</span>
							</button>
						{:else}
							<span class="disclosure-spacer" aria-hidden="true"></span>
						{/if}
						<button class="label" type="button" aria-current={active ? 'true' : undefined} onclick={() => onfilter(row.label.id)} title={row.label.name}>
							<span>{labelName(row.label)}</span>
							{#if row.label.stable_concept_id}<small title={`Standard concept: ${row.label.stable_concept_id}`}>{row.label.stable_concept_id}</small>{/if}
						</button>
						{#each [['Verified', counts.verified_count], ['Unverified', counts.unverified_count], ['ML', counts.ml_count]] as [label, value]}<span class="label-counts" title={`${label}: ${value}${countStatus === 'exact' ? '' : '+'}`}>{Number(value).toLocaleString(undefined, { notation: 'compact', maximumFractionDigits: 1 })}{countStatus === 'exact' ? '' : '+'}</span>{/each}
						{#if onpick && !row.label.deprecated_at}
							<button class="pick" type="button" onclick={() => onpick?.(row.label.id)} aria-label={`Use ${labelName(row.label)} for the pending annotation`}>+</button>
						{/if}
					</div>
				</li>
			{/each}
		</ul>
	{:else}
		<p class="empty">No project labels have been created.</p>
	{/if}
</section>

<style>
	.taxonomy-search { display: grid; gap: .2rem; margin: .35rem .45rem; font-size: var(--wb-font-caption); }.taxonomy-search input { min-width: 0; width: 100%; }.count-key { display: grid; grid-template-columns: minmax(0, 1fr) repeat(3, 2rem) 1.2rem; text-align: right; margin: .2rem .45rem; font-size: var(--wb-font-caption); color: var(--wb-text-secondary); }.count-key > span:first-child { text-align: left; }.label-counts { text-align: right; font-variant-numeric: tabular-nums; font-size: var(--wb-font-caption); color: var(--wb-text-secondary); }
	.taxonomy { display: flex; flex-direction: column; min-width: 0; width: 270px; max-width: 100%; min-height: 0; background: var(--wb-surface); border-right: 1px solid var(--wb-divider); color: var(--wb-text); }
	header { display: flex; align-items: start; justify-content: space-between; gap: .5rem; padding: .6rem .7rem .45rem; border-bottom: 1px solid var(--wb-divider); }
	h3 { margin: 0; font-size: var(--wb-font-heading); }
	.clear, .pick { border: 0; background: transparent; color: var(--wb-accent-strong); font-size: var(--wb-font-caption); font-weight: 700; }
	.clear { padding: .18rem .1rem; }
	.all-labels { margin: .4rem .45rem; padding: .32rem .45rem; border: 1px solid transparent; border-radius: .18rem; background: transparent; color: var(--wb-text-secondary); font: inherit; font-size: var(--wb-font-caption); font-weight: 700; text-align: left; }
	.all-labels:hover, .all-labels.active { border-color: var(--wb-divider-strong); background: var(--wb-accent-soft); color: var(--wb-accent-strong); }
	.tree { flex: 1; min-height: 0; margin: 0; padding: 0 .25rem .45rem; overflow: auto; list-style: none; }
	.tree li { margin: 0; padding: 0; }
	.label-row { display: grid; grid-template-columns: 1.1rem minmax(0, 1fr) repeat(3, 2rem) 1.2rem; align-items: center; min-height: 1.85rem; padding-left: calc(var(--depth) * .72rem); border-radius: .18rem; }
	.label-row:hover { background: var(--wb-surface-subtle); }
	.label-row.active { background: var(--wb-accent-soft); box-shadow: inset 2px 0 0 var(--wb-accent); }
	.label-row.deprecated .label { color: var(--wb-text-secondary); text-decoration: line-through; }
	.disclosure, .disclosure-spacer { display: grid; place-items: center; width: 1.3rem; height: 1.3rem; }
	.disclosure { padding: 0; border: 0; border-radius: .15rem; background: transparent; color: var(--wb-text-secondary); font-size: .8rem; }
	.disclosure:hover { background: var(--wb-surface-raised); color: var(--wb-text); }
	.label { display: grid; min-width: 0; padding: .2rem .2rem .2rem 0; border: 0; background: transparent; color: var(--wb-text); font: inherit; font-size: var(--wb-font-caption); text-align: left; }
	.label > span, .label small { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
	.label small { color: var(--wb-text-muted); font-size: .68rem; line-height: 1.05; }
	.label:hover, .label[aria-current='true'] { color: var(--wb-accent-strong); }
	.pick { min-height: 1.4rem; align-self: center; margin-right: .25rem; padding: .2rem; opacity: .7; }
	.label-row:hover .pick, .pick:focus-visible { opacity: 1; }
	button:focus-visible { outline: 2px solid var(--wb-accent); outline-offset: 1px; }
	.empty { margin: .7rem; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }
</style>
