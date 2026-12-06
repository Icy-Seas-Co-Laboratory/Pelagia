<script module lang="ts">
	import { PelagiaApiError, type PelagiaClient } from '@pelagia/api-client';

	export type SourcePreviewInfo = {
		data_url: string;
		source: {
			checksum: string; frame_count: number | null; width_px: number; height_px: number;
			channels: 1 | 3 | 4; dtype: string; scan_mode: 'area_scan' | 'line_scan' | null;
			line_scan_axis: 'x' | 'y' | null; source_foreground_polarity: 'dark' | 'bright' | null;
		};
	};
	type CacheEntry = {
		refs: number; queued: boolean; controller: AbortController | null;
		result: SourcePreviewInfo | null; error: Error | null;
		bytes: number; lastUsed: number;
		promise: Promise<SourcePreviewInfo>;
		resolve: (value: SourcePreviewInfo) => void; reject: (reason: Error) => void;
	};
	const cacheByClient = new WeakMap<PelagiaClient, Map<string, CacheEntry>>();
	const queue: { entry: CacheEntry; client: PelagiaClient; assetId: string; frameIndex: number; maxEdge: number }[] = [];
	let activeRequests = 0;
	const maxConcurrentRequests = 2;
	const maxCacheEntries = 128;
	const maxCacheBytes = 32 * 1024 * 1024;
	const capacityRetryDelays = [150, 300, 600, 1200, 1500];

	function waitForCapacity(milliseconds: number, signal: AbortSignal): Promise<void> {
		return new Promise((resolve, reject) => {
			if (signal.aborted) { reject(signal.reason); return; }
			const abort = () => { clearTimeout(timer); reject(signal.reason); };
			const timer = setTimeout(() => { signal.removeEventListener('abort', abort); resolve(); }, milliseconds);
			signal.addEventListener('abort', abort, { once: true });
		});
	}

	async function requestPreview(client: PelagiaClient, assetId: string, frameIndex: number, maxEdge: number, signal: AbortSignal): Promise<SourcePreviewInfo> {
		for (let attempt = 0; ; attempt += 1) {
			signal.throwIfAborted();
			try {
				return await client.request<SourcePreviewInfo>('/v2/explorer/source-preview', {
					method: 'POST', signal,
					body: JSON.stringify({ registered_asset_id: assetId, frame_index: frameIndex, max_edge: maxEdge }),
				});
			} catch (error) {
				// Cancelling the previous HTTP request need not finish its decoder.
				// A temporary capacity rejection must not strand the focused image.
				if (!(error instanceof PelagiaApiError) || error.status !== 429 || attempt >= capacityRetryDelays.length) throw error;
				await waitForCapacity(capacityRetryDelays[attempt], signal);
			}
		}
	}

	function evict(entries: Map<string, CacheEntry>): void {
		let retained = [...entries.entries()].filter(([, entry]) => entry.result && entry.refs === 0 && !entry.controller);
		let bytes = retained.reduce((total, [, entry]) => total + entry.bytes, 0);
		retained = retained.sort(([, left], [, right]) => left.lastUsed - right.lastUsed);
		while ((entries.size > maxCacheEntries || bytes > maxCacheBytes) && retained.length) {
			const [key, entry] = retained.shift()!;
			entries.delete(key); bytes -= entry.bytes;
		}
	}

	function startQueued(): void {
		while (activeRequests < maxConcurrentRequests && queue.length) {
			const item = queue.shift()!;
			const { entry, client, assetId, frameIndex, maxEdge } = item;
			if (!entry.queued) continue;
			if (entry.refs === 0) { entry.queued = false; continue; }
			entry.queued = false;
			entry.controller = new AbortController();
			activeRequests += 1;
			void requestPreview(client, assetId, frameIndex, maxEdge, entry.controller.signal)
				.then((result) => { entry.result = result; entry.bytes = (result.data_url.length * 2) + (JSON.stringify(result.source).length * 2); entry.lastUsed = Date.now(); entry.resolve(result); })
				.catch((reason: unknown) => {
					const error = reason instanceof Error ? reason : new Error('First source frame is unavailable.');
					entry.error = error; entry.reject(error);
				})
				.finally(() => { entry.controller = null; activeRequests -= 1; evict(cacheByClient.get(client) ?? new Map()); startQueued(); });
		}
	}

	/**
	 * Share one raw-source preview between cards and the Process inspector. The
	 * source endpoint returns the unmodified registered frame; no display or
	 * polarity preference is applied here.
	 */
	export function acquireSourcePreview(client: PelagiaClient, assetId: string, maxEdge = 256, frameIndex = 0): { promise: Promise<SourcePreviewInfo>; release: () => void } {
		const boundedEdge = Math.max(32, Math.min(1024, Math.round(maxEdge)));
		const boundedFrameIndex = Math.max(0, Math.round(frameIndex));
		let entries = cacheByClient.get(client);
		if (!entries) { entries = new Map(); cacheByClient.set(client, entries); }
		const cacheKey = `${assetId}:${boundedFrameIndex}:${boundedEdge}`;
		let entry = entries.get(cacheKey);
		if (entry && (entry.error || entry.controller?.signal.aborted)) { entries.delete(cacheKey); entry = undefined; }
		if (!entry) {
			let resolve!: (value: SourcePreviewInfo) => void;
			let reject!: (reason: Error) => void;
			const promise = new Promise<SourcePreviewInfo>((nextResolve, nextReject) => { resolve = nextResolve; reject = nextReject; });
			entry = { refs: 0, queued: true, controller: null, result: null, error: null, bytes: 0, lastUsed: Date.now(), promise, resolve, reject };
			entries.set(cacheKey, entry);
			queue.push({ entry, client, assetId, frameIndex: boundedFrameIndex, maxEdge: boundedEdge });
		}
		entry.refs += 1;
		entry.lastUsed = Date.now();
		startQueued();
		let released = false;
		return {
			promise: entry.result ? Promise.resolve(entry.result) : entry.error ? Promise.reject(entry.error) : entry.promise,
			release: () => {
				if (released) return;
				released = true;
				entry!.refs = Math.max(0, entry!.refs - 1);
				if (entry!.refs === 0 && entry!.queued) {
					entry!.queued = false;
					entry!.error = new DOMException('Thumbnail request released before it started.', 'AbortError');
					entry!.reject(entry!.error);
					if (entries!.get(cacheKey) === entry) entries!.delete(cacheKey);
				}
				if (entry!.refs === 0 && entry!.controller) entry!.controller.abort();
				if (entry!.refs === 0 && entry!.error) if (entries!.get(cacheKey) === entry) entries!.delete(cacheKey);
				evict(entries!);
			},
		};
	}
