import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { spawn } from 'node:child_process';
import { cp, mkdtemp, mkdir, rm } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { tmpdir } from 'node:os';
import { chromium, expect } from '@playwright/test';

test('native transfer progress stays cancellable above a Help dialog in both themes', { timeout: 30000 }, async () => {
  const upstream = createServer((request, response) => {
    response.writeHead(200, { 'content-type': 'application/json' });
    response.end(JSON.stringify(request.url === '/v2/capabilities'
      ? { version: 2, pipelines: ['versioned_roi_refinement.v1'] } : { status: 'ok' }));
  }).listen(0, '127.0.0.1');
  await once(upstream, 'listening');
  const reservation = createServer().listen(0, '127.0.0.1');
  await once(reservation, 'listening');
  const port = reservation.address().port;
  await new Promise((resolve) => reservation.close(resolve));
  const origin = `http://127.0.0.1:${port}`, token = 'c'.repeat(64);
  const directory = await mkdtemp(join(tmpdir(), 'pelagia-download-ui-'));
  await cp(resolve('apps/desktop-client/src-tauri/resources'), directory, { recursive: true });
  const child = spawn(join(directory, process.platform === 'win32' ? 'node.exe' : 'node'), ['desktop-entry.mjs'], {
    cwd: directory, env: { ...process.env, HOST: '127.0.0.1', PORT: String(port), ORIGIN: origin,
      PELAGIA_DESKTOP_SECRET: token, PELAGIA_DESKTOP_API: `http://127.0.0.1:${upstream.address().port}`,
      PELAGIA_SERVER_DIRECTORY: '[{"name":"Selected Pelagia server","url":"/api"}]' }
  });
  let browser;
  try {
    let ready = false;
    for (let attempt = 0; attempt < 100; attempt++) {
      if (child.exitCode !== null) throw new Error('Gateway exited before ready');
      try { ready = (await fetch(`${origin}/desktop/ready`, { headers: { 'x-pelagia-desktop-session': token } })).ok; } catch {}
      if (ready) break;
      await new Promise((resolve) => setTimeout(resolve, 100));
    }
    assert.ok(ready);
    browser = await chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 390, height: 820 } });
    await page.addInitScript(() => {
      globalThis.isTauri = true;
      window.nativeCalls = [];
      window.__TAURI_INTERNALS__ = { invoke: async (command, args, options) => {
        window.nativeCalls.push({ command, args, options });
        if (command === 'download_begin') { window.releaseWrite = undefined; return 'test-transfer'; }
        if (command === 'download_write') return new Promise((resolve) => { window.releaseWrite = () => resolve(args.byteLength); });
      } };
    });
    await page.goto(`${origin}/desktop/bootstrap?token=${token}`);
    await expect(page.getByRole('button', { name: 'Sign in', exact: true })).toBeVisible();
    await mkdir('.cache/desktop', { recursive: true });
    for (const theme of ['light', 'dark']) {
      await page.evaluate((theme) => {
        document.documentElement.dataset.theme = theme;
        window.dispatchEvent(new CustomEvent('pelagia:open-help', { detail: { topic: 'getting-started' } }));
      }, theme);
      const help = page.getByRole('dialog', { name: 'Get started' });
      await expect(help).toBeVisible();
      await help.getByRole('link', { name: 'Markdown source' }).click();
      const progress = page.getByRole('dialog', { name: 'Saving download' });
      await expect(progress).toBeVisible();
      await expect(progress.getByRole('button', { name: 'Cancel download' })).toBeFocused();
      await page.waitForFunction(() => typeof window.releaseWrite === 'function');
      const bounds = await progress.boundingBox();
      assert.ok(bounds.x >= 0 && bounds.x + bounds.width <= 390);
      await page.screenshot({ path: `.cache/desktop/download-progress-${theme}.png` });
      await progress.getByRole('button', { name: 'Cancel download' }).click();
      await expect(page.getByRole('dialog', { name: 'Cancelling download…' })).toBeVisible();
      await page.evaluate(() => window.releaseWrite());
      await expect(page.getByRole('dialog', { name: /Saving download|Cancelling download/ })).toHaveCount(0);
      await expect(help.getByRole('link', { name: 'Markdown source' })).toBeFocused();
      await help.getByRole('button', { name: 'Close help' }).click();
    }
    const commands = await page.evaluate(() => window.nativeCalls.map((call) => call.command));
    assert.equal(commands.filter((command) => command === 'download_abort').length, 2);
    assert.ok(!commands.includes('download_finish'));
  } finally {
    await browser?.close();
    child.kill(); if (child.exitCode === null) await once(child, 'exit');
    upstream.closeAllConnections(); await new Promise((resolve) => upstream.close(resolve));
    await rm(directory, { recursive: true, force: true });
  }
});
