import assert from 'node:assert/strict';
import { execFileSync, spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdir, mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { createInterface } from 'node:readline';
import { test } from 'node:test';
import { chromium, webkit, expect } from '@playwright/test';
import { build, preview } from 'vite';

const app = resolve(import.meta.dirname, '..');
const python = resolve(app, '../../.venv/bin/python');

test('curates and exports a real Oracle SQLite dataset through the Registry workspace', { timeout: 45_000 }, async () => {
  const temporary = await mkdtemp(join(tmpdir(), 'registry-browser-'));
  const source = join(temporary, 'source.sqlite');
  const destination = join(temporary, 'export.sqlite');
  const mask = join(temporary, 'mask.sqlite');
  const large = join(temporary, 'large.sqlite');
  const project = join(temporary, 'project');
  const library = join(temporary, 'image-library');
  let browser;
  let sidecar;
  let server;
  try {
    execFileSync(python, [join(import.meta.dirname, 'make_browser_fixture.py'), source, library, mask, large]);
    const originalSource = await readFile(source);
    await mkdir(project);
    const dist = join(temporary, 'frontend');
    await build({ root: app, build: { outDir: dist, emptyOutDir: true } });
    server = await preview({ root: app, build: { outDir: dist }, preview: { host: '127.0.0.1', port: 0 } });
    sidecar = spawn(python, [join(app, 'service/pelagic_registry_service.py')], {
      stdio: ['pipe', 'pipe', 'inherit'],
    });
    const lines = createInterface({ input: sidecar.stdout })[Symbol.asyncIterator]();
    let pending = Promise.resolve();
    function call(request) {
      const operation = pending.then(async () => {
        sidecar.stdin.write(`${JSON.stringify(request)}\n`);
        const reply = await lines.next();
        assert.equal(reply.done, false, 'Registry service exited unexpectedly');
        const output = JSON.parse(reply.value);
        if (output.error) throw new Error(output.error);
        return output.result;
      });
      pending = operation.catch(() => {});
      return operation;
    }

    browser = await (process.env.PELAGIC_REGISTRY_BROWSER === 'webkit' ? webkit : chromium).launch();
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });
    page.setDefaultTimeout(8_000);
    const pageErrors = [];
    page.on('pageerror', (error) => pageErrors.push(error.message));
    const folders = [project, library];
    const databases = [source, source, mask, large];
    await page.exposeFunction('registryTestInvoke', async (command, args) => {
      if (command === 'pick_dataset_file') return { path: databases.shift() };
      if (command === 'pick_directory') return { path: folders.shift() };
      if (command === 'save_export_file') return { path: destination };
      assert.equal(command, 'registry_call');
      return call(args.request);
    });
    await page.addInitScript(() => {
      window.__TAURI_INTERNALS__ = { invoke: (...args) => window.registryTestInvoke(...args) };
    });
    const captures = process.env.PELAGIC_REGISTRY_QA_CAPTURE;
    if (captures) await mkdir(captures, { recursive: true });
    await page.goto(server.resolvedUrls.local[0]);
    await page.locator('.command-menu summary').filter({ hasText: /^Open$/ }).click();
    await page.getByRole('button', { name: 'New project', exact: true }).click();
    const createProject = page.getByRole('dialog', { name: 'Create project' });
    await createProject.getByLabel('Name', { exact: true }).fill('Registry Browser');
    await createProject.getByLabel('Shortname').fill('registry-browser');
    await createProject.getByRole('button', { name: 'Choose workspace' }).click();
    await expect(createProject).toBeHidden();
    await page.locator('.command-menu summary').filter({ hasText: /^Open$/ }).click();
    await page.getByRole('button', { name: 'Open project', exact: true }).click();
    await expect(page.getByRole('dialog', { name: 'Open project' })).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog', { name: 'Open project' })).toBeHidden();
    await page.locator('.command-menu summary').filter({ hasText: /^Import$/ }).click();
    await page.getByRole('button', { name: 'Import as collection', exact: true }).click();
    await expect(page.locator('.roi-tile')).toHaveCount(10);
    const editedTile = page.locator('.roi-tile').filter({ hasText: 'station-03-roi-000.png' });
    await expect(editedTile).toContainText('copepod');
    await page.getByRole('button', { name: '1:1', exact: true }).click();
    const originalTile = editedTile.locator('.thumbnail');
    await expect(originalTile).toHaveAttribute('data-raster', 'intrinsic');
    await expect.poll(() => originalTile.evaluate((tile) => {
      const image = tile.querySelector('img');
      const rect = image.getBoundingClientRect();
      return [Math.round(rect.width * devicePixelRatio), Math.round(rect.height * devicePixelRatio)];
    })).toEqual([28, 184]);
    if (captures) await page.screenshot({ path: join(captures, 'registry-original-pixels.png') });
    const scale = page.getByRole('slider', { name: 'Scale' });
    await expect(scale).toHaveAttribute('min', '0.1');
    await expect(scale).toHaveAttribute('max', '10');
    await scale.fill('10');
    await expect.poll(() => originalTile.evaluate((tile) => Math.round(tile.getBoundingClientRect().width * devicePixelRatio))).toBe(280);
    await scale.fill('0.1');
    await expect.poll(() => originalTile.evaluate((tile) => Math.round(tile.getBoundingClientRect().height * devicePixelRatio))).toBe(18);
    await page.getByRole('button', { name: 'Fit tiles', exact: true }).click();
    await editedTile.focus();
    await page.keyboard.press('Space');
    await expect(editedTile).toHaveAttribute('aria-pressed', 'true');
    await expect(page.locator('.focus-preview img')).toBeVisible();
    await expect.poll(() => page.locator('.focus-preview img').evaluate((img) => img.naturalWidth)).toBeGreaterThan(0);
    const classification = page.getByLabel('Classification', { exact: true });
    await classification.fill('detritus');
    await page.getByRole('textbox', { name: 'Actor' }).fill('browser curator');
    await page.getByRole('button', { name: 'Assign label' }).click();
    await expect(editedTile).toContainText('detritus');
    await editedTile.focus();
    await page.keyboard.press('v');
    await expect(editedTile).toContainText(/verified/i);
    const targetTag = page.getByLabel('Target descriptor');
    await targetTag.fill('damaged');
    await targetTag.press('Enter');
    await expect(editedTile).toContainText('damaged');
    await page.getByRole('button', { name: 'Metadata and provenance' }).click();
    const metadata = page.getByRole('dialog', { name: 'Dataset metadata', exact: true });
    await expect(metadata).toHaveCSS('background-color', 'rgb(24, 35, 40)');
    await expect(metadata.locator('header')).toHaveCSS('background-color', 'rgb(24, 35, 40)');
    if (captures) await metadata.screenshot({ path: join(captures, 'registry-metadata-dark.png') });
    await metadata.getByLabel('Title', { exact: true }).fill('Reviewed ROI fixture');
    await metadata.getByRole('button', { name: 'Save metadata' }).click();
    await expect(metadata).toBeHidden();
    await page.getByRole('button', { name: 'Table', exact: true }).click();
    await expect(page.getByRole('row')).toHaveCount(11);
    await page.getByRole('button', { name: 'Gallery', exact: true }).click();
    await expect.poll(() => page.locator('.roi-tile img').count()).toBe(10);
    assert.ok(await page.locator('.roi-tile').evaluateAll((tiles) => tiles.every((tile) => {
      const image = tile.querySelector('img').getBoundingClientRect();
      const metadata = tile.querySelector('.tile-meta').getBoundingClientRect();
      return image.bottom <= metadata.top + 1;
    })), 'Thumbnail boxes must end before the tile metadata');
    assert.ok(await page.evaluate(() => document.documentElement.scrollHeight <= innerHeight),
      'Desktop workspace controls must fit the viewport');

    await page.getByPlaceholder('View name').fill('Verified detritus');
    await page.getByRole('textbox', { name: 'Search items' }).fill('station-03-roi-000.png');
    await page.getByRole('button', { name: 'Apply filters' }).click();
    await expect(page.locator('.roi-tile')).toHaveCount(1);
    await page.getByRole('button', { name: 'Save current view' }).click();
    await expect(page.getByRole('button', { name: 'Verified detritus' })).toBeVisible();
    await page.getByRole('button', { name: 'Freeze matching selection' }).click();
    await expect(page.getByText('1 frozen matches')).toBeVisible();
    await page.getByRole('button', { name: 'Clear frozen selection' }).click();
    await editedTile.click();
    await page.getByRole('button', { name: 'Open ROI viewer' }).click();
    const viewer = page.getByRole('dialog', { name: 'ROI viewer' });
    await expect(viewer.getByRole('img')).toBeVisible();
    await expect(viewer).toContainText('ROI pixel grid');
    await viewer.getByRole('button', { name: '1:1 display' }).click();
    await viewer.getByRole('button', { name: 'Close', exact: true }).click();
    await page.getByRole('textbox', { name: 'Search items' }).clear();
    await page.getByRole('button', { name: 'Apply filters' }).click();
    await expect(page.locator('.roi-tile')).toHaveCount(10);
    await expect(page.locator('.roi-tile img')).toHaveCount(10);

    if (captures) await page.screenshot({ path: join(captures, 'registry-dark.png') });
    await page.getByRole('button', { name: 'Toggle theme' }).click();
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
    await page.getByRole('button', { name: 'Metadata and provenance' }).click();
    await expect(metadata).toHaveCSS('background-color', 'rgb(255, 255, 255)');
    await expect(metadata.locator('header')).toHaveCSS('background-color', 'rgb(255, 255, 255)');
    if (captures) await metadata.screenshot({ path: join(captures, 'registry-metadata-light.png') });
    await page.keyboard.press('Escape');
    await expect(metadata).toBeHidden();
    if (captures) await page.screenshot({ path: join(captures, 'registry-light.png') });
    await page.setViewportSize({ width: 390, height: 850 });
    await page.getByRole('button', { name: 'Browse', exact: true }).click();
    await expect(page.getByRole('complementary', { name: 'Dataset navigation' })).toBeVisible();
    await page.getByRole('button', { name: 'Close navigation' }).click();
    await page.getByRole('button', { name: 'Inspect', exact: true }).click();
    await expect(page.getByRole('complementary', { name: 'Focused ROI inspector' })).toBeVisible();
    await page.getByRole('button', { name: 'Close inspector' }).click();
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    if (captures) await page.screenshot({ path: join(captures, 'registry-narrow.png') });
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.locator('.command-menu summary').filter({ hasText: /^Dataset$/ }).click();
    await page.getByRole('button', { name: 'Export SQLite' }).click();
    await expect.poll(async () => {
      try {
        return (await call({ method: 'inspect_dataset', params: { path: destination } })).title;
      } catch {
        return undefined;
      }
    }).toBe('Reviewed ROI fixture');
    const exported = await call({ method: 'browse_items', params: { path: destination } });
    const exportedItem = exported.items.find((item) => item.source_key === 'station-03-roi-000.png');
    assert.equal(exportedItem.label_name, 'detritus');
    assert.equal(exportedItem.review_decision, 'verified');
    assert.deepEqual(exportedItem.target_descriptors, ['damaged']);
    assert.deepEqual(await readFile(source), originalSource, 'Managed import must preserve the original dataset');

    await page.locator('.command-menu summary').filter({ hasText: /^Dataset$/ }).click();
    await page.getByRole('button', { name: 'Compare datasets', exact: true }).click();
    const comparison = page.getByRole('dialog', { name: 'Compare datasets' });
    await comparison.getByRole('button', { name: 'Choose comparison dataset' }).click();
    await comparison.getByRole('combobox', { name: 'Comparison scope' }).selectOption('conflicts');
    await expect(comparison.locator('.comparison-row')).toHaveCount(1);
    await expect(comparison.locator('.comparison-row')).toContainText('label');
    await comparison.locator('.comparison-row button').click();
    const difference = page.getByRole('dialog', { name: 'Comparison detail' });
    await expect(difference).toContainText('detritus');
    await difference.getByRole('button', { name: 'Close' }).click();
    await comparison.getByRole('button', { name: 'Close' }).click();

    await page.locator('.command-menu summary').filter({ hasText: /^Import$/ }).click();
    await page.getByRole('button', { name: 'Import folder', exact: true }).click();
    const folderImport = page.getByRole('dialog', { name: 'Import folder preview' });
    await expect(folderImport).toContainText('2 images found');
    await expect(folderImport).toContainText('copepod');
    await folderImport.getByRole('button', { name: 'Create managed dataset' }).click();
    await expect(folderImport).toBeHidden();
    await expect(page.locator('.roi-tile')).toHaveCount(2);
    await expect(page.locator('.roi-tile').first()).toContainText(/candidate/i);
    await page.getByText('Add dataset label', { exact: true }).click();
    await page.getByRole('complementary', { name: 'Dataset navigation' }).getByLabel('Name', { exact: true }).fill('animalia');
    await page.getByLabel('Pelagia Core concept').selectOption('taxon_animalia');
    await page.getByRole('button', { name: 'Create label', exact: true }).click();
    await expect(page.getByRole('button', { name: 'animalia', exact: true })).toBeVisible();
    await page.locator('.command-menu summary').filter({ hasText: /^Open$/ }).click();
    await page.getByRole('button', { name: 'Open dataset', exact: true }).click();
    await expect(page.locator('.roi-tile')).toHaveCount(1);
    await page.getByRole('button', { name: 'Edit truth mask' }).click();
    const editor = page.getByRole('dialog', { name: 'Mask editor' });
    await expect(editor).toContainText('132 × 118 intrinsic pixels');
    if (captures) await page.screenshot({ path: join(captures, 'registry-mask-editor.png') });
    await editor.getByLabel('Candidate overlay').check();
    await expect(editor.getByRole('img', { name: 'Candidate mask overlay' })).toBeVisible();
    await editor.getByRole('button', { name: 'Initialize from candidate' }).click();
    await editor.locator('canvas.overlay').click({ position: { x: 10, y: 10 } });
    await editor.getByRole('button', { name: 'Undo', exact: true }).click();
    await editor.getByLabel('Notes').fill('Browser truth mask');
    await editor.getByRole('button', { name: 'Save mask revision' }).click();
    await expect(editor).toBeHidden();
    const maskItems = await call({ method: 'browse_items', params: { path: mask } });
    const state = await call({ method: 'mask_workspace', params: { path: mask, item_id: maskItems.items[0].item_id } });
    assert.equal(state.current_annotation.notes, 'Browser truth mask');
    assert.ok(state.candidate_data_url && state.truth_data_url);

    await page.getByRole('button', { name: 'Revise bounding box' }).click();
    const geometry = page.getByRole('dialog', { name: 'Revise bounding box' });
    await geometry.getByLabel('X', { exact: true }).fill('1');
    await geometry.getByLabel('Width', { exact: true }).fill('131');
    await geometry.getByLabel('Reason').fill('Discard edge pixel from object extent');
    await geometry.getByRole('button', { name: 'Create revised ROI' }).click();
    await expect(geometry).toBeHidden();
    await expect(page.locator('.roi-tile')).toHaveCount(2);
    await page.locator('.command-menu summary').filter({ hasText: /^Open$/ }).click();
    await page.getByRole('button', { name: 'Open dataset', exact: true }).click();
    await expect(page.locator('.roi-tile')).toHaveCount(500);
    await expect(page.getByRole('region', { name: 'ROI browser' }).locator('.result-tools')).toContainText('650 ROIs');
    const bounds = await page.locator('.gallery').evaluate((node) => {
      const tile = node.querySelector('.roi-tile');
      return { scroll: node.scrollHeight, viewport: node.clientHeight, tile: tile.getBoundingClientRect().height };
    });
    assert.ok(bounds.tile >= 150 && bounds.scroll > bounds.viewport * 4, JSON.stringify(bounds));
    const first = page.locator('.roi-tile').first();
    await first.focus();
    await page.keyboard.press('Space');
    await page.locator('.roi-tile').nth(2).click({ modifiers: ['Shift'] });
    await expect(page.locator('.roi-tile[aria-pressed="true"]')).toHaveCount(3);
    const selectedRows = await page.locator('.roi-tile[aria-pressed="true"] .tile-meta small').allTextContents();
    await page.getByRole('textbox', { name: 'Search items' }).fill(selectedRows[2]);
    await page.getByRole('button', { name: 'Apply filters' }).click();
    await expect(page.locator('.roi-tile')).toHaveCount(1);
    await expect(page.getByText('3 selected · 2 outside results')).toBeVisible();
    await page.getByRole('button', { name: /^Verify/ }).click();
    await expect(page.locator('.roi-tile')).toContainText('verified');
    const reviewed = await call({ method: 'browse_items', params: { path: large, filters: { review: 'verified' } } });
    assert.deepEqual(reviewed.items.map((item) => item.source_key).sort(), selectedRows.sort());
    await page.getByRole('button', { name: 'Clear filters' }).click();
    await expect(page.locator('.roi-tile')).toHaveCount(500);
    await page.getByRole('button', { name: 'Load more ROIs' }).click();
    await expect(page.locator('.roi-tile')).toHaveCount(650);
    await page.setViewportSize({ width: 960, height: 680 });
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(960);
    await page.getByRole('button', { name: 'Inspect', exact: true }).click();
    await expect(page.getByRole('button', { name: 'Open ROI viewer' })).toBeVisible();
    await page.getByRole('button', { name: 'Close inspector' }).click();
    if (captures) await page.screenshot({ path: join(captures, 'registry-500-roi-layout.png') });
    assert.deepEqual(pageErrors, []);
  } finally {
    await browser?.close();
    if (sidecar && sidecar.exitCode === null) {
      sidecar.stdin.end();
      await once(sidecar, 'exit');
    }
    if (server) await new Promise((done) => server.httpServer.close(done));
    await rm(temporary, { recursive: true, force: true });
  }
});
