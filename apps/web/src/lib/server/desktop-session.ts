import { randomBytes, timingSafeEqual } from 'node:crypto';

const COOKIE = 'pelagia_desktop_session';
const safeEqual = (a: string, b: string): boolean => {
  const left = Buffer.from(a), right = Buffer.from(b);
  return left.length === right.length && timingSafeEqual(left, right);
};

/** A desktop web server is private to the WebView, including its API proxy. */
export class DesktopSession {
  private redeemed = false;
  private readonly secret: string;
  private readonly origin: string;
  private readonly sessionSecret = randomBytes(32).toString('hex');

  constructor(secret: string, origin: string) {
    if (secret && (secret.length < 32 || !/^http:\/\/(?:127\.0\.0\.1|pelagia-[a-f0-9]{24}\.localhost):\d+$/.test(origin))) {
      throw new Error('Desktop web sessions require a strong secret and loopback origin.');
    }
    this.secret = secret;
    this.origin = origin;
  }

  authorize(request: Request): Response | null {
    if (!this.secret) return null;
    const url = new URL(request.url);
    const reject = (status = 401) => new Response('This desktop session is private.', {
      status, headers: { 'cache-control': 'no-store', 'referrer-policy': 'no-referrer' }
    });
    if (url.origin !== this.origin) return reject(403);
    if (url.pathname === '/desktop/ready' && request.method === 'GET') {
      return safeEqual(request.headers.get('x-pelagia-desktop-session') ?? '', this.secret)
        ? new Response('ready', { headers: { 'cache-control': 'no-store' } }) : reject();
    }
    if (url.pathname === '/desktop/bootstrap' && request.method === 'GET') {
      if (this.redeemed || !safeEqual(url.searchParams.get('token') ?? '', this.secret)) return reject();
      this.redeemed = true;
      return new Response(null, { status: 303, headers: {
        location: '/', 'set-cookie': `${COOKIE}=${this.sessionSecret}; HttpOnly; SameSite=Strict; Path=/`,
        'cache-control': 'no-store', 'referrer-policy': 'no-referrer'
      } });
    }
    const cookie = (request.headers.get('cookie') ?? '').split(';').map((part) => part.trim())
      .find((part) => part.startsWith(`${COOKIE}=`))?.slice(COOKIE.length + 1) ?? '';
    if (!this.redeemed || !safeEqual(cookie, this.sessionSecret)) return reject();
    if (!['GET', 'HEAD', 'OPTIONS'].includes(request.method) && request.headers.get('origin') !== this.origin) return reject(403);
    return null;
  }
}

export function desktopApiTarget(base: string, path: string, search: string): URL {
  const target = new URL(base);
  const loopback = ['127.0.0.1', 'localhost', '[::1]'].includes(target.hostname);
  if ((target.protocol !== 'https:' && !(target.protocol === 'http:' && loopback)) ||
      target.username || target.password || target.search || target.hash) {
    throw new Error('Choose an HTTPS API address or an HTTP loopback API address.');
  }
  const prefix = target.pathname.replace(/\/+$/, '');
  target.pathname = `${prefix}/${path.replace(/^\/+/, '')}`;
  if (prefix && target.pathname !== prefix && !target.pathname.startsWith(`${prefix}/`)) {
    throw new Error('The request path leaves the configured API prefix.');
  }
  target.search = search;
  return target;
}
