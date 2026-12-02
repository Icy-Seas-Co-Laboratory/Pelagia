<script lang="ts">
	export type RegistryAnnotationSummary = {
		label_name?: string | null;
		status?: string | null;
		actor_username?: string | null;
		created_at?: string | null;
	};

	export type RegistryObservation = {
		id: string;
		roi_index?: number | null;
		asset_filename: string;
		area: number | null;
		image_width?: number | null;
		image_height?: number | null;
		refinement_method: string;
		current_annotation?: RegistryAnnotationSummary | null;
	};

	let {
		observations,
		selectedIds,
		focusedId = null,
		mayAnnotate = false,
		onfocus,
		ontoggle,
		onopen,
		onannotate,
	}: {
		observations: RegistryObservation[];
		selectedIds: ReadonlySet<string>;
		focusedId?: string | null;
		mayAnnotate?: boolean;
		onfocus: (id: string) => void;
		ontoggle: (id: string, event: MouseEvent) => void;
		onopen: (id: string) => void;
		onannotate: (id: string) => void;
	} = $props();

	function observationTitle(observation: RegistryObservation): string {
		return `ROI ${observation.roi_index ?? observation.id.slice(-8)}`;
	}

	function dimensions(observation: RegistryObservation): string | null {
		if (!observation.image_width || !observation.image_height) return null;
		return `${observation.image_width} × ${observation.image_height} px`;
	}

	function annotationText(observation: RegistryObservation): string {
		const annotation = observation.current_annotation;
		if (!annotation?.label_name) return 'No human label';
		return annotation.status ? `${annotation.label_name} · ${annotation.status}` : annotation.label_name;
	}

</script>

<section class="registry" aria-labelledby="registry-heading">
	<header class="registry-header">
		<h3 id="registry-heading">Annotation registry</h3>
	</header>

	{#if observations.length}
		<div class="table-wrap" role="region" aria-label="Observation registry">
			<div class="registry-table" role="table" aria-label="Observation registry">
				<div class="registry-row headings" role="row">
					<span role="columnheader" aria-label="Selection"></span>
					<span role="columnheader">Observation</span>
					<span role="columnheader">Source and crop</span>
					<span role="columnheader">Human annotation</span>
					<span role="columnheader" aria-label="Actions"></span>
				</div>
				{#each observations as observation (observation.id)}
					{@const selected = selectedIds.has(observation.id)}
					{@const focused = focusedId === observation.id}
					<div id={`registry-row-${observation.id}`} class:selected class:focused class="registry-row" role="row">
						<span class="selection" role="cell">
							<input aria-label={`Select ${observationTitle(observation)} ${observation.id}`} type="checkbox" checked={selected} onclick={(event) => ontoggle(observation.id, event)} />
						</span>
						<span class="observation" role="cell">
							<button class:focused type="button" aria-pressed={focused} onclick={() => onfocus(observation.id)} ondblclick={() => onopen(observation.id)}>{observationTitle(observation)}</button>
							<code title={observation.id}>{observation.id}</code>
						</span>
						<span class="source" role="cell">
							<strong title={observation.asset_filename}>{observation.asset_filename}</strong>
							<span>{dimensions(observation) ?? 'Crop dimensions unavailable'}{#if observation.area !== null} · {observation.area.toLocaleString(undefined, { maximumFractionDigits: 2 })} px²{/if} · {observation.refinement_method}</span>
						</span>
						<span class="annotation" role="cell">
							<strong class:empty={!observation.current_annotation?.label_name}>{annotationText(observation)}</strong>
							{#if observation.current_annotation?.actor_username}<span>{observation.current_annotation.actor_username}{#if observation.current_annotation.created_at} · {new Date(observation.current_annotation.created_at).toLocaleString()}{/if}</span>{/if}
						</span>
						<span class="actions" role="cell">
							{#if mayAnnotate}<button class="primary-action" type="button" onclick={() => onannotate(observation.id)}>Annotate</button>
							{:else}<button type="button" onclick={() => onopen(observation.id)}>Inspect</button>{/if}
						</span>
					</div>
				{/each}
			</div>
		</div>
	{:else}
		<p class="empty">No observations are loaded for this scope. Adjust the Review filters or load the next page.</p>
	{/if}
</section>

<style>
	.registry { container-type: inline-size; display: flex; flex-direction: column; min-height: 0; height: 100%; background: var(--wb-bg); color: var(--wb-text); }
	.registry-header { padding: .45rem .7rem; border-bottom: 1px solid var(--wb-divider); background: var(--wb-surface); }
	h3 { margin: 0; font-size: var(--wb-font-heading); }
	.table-wrap { flex: 1; min-height: 0; overflow: auto; outline: none; }
	.table-wrap:focus-visible { outline: 3px solid var(--wb-accent); outline-offset: -3px; }
	.registry-table { min-width: 0; }
	.registry-row { display: grid; grid-template-columns: 2rem minmax(7rem, .9fr) minmax(8rem, 1.15fr) minmax(9rem, 1.35fr) auto; align-items: center; gap: .5rem; min-height: 4rem; padding: .35rem .65rem; border-bottom: 1px solid var(--wb-divider); outline: none; }
	.registry-row:not(.headings):hover { background: var(--wb-surface-subtle); }
	.registry-row.selected { box-shadow: inset 3px 0 0 var(--wb-accent); background: var(--wb-accent-soft); }
	.registry-row.focused { outline: 2px solid var(--wb-accent); outline-offset: -2px; }
	.headings { position: sticky; top: 0; z-index: 1; min-height: 2rem; padding-block: .25rem; background: var(--wb-surface-raised); color: var(--wb-text-secondary); font-size: var(--wb-font-caption); font-weight: 700; }
	.selection { display: grid; place-items: center; }
	input { accent-color: var(--wb-accent); }
	.observation, .source, .annotation { display: grid; min-width: 0; gap: .18rem; }
	.observation button { justify-self: start; padding: 0; border: 0; background: transparent; color: var(--wb-text); font-weight: 750; text-align: left; }
	.observation button:hover { color: var(--wb-accent); text-decoration: underline; }
	.observation button.focused { color: var(--wb-accent); }
	.observation button:focus-visible { outline: 2px solid var(--wb-accent); outline-offset: 3px; }
	.observation code, .source span, .annotation span { overflow: hidden; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); text-overflow: ellipsis; white-space: nowrap; }
	.source strong, .annotation strong { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: var(--wb-font-caption); }
	.annotation strong.empty { color: var(--wb-text-secondary); font-weight: 500; }
	.actions { display: flex; justify-content: end; gap: .35rem; }
	.actions button { padding: .25rem .45rem; font-size: var(--wb-font-caption); border-color: var(--wb-divider-strong); color: var(--wb-text); background: var(--wb-surface-raised); }
	.actions .primary-action { border-color: var(--wb-accent); color: var(--wb-accent-strong); background: var(--wb-accent-soft); }
	.empty { margin: 1rem; color: var(--wb-text-secondary); }
	@container (max-width: 570px) {
		.registry-row { grid-template-columns: 2rem minmax(0, 1fr) auto; grid-template-areas: 'selection observation actions' 'selection source actions' 'selection annotation actions'; align-items: start; min-height: 5rem; }
		.headings { position: absolute; width: 1px; height: 1px; min-height: 0; overflow: hidden; clip-path: inset(50%); padding: 0; border: 0; white-space: nowrap; }
		.selection { grid-area: selection; padding-top: .25rem; }
		.observation { grid-area: observation; }
		.source { grid-area: source; }
		.annotation { grid-area: annotation; }
		.actions { grid-area: actions; align-self: center; }
	}
</style>
