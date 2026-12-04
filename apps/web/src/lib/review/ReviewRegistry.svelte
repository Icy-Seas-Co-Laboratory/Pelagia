<script lang="ts">
	import type { PelagiaClient } from '@pelagia/api-client';
	import ObservationTable, { type TableObservation } from './ObservationTable.svelte';

	export type RegistryAnnotationSummary = NonNullable<TableObservation['current_annotation']>;
	export type RegistryObservation = TableObservation;

	let {
		observations,
		client,
		signal,
		inverted = false,
		selectedIds,
		focusedId = null,
		mayAnnotate = false,
		onfocus,
		onselect,
		onopen,
		onannotate,
	}: {
		observations: RegistryObservation[];
		client: PelagiaClient | null;
		signal: AbortSignal;
		inverted?: boolean;
		selectedIds: ReadonlySet<string>;
		focusedId?: string | null;
		mayAnnotate?: boolean;
		onfocus: (id: string) => void;
		onselect: (id: string, action: 'toggle' | 'range') => void;
		onopen: (id: string) => void;
		onannotate: (id: string) => void;
	} = $props();
</script>

<ObservationTable {observations} {client} {signal} {inverted} {selectedIds} {focusedId} {mayAnnotate}
	workflow="registry" onfocus={onfocus} onselect={onselect} oninspect={onopen} onannotate={onannotate} />
