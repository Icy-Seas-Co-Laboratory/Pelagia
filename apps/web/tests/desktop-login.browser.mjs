import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { spawn } from 'node:child_process';
import { cp, mkdtemp, rm } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { tmpdir } from 'node:os';
import { chromium, expect } from '@playwright/test';

test('desktop sign-in probes retain the private session without forwarding cookies', { timeout: 30000 }, async () => {
  const calls = [];
  const upstream = createServer((request, response) => {
    calls.push({ path: request.url, cookie: request.headers.cookie });
    response.writeHead(200, { 'content-type': 'application/json' });
    response.end(JSON.stringify(request.url === '/v2/capabilities'
      ? { version: 2, pipelines: ['versioned_roi_refinement.v1'] }
      : { status: 'ok' }));
  }).listen(0, '127.0.0.1');
  await once(upstream, 'listening');
  const reservation = createServer().listen(0, '127.0.0.1');
  await once(reservation, 'listening');
  const port = reservation.address().port;
  await new Promise((resolve) => reservation.close(resolve));
  const origin = `http://127.0.0.1:${port}`, secret = 'b'.repeat(64);
  const directory = await mkdtemp(join(tmpdir(), 'pelagia-login-'));
  await cp(resolve('apps/desktop-client/src-tauri/resources'), directory, { recursive: true });
  const child = spawn(join(directory, process.platform === 'win32' ? 'node.exe' : 'node'), ['desktop-entry.mjs'], {
    cwd: directory, env: { ...process.env, HOST: '127.0.0.1', PORT: String(port), ORIGIN: origin,
      PELAGIA_DESKTOP_SECRET: secret, PELAGIA_DESKTOP_API: `http://127.0.0.1:${upstream.address().port}`,
      PELAGIA_SERVER_DIRECTORY: '[{"name":"Selected Pelagia server","url":"/api"}]' }
  });
  let errors = '', browser;
  child.stderr.on('data', (chunk) => { errors += chunk; });
  try {
    let ready = false;
    for (let attempt = 0; attempt < 100; attempt++) {
      if (child.exitCode !== null) throw new Error(errors || 'Gateway exited');
      try { ready = (await fetch(`${origin}/desktop/ready`, { headers: { 'x-pelagia-desktop-session': secret } })).ok; } catch {}
      if (ready) break;
      await new Promise((resolve) => setTimeout(resolve, 100));
    }
    assert.ok(ready, errors);
    browser = await chromium.launch({ headless: true });
    const page = await browser.newPage();
    await page.goto(`${origin}/desktop/bootstrap?token=${secret}`);
    await expect(page.locator('.connection-status')).toHaveText('Available');
    await expect(page.getByRole('button', { name: 'Sign in', exact: true })).toBeVisible();
    assert.ok(calls.some((call) => call.path === '/health'));
    assert.ok(calls.some((call) => call.path === '/v2/capabilities'));
    assert.ok(calls.every((call) => call.cookie === undefined));
  } finally {
    await browser?.close();
    child.kill();
    if (child.exitCode === null) await once(child, 'exit');
    upstream.closeAllConnections();
    await new Promise((resolve) => upstream.close(resolve));
    await rm(directory, { recursive: true, force: true });
  }
});
