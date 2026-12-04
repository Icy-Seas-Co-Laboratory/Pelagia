<script lang="ts">
 let { matchingCount, selectLabel = `Select all ${matchingCount} matching assets`, disabled = false, onselectall, onclear }: { matchingCount: number; selectLabel?: string; disabled?: boolean; onselectall: () => void; onclear?: () => void } = $props();
</script>
<div class="selection-actions" aria-label="Selection actions">
 <button class="secondary" type="button" disabled={disabled || !matchingCount} onclick={onselectall}>{selectLabel}</button>
 {#if onclear}<button class="secondary" type="button" disabled={disabled} onclick={onclear}>Clear selection</button>{/if}
</div>
<style>.selection-actions { display: flex; flex-wrap: wrap; gap: .5rem; align-items: center; }</style>
