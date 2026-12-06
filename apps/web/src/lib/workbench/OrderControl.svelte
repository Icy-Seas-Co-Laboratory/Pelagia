<script lang="ts">
	let { options, sort, direction, onchange }: {
		options: { id: string; label: string }[]; sort: string; direction: 'asc' | 'desc';
		onchange: (sort: string, direction: 'asc' | 'desc') => void;
	} = $props();
	const id = $props.id();
	let anchor = $state<HTMLButtonElement>(), menu = $state<HTMLDivElement>();
	let position = $state({ left: 0, top: 0 });
	const label = $derived(options.find((option) => option.id === sort)?.label ?? 'Recorded');
	function positionMenu(): void {
		const bounds = anchor?.getBoundingClientRect();
		if (bounds) position = { left: Math.max(8, Math.min(bounds.left, window.innerWidth - 232)), top: Math.min(bounds.bottom + 4, window.innerHeight - 220) };
	}
</script>
<div class="ordering">
	<button type="button" bind:this={anchor} popovertarget={id} title="Order this view" aria-label="Order view">↕ {label}</button>
	<button type="button" aria-label={`Order ${direction === 'asc' ? 'descending' : 'ascending'}`} onclick={() => onchange(sort, direction === 'asc' ? 'desc' : 'asc')}>{direction === 'asc' ? '↑' : '↓'}</button>
</div>
<div bind:this={menu} id={id} popover="auto" class="order-menu" role="group" aria-label="View order" onbeforetoggle={positionMenu} style:left={`${position.left}px`} style:top={`${position.top}px`}>
	{#each options as option (option.id)}<button type="button" aria-pressed={sort === option.id} onclick={() => { onchange(option.id, direction); menu?.hidePopover(); }}>{option.label}</button>{/each}
</div>
<style>
	.ordering{display:flex;gap:.25rem;align-items:center}.ordering button{min-height:var(--wb-control-compact);padding:.2rem .5rem;background:var(--wb-surface);color:var(--wb-text);border-color:var(--wb-divider-strong)}.order-menu{position:fixed;margin:0;inset:auto;width:14rem;max-height:min(28rem,65dvh);overflow:auto;padding:.3rem;border:1px solid var(--wb-divider-strong);border-radius:var(--wb-radius-overlay);color:var(--wb-text);background:var(--wb-surface-raised)}.order-menu:popover-open{display:grid;gap:.15rem}.order-menu button{text-align:left;padding:.3rem .5rem;background:var(--wb-surface);color:var(--wb-text);border:1px solid transparent}.order-menu button[aria-pressed=true]{background:var(--wb-accent-soft);color:var(--wb-accent-strong);border-color:var(--wb-accent)}
</style>
