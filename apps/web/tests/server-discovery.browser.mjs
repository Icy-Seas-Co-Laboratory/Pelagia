import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createServer as httpServer } from 'node:http';
import { createServer as httpsServer } from 'node:https';
import { once } from 'node:events';
import { spawn, execFileSync } from 'node:child_process';
import { mkdtemp, readFile, rm, mkdir } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { tmpdir } from 'node:os';
import { chromium, expect } from '@playwright/test';

// Run after npm run build -w @pelagia/web. Uses a local trusted HTTPS directory.
test('hosted discovery sign-in, credentials, themes, viewport and offline fallback', { timeout: 60000 }, async (t) => {
  const directory = await mkdtemp(join(tmpdir(), 'pelagia-discovery-'));
  const key = join(directory, 'key.pem'), cert = join(directory, 'cert.pem');
  let upstream, browser;
  const children = [];
  try {
    execFileSync('openssl', ['req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', key, '-out', cert,
      '-days', '1', '-subj', '/CN=localhost', '-addext', 'subjectAltName=DNS:localhost,IP:127.0.0.1'], { stdio: 'ignore' });
    const calls = [];
    upstream = httpsServer({ key: await readFile(key), cert: await readFile(cert) }, (request, response) => {
      calls.push({ path: request.url, cookie: request.headers.cookie, authorization: request.headers.authorization });
      response.writeHead(request.url === '/missing' ? 404 : 200, { 'content-type': 'application/json' });
      response.end(JSON.stringify({ schema_version: 1, name: 'Icy Seas Pelagia Network', description: 'Scientific servers', instances: [
        { name: 'Production', url: 'https://production.test/api', description: 'Primary scientific processing server', access: ['vpn', 'lan'] },
        { name: 'Pelagia Demo', url: 'https://demo.test/api', description: 'Public demonstration and sample datasets', access: ['public'], default: true, credentials: [
          { name: 'Demo Viewer', username: 'demo', password: 'demo', role: 'viewer' },
          { name: 'Demo Manager', username: 'demo-manager', password: 'demo', role: 'manager' }
        ] },
        { name: 'Local Workstation', url: 'http://localhost:8000', access: ['localhost'] },
        { name: 'Unsupported URL', url: 'ftp://remote.test:8000' },
        { name: 'VPN server', url: 'http://100.64.0.22/pelagia/api', access: ['vpn'], credentials: [{ username: 'vpn-demo', password: 'vpn-demo' }] }
      ] }));
    }).listen(0, '127.0.0.1');
    await once(upstream, 'listening');
    const source = `https://127.0.0.1:${upstream.address().port}`;
    async function start(path, configured = '', discoverySource = source) {
      const reserve = httpServer().listen(0, '127.0.0.1');
      await once(reserve, 'listening');
      const port = reserve.address().port;
      await new Promise((done) => reserve.close(done));
      const origin = `http://127.0.0.1:${port}`;
      const child = spawn(process.execPath, ['build/index.js'], { cwd: resolve('apps/web'), env: {
        ...process.env, HOST: '127.0.0.1', PORT: String(port), ORIGIN: origin, NODE_EXTRA_CA_CERTS: cert,
        PELAGIA_DISCOVERY_URL: `${discoverySource}${path}`, PELAGIA_SERVER_DIRECTORY: configured,
        PELAGIA_DESKTOP_SECRET: ''
      }, stdio: ['ignore', 'ignore', 'pipe'] });
      children.push(child);
      let errors = '';
      child.stderr.on('data', (chunk) => { errors += chunk; });
      for (let attempt = 0; attempt < 100; attempt++) {
        if (child.exitCode !== null) throw new Error(errors || 'Web server exited');
        try { if ((await fetch(origin)).ok) return origin; } catch {}
        await new Promise((done) => setTimeout(done, 100));
      }
      throw new Error('Web server did not start: ' + errors);
    }
    const origin = await start('/discovery.json');
    browser = await chromium.launch({ headless: true });
    const context = await browser.newContext();
    const page = await context.newPage();
    const logins = [], errors = [];
    page.on('pageerror', (error) => errors.push(error.message));
    await page.route((url) => url.hostname.endsWith('.test') || url.hostname.startsWith('100.64.0.'), async (route) => {
      const request = route.request();
      if (request.url().endsWith('/auth/login')) {
        logins.push({ url: request.url(), body: request.postDataJSON() });
        await route.fulfill({ status: 401, json: { detail: 'Fixture login rejected' } });
      } else await route.fulfill({ json: request.url().endsWith('/v2/capabilities') ? { version: 2, pipelines: ['versioned_roi_refinement.v1'] } : { status: 'ok' } });
    });
    await page.goto(origin);
    assert.ok(!(await page.content()).includes(source), 'Discovery host configuration stays out of browser layout data');
    await expect(page.getByLabel('Server', { exact: true })).toHaveValue('https://demo.test/api');
    const serverPicker = page.getByLabel('Server', { exact: true });
    assert.deepEqual(await serverPicker.locator('optgroup').evaluateAll((groups) => groups.map((group) => group.label)), ['Local', 'LAN', 'VPN', 'Public']);
    await expect(serverPicker.locator('option').first()).toHaveAttribute('value', '/api');
    await expect(page.locator('.connection-status')).toHaveText('Available');
    await expect(page.getByText('Icy Seas Pelagia Network', { exact: true })).toBeVisible();
    await expect(page.getByText(/1 unsupported server entry/)).toBeVisible();
    await expect(page.getByLabel('Username')).toHaveValue('');
    await page.getByRole('button', { name: 'Use advertised demo credentials' }).click();
    await expect(page.getByLabel('Username')).toHaveValue('demo');
    await expect(page.getByLabel('Password', { exact: true })).toHaveValue('demo');
    assert.equal(logins.length, 0);
    await page.getByRole('button', { name: 'Sign in', exact: true }).click();
    await expect(page.getByRole('alert')).toHaveText('Fixture login rejected');
    assert.deepEqual(logins, [{ url: 'https://demo.test/api/auth/login', body: { username: 'demo', password: 'demo', project_selection: true } }]);
    await expect(page.getByLabel('Demo account')).toContainText('Demo Viewer · viewer');
    await page.getByLabel('Demo account').selectOption('1');
    await expect(page.getByLabel('Username')).toHaveValue('');
    await expect(page.getByLabel('Password', { exact: true })).toHaveValue('');
    await page.getByRole('button', { name: 'Use advertised demo credentials' }).click();
    await expect(page.getByLabel('Username')).toHaveValue('demo-manager');
    assert.equal(logins.length, 1);
    await page.getByLabel('Server', { exact: true }).selectOption('http://100.64.0.22/pelagia/api');
    await expect(page.locator('.connection-status')).toHaveText('Available');
    await expect(page.getByLabel('Username')).toHaveValue('');
    await expect(page.getByLabel('Demo account')).toHaveCount(0);
    await page.getByRole('button', { name: 'Use advertised demo credentials' }).click();
    await page.getByRole('button', { name: 'Sign in', exact: true }).click();
    await expect(page.getByRole('alert')).toHaveText('Fixture login rejected');
    assert.deepEqual(logins.at(-1), { url: 'http://100.64.0.22/pelagia/api/auth/login', body: { username: 'vpn-demo', password: 'vpn-demo', project_selection: true } });
    await page.getByLabel('Server', { exact: true }).selectOption('https://production.test/api');
    await expect(page.getByLabel('Username')).toHaveValue('');
    await expect(page.getByLabel('Password', { exact: true })).toHaveValue('');
    await expect(page.getByRole('button', { name: 'Use advertised demo credentials' })).toHaveCount(0);
    await expect(page.getByText(/Connect to the required network/)).toBeVisible();
    assert.equal(await page.evaluate(() => sessionStorage.getItem('pelagia.session.v1')), null);
    const screenshots = process.env.PELAGIA_DISCOVERY_SCREENSHOTS;
    if (screenshots) await mkdir(screenshots, { recursive: true });
    for (const theme of ['light', 'dark']) {
      await page.evaluate((theme) => localStorage.setItem('pelagia.theme.v1', theme), theme);
      for (const width of [1280, 390]) {
        await page.setViewportSize({ width, height: 900 });
        await page.reload();
        await expect(page.getByRole('button', { name: 'Sign in', exact: true })).toBeVisible();
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
        if (screenshots) await page.screenshot({ path: join(screenshots, `discovery-${theme}-${width}.png`), fullPage: true });
      }
    }
    const fallback = await start('/missing', '[{"name":"Configured local","url":"/api"}]');
    await page.goto(fallback);
    await expect(page.getByText(/Server discovery is unavailable/)).toBeVisible();
    await expect(page.getByLabel('Server', { exact: true })).toHaveValue('/api');
    await page.getByRole('button', { name: 'Add server' }).click();
    await page.getByLabel('Server name').fill('Personal server');
    await page.getByLabel('API address').fill('http://100.64.0.29/pelagia/api');
    await page.getByRole('button', { name: 'Save server' }).click();
    await expect(page.getByLabel('Server', { exact: true })).toHaveValue('http://100.64.0.29/pelagia/api');
    await page.reload();
    await expect(page.getByRole('option', { name: /Personal server/ })).toHaveCount(1);
    assert.ok((await context.cookies()).every((cookie) => !cookie.value.includes('password')));
    assert.ok(calls.every((call) => !call.cookie && !call.authorization));
    if (process.env.PELAGIA_DISCOVERY_LIVE === '1') {
      const live = await start('/discovery.json', '', 'https://pelagia.studio');
      await page.goto(live);
      await expect(page.getByText('Icy Seas Pelagia Network', { exact: true })).toBeVisible();
      await expect(page.getByLabel('Server', { exact: true })).toHaveValue('https://demo.pelagia.studio/pelagia-api');
      await expect(page.getByLabel('Demo account').locator('option')).toHaveCount(4);
      await expect(page.getByRole('option', { name: /Plankline-7/ })).toHaveCount(1);
      await expect(page.getByRole('option', { name: /Plankline-8/ })).toHaveCount(1);
      await expect(page.getByRole('option', { name: /Plankline-9/ })).toHaveCount(1);
      await page.getByRole('button', { name: 'Use advertised demo credentials' }).click();
      await expect(page.getByLabel('Username')).toHaveValue('demo-viewer');
      await expect(page.locator('.connection-status')).not.toHaveText('Checking…');
      t.diagnostic('Live demo browser status: ' + await page.locator('.connection-status').innerText());
      if (screenshots) await page.screenshot({ path: join(screenshots, 'discovery-live.png'), fullPage: true });
    }
    assert.deepEqual(errors, []);
  } finally {
    await browser?.close();
    for (const child of children) { child.kill(); if (child.exitCode === null) await once(child, 'exit'); }
    if (upstream) { upstream.closeAllConnections(); await new Promise((done) => upstream.close(done)); }
    await rm(directory, { recursive: true, force: true });
  }
});
