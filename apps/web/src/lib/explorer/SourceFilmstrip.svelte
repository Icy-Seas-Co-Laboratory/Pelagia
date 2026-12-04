<script lang="ts">
	type Asset = { id: string; filename: string; kind?: string };
	let { assets, activeId, frameIndex, frameCount, onselect, onprevious, onnext }: { assets: Asset[]; activeId: string; frameIndex: number; frameCount: number | null; onselect: (id: string) => void; onprevious: () => void; onnext: () => void } = $props();
</script>
<section class="filmstrip" aria-label="Source frames">
	<div class="frame-nav"><button type="button" onclick={onprevious} disabled={frameIndex <= 0}>Previous frame</button><strong>Frame {frameIndex + 1}{frameCount ? ` of ${frameCount.toLocaleString()}` : ''}</strong><button type="button" onclick={onnext} disabled={frameCount !== null && frameIndex + 1 >= frameCount}>Next frame</button></div>
	<div class="asset-strip">{#each assets as asset (asset.id)}<button type="button" class:active={asset.id === activeId} onclick={() => onselect(asset.id)}><span>{asset.filename}</span><small>{asset.kind ?? 'source'}</small></button>{/each}</div>
</section>
<style>
	.asset-strip button, .frame-nav button { background: var(--wb-surface); color: var(--wb-text); border-color: var(--wb-divider-strong); padding: .25rem .5rem; min-height: var(--wb-control-compact); }

.filmstrip { height: 100%; display: grid; grid-template-columns: auto minmax(0, 1fr); gap: .55rem; padding: .45rem .65rem; box-sizing: border-box; }.frame-nav { display: grid; align-content: center; gap: .25rem; font-size: var(--wb-font-caption); }.asset-strip { display: flex; align-items: center; gap: .4rem; overflow: auto; }.asset-strip button { display: grid; min-width: 9rem; max-width: 13rem; text-align: left; }.asset-strip button.active { border-color: var(--wb-accent-strong); background: var(--wb-accent-soft); }.asset-strip span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }.asset-strip small { color: var(--wb-text-secondary); }	@media (max-width: 800px) { .filmstrip { grid-template-columns: minmax(0, 1fr); grid-template-rows: auto auto; height: auto; }.frame-nav { display: flex; align-items: center; justify-content: space-between; }.asset-strip { max-height: 3.5rem; }.asset-strip button { min-width: 8rem; } }
</style>
