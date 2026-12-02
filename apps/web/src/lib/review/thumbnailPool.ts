const MAX_CONCURRENT_THUMBNAILS = 4;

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
