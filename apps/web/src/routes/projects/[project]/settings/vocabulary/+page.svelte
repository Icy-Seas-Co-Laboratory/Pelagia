<script lang="ts">
	import { page } from '$app/state';
	import VocabularyManager from '../../../../../lib/review/VocabularyManager.svelte';
</script>
<svelte:head><title>Project vocabulary · Pelagia</title></svelte:head>
<VocabularyManager backHref={`/projects/${encodeURIComponent(page.params.project ?? '')}/review`} />
