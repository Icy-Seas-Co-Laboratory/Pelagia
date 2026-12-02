import type { LayoutServerLoad } from './$types';

// Connection discovery is intentionally browser-only. Server-side probing of a
// user supplied URL would turn the workspace into an SSRF proxy.
export const load: LayoutServerLoad = () => ({});
