<script lang="ts">
	let {
		label,
		column,
		sort,
		direction,
		onsort,
	}: {
		label: string;
		column: string;
		sort: string;
		direction: 'asc' | 'desc';
		onsort: (column: string) => void;
	} = $props();

	const active = $derived(sort === column);
</script>

<button
	class="table-sort-button"
	type="button"
	aria-label={`${label}; ${active ? `sorted ${direction === 'asc' ? 'ascending' : 'descending'}. Activate to sort ${direction === 'asc' ? 'descending' : 'ascending'}` : 'activate to sort ascending'}`}
	onclick={() => onsort(column)}
>
	<span>{label}</span>{#if active}<span class="indicator" aria-hidden="true">{direction === 'asc' ? '↑' : '↓'}</span>{/if}
</button>

<style>
	.table-sort-button { min-height: 0; padding: 0; border: 0; color: inherit; background: transparent; font: inherit; font-weight: 700; text-align: inherit; }
	.table-sort-button:hover { color: var(--wb-accent-strong); }
	.indicator { margin-left: .25rem; color: var(--wb-accent-strong); }
</style>
