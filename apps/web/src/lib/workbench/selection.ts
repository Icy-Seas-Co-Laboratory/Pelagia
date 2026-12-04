/** Inclusive displayed-order range; hidden anchors start a new range at the target. */
export function selectionRange<T>(rows: readonly T[], key: (row: T) => string, anchor: string | null, target: string): T[] {
 const end = rows.findIndex((row) => key(row) === target);
 if (end < 0) return [];
 const start = rows.findIndex((row) => key(row) === anchor);
 return start < 0 ? [rows[end]] : rows.slice(Math.min(start, end), Math.max(start, end) + 1);
}

/** Add a range without clearing sticky selections outside the displayed population. */
export function addSelection(selected: readonly string[], added: readonly string[]): string[] {
 return [...new Set([...selected, ...added])];
}
