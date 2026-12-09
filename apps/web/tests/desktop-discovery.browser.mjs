import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createServer } from 'node:http';
import { createServer as httpsServer } from 'node:https';
import { once } from 'node:events';
import { spawn, execFileSync } from 'node:child_process';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { tmpdir } from 'node:os';
import { chromium, expect } from '@playwright/test';

// Uses the current production web build, rather than previously assembled resources.
test('desktop discovery advertises the selected HTTP API through its private gateway', { timeout: 45000 }, async () => {
  const directory = await mkdtemp(join(tmpdir(), 'pelagia-desktop-discovery-'));
  const calls = [], children = [];
  let api, discovery, browser;
  try {
    api = createServer((request, response) => {
      calls.push({ path: request.url, cookie: request.headers.cookie, origin: request.headers.origin });
      const chunks = [];
      request.on('data', chunk => chunks.push(chunk));
      request.on('end', () => {
        if (request.url.endsWith('/auth/login')) calls.at(-1).body = JSON.parse(Buffer.concat(chunks));
        response.writeHead(request.url.endsWith('/auth/login') ? 401 : 200, { 'content-type': 'application/json' });
        response.end(JSON.stringify(request.url.endsWith('/auth/login') ? { detail: 'Fixture login rejected' }
          : request.url.endsWith('/v2/capabilities') ? { version: 2, pipelines: ['versioned_roi_refinement.v1'] } : { status: 'ok' }));
      });
    }).listen(0, '127.0.0.1');
    await once(api, 'listening');
    const target = `http://127.0.0.1:${api.address().port}/pelagia/api`;
    const key = join(directory, 'key.pem'), cert = join(directory, 'cert.pem');
    execFileSync('openssl', ['req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', key, '-out', cert,
      '-days', '1', '-subj', '/CN=localhost', '-addext', 'subjectAltName=IP:127.0.0.1'], { stdio: 'ignore' });
    discovery = httpsServer({ key: await readFile(key), cert: await readFile(cert) }, (request, response) => {
      assert.equal(request.headers.authorization, undefined);
      assert.equal(request.headers.cookie, undefined);
      response.writeHead(200, { 'content-type': 'application/json' });
      response.end(JSON.stringify({ schema_version: 1, name: 'Desktop Network', instances: [
        { name: 'VPN science server', url: target, access: ['vpn'], credentials: [{ name: 'Viewer', username: 'viewer', password: 'public' }] },
        { name: 'Other server', url: 'https://other.invalid/api', credentials: [{ username: 'other', password: 'other' }] }
      ] }));
    }).listen(0, '127.0.0.1');
    await once(discovery, 'listening');
    async function start(source) {
      const reserve = createServer().listen(0, '127.0.0.1');
      await once(reserve, 'listening');
      const port = reserve.address().port;
      await new Promise(done => reserve.close(done));
      const origin = `http://127.0.0.1:${port}`, secret = 'a'.repeat(64);
      const child = spawn(process.execPath, ['build/index.js'], { cwd: resolve('apps/web'), env: {
        ...process.env, HOST: '127.0.0.1', PORT: String(port), ORIGIN: origin, NODE_EXTRA_CA_CERTS: cert,
        PELAGIA_DESKTOP_SECRET: secret, PELAGIA_DESKTOP_API: target,
        PELAGIA_SERVER_DIRECTORY: '[{"name":"Selected Pelagia server","url":"/api"}]', PELAGIA_DISCOVERY_URL: source
      }, stdio: ['ignore', 'ignore', 'pipe'] });
      children.push(child);
      let errors = '';
      child.stderr.on('data', chunk => { errors += chunk; });
      for (let attempt = 0; attempt < 100; attempt++) {
        if (child.exitCode !== null) throw new Error(errors);
        try {
          if ((await fetch(`${origin}/desktop/ready`, { headers: { 'x-pelagia-desktop-session': secret } })).ok) {
            assert.equal((await fetch(origin)).status, 401);
            return `${origin}/desktop/bootstrap?token=${secret}`;
          }
        } catch {}
        await new Promise(done => setTimeout(done, 100));
      }
      throw new Error('Gateway not ready: ' + errors);
    }
    browser = await chromium.launch({ headless: true });
    const page = await browser.newPage();
    const external = [];
    page.on('request', request => { if (new URL(request.url()).hostname === 'other.invalid') external.push(request.url()); });
    await page.goto(await start(`https://127.0.0.1:${discovery.address().port}/discovery.json`));
    await expect(page.getByText('Desktop Network', { exact: true })).toBeVisible();
    assert.ok(!(await page.content()).includes('other.invalid'), 'Unselected directory entries stay out of desktop page data');
    const selector = page.getByLabel('Server', { exact: true });
    await expect(selector).toHaveValue('/api');
    await expect(selector.locator('option')).toHaveCount(1);
    await expect(selector).toContainText('VPN science server');
    await expect(page.locator('.connection-status')).toHaveText('Available');
    await expect(page.getByText(/Connect to the required network/)).toBeVisible();
    await expect(page.getByLabel('Username')).toHaveValue('');
    await page.getByRole('button', { name: 'Use advertised demo credentials' }).click();
    await expect(page.getByLabel('Username')).toHaveValue('viewer');
    await page.getByRole('button', { name: 'Sign in', exact: true }).click();
    await expect(page.getByRole('alert')).toHaveText('Fixture login rejected');
    assert.deepEqual(calls.find(call => call.path.endsWith('/auth/login')).body,
      { username: 'viewer', password: 'public', project_selection: true });
    assert.ok(calls.every(call => call.path.startsWith('/pelagia/api/') && !call.cookie && !call.origin));
    assert.deepEqual(external, []);
    const offline = await browser.newPage();
    await offline.goto(await start(''));
    await expect(offline.locator('.connection-status')).toHaveText('Available');
    await expect(offline.getByRole('button', { name: 'Use advertised demo credentials' })).toHaveCount(0);
    await expect(offline.getByLabel('Server', { exact: true })).toContainText('Selected Pelagia server');
  } finally {
    await browser?.close();
    for (const child of children) { child.kill(); if (child.exitCode === null) await once(child, 'exit'); }
    for (const server of [api, discovery]) if (server) { server.closeAllConnections(); await new Promise(done => server.close(done)); }
    await rm(directory, { recursive: true, force: true });
  }
});
