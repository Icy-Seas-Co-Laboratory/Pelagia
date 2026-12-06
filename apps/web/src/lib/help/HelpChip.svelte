<script lang="ts">
	import { helpTopic, openHelp, type HelpTopicId } from './topics';
	let { topic, label, summary, text }: { topic: HelpTopicId; label?: string; summary?: string; text?: string } = $props();
	let button = $state<HTMLButtonElement>();
	const guide = $derived(helpTopic(topic));
</script>

<button bind:this={button} class="help-chip" class:with-text={Boolean(text)} type="button" aria-label={label ?? `Help: ${guide?.title ?? topic}`} title={summary ?? guide?.summary} onclick={(event) => { event.preventDefault(); openHelp(topic, button); }}>{text ?? '?'}</button>

<style>
	.help-chip{display:inline-grid;place-items:center;flex:0 0 auto;min-width:1.5rem;min-height:1.5rem;padding:.05rem .35rem;border:1px solid var(--wb-divider-strong);border-radius:50%;color:var(--wb-accent-strong);background:var(--wb-surface);font-size:var(--wb-font-caption);font-weight:700;line-height:1.25;vertical-align:middle}.help-chip:hover{background:var(--wb-accent-soft)}.help-chip.with-text{border-radius:var(--wb-radius-control);padding-inline:.5rem}
</style>
