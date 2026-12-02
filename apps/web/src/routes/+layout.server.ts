import { normalizeServerBase } from '#lib/connection-directory';
import type { LayoutServerLoad } from './$types';

export const load: LayoutServerLoad = () => ({
  servers: (process.env.PELAGIA_SERVER_DIRECTORY ?? '').split(',').flatMap((value) => {
    const server = normalizeServerBase(value);
    return server ? [server] : [];
  }),
});
