import assert from 'node:assert/strict';
import { mkdir } from 'node:fs/promises';
import { test } from 'node:test';
import { build } from 'esbuild';
import { chromium, expect } from '@playwright/test';

test('page confirmations work without native dialogs and preserve focus in both themes', async () => {
  const built = await build({
    entryPoints: ['packages/desktop-ui/src/confirmation.ts'], bundle: true,
    write: false, platform: 'browser', format: 'iife', globalName: 'Confirmation',
    loader: { '.css': 'empty' }
  });
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 390, height: 820 } });
    await page.setContent('<button id="trigger">Open confirmation</button>');
    await page.addStyleTag({ path: 'apps/web/src/app.css' });
    await page.addStyleTag({ path: 'packages/desktop-ui/src/confirmation.css' });
    await page.addScriptTag({ content: built.outputFiles[0].text });
    await page.evaluate(() => {
      window.confirm = () => { throw new Error('Native dialogs must not be used'); };
      document.getElementById('trigger').onclick = () => {
        window.result = 'pending';
        Confirmation.confirmAction('Stop this work? <img src=x onerror=alert(1)>').then((result) => { window.result = result; });
      };
    });
    await mkdir('.cache/desktop', { recursive: true });
    const colors = [];
    for (const theme of ['light', 'dark']) {
      await page.evaluate((theme) => { document.documentElement.dataset.theme = theme; }, theme);
      await page.getByRole('button', { name: 'Open confirmation' }).click();
      const dialog = page.getByRole('dialog', { name: 'Confirm action' });
      await expect(dialog).toBeVisible();
      await expect(dialog.getByRole('button', { name: 'Cancel' })).toBeFocused();
      await expect(dialog.locator('img')).toHaveCount(0);
      assert.equal(await page.evaluate(() => Confirmation.confirmAction('Another action?')), false);
      const bounds = await dialog.boundingBox();
      assert.ok(bounds.x >= 0 && bounds.x + bounds.width <= 390);
      colors.push(await dialog.evaluate((element) => ({ color: getComputedStyle(element).color, background: getComputedStyle(element).backgroundColor })));
      await page.screenshot({ path: `.cache/desktop/confirmation-${theme}.png` });
      await page.keyboard.press('Escape');
      await expect(dialog).toHaveCount(0);
      await expect.poll(() => page.evaluate(() => window.result)).toBe(false);
      await expect(page.getByRole('button', { name: 'Open confirmation' })).toBeFocused();
      await page.getByRole('button', { name: 'Open confirmation' }).click();
      await page.getByRole('button', { name: 'Continue', exact: true }).click();
      await expect.poll(() => page.evaluate(() => window.result)).toBe(true);
      await expect(page.getByRole('dialog')).toHaveCount(0);
    }
    assert.notDeepEqual(colors[0], colors[1]);
  } finally { await browser.close(); }
});
