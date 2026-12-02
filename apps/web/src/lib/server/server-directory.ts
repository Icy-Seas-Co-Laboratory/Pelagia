import { DEFAULT_SERVER, mergeServers, normalizeServerBase, parseServerEntry, serverFromAddress } from '#lib/connection-directory';
import type { ServerEntry } from '#lib/connection-directory';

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
