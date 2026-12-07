import type { PelagiaClient } from '@pelagia/api-client';
import { saveDownload } from '../downloads';

export function downloadArtifact(client: PelagiaClient, id: string, filename: string, signal: AbortSignal): Promise<void> {
	return downloadResponse(filename, signal, (active) => client.exportArtifactResponse(id, active));
}

export function downloadResponse(filename: string, signal: AbortSignal, source: (active: AbortSignal) => Promise<Response>): Promise<void> {
	return saveDownload(filename, signal, source);
}
