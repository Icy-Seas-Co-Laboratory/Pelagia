/** Embedded controls own their action; the rest of a record row focuses it. */
export function isRowFocusClick(event: MouseEvent): boolean {
	return !event.defaultPrevented && !(event.target instanceof Element && event.target.closest(
		'button, a, input, select, textarea, label, summary, [contenteditable]:not([contenteditable="false"]), [role="button"], [role="link"], [role="checkbox"], [role="switch"], [role="radio"], [role="combobox"], [role="slider"], [role="textbox"], [data-row-control]',
	));
}
