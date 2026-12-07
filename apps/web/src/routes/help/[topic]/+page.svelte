<script lang="ts">
	import { appPath } from '#lib/app-path';
	import { helpTopics, helpBody } from '#lib/help/topics';
	import { markdownToHtml } from '#lib/help/markdown';
	import '../../../lib/help/help.css';
	let { data } = $props();
	const html = $derived(markdownToHtml(helpBody(data.markdown)));
</script>

<svelte:head><title>{data.topic.title} · Pelagia Help</title></svelte:head>
<main class="guide-page"><header><a href={appPath('/help')}>Pelagia Help</a><a href={appPath('/')}>Open workspace</a></header><div class="guide-layout"><nav aria-label="Help guides">{#each helpTopics as topic}<a class:active={topic.id === data.topic.id} aria-current={topic.id === data.topic.id ? 'page' : undefined} href={appPath(`/help/${topic.id}`)}>{topic.title}</a>{/each}</nav><article><h1>{data.topic.title}</h1><div class="help-prose">{@html html}</div><footer><a href={appPath(`/help/${data.topic.id}/source`)}>View Markdown source</a></footer></article></div></main>

<style>
	.guide-page{max-width:76rem;margin:0 auto;padding:1rem}header{display:flex;justify-content:space-between;gap:1rem;padding:.5rem 0 1rem;border-bottom:1px solid var(--wb-divider)}header>a:first-child{font-weight:700}a{color:var(--wb-accent-strong)}.guide-layout{display:grid;grid-template-columns:15rem minmax(0,1fr);gap:2rem;padding-top:1rem}nav{display:grid;align-content:start;gap:.2rem}nav a{padding:.4rem .5rem;text-decoration:none;border-radius:var(--wb-radius-control)}nav a.active{background:var(--wb-accent-soft)}article{min-width:0;max-width:50rem}h1{font-size:1.5rem;margin:.2rem 0 1rem}footer{margin:2rem 0;padding-top:1rem;border-top:1px solid var(--wb-divider);font-size:var(--wb-font-caption)}@media(max-width:700px){.guide-layout{grid-template-columns:minmax(0,1fr);gap:1rem}nav{display:flex;overflow:auto;gap:.4rem;padding-bottom:.5rem}nav a{white-space:nowrap}}
</style>
