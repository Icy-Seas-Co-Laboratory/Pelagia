import { parseServerEntry, type AdvertisedCredential, type ServerEntry } from '#lib/connection-directory';

export const DEFAULT_DISCOVERY_URL = 'https://pelagia.studio/discovery.json';
const MAX_BYTES = 128 * 1024;
const ACCESS = new Set(['public', 'vpn', 'lan', 'localhost']);
type Directory = { name: string; description?: string; instances: ServerEntry[]; rejected: number };
export type Discovery = { status: 'available' | 'unavailable'; directory?: Directory };

function text(value: unknown, max: number): string | undefined {
  return typeof value === 'string' && value.trim().length > 0 && value.length <= max ? value.trim() : undefined;
}

function parseCredentials(value: unknown): AdvertisedCredential[] | undefined {
  const accounts: AdvertisedCredential[] = [];
  for (const item of (Array.isArray(value) ? value.slice(0, 20) : [value])) {
    if (!item || typeof item !== 'object') continue;
    const credentials = item as Record<string, unknown>;
    const username = text(credentials.username, 128);
    // Preserve password whitespace exactly; these details are intentionally public.
    if (username && typeof credentials.password === 'string' && credentials.password.length > 0 && credentials.password.length <= 256) {
      accounts.push({ username, password: credentials.password,
        ...(text(credentials.name, 64) ? { name: text(credentials.name, 64) } : {}),
        ...(text(credentials.role, 64) ? { role: text(credentials.role, 64) } : {})
      });
    }
  }
  return accounts.length ? accounts : undefined;
}

export function parseDiscovery(value: unknown): Directory {
  if (!value || typeof value !== 'object') throw new Error('Invalid discovery document');
  const body = value as Record<string, unknown>;
  const name = text(body.name, 128);
  if (body.schema_version !== 1 || !name || !Array.isArray(body.instances) || body.instances.length > 100) {
    throw new Error('Unsupported discovery document');
  }
  const instances: ServerEntry[] = [];
  let rejected = 0;
  for (const value of body.instances) {
    const entry = parseServerEntry(value);
    if (!entry) { rejected++; continue; }
    const item = value as Record<string, unknown>;
    entry.description = text(item.description, 1000);
    entry.access = Array.isArray(item.access) ? [...new Set(item.access.filter((tag): tag is string => typeof tag === 'string' && ACCESS.has(tag)))] : [];
    entry.default = item.default === true;
    entry.credentials = parseCredentials(item.credentials);
    instances.push(entry);
  }
  return { name, description: text(body.description, 1000), instances, rejected };
}

/** Only deployment configuration chooses the source. Never fetch instance URLs here. */
export function createDiscoveryLoader(fetcher: typeof fetch = fetch, now = Date.now) {
  let cached: { source: string; expires: number; result: Promise<Discovery> } | undefined;
  return (source: string): Promise<Discovery> => {
    if (cached?.source === source && cached.expires > now()) return cached.result;
    const result = (async (): Promise<Discovery> => {
      try {
        const url = new URL(source);
        if (url.protocol !== 'https:' || url.username || url.password || url.search || url.hash) throw new Error('Invalid discovery URL');
        const response = await fetcher(url, {
          signal: AbortSignal.timeout(3_000), redirect: 'error', credentials: 'omit',
          headers: { accept: 'application/json' }, referrerPolicy: 'no-referrer'
        });
        if (!response.ok || !response.body || Number(response.headers.get('content-length')) > MAX_BYTES) {
          await response.body?.cancel();
          throw new Error('Discovery unavailable');
        }
        const reader = response.body.getReader();
        const chunks: Uint8Array[] = [];
        let size = 0;
        try {
          while (true) {
            const { value, done } = await reader.read();
            if (done) break;
            size += value.byteLength;
            if (size > MAX_BYTES) throw new Error('Discovery too large');
            chunks.push(value);
          }
        } finally { await reader.cancel(); }
        const bytes = new Uint8Array(size);
        let offset = 0;
        for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.length; }
        return { status: 'available', directory: parseDiscovery(JSON.parse(new TextDecoder().decode(bytes))) };
      } catch {
        // Do not expose fetch errors or remote response bodies in the sign-in screen.
        return { status: 'unavailable' };
      }
    })();
    const entry = { source, expires: now() + 5 * 60_000, result };
    cached = entry;
    void result.then((value) => { if (value.status === 'unavailable') entry.expires = now() + 30_000; });
    return result;
  };
}

export const loadDiscovery = createDiscoveryLoader();
