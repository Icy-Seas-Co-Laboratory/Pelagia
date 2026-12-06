<script lang="ts">
	import ScientificImageViewer from '../ScientificImageViewer.svelte';

	let token = $state('accepted-a');
	let observation = $state('stable-observation');
	let title = $state('Accepted A');
	let origin = $state({ x: 10, y: 20 });
	let failNext = $state(false);
	let color = $state('#267c86');
	let narrow = $state(false);

	const overlays = $derived([{
		x: origin.x + 20,
		y: origin.y + 15,
		width: 10,
		height: 8,
		coordinateSpace: 'source' as const,
		label: 'Source overlay',
	}]);

	async function loadImage(kind: 'roi' | 'mask', signal: AbortSignal): Promise<Blob> {
		if (kind === 'mask') throw new Error('No harness mask.');
		const shouldFail = failNext;
		const acceptedColor = color;
		await new Promise<void>((resolve, reject) => {
			const timer = window.setTimeout(resolve, 25);
			signal.addEventListener('abort', () => {
				window.clearTimeout(timer);
				reject(new DOMException('Aborted', 'AbortError'));
			}, { once: true });
		});
		if (shouldFail) throw new Error('Synthetic refresh failed.');
		return new Blob([
			`<svg xmlns="http://www.w3.org/2000/svg" width="100" height="80"><rect width="100" height="80" fill="${acceptedColor}"/></svg>`,
		], { type: 'image/svg+xml' });
	}

	function rejectRefresh() {
		failNext = true;
		title = 'Rejected B';
		origin = { x: 100, y: 200 };
		color = '#a34d42';
		token = 'rejected-b';
	}

	function acceptRefresh() {
		failNext = false;
		title = 'Accepted C';
		origin = { x: 300, y: 400 };
		color = '#4f7f38';
		token = 'accepted-c';
	}

	function changeObservation() {
		observation = 'next-observation';
		failNext = false;
		title = 'Accepted D';
		origin = { x: 500, y: 600 };
		color = '#6b4b8a';
		token = 'accepted-d';
	}

	function changeObservationAgain() {
		observation = 'last-observation';
		failNext = false;
		title = 'Accepted E';
		origin = { x: 700, y: 800 };
		color = '#9a6324';
		token = 'accepted-e';
	}
</script>

<main>
	<nav aria-label="Harness controls">
		<button type="button" onclick={rejectRefresh}>Reject refresh</button>
		<button type="button" onclick={acceptRefresh}>Accept refresh</button>
		<button type="button" onclick={changeObservation}>Change observation</button>
		<button type="button" onclick={changeObservationAgain}>Change observation again</button>
		<button type="button" onclick={() => narrow = !narrow}>Resize viewer</button>
	</nav>
	<div class:narrow class="viewer">
		<ScientificImageViewer
			embedded
			showInspector={false}
			observationId={observation}
			updateToken={token}
			{title}
			coordinateOrigin={origin}
			overlayRegions={overlays}
			calibration={{ xPerPixel: 2, yPerPixel: 3, unit: 'µm', source: `calibration-${token}` }}
			{loadImage}
		/>
	</div>
</main>

<style>
	main { display: grid; grid-template-rows: auto minmax(0, 1fr); width: 900px; height: 620px; }
	nav { display: flex; gap: .5rem; padding: .5rem; }
	.viewer { min-height: 0; }
	.viewer.narrow { width: 620px; }
</style>
