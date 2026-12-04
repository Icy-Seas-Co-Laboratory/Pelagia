import type { PelagiaClient } from '@pelagia/api-client';
import { emptyCapabilities, type CapabilityBundle } from './types';

export async function loadPresetCapabilities(client: PelagiaClient, signal: AbortSignal): Promise<CapabilityBundle> {
 return client.request<CapabilityBundle>('/v2/preset-options', { signal });
}

export { emptyCapabilities };
