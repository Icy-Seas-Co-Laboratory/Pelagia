<script lang="ts">
	import type { PelagiaClient, Schema } from '@pelagia/api-client';

	let { client, signal, view, presetRevisionId = '', refreshKey = 0 }: {
		client: PelagiaClient | null;
		signal: AbortSignal;
		view: 'collection' | 'project';
		presetRevisionId?: string;
		refreshKey?: number;
	} = $props();

	const columns = [
		['preprocessing', 'Preprocess'], ['segmentation', 'Segment'],
		['roi_refinement', 'Refine ROIs'], ['ml_evidence', 'ML evidence'],
	] as const;
	type Counts = Schema['ProcessingSummary'];
	type Collection = Schema['ProcessingSummaryCollection'];
	type Comparison = Schema['ProcessingSummaryComparison'];
	type Page = Schema['ProcessingSummaryPage'];

	let summary = $state<{ project: Counts; collections: Collection[]; comparison: Comparison } | null>(null);
	let assessed = $state(0), refresh = $state(0), loading = $state(false), error = $state('');
	let showProjectTotals = $state(false);
	let totals = $state<Schema['DashboardProjectTotals'] | null>(null);
	let totalsLoading = $state(false), totalsError = $state('');
	const number = new Intl.NumberFormat();
	function emptyCounts(): Counts {
		return { asset_count: 0, ready_count: 0, stages: { preprocessing: 0, segmentation: 0, roi_refinement: 0, ml_evidence: 0 } };
	}
	function accumulate(total: Counts, page: Counts): void {
		total.asset_count += page.asset_count;
		total.ready_count += page.ready_count;
		for (const [stage] of columns) total.stages[stage] += page.stages[stage];
	}
	function fraction(completed: number, total: number): string {
		return `${number.format(completed)} / ${number.format(total)}`;
	}
	function comparisonLabel(comparison: Comparison): string {
		if (comparison.source === 'recorded_production') return 'Recorded Production results';
		if (comparison.source === 'explicit_revision') return 'Compared with selected preset revision';
		return `Production target · ${comparison.preset_name ?? 'Preset'} v${comparison.preset_revision_number ?? '—'}`;
	}

	$effect(() => {
		if (view === 'project') showProjectTotals = true;
	});
	$effect(() => {
		const source = client;
		refresh;
		if (!showProjectTotals || !source) return;
		const controller = new AbortController();
		const combined = AbortSignal.any([signal, controller.signal]);
		totals = null;
		totalsLoading = true;
		totalsError = '';
		void source.request<Schema['DashboardProjectTotals']>('/v2/dashboard/project-totals', { signal: combined, cache: 'no-store' })
			.then((result) => { if (!combined.aborted) totals = result; })
			.catch((reason) => { if (!combined.aborted) totalsError = reason instanceof Error ? reason.message : 'Project totals are unavailable.'; })
			.finally(() => { if (!combined.aborted) totalsLoading = false; });
		return () => controller.abort();
	});

	$effect(() => {
		const source = client, revision = presetRevisionId;
		refresh; refreshKey;
		summary = null;
		assessed = 0;
		error = '';
		loading = Boolean(source);
		if (!source) return;
		const controller = new AbortController();
		const combined = AbortSignal.any([signal, controller.signal]);
		async function load(api: PelagiaClient): Promise<void> {
			const total = emptyCounts();
			const collections = new Map<string, Collection>();
			let cursor: string | null = null;
			let comparison: Comparison | null = null;
			try {
				do {
					const params = new URLSearchParams();
					if (revision) params.set('preset_revision_id', revision);
					if (cursor) params.set('cursor', cursor);
					const page: Page = await api.request<Page>(`/v2/dashboard/processing-summary${params.size ? `?${params}` : ''}`, { signal: combined, cache: 'no-store' });
					if (combined.aborted) return;
					accumulate(total, page.project);
					for (const group of page.collections) {
						const sum = collections.get(group.name) ?? { name: group.name, ...emptyCounts() };
						accumulate(sum, group);
						collections.set(group.name, sum);
					}
					comparison = page.comparison;
					assessed = total.asset_count;
					cursor = page.next_cursor ?? null;
				} while (cursor);
				if (comparison) summary = { project: total, collections: [...collections.values()].sort((a, b) => a.name.localeCompare(b.name)), comparison };
			} catch (reason) {
				if (!combined.aborted) error = reason instanceof Error ? reason.message : 'Processing summary unavailable.';
			} finally {
				if (!combined.aborted) loading = false;
			}
		}
		void load(source);
		return () => controller.abort();
	});
