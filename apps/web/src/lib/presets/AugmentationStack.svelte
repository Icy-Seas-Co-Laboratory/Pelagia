<script lang="ts">
	import { newRequestId } from '@pelagia/desktop-ui/request-id';
	import { tick } from 'svelte';
	import type { AugmentationOperation, OptionField, Scalar } from './types';

	type Layer = { id: string; operation: string; enabled: boolean; parameters: Record<string, unknown> };

	let { field, value, disabled = false, onchange }: {
		field: OptionField;
		value: unknown;
		disabled?: boolean;
		onchange: (layers: Layer[]) => void;
	} = $props();

	let selectedId = $state<string | null>(null);
	let operationToAdd = $state('');
	let editor = $state<HTMLDialogElement>();
	let draggingId = $state<string | null>(null);
	const operations = $derived(field.operations ?? []);
	const layers = $derived(asLayers(value));
	const selected = $derived(layers.find((layer) => layer.id === selectedId) ?? null);
	const selectedOperation = $derived(operations.find((operation) => operation.operation === selected?.operation) ?? null);

	function asLayers(raw: unknown): Layer[] {
		if (!Array.isArray(raw)) return [];
		return raw.flatMap((item) => {
			if (!item || typeof item !== 'object') return [];
			const layer = item as Partial<Layer>;
			if (typeof layer.id !== 'string' || typeof layer.operation !== 'string' || typeof layer.enabled !== 'boolean' || !layer.parameters || typeof layer.parameters !== 'object' || Array.isArray(layer.parameters)) return [];
			return [{ id: layer.id, operation: layer.operation, enabled: layer.enabled, parameters: { ...layer.parameters } }];
		});
	}
	function emit(next: Layer[]): void { onchange(next.map((layer) => ({ ...layer, parameters: { ...layer.parameters } }))); }
	function defaultsFor(operation: AugmentationOperation): Record<string, unknown> {
		return Object.fromEntries(operation.parameters.map((parameter) => [parameter.key, parameter.default ?? (parameter.type === 'boolean' ? false : parameter.type.includes('number') || parameter.type.includes('integer') ? parameter.min ?? 0 : '')]));
	}
	function newId(operation: string): string {
		return `layer-${operation}-${newRequestId()}`;
	}
	function add(): void {
		const operation = operations.find((item) => item.operation === operationToAdd);
		if (!operation || disabled) return;
		const layer = { id: newId(operation.operation), operation: operation.operation, enabled: true, parameters: defaultsFor(operation) };
		emit([...layers, layer]); selectedId = layer.id;
	}
	function remove(id: string): void {
		if (disabled) return;
		emit(layers.filter((layer) => layer.id !== id));
		if (selectedId === id) selectedId = null;
	}
	function toggle(id: string, enabled: boolean): void { emit(layers.map((layer) => layer.id === id ? { ...layer, enabled } : layer)); }
	function setParameter(key: string, parameter: OptionField, raw: string | boolean): void {
		if (!selected || disabled) return;
		const value = parameter.type === 'boolean' ? raw : parameter.type.includes('number') || parameter.type.includes('integer') ? raw === '' ? null : Number(raw) : raw;
		emit(layers.map((layer) => layer.id === selected.id ? { ...layer, parameters: { ...layer.parameters, [key]: value } } : layer));
	}
	async function editLayer(id: string): Promise<void> {
		selectedId = id;
		await tick();
		if (editor && !editor.open) editor.showModal();
	}
	function closeEditor(): void { editor?.close(); }
	function moveTo(id: string, target: number): void {
		if (disabled) return;
		const index = layers.findIndex((layer) => layer.id === id);
		if (index < 0 || target < 0 || target >= layers.length || index === target) return;
		const next = [...layers];
		const [layer] = next.splice(index, 1);
		next.splice(target, 0, layer);
		emit(next);
	}
	function dragStart(id: string, event: DragEvent): void {
		if (disabled) { event.preventDefault(); return; }
		draggingId = id;
		event.dataTransfer?.setData('text/plain', id);
		if (event.dataTransfer) event.dataTransfer.effectAllowed = 'move';
	}
	function dropOn(targetId: string, event: DragEvent): void {
		event.preventDefault();
		const id = draggingId ?? event.dataTransfer?.getData('text/plain');
		if (id) moveTo(id, layers.findIndex((layer) => layer.id === targetId));
		draggingId = null;
	}
	function reorderKey(id: string, event: KeyboardEvent): void {
		const index = layers.findIndex((layer) => layer.id === id);
		if (event.key === 'ArrowUp') { event.preventDefault(); moveTo(id, index - 1); }
		if (event.key === 'ArrowDown') { event.preventDefault(); moveTo(id, index + 1); }
	}
	function pointerStart(id: string, event: PointerEvent): void {
		// Native drag events do not cover touch screens. The handle supplies the
		// same ordered-list move operation for touch and pen input.
		if (disabled || event.pointerType === 'mouse') return;
		draggingId = id;
		(event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
		event.preventDefault();
	}
	function pointerMove(event: PointerEvent): void {
		if (!draggingId || event.pointerType === 'mouse') return;
		const target = document.elementFromPoint(event.clientX, event.clientY)?.closest<HTMLElement>('[data-layer-id]')?.dataset.layerId;
		if (target) moveTo(draggingId, layers.findIndex((layer) => layer.id === target));
	}
	function pointerEnd(event: PointerEvent): void {
		if (event.pointerType !== 'mouse') draggingId = null;
	}
	function optionValue(option: Scalar): string { return String(option); }
</script>

<section class="augmentation-stack" aria-label="Mask augmentation stack">
	<div class="stack-heading"><div><h4>{field.label}</h4><p>Configured operations run in this order. Disabled layers retain their parameters but do not change the mask.</p></div></div>
	{#if layers.length}
		<ol class="layers" aria-label="Configured augmentation layers">
			{#each layers as layer, index (layer.id)}
				<li data-layer-id={layer.id} class:selected={selectedId === layer.id} class:dragging={draggingId === layer.id} ondragover={(event) => event.preventDefault()} ondrop={(event) => dropOn(layer.id, event)}>
					<label class="enabled"><input type="checkbox" checked={layer.enabled} disabled={disabled} onchange={(event) => toggle(layer.id, (event.currentTarget as HTMLInputElement).checked)} /><span>{layer.enabled ? 'Enabled' : 'Disabled'}</span></label>
					<div class="layer-name"><button type="button" class="drag-handle quiet" draggable={!disabled} disabled={disabled} aria-label={`Reorder ${layer.operation} layer; use arrow keys to move`} ondragstart={(event) => dragStart(layer.id, event)} ondragend={() => draggingId = null} onpointerdown={(event) => pointerStart(layer.id, event)} onpointermove={pointerMove} onpointerup={pointerEnd} onpointercancel={pointerEnd} onkeydown={(event) => reorderKey(layer.id, event)} title="Drag to reorder; use arrow keys">⠿</button><span>{index + 1}. {operations.find((item) => item.operation === layer.operation)?.label ?? layer.operation}</span></div>
					<div class="layer-actions"><button type="button" class="quiet" disabled={disabled} aria-label={`Edit ${layer.operation} layer parameters`} onclick={() => void editLayer(layer.id)} title="Edit layer parameters">✎</button><button type="button" class="quiet danger" disabled={disabled} aria-label={`Remove ${layer.operation} layer`} onclick={() => remove(layer.id)}>Remove</button></div>
				</li>
			{/each}
		</ol>
	{:else}
		<p class="empty">No augmentation layers are configured.</p>
	{/if}
	<div class="add-layer"><label>Add operation<select aria-label="Augmentation operation" bind:value={operationToAdd} disabled={disabled || !operations.length}><option value="" disabled>Choose operation</option>{#each operations as operation}<option value={operation.operation}>{operation.label}</option>{/each}</select></label><button type="button" disabled={disabled || !operations.some((operation) => operation.operation === operationToAdd)} onclick={add}>Add layer</button></div>

	<dialog class="layer-editor" bind:this={editor} aria-label="Augmentation layer parameters" onclose={() => selectedId = null}>
		{#if selected && selectedOperation}
			<div class="editor-heading"><strong>{selectedOperation.label}</strong><button type="button" class="quiet" onclick={closeEditor} aria-label="Close layer parameters">Close</button></div>
			{#if selectedOperation.parameters.length}
				<div class="parameter-fields">{#each selectedOperation.parameters as parameter (parameter.key)}{@const parameterValue = selected.parameters[parameter.key]}<label class:toggle={parameter.type === 'boolean'}><span>{parameter.label}</span>{#if parameter.type === 'boolean'}<input type="checkbox" checked={Boolean(parameterValue)} disabled={disabled} onchange={(event) => setParameter(parameter.key, parameter, (event.currentTarget as HTMLInputElement).checked)} />{:else if parameter.type === 'enum'}<select value={parameterValue == null ? '' : String(parameterValue)} disabled={disabled} onchange={(event) => setParameter(parameter.key, parameter, (event.currentTarget as HTMLSelectElement).value)}>{#each parameter.options ?? [] as option}<option value={optionValue(option)}>{optionValue(option)}</option>{/each}</select>{:else}<input type={parameter.type.includes('number') || parameter.type.includes('integer') ? 'number' : 'text'} value={parameterValue == null ? '' : String(parameterValue)} min={parameter.min} max={parameter.max} step={parameter.type.includes('integer') ? 1 : parameter.step ?? 'any'} disabled={disabled} oninput={(event) => setParameter(parameter.key, parameter, (event.currentTarget as HTMLInputElement).value)} />{/if}</label>{/each}</div>
			{:else}<p class="empty">This operation has no parameters.</p>{/if}
		{:else}<p class="empty">Select a configured layer to edit its parameters.</p>{/if}
	</dialog>
</section>

<style>
	.augmentation-stack { display: grid; gap: .5rem; grid-column: 1 / -1; }.stack-heading { display: flex; gap: .5rem; }.stack-heading h4 { margin: 0; font-size: var(--wb-font-small); }.stack-heading p, .empty { margin: .2rem 0 0; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }.layers { display: grid; gap: .3rem; margin: 0; padding: 0; list-style: none; }.layers li { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; gap: .25rem; padding: .35rem; border: 1px solid var(--wb-divider); border-radius: var(--wb-radius-control); background: var(--wb-surface); }.layers li.selected { background: var(--wb-focused-bg); }.layers li.dragging { opacity: .55; }.enabled { grid-column: 1 / -1; grid-row: 2; display: inline-flex; align-items: center; gap: .25rem; font-size: var(--wb-font-caption); }.enabled input { min-height: auto; width: 1rem; height: 1rem; }.layer-name { display: flex; align-items: center; min-width: 0; min-height: var(--wb-control-compact); padding: .2rem 0; color: var(--wb-text); text-align: left; }.layer-name span { overflow-wrap: anywhere; }.drag-handle { flex: 0 0 auto; cursor: grab; min-height: var(--wb-control-compact); padding: .15rem .3rem; color: var(--wb-text-secondary); touch-action: none; }.layer-actions { display: flex; align-items: center; gap: .15rem; }.layer-actions button { min-height: var(--wb-control-compact); padding: .2rem .35rem; }.danger { color: var(--wb-bad); }.add-layer { display: flex; align-items: end; gap: .4rem; }.add-layer label { flex: 1; }.add-layer select { width: 100%; }.layer-editor { width: min(calc(100vw - 2rem), 26rem); margin: auto; padding: .7rem; border: 1px solid var(--wb-divider-strong); border-radius: var(--wb-radius-overlay); background: var(--wb-surface-raised); color: var(--wb-text); box-shadow: 0 .6rem 1.8rem rgb(16 35 40 / .26); }.layer-editor::backdrop { background: rgb(16 35 40 / .38); }.editor-heading { display: flex; align-items: center; justify-content: space-between; gap: .5rem; }.parameter-fields { display: grid; grid-template-columns: repeat(auto-fit, minmax(10rem, 1fr)); gap: .45rem; margin-top: .6rem; }.parameter-fields label { display: grid; gap: .2rem; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }.parameter-fields label.toggle { grid-template-columns: minmax(0, 1fr) auto; align-items: center; }.parameter-fields input, .parameter-fields select { min-width: 0; width: 100%; }.parameter-fields .toggle input { width: auto; min-height: auto; }
	@media (max-width: 520px) { .add-layer { align-items: stretch; flex-direction: column; } }
</style>
