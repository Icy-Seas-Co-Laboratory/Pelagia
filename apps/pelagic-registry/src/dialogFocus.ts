export function dialogFocus(node: HTMLElement, close: () => void): { destroy(): void } {
  const previous = document.activeElement;
  const previousMenu = previous?.closest('.command-menu')?.querySelector('summary');
  const tabbable = () => [...node.querySelectorAll<HTMLElement>(
    'button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), summary, [tabindex="0"]'
  )].filter((element) => element.getClientRects().length);
  node.tabIndex = -1;
  queueMicrotask(() => {
    if (!node.isConnected) return;
    const first = node.querySelector<HTMLElement>('[data-initial-focus]:not(:disabled)')
      ?? node.querySelector<HTMLElement>('input:not(:disabled):not([type=range]):not([readonly])')
      ?? node;
    first.focus();
  });
  function handleKey(event: KeyboardEvent) {
    if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); close(); return; }
    if (event.key !== 'Tab') return;
    const controls = tabbable();
    const target = event.shiftKey ? controls.at(-1) : controls[0];
    const edge = event.shiftKey ? controls[0] : controls.at(-1);
    if (!controls.length || document.activeElement === node || document.activeElement === edge) {
      event.preventDefault();
      (target ?? node).focus();
    }
  }
  node.addEventListener('keydown', handleKey);
  return { destroy() {
    node.removeEventListener('keydown', handleKey);
    if (previousMenu?.isConnected) previousMenu.focus();
    else if (previous instanceof HTMLElement && previous.isConnected) previous.focus();
  } };
}
