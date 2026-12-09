export const DEFAULT_API_SERVER = '/api';
export const DEFAULT_SERVER = { name: 'This Pelagia server', url: DEFAULT_API_SERVER };

export type AdvertisedCredential = { name?: string; username: string; password: string; role?: string };

export type ServerEntry = {
  name: string; url: string; description?: string; access?: string[]; default?: boolean;
  // Public demonstration credentials, supplied only by the discovery document.
  credentials?: AdvertisedCredential[];
};

export type ServerDirectoryGroup = {
  label: string;
  servers: ServerEntry[];
};

const SERVER_ACCESS_GROUPS: ReadonlyArray<{ key: string; label: string; access: string[] }> = [
  { key: 'local', label: 'Local', access: ['localhost'] },
  { key: 'lan', label: 'LAN', access: ['lan'] },
  { key: 'vpn', label: 'VPN', access: ['vpn'] },
  { key: 'public', label: 'Public', access: ['public'] },
];

function serverAccessGroup(entry: ServerEntry): string {
  if (entry.url === DEFAULT_API_SERVER) return 'local';
  try {
    const hostname = new URL(entry.url).hostname.toLowerCase();
    if (hostname === 'localhost' || hostname === '127.0.0.1' || hostname === '[::1]') return 'local';
  } catch { /* Entries have already been validated before reaching the picker. */ }
  for (const group of SERVER_ACCESS_GROUPS) {
    if (entry.access?.some((access) => group.access.includes(access))) return group.key;
  }
  return 'other';
}

/** Present local connections first, then group remote endpoints by their access path. */
export function groupServersByAccess(servers: ServerEntry[]): ServerDirectoryGroup[] {
  const groups = new Map<string, ServerEntry[]>();
  for (const entry of servers) {
    const key = serverAccessGroup(entry);
    const entries = groups.get(key) ?? [];
    if (entry.url === DEFAULT_API_SERVER) entries.unshift(entry);
    else entries.push(entry);
    groups.set(key, entries);
  }
  return [
    ...SERVER_ACCESS_GROUPS.map(({ key, label }) => ({ label, servers: groups.get(key) ?? [] })),
    { label: 'Other', servers: groups.get('other') ?? [] },
  ].filter((group) => group.servers.length > 0);
}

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
