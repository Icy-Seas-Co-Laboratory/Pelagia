import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createServer } from 'node:http';
import { mkdir, readFile } from 'node:fs/promises';
import { join, resolve, extname } from 'node:path';
import { once } from 'node:events';
import { chromium, expect } from '@playwright/test';

const frontend = resolve('apps/desktop-client/frontend');
const directory = {
  enabled: true,
  name: 'Icy Seas Pelagia Network',
  description: 'Scientific processing servers',
  rejected: 1,
  instances: [
    { name: 'Public demo', description: 'Sample datasets', url: 'https://demo.pelagia.studio/api', access: ['public'], default: true },
    { name: 'VPN server', url: 'http://100.64.0.22/pelagia/api', access: ['vpn'] },
  ],
};

test('native connection discovery is advisory and never overrides a saved or manual choice', { timeout: 30000 }, async () => {
  const server = createServer(async (request, response) => {
    const file = request.url === '/' ? 'index.html' : request.url.slice(1);
    if (!['index.html', 'settings.js', 'style.css'].includes(file)) return response.writeHead(404).end();
    response.writeHead(200, { 'content-type': extname(file) === '.js' ? 'text/javascript' : extname(file) === '.css' ? 'text/css' : 'text/html' });
    response.end(await readFile(resolve(frontend, file)));
  }).listen(0, '127.0.0.1');
  await once(server, 'listening');
  let browser;
  const screenshots = process.env.PELAGIA_DISCOVERY_SCREENSHOTS;
  if (screenshots) await mkdir(screenshots, { recursive: true });
  try {
    browser = await chromium.launch({ headless: true });
    async function open(preferences, { delayedPreferences = false, delayedDiscovery = false } = {}) {
      const page = await browser.newPage();
      await page.addInitScript(({ preferences, directory, delayedPreferences, delayedDiscovery }) => {
        window.__TAURI__ = { core: { invoke(command) {
          if (command === 'client_preferences') return delayedPreferences
            ? new Promise((resolve) => { window.resolvePreferences = resolve; }) : Promise.resolve(preferences);
          if (command === 'discover_servers') return delayedDiscovery
            ? new Promise((resolve) => { window.resolveDiscovery = resolve; }) : Promise.resolve(directory);
          if (command === 'connect') return Promise.resolve();
          return Promise.reject(new Error(`Unexpected command: ${command}`));
        } } };
      }, { preferences, directory, delayedPreferences, delayedDiscovery });
      await page.goto(`http://127.0.0.1:${server.address().port}/`);
      if (!delayedPreferences && !delayedDiscovery) await expect(page.getByText('Icy Seas Pelagia Network', { exact: true })).toBeVisible();
      return page;
    }

    const fresh = await open({ api: 'http://127.0.0.1:8000', recent: [], isFresh: true });
    await expect(fresh.getByLabel('API address')).toHaveValue('https://demo.pelagia.studio/api');
    await expect(fresh.getByText('1 unsupported server entry was ignored.')).toBeVisible();
    await fresh.getByRole('button', { name: 'Use VPN server' }).click();
    await expect(fresh.getByLabel('API address')).toHaveValue('http://100.64.0.22/pelagia/api');
    await fresh.setViewportSize({ width: 390, height: 800 });
    assert.ok(await fresh.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    if (screenshots) await fresh.screenshot({ path: join(screenshots, 'desktop-client-discovery-light-390.png'), fullPage: true });
    await fresh.emulateMedia({ colorScheme: 'dark' });
    await expect(fresh.getByRole('button', { name: 'Open Pelagia' })).toBeVisible();
    if (screenshots) await fresh.screenshot({ path: join(screenshots, 'desktop-client-discovery-dark-390.png'), fullPage: true });

    const saved = await open({ api: 'http://saved.internal:8000/api', recent: ['http://saved.internal:8000/api'], isFresh: false });
    await expect(saved.getByLabel('API address')).toHaveValue('http://saved.internal:8000/api');
    await expect(saved.getByRole('option', { name: 'http://saved.internal:8000/api' })).toHaveCount(1);

    const delayedPrefs = await open({ api: 'http://saved.internal:8000/api', recent: [], isFresh: false }, { delayedPreferences: true });
    await delayedPrefs.getByLabel('API address').fill('http://manual.internal:8000/api');
    await delayedPrefs.evaluate((preferences) => window.resolvePreferences(preferences), { api: 'http://saved.internal:8000/api', recent: [], isFresh: false });
    await expect(delayedPrefs.getByLabel('API address')).toHaveValue('http://manual.internal:8000/api');

    const delayedDirectory = await open({ api: 'http://127.0.0.1:8000', recent: [], isFresh: true }, { delayedDiscovery: true });
    await delayedDirectory.getByLabel('API address').fill('http://manual.internal:8000/api');
    await delayedDirectory.getByRole('button', { name: 'Open Pelagia' }).click();
    await delayedDirectory.evaluate((directory) => window.resolveDiscovery(directory), directory);
    await expect(delayedDirectory.getByLabel('API address')).toHaveValue('http://manual.internal:8000/api');

    const submittedDefault = await open({ api: 'http://127.0.0.1:8000', recent: [], isFresh: true }, { delayedDiscovery: true });
    await submittedDefault.getByRole('button', { name: 'Open Pelagia' }).click();
    await submittedDefault.evaluate((directory) => window.resolveDiscovery(directory), directory);
    await expect(submittedDefault.getByLabel('API address')).toHaveValue('http://127.0.0.1:8000');
    await Promise.all([fresh.close(), saved.close(), delayedPrefs.close(), delayedDirectory.close(), submittedDefault.close()]);
  } finally {
    await browser?.close();
    await new Promise((done) => server.close(done));
  }
});
