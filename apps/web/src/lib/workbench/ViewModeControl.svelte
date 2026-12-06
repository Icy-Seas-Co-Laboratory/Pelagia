<script lang="ts">
	type ViewMode = 'list' | 'thumbnail' | 'filmstrip';

	let {
		value = $bindable<ViewMode>(),
		label = 'View',
		thumbnailLabel = 'Thumbnails',
		onchange,
	}: {
		value: ViewMode;
		label?: string;
		thumbnailLabel?: string;
		onchange?: (value: ViewMode) => void;
	} = $props();

	function selectMode(event: Event): void {
		const next = (event.currentTarget as HTMLSelectElement).value as ViewMode;
		value = next;
		onchange?.(next);
	}
</script>

<label class="view-mode-control">
	<span>{label}</span>
	<select aria-label={label} value={value} onchange={selectMode}>
		<option value="list">List</option>
		<option value="thumbnail">{thumbnailLabel}</option>
		<option value="filmstrip">Filmstrip</option>
	</select>
</label>

<style>
	.view-mode-control { display: inline-flex; align-items: center; gap: .25rem; color: var(--wb-text); font-size: var(--wb-font-caption); font-weight: 700; }
	select { min-height: var(--wb-control-compact); max-width: 13rem; padding: .12rem .3rem; color: var(--wb-text); background: var(--wb-surface); border: 1px solid var(--wb-divider-strong); border-radius: 4px; font: inherit; }
</style>