</script>

<script lang="ts">
	let { assetId, client, signal, frameIndex = 0, alt = '', size = 152, maxEdge = 256 }: {
		assetId: string; client: PelagiaClient | null; signal: AbortSignal; frameIndex?: number; alt?: string; size?: number; maxEdge?: number;
	} = $props();
	let host = $state<HTMLElement>();
	let visible = $state(false);
	let dataUrl = $state<string | null>(null);
	let unavailable = $state(false);

	$effect(() => {
		if (!host) return;
		const observer = new IntersectionObserver((entries) => visible = entries.some((entry) => entry.isIntersecting), { rootMargin: '280px' });
		observer.observe(host);
		return () => observer.disconnect();
	});
	$effect(() => {
		dataUrl = null; unavailable = false;
		if (!visible || !client) return;
		let alive = true;
		const request = acquireSourcePreview(client, assetId, maxEdge, frameIndex);
		void request.promise.then((result) => { if (alive && !signal.aborted) dataUrl = result.data_url; })
			.catch(() => { if (alive && !signal.aborted) unavailable = true; });
		return () => { alive = false; request.release(); };
	});
</script>

<span bind:this={host} class="asset-thumb" style:width={`${size}px`} style:height={`${size}px`}>
	{#if dataUrl}<img src={dataUrl} {alt} decoding="async" />
	{:else if unavailable}<span title="First source frame unavailable">—</span>
	{:else}<i aria-hidden="true"></i>{/if}
</span>

<style>
	.asset-thumb { display: grid; place-items: center; overflow: hidden; border: 1px solid var(--wb-divider-strong); background: var(--wb-stage); }
	img, i, span { width: 100%; height: 100%; object-fit: contain; }.asset-thumb > span { display: grid; place-items: center; color: var(--wb-text-secondary); background: var(--wb-surface-subtle); }.asset-thumb i { background: var(--wb-surface-subtle); }
</style>