</script>

<section class="summary" aria-label={view === 'project' ? 'Project processing summary' : 'Collection processing summary'}>
	<header>
		<div>{#if summary}<p>{comparisonLabel(summary.comparison)}</p>{/if}</div>
		<button type="button" disabled={loading || totalsLoading} onclick={() => refresh++}>Refresh totals</button>
	</header>
	{#if view === 'project'}
		{#if totals}
			<dl class="metrics" aria-label="Project totals">
				<div><dt>Registered source frames</dt><dd>{number.format(totals.source_frame_count)}</dd></div>
				<div><dt>Production ROIs</dt><dd>{number.format(totals.production_roi_count)}</dd></div>
			</dl>
		{:else if totalsLoading}
			<p role="status">Counting source frames and Production ROIs…</p>
		{:else if totalsError}
			<p class="error" role="alert">Project totals could not be loaded. {totalsError}</p>
		{/if}
	{/if}
	{#if loading}
		<p role="status">Checking project assets…{assessed ? ` ${number.format(assessed)} assessed.` : ''}</p>
	{:else if error}
		<p class="error" role="alert">{error}</p>
	{:else if summary && view === 'project'}
		{@const project = summary.project}
		<dl class="metrics">
			<div><dt>Registered assets</dt><dd>{number.format(project.asset_count)}</dd></div>
			{#each columns as [stage, label]}
				<div><dt>{label}</dt><dd>{fraction(project.stages[stage], project.asset_count)}</dd></div>
			{/each}
			<div><dt>Ready for Review</dt><dd>{fraction(project.ready_count, project.asset_count)}</dd></div>
		</dl>
	{:else if summary?.collections.length}
		<div class="table-scroll">
			<table aria-label="Processing steps by collection">
				<thead><tr><th scope="col">Collection</th><th scope="col" title="Assets assigned to multiple collections count in each collection.">Assets</th>{#each columns as [, label]}<th scope="col">{label}</th>{/each}<th scope="col">Ready for Review</th></tr></thead>
				<tbody>
					{#each summary.collections as group (group.name)}
						<tr><th scope="row">{group.name}</th><td>{number.format(group.asset_count)}</td>{#each columns as [stage]}<td>{fraction(group.stages[stage], group.asset_count)}</td>{/each}<td>{fraction(group.ready_count, group.asset_count)}</td></tr>
					{/each}
				</tbody>
			</table>
		</div>
	{:else if summary}
		<p>No collections with registered assets.</p>
	{/if}
</section>

<style>
	.summary { min-width: 0; padding: .7rem; display: flex; flex-direction: column; gap: .65rem; }
	header { display: flex; flex-wrap: wrap; justify-content: space-between; gap: .35rem .65rem; align-items: center; font-size: var(--wb-font-caption); color: var(--wb-text-secondary); }
	p, dl, dd { margin: 0; }
	button { min-height: var(--wb-control-compact); }
	.error { color: var(--wb-bad); }
	.metrics { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 9rem), 1fr)); gap: .5rem; }
	.metrics div { min-width: 0; border-top: 1px solid var(--wb-divider); padding: .45rem .1rem; }
	dt { font-size: var(--wb-font-caption); color: var(--wb-text-secondary); }
	dd { font-size: var(--wb-font-title); font-weight: 700; font-variant-numeric: tabular-nums; }
	.table-scroll { max-width: 100%; overflow: auto; }
	table { width: 100%; border-collapse: collapse; font-size: var(--wb-font-caption); }
	th, td { text-align: left; padding: .45rem .55rem; border-bottom: 1px solid var(--wb-divider); }
	thead { background: var(--wb-surface); }
	th[scope=row] { min-width: 8rem; max-width: 16rem; overflow-wrap: anywhere; }
	td { white-space: nowrap; font-variant-numeric: tabular-nums; }
</style>
