<script lang="ts">
	import PreviewCanvas from './PreviewCanvas.svelte';
	import type { ScientificImageViewport } from '../imaging/viewport';
	import { availableProduct, type ExplorerConfiguration, type ExplorerPreview, type ExplorerProduct } from './types';
	let { configurations, previews, staleConfigurationIds = new Set<string>(), product, inverted, pending = {}, queuedIds = new Set<string>(), errors = {}, unavailableReasons = {}, busy = false, onretry, oncancel }: {
		configurations: ExplorerConfiguration[]; previews: Record<string, ExplorerPreview | null>; staleConfigurationIds?: Set<string>; product: ExplorerProduct; inverted?: boolean;
		pending?: Record<string, boolean>; queuedIds?: Set<string>; errors?: Record<string, string>; unavailableReasons?: Record<string, string | null>; busy?: boolean;
		onretry: (id: string) => void; oncancel: () => void;
	} = $props();
	let sharedViewport = $state<ScientificImageViewport | null>(null);
	const viewportLeaderId = $derived((product === 'candidates' || product === 'refinements') ? '' : configurations.find((configuration) => availableProduct(previews[configuration.id], product)?.image_data_url)?.id ?? '');
</script>
<section class="compare" aria-label="Configuration comparison">
	{#if !configurations.length}<p class="empty">Select configurations above to compare. Comparison never assumes ROI index correspondence.</p>
	{:else}
		<div class:single={configurations.length === 1} class:three={configurations.length >= 3} class="comparison-grid">
			{#each configurations.slice(0, 3) as configuration (configuration.id)}
				<section class="comparison-cell" aria-label={`Comparison for ${configuration.name}`}>
					<div class="preview-actions">
						{#if pending[configuration.id]}<span role="status">Updating {configuration.name}…</span><button type="button" aria-label={`Cancel preview for ${configuration.name}`} onclick={oncancel}>Cancel preview</button>
						{:else if queuedIds.has(configuration.id)}<span role="status">Waiting to update</span>
						{:else if previews[configuration.id]}<span role="status">Current result</span>{/if}
					</div>
					{#if errors[configuration.id]}<div class="retry"><p class="error" role="alert">{errors[configuration.id]}</p><button type="button" aria-label={`Retry preview for ${configuration.name}`} disabled={busy || Boolean(unavailableReasons[configuration.id])} onclick={() => onretry(configuration.id)}>Retry preview</button></div>{/if}
					{#if unavailableReasons[configuration.id]}<p class="stale">{unavailableReasons[configuration.id]}</p>
					{:else if staleConfigurationIds.has(configuration.id) && !errors[configuration.id]}<p class="stale">Input, settings or product changed. Results update automatically.</p>{/if}
					<PreviewCanvas preview={previews[configuration.id] ?? null} {product} {inverted} title={`${configuration.name}${configuration.is_baseline ? ' · baseline' : ''}`} viewport={sharedViewport} onViewportChange={(next) => sharedViewport = next} publishInitialViewport={configuration.id === viewportLeaderId} />
				</section>
			{/each}
		</div>
		{#if configurations.length > 3}<p class="notice">Showing the first three selected configurations. {configurations.length - 3} additional configuration{configurations.length === 4 ? '' : 's'} remain selected.</p>{/if}
	{/if}
</section>
<style>
	.compare { height: 100%; min-height: 0; display: flex; flex-direction: column; }
	.comparison-grid { flex: 1; min-height: 0; display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 1px; background: var(--wb-divider); }
	.comparison-grid.single { grid-template-columns: minmax(0, 1fr); }.comparison-grid.three { grid-template-columns: repeat(3, minmax(0, 1fr)); }
	.comparison-cell { min-width: 0; min-height: 0; display: flex; flex-direction: column; background: var(--wb-surface); }
	.comparison-cell :global(.preview-canvas) { flex: 1; height: auto; min-height: 0; }
	.preview-actions { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: .4rem; padding: .35rem .65rem; font-size: var(--wb-font-caption); }
	.preview-actions button { min-height: var(--wb-control-compact); font-size: var(--wb-font-caption); }
	.preview-actions:empty { display: none; }.retry { display: flex; flex-wrap: wrap; align-items: center; gap: .3rem; padding: .3rem .65rem; }.retry .error { padding: 0; flex: 1; }.retry button { min-height: var(--wb-control-compact); font-size: var(--wb-font-caption); }
	.empty, .notice, .stale, .error { padding: .4rem .65rem; margin: 0; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }.stale { color: var(--wb-warn); }.error { color: var(--wb-bad); }.notice { background: var(--wb-surface); }
	@media (max-width: 760px) { .comparison-grid, .comparison-grid.three { overflow: auto; display: flex; flex-direction: column; }.comparison-cell { flex: 0 0 28rem; } }
</style>
