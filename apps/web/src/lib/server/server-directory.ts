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
  // Keep the same-origin API available first even when a deployment also
  // publishes remote servers. Keep the configured first entry as the default.
  const local = configured.find((entry) => entry.url === DEFAULT_SERVER.url) ?? DEFAULT_SERVER;
  const servers = mergeServers([local], configured.filter((entry) => entry.url !== DEFAULT_SERVER.url), personal);
  const configuredDefault = configured[0];
  return configuredDefault && configuredDefault.url !== DEFAULT_SERVER.url
    ? servers.map((entry) => ({ ...entry, default: entry.url === configuredDefault.url }))
    : servers;
}

export async function discoveredServerDirectory(personal: ServerEntry[], loader = loadDiscovery) {
  const source = (process.env.PELAGIA_DISCOVERY_URL ?? DEFAULT_DISCOVERY_URL).trim();
  const desktop = Boolean(process.env.PELAGIA_DESKTOP_SECRET);
  const gateway = { name: serverDirectory([]).find((entry) => entry.url === '/api')?.name ?? 'Selected Pelagia server', url: '/api' };
  if (!source) return { servers: desktop ? [gateway] : serverDirectory(personal), discovery: null };
  const discovery = await loader(source);
  const discovered = discovery.directory?.instances ?? [];
  if (desktop) {
    // Discovery supplies labels and public account hints for this endpoint.
    // Every request still goes through the one native-selected private gateway.
    const selected = normalizeServerBase(process.env.PELAGIA_DESKTOP_API ?? '');
    const advertised = discovered.find((entry) => entry.url === selected);
    return {
      servers: [advertised ? { ...advertised, url: '/api' } : gateway],
      discovery: discovery.directory
        ? { ...discovery, directory: { ...discovery.directory, instances: [] } }
        : discovery
    };
  }
  const configured = serverDirectory([]);
  const hasConfig = Boolean(process.env.PELAGIA_SERVER_DIRECTORY?.trim());
  const servers = mergeServers(configured, discovered, personal);
  // Explicit deployment configuration owns the initial selection when present.
  const configuredDefault = configured.find((entry) => entry.default) ?? configured[0];
  return {
    servers: hasConfig ? servers.map((entry) => ({ ...entry, default: entry.url === configuredDefault.url })) : servers,
    discovery
  };
}
