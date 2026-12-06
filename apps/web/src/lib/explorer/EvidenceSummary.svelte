<script lang="ts">
	import SharedEvidenceSummary from '../evidence/EvidenceSummary.svelte';
	import type { EvidenceItem } from '../evidence/evidence';
	let { item, compact = false }: { item: EvidenceItem; compact?: boolean } = $props();
</script>
<SharedEvidenceSummary {item} {compact} />
