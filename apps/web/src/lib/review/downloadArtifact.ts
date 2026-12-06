import type { PelagiaClient } from '@pelagia/api-client';

type SaveHandle = { createWritable: () => Promise<WritableStream<Uint8Array>> };
type SaveWindow = Window & { showSaveFilePicker?: (options: { suggestedName: string }) => Promise<SaveHandle> };

export async function downloadArtifact(client: PelagiaClient, id: string, filename: string, signal: AbortSignal): Promise<void> {
	return downloadResponse(filename, signal, () => client.exportArtifactResponse(id, signal));
}

export async function downloadResponse(filename: string, signal: AbortSignal, responseForDownload: () => Promise<Response>): Promise<void> {
	const picker = (window as SaveWindow).showSaveFilePicker;
	// Request the destination while the user's click still has browser activation.
	const handle = picker ? await picker.call(window, { suggestedName: filename }) : null;
	const response = await responseForDownload();
	if (!response.body) throw new Error('The export body is unavailable.');
	if (handle) {
		await response.body.pipeTo(await handle.createWritable(), { signal });
		return;
	}
	const maximum = 64 * 1024 * 1024;
	const reader = response.body.getReader(), chunks: Uint8Array[] = [];
	let size = 0;
	try {
		while (true) {
			const { done, value } = await reader.read();
			if (done) break;
			size += value.byteLength;
			if (size > maximum) throw new Error('For exports larger than 64 MiB, use a browser supporting streamed file saving. The prepared export remains available.');
			chunks.push(value);
		}
	} catch (reason) { await reader.cancel().catch(() => {}); throw reason; }
	const url = URL.createObjectURL(new Blob(chunks as BlobPart[], { type: response.headers.get('content-type') || 'application/octet-stream' }));
	const link = document.createElement('a'); link.href = url; link.download = filename; link.click();
	window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}
