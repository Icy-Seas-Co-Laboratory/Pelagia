export const DEFAULT_API_SERVER = '/api';

export function normalizeServerBase(value: string): string | null {
  const candidate = value.trim().replace(/\/+$/, '');
  if (candidate === DEFAULT_API_SERVER) return candidate;
  try {
    const url = new URL(candidate);
    if (url.username || url.password || url.search || url.hash) return null;
    const loopback = ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname);
    if (url.protocol !== 'https:' && !(url.protocol === 'http:' && loopback)) return null;
    return `${url.origin}${url.pathname.replace(/\/+$/, '')}`;
  } catch {
    return null;
  }
}
