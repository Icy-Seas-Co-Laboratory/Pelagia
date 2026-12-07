<script lang="ts">
	import { appPath } from '#lib/app-path';
	import { helpTopics } from '#lib/help/topics';
	let search = $state('');
	const visible = $derived(helpTopics.filter((topic) => `${topic.title} ${topic.summary} ${topic.keywords}`.toLowerCase().includes(search.trim().toLowerCase())));
</script>
<svelte:head><title>Pelagia Help</title></svelte:head>
<main><header><h1>Pelagia Help</h1><a href={appPath('/')}>Open workspace</a></header><label>Find a guide<input type="search" bind:value={search} placeholder="Search workflows, algorithms or settings" /></label><ul>{#each visible as topic}<li><a href={appPath(`/help/${topic.id}`)}>{topic.title}</a><p>{topic.summary}</p></li>{:else}<li>No matching guides. Try “ROI”, “processing” or “storage”.</li>{/each}</ul></main>
<style>
	main{max-width:56rem;padding:1rem;margin:auto}header{display:flex;align-items:center;justify-content:space-between;gap:1rem}h1{font-size:1.5rem}a{color:var(--wb-accent-strong)}label{margin:1rem 0}ul{list-style:none;padding:0}li{border-top:1px solid var(--wb-divider);padding:.8rem 0}li>a{font-weight:700}p{margin:.25rem 0 0;color:var(--wb-text-secondary)}
</style>
