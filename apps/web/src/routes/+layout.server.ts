import { readServerEntries, discoveredServerDirectory, SERVER_DIRECTORY_COOKIE } from '#lib/server/server-directory';
import type { LayoutServerLoad } from './$types';

export const load: LayoutServerLoad = async ({ cookies, setHeaders }) => {
  setHeaders({ 'cache-control': 'private, no-store' });
  return {
    ...await discoveredServerDirectory(readServerEntries(cookies.get(SERVER_DIRECTORY_COOKIE) ?? '[]')),
    desktop: Boolean(process.env.PELAGIA_DESKTOP_SECRET),
    desktopApi: process.env.PELAGIA_DESKTOP_SECRET ? process.env.PELAGIA_DESKTOP_API : undefined
  };
};
