<script lang="ts">
	let { label, value, min, max, direction, onresize, oncommit }: {
		label: string;
		value: number;
		min: number;
		max: number;
		direction: 1 | -1;
		onresize: (value: number) => void;
		oncommit: () => void;
	} = $props();

	let drag: { pointerId: number; startX: number; width: number } | null = null;
	let dragging = $state(false);

	function resize(next: number): void {
		onresize(Math.round(Math.min(max, Math.max(min, next))));
	}

	function start(event: PointerEvent): void {
		if (event.button !== 0 || drag) return;
		const handle = event.currentTarget as HTMLElement;
		handle.focus({ preventScroll: true });
		handle.setPointerCapture(event.pointerId);
		drag = { pointerId: event.pointerId, startX: event.clientX, width: value };
		dragging = true;
		event.preventDefault();
	}

	function move(event: PointerEvent): void {
		if (drag?.pointerId === event.pointerId) resize(drag.width + (event.clientX - drag.startX) * direction);
	}

	function end(event: PointerEvent): void {
		if (drag?.pointerId !== event.pointerId) return;
		drag = null;
		dragging = false;
		oncommit();
	}

	function keydown(event: KeyboardEvent): void {
		if (event.key === 'Home') resize(min);
		else if (event.key === 'End') resize(max);
		else if (event.key === 'ArrowLeft') resize(value - 16 * direction);
		else if (event.key === 'ArrowRight') resize(value + 16 * direction);
		else return;
		event.preventDefault();
		oncommit();
	}
</script>

<!-- Interactive separator per the ARIA window splitter pattern. -->
<!-- svelte-ignore a11y_no_noninteractive_tabindex a11y_no_noninteractive_element_interactions -->
<div class:dragging role="separator" tabindex="0" aria-label={label} aria-orientation="vertical"
	aria-valuemin={min} aria-valuemax={max} aria-valuenow={value} aria-valuetext={`${value} pixels`}
	onpointerdown={start} onpointermove={move} onpointerup={end} onpointercancel={end}
	onlostpointercapture={end}
></div>

<style>
	div {
		position: relative;
		background: var(--wb-surface-subtle);
		cursor: col-resize;
		touch-action: none;
		outline-offset: -1px;
	}
	div::after {
		position: absolute;
		inset: 0 -3px;
		content: '';
	}
	div::before { position: absolute; inset: 0 50% 0 auto; border-left: 1px solid var(--wb-divider-strong); content: ''; }
	div:hover, div.dragging, div:focus-visible { background: var(--wb-accent); }
	div:focus-visible { outline: 2px solid var(--wb-accent-strong); z-index: 1; }
	@media (max-width: 900px) { div { display: none; } }
</style>
