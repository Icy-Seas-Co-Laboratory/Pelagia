import assert from 'node:assert/strict';
import { test } from 'node:test';
import { DesktopSession, desktopApiTarget } from '../src/lib/server/desktop-session.ts';

const secret = 'a'.repeat(64), origin = 'http://127.0.0.1:45678';
const request = (path, options) => new Request(`${origin}${path}`, options);

test('desktop bootstrap is single-use and protects API, SSR and event requests', () => {
  const session = new DesktopSession(secret, origin);
  for (const path of ['/', '/api/auth/login', '/api/jobs/stream', '/servers']) assert.equal(session.authorize(request(path)).status, 401);
  assert.equal(session.authorize(request('/desktop/bootstrap?token=wrong')).status, 401);
  const bootstrap = session.authorize(request(`/desktop/bootstrap?token=${secret}`));
  assert.equal(bootstrap.status, 303);
  assert.match(bootstrap.headers.get('set-cookie'), /HttpOnly; SameSite=Strict/);
  const cookie = bootstrap.headers.get('set-cookie').split(';')[0];
  assert.notEqual(cookie, `pelagia_desktop_session=${secret}`);
  assert.equal(session.authorize(request(`/desktop/bootstrap?token=${secret}`)).status, 401);
  assert.equal(session.authorize(request('/api/jobs/stream', { headers: { cookie } })), null);
});

test('desktop rejects cross-origin mutation and host confusion; readiness is private', () => {
  const session = new DesktopSession(secret, origin);
  const cookie = session.authorize(request(`/desktop/bootstrap?token=${secret}`)).headers.get('set-cookie').split(';')[0];
  assert.equal(session.authorize(request('/api/x', { method: 'POST', headers: { cookie, origin: 'https://other.example' } })).status, 403);
  assert.equal(session.authorize(request('/api/x', { method: 'POST', headers: { cookie, origin } })), null);
  assert.equal(session.authorize(new Request('http://localhost:45678/', { headers: { cookie } })).status, 403);
  assert.equal(session.authorize(request('/desktop/ready')).status, 401);
  assert.equal(session.authorize(request('/desktop/ready', { headers: { 'x-pelagia-desktop-session': secret } })).status, 200);
});

test('browser deployments have no desktop gate and upstream paths cannot replace the API origin', () => {
  assert.equal(new DesktopSession('', '').authorize(request('/')), null);
  assert.equal(desktopApiTarget('https://api.example/prefix', '//evil.example/image', '?x=1').href, 'https://api.example/prefix/evil.example/image?x=1');
  assert.equal(desktopApiTarget('http://100.64.0.22/pelagia/api', 'health', '').href, 'http://100.64.0.22/pelagia/api/health');
  assert.throws(() => desktopApiTarget('ftp://remote.example', 'x', ''));
  assert.throws(() => desktopApiTarget('https://user:secret@example.org', 'x', ''));
  assert.throws(() => desktopApiTarget('https://api.example/prefix', '../admin', ''));
  assert.throws(() => desktopApiTarget('https://api.example/prefix', '%2e%2e/admin', ''));
});
