import { error } from '@sveltejs/kit';
import type { RequestHandler } from './$types';
import { desktopApiTarget } from '#lib/server/desktop-session';

const proxy: RequestHandler = async ({ request, params, url }) => {
  // Production browser deployments retain their existing external reverse proxy.
  if (!process.env.PELAGIA_DESKTOP_SECRET || !process.env.PELAGIA_DESKTOP_API) error(404, 'API proxy is not enabled.');
  let target: URL;
  try { target = desktopApiTarget(process.env.PELAGIA_DESKTOP_API, params.path ?? '', url.search); }
  catch { error(400, 'Invalid API path.'); }
  const headers = new Headers(request.headers);
  const connectionHeaders = (headers.get('connection') ?? '').split(',').map((name) => name.trim()).filter(Boolean);
  for (const name of [...headers.keys()]) {
    if (/^(x-forwarded-|proxy-)/i.test(name) || ['forwarded', 'via'].includes(name.toLowerCase())) headers.delete(name);
  }
  for (const name of ['host', 'cookie', 'origin', 'referer', 'connection', 'keep-alive', 'te', 'trailer', 'transfer-encoding', 'upgrade', 'content-length', 'x-pelagia-desktop-session', ...connectionHeaders]) headers.delete(name);
  // Request bodies and responses stay streamed, including image/media and SSE.
  const options: RequestInit & { duplex?: 'half' } = {
    method: request.method, headers, redirect: 'manual', signal: request.signal
  };
  if (!['GET', 'HEAD'].includes(request.method)) { options.body = request.body; options.duplex = 'half'; }
  let response: Response;
  try { response = await fetch(target, options); }
  catch { error(502, 'The selected Pelagia API is unavailable.'); }
  // Never turn an upstream redirect into credential forwarding or a proxy escape.
  if (response.status >= 300 && response.status < 400) {
    await response.body?.cancel();
    error(502, 'The API redirected this request. Configure its final API address.');
  }
  const outputHeaders = new Headers(response.headers);
  const responseConnectionHeaders = (response.headers.get('connection') ?? '').split(',').map((name) => name.trim()).filter(Boolean);
  for (const name of ['set-cookie', 'connection', 'keep-alive', 'proxy-connection', 'te', 'trailer', 'transfer-encoding', 'upgrade', 'content-encoding', 'content-length', 'access-control-allow-origin', 'access-control-allow-credentials', ...responseConnectionHeaders]) outputHeaders.delete(name);
  return new Response(response.body, { status: response.status, headers: outputHeaders });
};

export const GET = proxy;
export const HEAD = proxy;
export const POST = proxy;
export const PUT = proxy;
export const PATCH = proxy;
export const DELETE = proxy;
