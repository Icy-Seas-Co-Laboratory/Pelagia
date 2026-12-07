<script lang="ts">
	import { appPath } from '#lib/app-path';
	import { page } from '$app/state';
	import VocabularyManager from '../../../../../lib/review/VocabularyManager.svelte';
</script>
<svelte:head><title>Project vocabulary · Pelagia</title></svelte:head>
<VocabularyManager backHref={appPath(`/projects/${encodeURIComponent(page.params.project ?? '')}/review`)} />
