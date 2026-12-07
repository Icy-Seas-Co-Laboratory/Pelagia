import { json } from '@sveltejs/kit';
import { parseServerEntry } from '#lib/connection-directory';
import { readServerEntries, serverDirectory, SERVER_DIRECTORY_COOKIE } from '#lib/server/server-directory';
import type { RequestHandler } from './$types';

export const POST: RequestHandler = async ({ cookies, request, url }) => {
  if (process.env.PELAGIA_DESKTOP_SECRET) {
    return json({ message: 'Use the desktop Connection menu to choose another API.' }, { status: 409 });
  }
  if (request.headers.get('origin') !== url.origin) {
    return json({ message: 'Add servers from the Pelagia sign-in page.' }, { status: 403 });
  }
  const entry = parseServerEntry(await request.json().catch(() => null));
  if (!entry) {
    return json({ message: 'Enter a name and an HTTPS API address, /api, or a loopback HTTP address.' }, { status: 400 });
  }

  const personal = readServerEntries(cookies.get(SERVER_DIRECTORY_COOKIE) ?? '[]');
  const existing = serverDirectory(personal).find((server) => server.url === entry.url);
  if (existing) return json(existing);

  const saved = JSON.stringify([...personal, entry]);
  if (encodeURIComponent(saved).length > 3_000) {
    return json({ message: 'This browser’s server directory is full.' }, { status: 400 });
  }
  cookies.set(SERVER_DIRECTORY_COOKIE, saved, {
    path: '/',
    httpOnly: true,
    sameSite: 'lax',
    secure: url.protocol === 'https:',
    maxAge: 60 * 60 * 24 * 365
  });
  return json(entry, { status: 201 });
};
