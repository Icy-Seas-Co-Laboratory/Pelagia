import type { Handle } from '@sveltejs/kit/hooks';
import { DesktopSession } from '#lib/server/desktop-session';

const session = new DesktopSession(process.env.PELAGIA_DESKTOP_SECRET ?? '', process.env.ORIGIN ?? '');

export const handle: Handle = async ({ event, resolve }) => {
  const denied = session.authorize(event.request);
  if (denied) return denied;
  const response = await resolve(event);
  if (process.env.PELAGIA_DESKTOP_SECRET) {
    response.headers.set('referrer-policy', 'no-referrer');
    response.headers.set('cache-control', 'private, no-store');
  }
  return response;
};
