import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createServer } from 'node:http';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { resolve } from 'node:path';
import { cp, mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

test('packaged production gateway protects sessions and streams authenticated API traffic', { timeout: 30000 }, async () => {
  let calls = 0, received;
  const upstream = createServer(async (request, response) => {
    calls++;
    received = request.headers;
    if (request.url === '/prefix/redirect') { response.writeHead(302, { location: 'https://other.invalid/' }); return response.end(); }
    if (request.url === '/prefix/events') {
      response.writeHead(200, { 'content-type': 'text/event-stream' }); response.write('data: first\n\n');
      return setTimeout(() => response.end('data: second\n\n'), 100);
    }
    const body = [];
    for await (const chunk of request) body.push(chunk);
    response.writeHead(200, { 'content-type': 'application/octet-stream', 'x-upstream-path': request.url });
    response.end(Buffer.concat(body));
  }).listen(0, '127.0.0.1');
  await once(upstream, 'listening');
  const reservation = createServer().listen(0, '127.0.0.1'); await once(reservation, 'listening');
  const port = reservation.address().port; await new Promise((resolve) => reservation.close(resolve));
  const origin = `http://127.0.0.1:${port}`, token = 'f'.repeat(64);
  // Isolate the bundle from the source tree and its node_modules.
  const isolated = await mkdtemp(join(tmpdir(), 'pelagia-client-bundle-'));
  await cp(resolve('apps/desktop-client/src-tauri/resources'), isolated, { recursive: true });
  const child = spawn(join(isolated, process.platform === 'win32' ? 'node.exe' : 'node'), [join(isolated, 'desktop-entry.mjs')], { cwd: isolated, env: {
    ...process.env, HOST: '127.0.0.1', PORT: String(port), ORIGIN: origin,
    PELAGIA_DESKTOP_SECRET: token, PELAGIA_DESKTOP_API: `http://127.0.0.1:${upstream.address().port}/prefix`,
    BODY_SIZE_LIMIT: 'Infinity', PELAGIA_SERVER_DIRECTORY: '[{"name":"Test server","url":"/api"}]'
  }, stdio: ['ignore', 'pipe', 'pipe'] });
  let logs = ''; child.stderr.on('data', (chunk) => { logs += chunk; });
  try {
    let ready = false;
    for (let attempt = 0; attempt < 100; attempt++) {
      if (child.exitCode !== null) throw new Error(`Packaged gateway exited: ${logs}`);
      try { ready = (await fetch(`${origin}/desktop/ready`, { headers: { 'x-pelagia-desktop-session': token } })).ok; } catch {}
      if (ready) break;
      await new Promise((resolve) => setTimeout(resolve, 100));
    }
    assert.ok(ready, logs);
    assert.equal((await fetch(`${origin}/api/data`)).status, 401); assert.equal(calls, 0);
    const bootstrap = await fetch(`${origin}/desktop/bootstrap?token=${token}`, { redirect: 'manual' });
    assert.equal(bootstrap.status, 303);
    const cookie = bootstrap.headers.get('set-cookie').split(';')[0];
    const headers = { cookie, origin, authorization: 'Bearer test-session', 'x-forwarded-for': 'spoofed', forwarded: 'for=spoofed', via: 'spoofed' };
    const body = Buffer.alloc(1024 * 1024, 37);
    const echoed = await fetch(`${origin}/api/echo?part=1`, { method: 'POST', headers, body });
    assert.equal(echoed.status, 200); assert.equal(echoed.headers.get('x-upstream-path'), '/prefix/echo?part=1');
    assert.deepEqual(Buffer.from(await echoed.arrayBuffer()), body);
    assert.equal(received.authorization, 'Bearer test-session'); assert.equal(received.cookie, undefined); assert.equal(received.origin, undefined);
    assert.equal(received['x-forwarded-for'], undefined); assert.equal(received.forwarded, undefined); assert.equal(received.via, undefined);
    assert.equal((await fetch(`${origin}/api/echo`, { method: 'POST', headers: { ...headers, origin: 'https://untrusted.invalid' } })).status, 403);
    const streamed = await fetch(`${origin}/api/events`, { headers });
    assert.match(streamed.headers.get('content-type'), /text\/event-stream/);
    const reader = streamed.body.getReader(), first = await reader.read();
    assert.match(new TextDecoder().decode(first.value), /first/);
    let remainder = '';
    for (;;) { const part = await reader.read(); if (part.done) break; remainder += new TextDecoder().decode(part.value); }
    assert.match(remainder, /second/);
    assert.equal((await fetch(`${origin}/api/redirect`, { headers })).status, 502);
    const page = await fetch(origin, { headers: { cookie } });
    assert.match(page.headers.get('content-security-policy') ?? '', /connect-src 'self'/);
    assert.match(page.headers.get('content-security-policy') ?? '', /img-src 'self' data: blob:/);
    assert.equal(page.status, 200); assert.match(await page.text(), /Pelagia/);
  } finally {
    child.kill(); if (child.exitCode === null) await once(child, 'exit');
    upstream.closeAllConnections(); await new Promise((resolve) => upstream.close(resolve));
    await rm(isolated, { recursive: true, force: true });
  }
});
