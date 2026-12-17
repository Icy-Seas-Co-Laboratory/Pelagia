<script lang="ts">
	import type { Schema } from '@pelagia/api-client';
	import HelpChip from '../help/HelpChip.svelte';

	type Label = Schema['Label'] & { searchText?: string };
	const digits = ['1', '2', '3', '4', '5', '6', '7', '8', '9', '0'];
	const visibleOptionLimit = 12;

	let { labels, target, targetLabel, preferenceScope, ready, busy, error, status, canPrevious, canNext,
		stagedLabel = $bindable(''), autoAdvance = $bindable(true), shortcutsEnabled, onassign, onprevious, onnext }: {
		labels: Label[];
		target: string | null;
		targetLabel: string | null;
		preferenceScope: string;
		ready: boolean;
		busy: boolean;
		error: string;
		status: string;
		canPrevious: boolean;
		canNext: boolean;
		stagedLabel?: string;
		autoAdvance?: boolean;
		shortcutsEnabled: boolean;
		onassign: (labelId: string, advance: boolean) => void;
		onprevious: () => void;
		onnext: () => void;
	} = $props();

	let hotkeys = $state<Record<string, string>>({});
	let search = $state('');
	let expanded = $state(false);
	let highlighted = $state(0);
	let settings = $state<HTMLDialogElement>();

	const options = $derived.by(() => {
		const terms = search.toLocaleLowerCase().trim().split(/\s+/).filter(Boolean);
		return labels.filter((label) => terms.every((term) => `${label.display_name ?? ''} ${label.name} ${label.stable_concept_id ?? ''} ${label.searchText ?? ''}`.toLocaleLowerCase().includes(term)));
	});
	const shownOptions = $derived(options.slice(0, visibleOptionLimit));
	const selected = $derived(labels.find((label) => label.id === stagedLabel));
	const shortcuts = $derived(digits.map((digit) => ({
		digit,
		label: labels.find((item) => item.id === hotkeys[digit]) ?? null,
	})));

	$effect(() => {
		const key = `pelagia.review.classification.${preferenceScope}`;
		try {
			const saved = JSON.parse(localStorage.getItem(key) ?? '{}');
			autoAdvance = saved?.advance !== false;
			hotkeys = Object.fromEntries(digits.flatMap((digit) => typeof saved?.keys?.[digit] === 'string' ? [[digit, saved.keys[digit]]] : []));
		} catch { autoAdvance = true; hotkeys = {}; }
	});

	$effect(() => {
		if (stagedLabel) { search = ''; expanded = false; }
	});

	function persist(): void {
		try { localStorage.setItem(`pelagia.review.classification.${preferenceScope}`, JSON.stringify({ advance: autoAdvance, keys: hotkeys })); }
		catch { /* The current session can still classify observations. */ }
	}

	function stage(label: Label): void {
		stagedLabel = label.id;
		search = '';
		expanded = false;
	}

	function assign(label: Label): void {
		if (!ready || busy) return;
		stage(label);
		onassign(label.id, autoAdvance);
	}

	function editShortcut(digit: string): void {
		expanded = false;
		settings?.showModal();
		queueMicrotask(() => document.getElementById(`classification-shortcut-${digit}`)?.focus());
	}

	function searchKey(event: KeyboardEvent): void {
		if (event.key === 'Escape') {
			if (expanded) { event.preventDefault(); expanded = false; }
			return;
		}
		if (event.key === 'Enter') {
			event.preventDefault();
			const label = expanded && search.trim() ? shownOptions[highlighted] : selected ?? shownOptions[highlighted];
			if (label) assign(label);
			return;
		}
		if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
		event.preventDefault();
		const offset = event.key === 'ArrowDown' ? 1 : -1;
		highlighted = expanded ? Math.max(0, Math.min(shownOptions.length - 1, highlighted + offset)) : 0;
		expanded = true;
		document.getElementById(`classification-option-${highlighted}`)?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
	}

	function classifyByNumber(event: KeyboardEvent): void {
		if (!shortcutsEnabled || !ready || busy || event.defaultPrevented || event.repeat || event.isComposing || settings?.open || event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
		if (event.target instanceof Element && event.target.closest('input, select, textarea, [contenteditable], dialog')) return;
		const match = shortcuts.find((shortcut) => shortcut.digit === event.key)?.label;
		if (!match) return;
		event.preventDefault();
		assign(match);
	}
</script>

<svelte:window onkeydown={classifyByNumber} />

<section class="classification" aria-label="Classification tools">
	<header>
		<h3>Assign human label</h3><HelpChip topic="keyboard-shortcuts" label="Classification keyboard shortcuts" />
		<span class="target">{#if target}<span title={target}>{target}</span><strong>{targetLabel ?? 'Unlabeled'}</strong>{:else}No focused ROI{/if}</span>
		<div class="navigation">
			<button type="button" class="square" aria-label="Previous ROI to classify" disabled={!canPrevious || busy} onclick={onprevious}>‹</button>
			<button type="button" class="square" aria-label="Next ROI to classify" disabled={!canNext || busy} onclick={onnext}>›</button>
		</div>
	</header>
	<div class="controls">
		<input type="search" role="combobox" aria-label="Search classifications" aria-autocomplete="list" aria-expanded={expanded}
			aria-controls={expanded ? 'classification-options' : undefined}
			aria-activedescendant={expanded && shownOptions.length ? `classification-option-${highlighted}` : undefined}
			placeholder={selected ? selected.display_name ?? selected.name : 'Find label or concept ID'} autocomplete="off" bind:value={search}
			onfocus={() => { expanded = true; highlighted = 0; }} oninput={() => { expanded = true; highlighted = 0; stagedLabel = ''; }} onkeydown={searchKey} />
		<button type="button" class="record" disabled={!ready || busy || !selected} onclick={() => { if (selected) assign(selected); }}>{busy ? 'Recording…' : 'Apply label'}</button>
		<label class="advance"><input type="checkbox" bind:checked={autoAdvance} onchange={persist} /> Auto-advance</label>
		<button type="button" onclick={() => { expanded = false; settings?.showModal(); }}>Shortcuts</button>
	</div>
	{#if expanded}
		{#if shownOptions.length}
			<div class="options" id="classification-options" role="listbox" aria-label="Matching classifications">
				{#each shownOptions as label, index (label.id)}
					<button id={`classification-option-${index}`} type="button" role="option" aria-selected={index === highlighted} onclick={() => stage(label)}>
						{label.display_name ?? label.name}{#if label.stable_concept_id}<small>{label.stable_concept_id}</small>{/if}
					</button>
				{/each}
			</div>
			{#if options.length > shownOptions.length}<p class="note">{options.length} matches. Refine the search to narrow the list.</p>{/if}
		{:else}<p class="note" id="classification-options">{labels.length ? 'No labels match.' : 'No project labels.'}</p>{/if}
	{/if}
	<div class="shortcuts" aria-label="Classification shortcuts">
		{#each shortcuts as { digit, label } (digit)}
			<button type="button" class:unassigned-shortcut={!label} aria-keyshortcuts={label ? digit : undefined}
				aria-label={`Configure shortcut ${digit}`} title={label ? label.display_name ?? label.name : 'Unassigned'}
				onclick={() => editShortcut(digit)}><kbd>{digit}</kbd></button>
		{/each}
	</div>
	{#if error}<p class="note error" role="alert">{error}</p>{:else if status}<p class="note" role="status">{status}</p>{/if}
</section>

<dialog bind:this={settings} aria-labelledby="classification-shortcuts-title">
	<div class="dialog-head"><h3 id="classification-shortcuts-title">Classification shortcuts</h3><button type="button" aria-label="Close classification shortcuts" onclick={() => settings?.close()}>×</button></div>
	<div class="shortcut-grid">
		{#each digits as digit (digit)}
			<label><kbd>{digit}</kbd><select id={`classification-shortcut-${digit}`} aria-label={`Assign shortcut ${digit}`} value={hotkeys[digit] ?? ''} onchange={(event) => { hotkeys = { ...hotkeys, [digit]: event.currentTarget.value }; persist(); }}>
				<option value="">Unassigned</option>
				{#each labels as label (label.id)}<option value={label.id}>{label.display_name ?? label.name}</option>{/each}
			</select></label>
		{/each}
	</div>
</dialog>

<style>
	.classification { container-type: inline-size; display: grid; gap: .35rem; padding: .35rem .65rem; color: var(--wb-text); }
	header, .dialog-head, .controls, .navigation, .shortcuts { display: flex; align-items: center; gap: .35rem .55rem; }
	header { min-width: 0; flex-wrap: wrap; }
	h3, p { margin: 0; }
	h3 { font-size: var(--wb-font-heading); }
	.target { min-width: 0; flex: 1; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; font-size: var(--wb-font-caption); color: var(--wb-text-secondary); }
	.target strong { padding-inline-start: .3rem; color: var(--wb-text); }
	.controls, .shortcuts { flex-wrap: wrap; }
	.controls input[type='search'] { flex: 1 1 10rem; min-width: 0; width: auto; }
	button { color: var(--wb-text); background: var(--wb-surface-raised); border-color: var(--wb-divider-strong); padding: .2rem .55rem; }
	button, select, input[type='search'] { min-height: var(--wb-control-compact); }
	button.record { color: var(--wb-accent-strong); background: var(--wb-accent-soft); border-color: var(--wb-accent); }
	.square { font-size: 1.05rem; min-width: var(--wb-control-compact); padding: 0 .35rem; }
	.advance { display: flex; align-items: center; gap: .25rem; white-space: nowrap; }
	.advance input { min-height: auto; accent-color: var(--wb-accent); }
	.options { display: flex; gap: .35rem; overflow: auto; min-width: 0; }
	.options button { min-width: max-content; }
	.options button[aria-selected='true'] { background: var(--wb-accent-soft); border-color: var(--wb-accent); }
	.options small { margin-left: .35rem; color: var(--wb-text-secondary); }
	.shortcuts { display: grid; grid-template-columns: repeat(10, minmax(0, 1.8rem)); min-width: 0; gap: .25rem; }
	.shortcuts button { min-width: 0; min-height: 1.55rem; padding: 0; color: var(--wb-accent-strong); border-color: var(--wb-accent); }
	.shortcuts .unassigned-shortcut { color: var(--wb-text-secondary); border-color: var(--wb-divider-strong); border-style: dashed; }
	kbd { font-size: var(--wb-font-caption); }
	.note { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }
	.error { color: var(--wb-bad); }
	dialog { max-width: min(34rem, calc(100% - 2rem)); width: 100%; padding: .75rem; border: 1px solid var(--wb-divider-strong); border-radius: var(--wb-radius-overlay); color: var(--wb-text); background: var(--wb-surface); }
	dialog::backdrop { background: rgb(10 24 27 / .55); }
	.dialog-head { justify-content: space-between; margin-bottom: .65rem; }
	.shortcut-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(13rem, 100%), 1fr)); gap: .4rem; }
	.shortcut-grid label { display: grid; grid-template-columns: 1.1rem minmax(0, 1fr); align-items: center; }
	.shortcut-grid select { min-width: 0; }
	@container (max-width: 470px) {
		.controls input[type='search'] { flex-basis: 100%; }
	}
</style>
