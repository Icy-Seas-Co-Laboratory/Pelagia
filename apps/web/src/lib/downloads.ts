import { invoke, isTauri, type InvokeArgs, type InvokeOptions } from '@tauri-apps/api/core';
import { get, writable } from 'svelte/store';

export type DownloadProgress = {
	name: string;
	phase: 'choosing' | 'saving' | 'finishing' | 'cancelling';
	written: number;
	total: number | null;
	cancel: () => void;
};
export const desktopDownload = writable<DownloadProgress | null>(null);
export type NativeInvoke = <T>(command: string, args?: InvokeArgs, options?: InvokeOptions) => Promise<T>;
export type DownloadSource = (signal: AbortSignal) => Promise<Response>;
const CHUNK_BYTES = 64 * 1024;

function cancelled(): DOMException { return new DOMException('Download cancelled.', 'AbortError'); }

/** Keep the selected path in Rust and stream only bounded data over IPC. */
export async function streamDesktopDownload(
	filename: string, signal: AbortSignal, source: DownloadSource, bridge: NativeInvoke = invoke
): Promise<void> {
	if (get(desktopDownload)) throw new Error('Finish or cancel the current download first.');
	if (signal.aborted) throw cancelled();
	const operation = new AbortController();
	const progress: DownloadProgress = {
		name: filename, phase: 'choosing', written: 0, total: null,
		cancel: () => operation.abort()
	};
	const publish = () => desktopDownload.set({ ...progress });
	const abort = () => operation.abort();
	signal.addEventListener('abort', abort, { once: true });
	let id: string | null = null;
	let reader: ReadableStreamDefaultReader<Uint8Array> | undefined;
	let committed = false;
	const cancelRead = () => {
		progress.phase = 'cancelling'; publish();
		void reader?.cancel().catch(() => {});
	};
	operation.signal.addEventListener('abort', cancelRead, { once: true });
	publish();
	try {
		id = await bridge<string | null>('download_begin', { suggestedName: filename, expectedBytes: null });
		if (id === null || operation.signal.aborted) throw cancelled();
		progress.phase = 'saving'; publish();
		const response = await source(operation.signal);
		if (!response.ok) {
			await response.body?.cancel().catch(() => {});
			throw new Error(`Download failed (HTTP ${response.status}).`);
		}
		if (!response.body) throw new Error('The download body is unavailable.');
		const length = response.headers.get('content-length');
		const total = length === null ? NaN : Number(length);
		progress.total = !response.headers.get('content-encoding') && Number.isSafeInteger(total) && total >= 0 ? total : null;
		publish();
		reader = response.body.getReader();
		let sequence = 0;
		for (;;) {
			if (operation.signal.aborted) throw cancelled();
			const part = await reader.read();
			if (part.done) break;
			for (let offset = 0; offset < part.value.byteLength; offset += CHUNK_BYTES) {
				if (operation.signal.aborted) throw cancelled();
				const chunk = part.value.subarray(offset, offset + CHUNK_BYTES);
				const written = await bridge<number>('download_write', chunk, { headers: {
					'x-pelagia-download-id': id, 'x-pelagia-download-sequence': String(sequence++)
				} });
				if (written !== progress.written + chunk.byteLength) throw new Error('Download byte count did not match.');
				progress.written = written; publish();
			}
		}
		if (operation.signal.aborted) throw cancelled();
		if (progress.total !== null && progress.written !== progress.total) throw new Error('The download ended before all bytes arrived.');
		progress.phase = 'finishing'; publish();
		await bridge('download_finish', { id, expectedBytes: progress.total });
		committed = true;
	} catch (reason) {
		if (operation.signal.aborted) throw cancelled();
		throw reason instanceof Error ? reason : new Error(String(reason));
	} finally {
		// Native abort drops only its own temporary file. Finish atomically
		// replaces the destination after all bytes have been flushed.
		await reader?.cancel().catch(() => {});
		if (id && !committed) await bridge('download_abort', { id }).catch(() => {});
		signal.removeEventListener('abort', abort);
		operation.signal.removeEventListener('abort', cancelRead);
		desktopDownload.set(null);
	}
}

type SaveHandle = { createWritable: () => Promise<WritableStream<Uint8Array>> };
type SaveWindow = Window & { showSaveFilePicker?: (options: { suggestedName: string }) => Promise<SaveHandle> };

export async function saveDownload(filename: string, signal: AbortSignal, source: DownloadSource): Promise<void> {
	if (isTauri()) return streamDesktopDownload(filename, signal, source);
	signal.throwIfAborted();
	const picker = (window as SaveWindow).showSaveFilePicker;
	const handle = picker ? await picker.call(window, { suggestedName: filename }) : null;
	signal.throwIfAborted();
	const response = await source(signal);
	if (!response.ok) throw new Error(`Download failed (HTTP ${response.status}).`);
	if (!response.body) throw new Error('The download body is unavailable.');
	if (handle) return response.body.pipeTo(await handle.createWritable(), { signal });
	const reader = response.body.getReader(), chunks: Uint8Array[] = [];
	let size = 0;
	try {
		for (;;) {
			signal.throwIfAborted();
			const { done, value } = await reader.read();
			if (done) break;
			size += value.byteLength;
			if (size > 64 * 1024 * 1024) throw new Error('For exports larger than 64 MiB, use a browser supporting streamed file saving. The prepared export remains available.');
			chunks.push(value);
		}
	} catch (reason) { await reader.cancel().catch(() => {}); throw reason; }
	const url = URL.createObjectURL(new Blob(chunks as BlobPart[], { type: response.headers.get('content-type') || 'application/octet-stream' }));
	const link = document.createElement('a'); link.href = url; link.download = filename; link.click();
	window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function saveBlob(filename: string, blob: Blob, signal: AbortSignal): Promise<void> {
	return saveDownload(filename, signal, async () => new Response(blob, {
		headers: { 'content-type': blob.type || 'application/octet-stream', 'content-length': String(blob.size) }
	}));
}
