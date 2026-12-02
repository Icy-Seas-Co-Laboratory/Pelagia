<script lang="ts">
	let { label, value, min, max, direction, orientation = 'vertical', onresize, oncommit }: {
		label: string;
		value: number;
		min: number;
		max: number;
		direction: 1 | -1;
		orientation?: 'vertical' | 'horizontal';
		onresize: (value: number) => void;
		oncommit: () => void;
	} = $props();

	let drag: { pointerId: number; start: number; size: number } | null = null;
	let dragging = $state(false);

	function resize(next: number): void {
		onresize(Math.round(Math.min(max, Math.max(min, next))));
	}

	function start(event: PointerEvent): void {
		if (event.button !== 0 || drag) return;
		const handle = event.currentTarget as HTMLElement;
		handle.focus({ preventScroll: true });
		handle.setPointerCapture(event.pointerId);
		drag = {
			pointerId: event.pointerId,
			start: orientation === 'vertical' ? event.clientX : event.clientY,
			size: value,
		};
		dragging = true;
		event.preventDefault();
	}

	function move(event: PointerEvent): void {
		if (drag?.pointerId !== event.pointerId) return;
		const position = orientation === 'vertical' ? event.clientX : event.clientY;
		resize(drag.size + (position - drag.start) * direction);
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
		else if (orientation === 'vertical' && event.key === 'ArrowLeft') resize(value - 16 * direction);
		else if (orientation === 'vertical' && event.key === 'ArrowRight') resize(value + 16 * direction);
		else if (orientation === 'horizontal' && event.key === 'ArrowUp') resize(value - 16 * direction);
		else if (orientation === 'horizontal' && event.key === 'ArrowDown') resize(value + 16 * direction);
		else return;
		event.preventDefault();
		oncommit();
	}
</script>

<!-- Interactive separator per the ARIA window splitter pattern. -->
<!-- svelte-ignore a11y_no_noninteractive_tabindex a11y_no_noninteractive_element_interactions -->
<div class:dragging class:horizontal={orientation === 'horizontal'} role="separator" tabindex="0" aria-label={label} aria-orientation={orientation}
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
	div.horizontal { cursor: row-resize; }
	div.horizontal::after { inset: -3px 0; }
	div.horizontal::before { inset: 50% 0 auto 0; border-top: 1px solid var(--wb-divider-strong); border-left: 0; }
	div:hover, div.dragging, div:focus-visible { background: var(--wb-accent); }
	div:focus-visible { outline: 2px solid var(--wb-accent-strong); z-index: 1; }
	@media (max-width: 900px) { div:not(.horizontal) { display: none; } }
</style>
