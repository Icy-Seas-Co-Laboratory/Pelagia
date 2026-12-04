<script lang="ts">
	import ScientificImageViewer from '../ScientificImageViewer.svelte';
	import type { ScientificImageViewport } from '../viewport';

	let viewport = $state<ScientificImageViewport | null>(null);
	let narrowSecond = $state(false);
	const contextKey = 'registered-asset:frame-7';

	function imageLoader(width: number, height: number, color: string) {
		return async (kind: 'roi' | 'mask'): Promise<Blob> => {
			if (kind === 'mask') throw new Error('No mask in linked viewer harness.');
			return new Blob([`<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}"><rect width="${width}" height="${height}" fill="${color}"/></svg>`], { type: 'image/svg+xml' });
		};
	}

	const loadFull = imageLoader(160, 100, '#267c86');
	const loadCrop = imageLoader(90, 70, '#9b6b32');
</script>

<main>
	<nav><button type="button" onclick={() => narrowSecond = !narrowSecond}>Resize second panel</button><output aria-label="Shared source viewport">{viewport ? JSON.stringify(viewport) : ''}</output></nav>
	<div class:narrowSecond class="viewers">
		<div class="viewer first">
			<ScientificImageViewer embedded showInspector={false} observationId="full-frame" updateToken="full-a" title="Full source frame" loadImage={loadFull} maskRendering="none" coordinateOrigin={{ x: 0, y: 0 }} viewportContextKey={contextKey} {viewport} onViewportChange={(next) => viewport = next} />
		</div>
		<div class="viewer second">
			<ScientificImageViewer embedded showInspector={false} observationId="source-crop" updateToken="crop-a" title="Source crop" loadImage={loadCrop} maskRendering="none" coordinateOrigin={{ x: 30, y: 15 }} viewportContextKey={contextKey} {viewport} publishInitialViewport={false} onViewportChange={(next) => viewport = next} />
		</div>
	</div>
</main>

<style>
	main { display: grid; grid-template-rows: auto minmax(0, 1fr); width: 920px; height: 620px; }
	nav { display: flex; align-items: center; gap: .6rem; min-width: 0; padding: .35rem; }
	output { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font: 11px monospace; }
	.viewers { display: grid; grid-template-columns: 500px 360px; gap: 12px; min-height: 0; }
	.viewers.narrowSecond { grid-template-columns: 500px 250px; }
	.viewer { min-width: 0; min-height: 0; }
	.second { height: 460px; }
</style>
