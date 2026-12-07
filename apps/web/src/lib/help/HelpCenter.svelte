<script lang="ts">
	import { appPath } from '#lib/app-path';
	import { onDestroy, onMount, tick } from 'svelte';
	import { isTauri } from '@tauri-apps/api/core';
	import { saveDownload } from '../downloads';
	import { page } from '$app/state';
	import { helpTopics, helpTopic, helpMarkdown, helpBody, type HelpTopicId } from './topics';
	import { markdownToHtml } from './markdown';
	import './help.css';
	let dialog = $state<HTMLDialogElement>();
	let topic = $state<HelpTopicId>('getting-started');
	let trigger: HTMLElement | undefined;
	let article = $state<HTMLElement>();
	let saveError = $state('');
	let saveOperation: AbortController | undefined;
	onDestroy(() => saveOperation?.abort());
	async function saveSource(event: MouseEvent) {
		if (!isTauri()) return;
		event.preventDefault();
		const selected = topic;
		saveOperation?.abort(); saveOperation = new AbortController();
		const signal = saveOperation.signal;
		saveError = '';
		try { await saveDownload(`${selected}.md`, signal, (active) => fetch(appPath(`/help/${selected}/source`), { signal: active })); }
		catch (reason) { if (!signal.aborted && (!(reason instanceof DOMException) || reason.name !== 'AbortError')) saveError = reason instanceof Error ? reason.message : 'Unable to save the guide.'; }
	}
	const guide = $derived(helpTopic(topic)!);
	const source = $derived(helpMarkdown(topic));
	const html = $derived(source ? markdownToHtml(helpBody(source)) : '');
	async function show(id: HelpTopicId, origin?: HTMLElement): Promise<void> {
		if (!helpTopic(id)) return;
		topic = id; trigger = origin;
		await tick();
		if (!dialog?.open) dialog?.showModal();
		if (article) article.scrollTop = 0;
	}
	function follow(event: MouseEvent): void {
		if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || event.button !== 0) return;
		const link = (event.target as Element).closest<HTMLAnchorElement>('a[data-help-topic]');
		const id = link?.dataset.helpTopic;
		if (id && helpTopic(id)) { event.preventDefault(); topic = id as HelpTopicId; if (article) article.scrollTop = 0; }
	}
	$effect(() => {
		if (!article) return;
		const node = article;
		// Native anchors supply keyboard activation; delegation only keeps related
		// guides in this dialog instead of navigating away from unsaved work.
		node.addEventListener('click', follow);
		return () => node.removeEventListener('click', follow);
	});
	onMount(() => {
		const open = (event: Event) => { const detail = (event as CustomEvent<{ topic: HelpTopicId; trigger?: HTMLElement }>).detail; void show(detail.topic, detail.trigger); };
		window.addEventListener('pelagia:open-help', open);
		return () => window.removeEventListener('pelagia:open-help', open);
	});
</script>

<dialog class="help-dialog" bind:this={dialog} aria-labelledby="help-dialog-title" onclose={() => { if (trigger?.isConnected) trigger.focus(); }}>
	<header><h2 id="help-dialog-title">{guide.title}</h2><button type="button" class="quiet" aria-label="Close help" onclick={() => dialog?.close()}>×</button></header>
	<div class="help-topic-picker"><label>Guide<select aria-label="Help topic" value={topic} onchange={(event) => { topic = event.currentTarget.value as HelpTopicId; if (article) article.scrollTop = 0; }}>{#each helpTopics as item}<option value={item.id}>{item.title}</option>{/each}</select></label></div>
	<article bind:this={article} class="help-prose">{#if source}{@html html}{:else}<p role="alert">This guide is unavailable.</p>{/if}</article>
	{#if saveError}<p role="alert">{saveError}</p>{/if}
	<footer><a href={appPath(`/help/${topic}`)} target={page.data.desktop ? undefined : '_blank'} rel="noopener" onclick={() => { if (page.data.desktop) dialog?.close(); }}>Open full guide ↗</a><a href={appPath(`/help/${topic}/source`)} target={page.data.desktop ? undefined : '_blank'} download={page.data.desktop ? `${topic}.md` : undefined} rel="noopener" onclick={saveSource}>Markdown source ↗</a></footer>
</dialog>

<style>
	.help-dialog{width:min(44rem,calc(100vw - 2rem));height:min(42rem,calc(100dvh - 2rem));max-width:none;max-height:none;padding:0;border:1px solid var(--wb-divider-strong);border-radius:var(--wb-radius-overlay);color:var(--wb-text);background:var(--wb-surface)}.help-dialog[open]{display:grid;grid-template-rows:auto auto minmax(0,1fr) auto}.help-dialog::backdrop{background:rgb(0 0 0/.48)}header{display:flex;justify-content:space-between;align-items:center;gap:.75rem;padding:.6rem .85rem;border-bottom:1px solid var(--wb-divider)}h2{font-size:var(--wb-font-heading);margin:0}.quiet{font-size:1.2rem;padding:.1rem .35rem;min-height:var(--wb-control-compact)}.help-topic-picker{padding:.5rem .85rem;border-bottom:1px solid var(--wb-divider)}label{display:flex;align-items:center;gap:.5rem}select{min-width:0;max-width:100%;flex:1;min-height:var(--wb-control-compact);padding:.2rem .4rem}article{padding:.7rem .95rem;overflow:auto;min-height:0}footer{display:flex;justify-content:space-between;gap:.5rem;flex-wrap:wrap;padding:.6rem .85rem;border-top:1px solid var(--wb-divider);font-size:var(--wb-font-caption)}footer a{color:var(--wb-accent-strong)}@media(max-width:600px){.help-dialog{width:100vw;height:100dvh;border:0;border-radius:0}}
</style>
