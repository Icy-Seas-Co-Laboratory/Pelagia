import type { PelagiaClient } from '@pelagia/api-client';

const MAX_CONCURRENT_THUMBNAILS = 4;
const MAX_CACHE_ITEMS = 96;
const MAX_CACHE_BYTES = 12 * 1024 * 1024;

// Each client belongs to one authenticated project session. Retained observation
// IDs address immutable products, so a new gallery can reuse compressed blobs.
const galleryCaches = new WeakMap<PelagiaClient, { images: Map<string, Blob>; bytes: number }>();

export async function galleryImage(client: PelagiaClient, id: string, original: boolean, signal: AbortSignal): Promise<Blob> {
	signal.throwIfAborted();
	const key = `${id}:${original ? 'original' : 'thumbnail'}`;
	let cache = galleryCaches.get(client);
	if (!cache) {
		cache = { images: new Map(), bytes: 0 };
		galleryCaches.set(client, cache);
	}
	const known = cache.images.get(key);
	if (known) {
		cache.images.delete(key);
		cache.images.set(key, known);
		return known;
	}
	const blob = await queueThumbnail(signal, () => original
		? client.observationOriginal(id, 'roi', signal)
		: client.observationThumbnail(id, signal));
	signal.throwIfAborted();
	if (blob.size <= MAX_CACHE_BYTES && !cache.images.has(key)) {
		cache.images.set(key, blob);
		cache.bytes += blob.size;
		while (cache.bytes > MAX_CACHE_BYTES || cache.images.size > MAX_CACHE_ITEMS) {
			const oldest = cache.images.entries().next().value;
			if (!oldest) break;
			cache.images.delete(oldest[0]);
			cache.bytes -= oldest[1].size;
		}
	}
	return blob;
}

type PendingRequest<T> = {
	signal: AbortSignal;
	run: () => Promise<T>;
	resolve: (value: T) => void;
	reject: (reason: unknown) => void;
	stopWaiting?: () => void;
};

let activeRequests = 0;
const pendingRequests: PendingRequest<unknown>[] = [];

function drain(): void {
	while (activeRequests < MAX_CONCURRENT_THUMBNAILS && pendingRequests.length > 0) {
		const request = pendingRequests.shift();
		if (!request || request.signal.aborted) continue;
		activeRequests += 1;
		request.stopWaiting?.();
		void request.run()
			.then(request.resolve, request.reject)
			.finally(() => {
				activeRequests -= 1;
				drain();
			});
	}
}

/** Queues visible image work so a large gallery cannot start unlimited decodes. */
export function queueThumbnail<T>(signal: AbortSignal, run: () => Promise<T>): Promise<T> {
	return new Promise<T>((resolve, reject) => {
		if (signal.aborted) {
			reject(signal.reason ?? new DOMException('Aborted', 'AbortError'));
			return;
		}
		const request: PendingRequest<T> = { signal, run, resolve, reject };
		const cancel = () => {
			const index = pendingRequests.indexOf(request as PendingRequest<unknown>);
			if (index >= 0) pendingRequests.splice(index, 1);
			reject(signal.reason ?? new DOMException('Aborted', 'AbortError'));
		};
		signal.addEventListener('abort', cancel, { once: true });
		request.stopWaiting = () => signal.removeEventListener('abort', cancel);
		pendingRequests.push(request as PendingRequest<unknown>);
		drain();
	});
}
