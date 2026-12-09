export type TableColumn = {
	id: string;
	label: string;
	required?: boolean;
};

export type TableSettings = {
	columns: string[];
	sort: string;
	direction: 'asc' | 'desc';
};

export type TableSortOption = { id: string; label: string };

export function tablePreferenceStorageKey(preferenceKey: string): string {
	return `pelagia.table.${preferenceKey}.v1`;
}

export function normalizeTableSettings(
	value: Partial<TableSettings> | null | undefined,
	defaults: TableSettings,
	columns: TableColumn[],
	sortOptions: TableSortOption[] = [],
): TableSettings {
	const available = new Set(columns.map((column) => column.id));
	const requested = Array.isArray(value?.columns) ? value.columns : defaults.columns;
	const visible = requested.filter((id, index): id is string => typeof id === 'string' && available.has(id) && requested.indexOf(id) === index);
	for (const column of columns) {
		if (column.required && !visible.includes(column.id)) {
			const defaultIndex = defaults.columns.indexOf(column.id);
			visible.splice(defaultIndex < 0 ? 0 : Math.min(defaultIndex, visible.length), 0, column.id);
		}
	}
	if (!visible.length && columns.length) visible.push(columns[0].id);
	const permittedSorts = new Set(sortOptions.map((option) => option.id));
	const sort = permittedSorts.size && value?.sort && permittedSorts.has(value.sort) ? value.sort : defaults.sort;
	return { columns: visible, sort, direction: value?.direction === 'asc' || value?.direction === 'desc' ? value.direction : defaults.direction };
}
