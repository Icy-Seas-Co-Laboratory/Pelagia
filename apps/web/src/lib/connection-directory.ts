export const DEFAULT_API_SERVER = '/api';
export const DEFAULT_SERVER = { name: 'This Pelagia server', url: DEFAULT_API_SERVER };

export type AdvertisedCredential = { name?: string; username: string; password: string; role?: string };

export type ServerEntry = {
  name: string; url: string; description?: string; access?: string[]; default?: boolean;
  // Public demonstration credentials, supplied only by the discovery document.
  credentials?: AdvertisedCredential[];
};

export function normalizeServerBase(value: string): string | null {
  const candidate = value.trim().replace(/\/+$/, '');
  if (candidate === DEFAULT_API_SERVER) return candidate;
  try {
    const url = new URL(candidate);
    if (url.username || url.password || url.search || url.hash) return null;
    if (url.protocol !== 'https:' && url.protocol !== 'http:') return null;
    return `${url.origin}${url.pathname.replace(/\/+$/, '')}`;
  } catch {
    return null;
  }
}

export function serverFromAddress(url: string): ServerEntry {
  return url === DEFAULT_API_SERVER ? DEFAULT_SERVER : { name: new URL(url).host, url };
}

export function parseServerEntry(value: unknown): ServerEntry | null {
  if (!value || typeof value !== 'object' || !('name' in value) || !('url' in value)) return null;
  if (typeof value.name !== 'string' || typeof value.url !== 'string') return null;
  const name = value.name.trim();
  const url = normalizeServerBase(value.url);
  return name && name.length <= 64 && url && url.length <= 400 ? { name, url } : null;
}

export function mergeServers(...lists: ServerEntry[][]): ServerEntry[] {
  const entries = new Map<string, ServerEntry>();
  for (const entry of lists.flat()) {
    if (!entries.has(entry.url)) entries.set(entry.url, entry);
  }
  return [...entries.values()];
}
