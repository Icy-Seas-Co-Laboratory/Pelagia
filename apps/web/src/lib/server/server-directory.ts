import { DEFAULT_SERVER, mergeServers, normalizeServerBase, parseServerEntry, serverFromAddress } from '#lib/connection-directory';
import type { ServerEntry } from '#lib/connection-directory';
import { DEFAULT_DISCOVERY_URL, loadDiscovery } from '#lib/server/discovery';

export const SERVER_DIRECTORY_COOKIE = 'pelagia_servers';

export function readServerEntries(value: string): ServerEntry[] {
  try {
    const entries: unknown = JSON.parse(value);
    return Array.isArray(entries) ? entries.map(parseServerEntry).filter((entry) => entry !== null) : [];
  } catch {
    return [];
  }
}

export function serverDirectory(personal: ServerEntry[]): ServerEntry[] {
  const config = process.env.PELAGIA_SERVER_DIRECTORY?.trim() ?? '';
  const configured = config.startsWith('[') ? readServerEntries(config) : config.split(',').flatMap((value) => {
    const url = normalizeServerBase(value);
    return url ? [serverFromAddress(url)] : [];
  });
  return mergeServers(configured.length ? configured : [DEFAULT_SERVER], personal);
}

export async function discoveredServerDirectory(personal: ServerEntry[], loader = loadDiscovery) {
  const source = (process.env.PELAGIA_DISCOVERY_URL ?? DEFAULT_DISCOVERY_URL).trim();
  // Desktop connections must continue through the native authenticated gateway.
  if (!source || process.env.PELAGIA_DESKTOP_SECRET) return { servers: serverDirectory(personal), discovery: null };
  const discovery = await loader(source);
  const discovered = discovery.directory?.instances ?? [];
  const configured = serverDirectory([]);
  const hasConfig = Boolean(process.env.PELAGIA_SERVER_DIRECTORY?.trim());
  let servers = hasConfig
    ? mergeServers(configured, discovered, personal)
    : mergeServers(discovered, configured, personal);
  // Explicit deployment configuration owns the initial selection when present.
  if (hasConfig) servers = servers.map((entry, index) => ({ ...entry, default: index === 0 }));
  return { servers, discovery };
}
