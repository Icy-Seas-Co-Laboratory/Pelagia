<script lang="ts">
  let { side, label, width, min, max, onresize, onreset }: {
    side: 'left' | 'right';
    label: string;
    width: number;
    min: number;
    max: number;
    onresize: (width: number) => void;
    onreset: () => void;
  } = $props();
  let drag = $state<{ x: number; width: number } | null>(null);
  const direction = $derived(side === 'left' ? 1 : -1);

  function start(event: PointerEvent) {
    if (event.button !== 0) return;
    (event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
    drag = { x: event.clientX, width };
  }

  function resize(event: PointerEvent) {
    if (drag) onresize(drag.width + direction * (event.clientX - drag.x));
  }

  function keyboard(event: KeyboardEvent) {
    const step = event.shiftKey ? 32 : 8;
    const target = {
      ArrowLeft: width - direction * step,
      ArrowRight: width + direction * step,
      Home: min,
      End: max,
    }[event.key];
    if (target === undefined) return;
    event.preventDefault();
    onresize(target);
  }
</script>

<!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions (Keyboard-operable window splitter) -->
<div class="rail-resize" class:left-splitter={side === "left"} class:right-splitter={side === "right"} class:dragging={!!drag} role="separator" tabindex="0"
  aria-label={label} aria-orientation="vertical" aria-valuenow={width} aria-valuemin={min} aria-valuemax={max}
  title="Drag to resize. Arrow keys adjust. Double-click resets."
  onpointerdown={start} onpointermove={resize} onlostpointercapture={() => drag = null}
  onkeydown={keyboard} ondblclick={onreset}></div>
