import { expect, test, type Page, type Route } from '@playwright/test';
import { appendFile, copyFile, mkdir } from 'node:fs/promises';
import { dirname, join } from 'node:path';

const project = process.env.PELAGIA_REVIEW_PROJECT_KEY;
const generation = process.env.PELAGIA_REVIEW_GENERATION_ID;
const offPage = process.env.PELAGIA_REVIEW_OFF_PAGE_ID;
const captureDirectory = process.env.PELAGIA_REVIEW_SCREENSHOTS;
const baseline = process.env.PELAGIA_REVIEW_BASELINE === '1';

async function signIn(page: Page, returnTo?: string) {
	await page.goto(returnTo ?? '/');
	await expect(page.getByRole('heading', { name: 'Sign in to Pelagia' })).toBeVisible();
	await expect(page.getByText(baseline ? 'Server availability: available' : 'Available', { exact: true })).toBeVisible();
	await page.getByLabel('Username').fill('review-visual-admin');
	await page.getByLabel('Password').fill('fixture-password');
	if (baseline) await page.getByLabel('Project key').fill(project!);
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
	if (!baseline) await page.getByRole('group', { name: 'Available projects' }).getByText(project!, { exact: true }).click();
	if (!baseline && !returnTo) {
		await expect(page).toHaveURL(`/projects/${project}`);
		await page.goto(`/projects/${project}/process`);
	} else await expect(page).toHaveURL(returnTo ?? `/projects/${project}/process`);
}

async function setTheme(page: Page, theme: 'light' | 'dark') {
	if (baseline) {
		await page.getByLabel('Color theme').selectOption(theme);
		return;
	}
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('button', { name: 'Preferences', exact: true }).click();
	await page.getByLabel('Color theme').selectOption(theme);
	await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
	await page.getByRole('button', { name: 'Close preferences' }).click();
	await expect(page.getByRole('dialog', { name: 'Preferences', exact: true })).not.toBeVisible();
	await expect(page.getByRole('button', { name: 'User menu', exact: true })).toBeFocused();
}

async function expectViewportWidth(page: Page) {
	const geometry = await page.evaluate(() => ({ width: window.innerWidth, content: document.documentElement.scrollWidth,
		overflow: [...document.querySelectorAll('body *')].filter((el) => el.getBoundingClientRect().right > window.innerWidth + 1).slice(0, 12).map((el) => `${el.tagName}.${el.className}`) }));
	expect(geometry.content, JSON.stringify(geometry.overflow)).toBeLessThanOrEqual(geometry.width);
}

async function capture(page: Page, name: string) {
	if (!captureDirectory) return;
	await mkdir(captureDirectory, { recursive: true });
	await page.screenshot({ path: join(captureDirectory, `${name}.png`) });
}

async function selectAllMatching(page: Page): Promise<void> {
	const task = page.waitForResponse((response) => response.request().method() === 'POST'
		&& new URL(response.url()).pathname.endsWith('/v2/selections/observations/async'));
	await page.getByRole('button', { name: /^Select all matching/ }).click();
	expect((await task).status()).toBe(202);
	await expect(page.getByRole('button', { name: 'Clear observation selection' })).toContainText('selected', { timeout: 30_000 });
}

test.skip(!project || !generation, 'Run from tests/test_review_ui.py or supply the isolated Review fixture environment.');

test('scientific Review workbench visual and interaction acceptance', async ({ page }) => {
	test.skip(baseline, 'The detached baseline uses its dedicated capture test.');
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	const source = page.getByRole('row').filter({ hasText: 'microscopy-validation-frame.png' });
	const assetButton = source.getByRole('button', { name: 'microscopy-validation-frame.png', exact: true });
	await assetButton.click();
	await expect(page.getByRole('region', { name: 'Run basket' }).getByRole('listitem')).toHaveCount(0);
	await expect(page.getByRole('complementary').getByText('microscopy-validation-frame.png', { exact: true })).toBeVisible();
	await assetButton.dblclick();
	await setTheme(page, 'dark');
	await capture(page, 'process-dark-1440x900-basket');
	const nav = page.getByRole('navigation', { name: 'Workspace modes' });
	await nav.getByRole('link', { name: 'Import' }).click();
	await expect(page.getByRole('heading', { name: 'Registered assets' })).toBeVisible();
	await page.getByRole('button', { name: 'Add assets', exact: true }).click();
 await page.getByRole('button', { name: 'import', exact: true }).click();
	await expect(page.getByRole('heading', { name: 'Import sources' })).toBeVisible();
	await page.getByRole('button', { name: 'Source microscopy-sequence', exact: true }).dblclick();
	await page.getByRole('region', { name: 'Import selection summary', exact: true }).getByRole('button', { name: 'Preview selection', exact: true }).click();
	const importSelection = page.getByRole('region', { name: 'Import selection', exact: true });
	await importSelection.getByRole('button', { name: 'Preview selected', exact: true }).click();
	await expect(importSelection.getByRole('list', { name: 'Import preview results' })).toBeVisible();
	await capture(page, 'import-dark-1440x900');
	await nav.getByRole('link', { name: 'Process' }).click();
	await expect(assetButton).toHaveAttribute('aria-pressed', 'true');
	await source.getByRole('link', { name: 'View preferred' }).click();
	await expect(page.getByRole('heading', { name: 'Retained ROIs' })).toBeVisible();
	await expect(page.getByRole('region', { name: 'ROI gallery', exact: true })).toBeVisible();
	await expect(page.getByRole('button', { name: /^ROI / }).first()).toBeVisible();
	await page.getByRole('tab', { name: 'Labels', exact: true }).click();
	await expect(page.getByLabel('Filter by human label', { exact: true })).toContainText('Diatom validation sample');
	const fitStages = page.locator('button[aria-label^="ROI "] .image-stage');
	const fitBounds = await Promise.all([0, 1, 2, 3].map(async (index) => fitStages.nth(index).boundingBox()));
	if (fitBounds.some((bound) => bound === null)) throw new Error('Expected the first four fit tiles to have visible image stages.');
	const fitWidths = fitBounds.map((bound) => bound!.width);
	const fitHeights = fitBounds.map((bound) => bound!.height);
	expect(Math.max(...fitWidths) - Math.min(...fitWidths)).toBeLessThanOrEqual(1);
	expect(Math.max(...fitHeights) - Math.min(...fitHeights)).toBeLessThanOrEqual(1);

	await setTheme(page, 'light');
	await capture(page, 'review-light-1440x900-fit');
	await setTheme(page, 'dark');
	await capture(page, 'review-dark-1440x900-fit');

	// Source dimensions, not rendered thumbnail dimensions, control original-pixel layout.
	await page.getByLabel('1:1 pixels').check();
	await expect(page.getByLabel('Gallery scale')).toBeEnabled();
	await page.getByLabel('Gallery scale').fill('1.5');
	await expect(page.getByText('150%', { exact: true })).toBeVisible();
	await capture(page, 'review-dark-1440x900-original-pixels');
	await page.getByLabel('Fit tiles').check();
	await setTheme(page, 'light');

	// Keyboard selection and contextual inspection must remain independent of the thumbnail load order.
	const tiles = page.getByRole('button', { name: /^ROI / });
	await tiles.first().focus();
	await page.keyboard.press('ArrowRight');
	await expect(tiles.nth(1)).toBeFocused();
	await page.keyboard.press('Enter');
	const viewer = page.getByRole('dialog', { name: /^Scientific image viewer for / });
	await expect(viewer).toBeVisible();
	const original = viewer.getByRole('img', { name: /^Original ROI / });
	await expect.poll(() => original.evaluate((image) => (image as HTMLImageElement).naturalWidth)).toBeGreaterThan(80);
	await viewer.getByRole('button', { name: '1:1' }).click();
	await viewer.getByRole('button', { name: 'Measure' }).click();
	const box = await original.boundingBox();
	if (!box) throw new Error('Original ROI image did not have a layout box.');
	const dimensions = await original.evaluate((image: HTMLImageElement) => ({ width: image.naturalWidth, height: image.naturalHeight }));
	expect(box.width).toBe(dimensions.width);
	expect(box.height).toBe(dimensions.height);
	await page.mouse.move(box.x + box.width * 0.35, box.y + box.height * 0.4);
	await page.mouse.down();
	await page.mouse.move(box.x + box.width * 0.58, box.y + box.height * 0.61);
	await page.mouse.up();
	await expect(viewer.getByText(/^Line \d+\.\d px/)).toBeVisible();
	await viewer.getByRole('button', { name: 'Measure' }).click();
	// A separate drag verifies panning after measurement mode is left.
	await page.mouse.move(box.x + box.width * 0.48, box.y + box.height * 0.48);
	await page.mouse.down();
	await page.mouse.move(box.x + box.width * 0.42, box.y + box.height * 0.42);
	await page.mouse.up();
	await expect(viewer.getByLabel('ROI mask')).toBeEnabled();
	await expect(viewer.getByText(/^x \d+, y \d+/)).toBeVisible();
	await expect(viewer.locator('svg')).toBeVisible();
	await viewer.getByLabel('ROI mask').uncheck();
	await viewer.getByLabel('ROI mask').check();
	const roiBounds = await original.boundingBox();
	expect(await viewer.locator('img.mask').boundingBox()).toEqual(roiBounds);
	await viewer.getByRole('button', { name: 'Fit' }).click();
	await capture(page, 'viewer-light-1440x900-mask-measure');
	for (const [name, suffix] of [
		['Download original-size PNG', 'roi'], ['Download mask', 'mask'],
		['Download masked ROI', 'masked'], ['Download annotated ROI', 'annotated'],
	]) {
		const downloading = page.waitForEvent('download');
		await viewer.getByRole('button', { name, exact: true }).click();
		const file = await downloading;
		expect(file.suggestedFilename()).toMatch(new RegExp(`-${suffix}\\.png$`));
		expect(await file.failure()).toBeNull();
	}
	await viewer.getByRole('button', { name: 'Close viewer' }).click();
	await expect(viewer).toHaveCount(0);
	await expect(tiles.nth(1)).toBeFocused();
	await expect(page.evaluate(() => document.documentElement.scrollHeight <= window.innerHeight + 1)).resolves.toBe(true);
	await setTheme(page, 'dark');
	// Preferences returns focus to its user-menu trigger; resume the ROI explicitly.
	await tiles.nth(1).focus();
	await page.keyboard.press('Enter');
	await expect(viewer).toBeVisible();
	await expect(viewer.getByLabel('ROI mask')).toBeEnabled();
	await capture(page, 'viewer-dark-1440x900-mask');
	const initialRoi = await original.getAttribute('alt');
	await viewer.getByRole('button', { name: '1:1' }).click();
	await viewer.getByRole('button', { name: 'Next', exact: true }).click();
	await expect(original).not.toHaveAttribute('alt', initialRoi!);
	await expect.poll(() => original.evaluate((image: HTMLImageElement) => ({
		loaded: image.naturalWidth > 0,
		actualSize: image.getBoundingClientRect().width === image.naturalWidth,
	}))).toEqual({ loaded: true, actualSize: true });
	await viewer.getByRole('button', { name: 'Previous', exact: true }).click();
	await expect(original).toHaveAttribute('alt', initialRoi!);
	await expect(viewer.getByRole('button', { name: '1:1' })).toHaveAttribute('aria-pressed', 'true');
	await viewer.getByRole('button', { name: 'Close viewer' }).click();
	await expect(tiles.nth(1)).toBeFocused();

	// Selection is independent of focus and persists across the gallery/table renderers.
	const selectedTile = await tiles.nth(1).getAttribute('aria-label');
	if (!selectedTile) throw new Error('Focused gallery tile did not expose an accessible ROI label.');
	const selectedId = selectedTile.replace(/^ROI\s+/, '');
	await tiles.nth(1).click();
	await expect(tiles.nth(1)).toHaveAttribute('aria-pressed', 'false');
	await expect(page.getByRole('img', { name: `ROI preview for observation ${selectedId}` })).toBeVisible();
	await expect(page.locator('.roi-preview .scale-bar')).toBeVisible();
	await tiles.nth(1).dblclick();
	await expect(tiles.nth(1)).toHaveAttribute('aria-pressed', 'true');
	await expect(viewer).toHaveCount(0);
	await expect(page.getByRole('region', { name: 'ROI gallery', exact: true }).getByRole('checkbox')).toHaveCount(0);
	await page.getByRole('button', { name: 'Table', exact: true }).click();
	await expect(page.getByRole('table', { name: 'Observation table' }).getByRole('button', { name: `ROI ${selectedId}`, exact: true })).toHaveAttribute('aria-pressed', 'true');
	await page.getByRole('button', { name: 'Gallery', exact: true }).click();
	await expect(page.getByLabel('Gallery scale')).toHaveValue('1.5');

	// Resizable rails are real separators and retain their changed geometry.
	for (const label of ['Resize filters', 'Resize inspector']) {
		const separator = page.getByRole('separator', { name: label });
		await expect(separator).toBeVisible();
		await separator.focus();
		await page.keyboard.press(label === 'Resize filters' ? 'ArrowRight' : 'ArrowLeft');
		await expect(separator).toBeFocused();
		const separatorBox = await separator.boundingBox();
		if (!separatorBox) throw new Error(`${label} did not have a layout box.`);
		await page.mouse.move(separatorBox.x + separatorBox.width / 2, separatorBox.y + 80);
		await page.mouse.down();
		await page.mouse.move(separatorBox.x + 45, separatorBox.y + 80);
		await page.mouse.up();
	}

	await page.setViewportSize({ width: 1280, height: 800 });
	await page.getByLabel('Gallery scale').fill('1.4');
	await expect(page.evaluate(() => document.documentElement.scrollHeight <= window.innerHeight + 1)).resolves.toBe(true);
	await setTheme(page, 'light');
	await capture(page, 'review-light-1280x800');
	await setTheme(page, 'dark');
	await capture(page, 'review-dark-1280x800');

	await page.setViewportSize({ width: 390, height: 820 });
	await expect(page.getByLabel('Selected observation')).toHaveCount(0);
	await expect(page.getByRole('button', { name: 'Open inspector' })).toBeVisible();
	await page.getByRole('button', { name: 'Open inspector' }).click();
	await expect(page.getByLabel('Selected observation')).toBeVisible();
	await capture(page, 'review-dark-390x820');
	await page.getByRole('button', { name: 'Close inspector' }).click();
	await page.getByLabel('Gallery scale').fill('1');
	await capture(page, 'review-dark-390x820-gallery');

	await page.getByRole('button', { name: 'Export 1 selected', exact: true }).click();
	await expect(page).toHaveURL(/\/export\?selection=/, { timeout: 30_000 });
	const frozenGeometry = page.getByRole('region', { name: 'Selected ROI geometry', exact: true });
	await expect(frozenGeometry.getByText('1 selected ROIs', { exact: true })).toBeVisible();
	await page.getByRole('button', { name: 'Preview geometry' }).click();
	await expect(frozenGeometry.getByText(/^1 observations ·/)).toBeVisible();
	await page.setViewportSize({ width: 1280, height: 800 });
	await capture(page, 'export-dark-1280x800-selected');
	await page.getByRole('button', { name: 'Queue selected-ROI geometry export', exact: true }).click();
	await expect(frozenGeometry.getByRole('status').filter({ hasText: /Export succeeded/ })).toBeVisible({ timeout: 30_000 });
	await page.evaluate(() => Object.defineProperty(window, 'showSaveFilePicker', { value: undefined, configurable: true }));
	const zip = page.waitForEvent('download');
	await page.getByRole('button', { name: 'Download selected-ROI geometry ZIP', exact: true }).click();
	const selectedExport = await zip;
	expect(await selectedExport.failure()).toBeNull();

	// The exact export context is server-backed and remains reproducible in a new tab.
	const otherTab = await page.context().newPage();
	await signIn(otherTab, page.url());
	await expect(otherTab.getByRole('region', { name: 'Selected ROI geometry', exact: true }).getByText('1 selected ROIs', { exact: true })).toBeVisible();
	await otherTab.close();
});

test('scientific Review workbench baseline visual capture', async ({ page }) => {
	test.skip(!baseline, 'Only used against the detached v2 baseline worktree.');
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	await page.getByRole('navigation', { name: 'Workspace modes' }).getByRole('link', { name: 'Review' }).click();
	await expect(page.getByRole('heading', { name: /Review retained observations|Retained ROIs/ })).toBeVisible();
	await expect(page.getByRole('img', { name: /^ROI / }).first()).toBeVisible();
	await setTheme(page, 'light');
	await capture(page, 'baseline-light-1440x900');
	await setTheme(page, 'dark');
	await capture(page, 'baseline-dark-1440x900');
	await page.setViewportSize({ width: 1280, height: 800 });
	await setTheme(page, 'light');
	await capture(page, 'baseline-light-1280x800');
	await setTheme(page, 'dark');
	await capture(page, 'baseline-dark-1280x800');
});

test('scientific Review workbench selects complete matching populations for exact export', async ({ page }) => {
	test.skip(baseline || !offPage, 'Requires the two-asset microscopy fixture.');
	const population = Number(process.env.PELAGIA_REVIEW_POPULATION ?? 240);
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	await page.getByRole('navigation', { name: 'Workspace modes' }).getByRole('link', { name: 'Review' }).click();
	const gallery = page.getByRole('region', { name: 'ROI gallery', exact: true });
	const tiles = gallery.getByRole('button', { name: /^ROI / });
	await expect(tiles).toHaveCount(100);
	const started = performance.now();
	await selectAllMatching(page);
	await expect(page.getByRole('button', { name: 'Clear observation selection' })).toContainText(`${population.toLocaleString()} selected`);
	await expect(tiles).toHaveCount(100);
	console.log(`${population}-ROI exact selection prepared in ${Math.round(performance.now() - started)} ms`);
	await setTheme(page, 'light');
	await capture(page, `selected-review-light-1440x900-${population}`);
	await setTheme(page, 'dark');
	await capture(page, `selected-review-dark-1440x900-${population}`);

	await page.getByRole('button', { name: `Export ${population.toLocaleString()} selected`, exact: true }).click();
	await expect(page).toHaveURL(/\/export\?selection=/);
	await page.reload();
	const selectedGeometry = page.getByRole('region', { name: 'Selected ROI geometry', exact: true });
	await expect(selectedGeometry.getByText(`${population.toLocaleString()} selected ROIs`, { exact: true })).toBeVisible();
	await page.getByRole('button', { name: 'Preview geometry', exact: true }).click();
	await expect(page.getByText(new RegExp(`^${population.toLocaleString()} observations ·`))).toBeVisible();
	await page.getByRole('button', { name: 'Queue selected-ROI geometry export', exact: true }).click();
	await expect(page.getByRole('status').filter({ hasText: /Export succeeded/ })).toBeVisible({ timeout: 30_000 });
	await page.evaluate(() => Object.defineProperty(window, 'showSaveFilePicker', { value: undefined, configurable: true }));
	const download = page.waitForEvent('download');
	await page.getByRole('button', { name: 'Download selected-ROI geometry ZIP', exact: true }).click();
	expect(await (await download).failure()).toBeNull();
	await page.setViewportSize({ width: 1280, height: 800 });
	await capture(page, `selected-export-dark-1280x800-${population}`);
	await expect(page.evaluate(() => document.documentElement.scrollHeight <= window.innerHeight + 1)).resolves.toBe(true);
});

test('scientific Review workbench imports multiple paths and configures tables', async ({ page }) => {
	test.skip(baseline, 'Requires the current Import workbench.');
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	const nav = page.getByRole('navigation', { name: 'Workspace modes' });
	await nav.getByRole('link', { name: 'Import' }).click();
	await page.getByRole('button', { name: 'Add assets', exact: true }).click();
 await page.getByRole('button', { name: 'import', exact: true }).click();
	await page.getByLabel('Scan type', { exact: true }).selectOption('area_scan');
	await page.getByLabel('Source polarity', { exact: true }).selectOption('bright');
	const table = page.getByRole('table', { name: 'Import source table' });
	await expect(table.getByRole('button', { name: 'Source standalone.png', exact: true })).toBeVisible();
	await page.getByRole('button', { name: 'Configure table columns', exact: true }).click();
	await page.getByRole('checkbox', { name: 'Modified', exact: true }).uncheck();
	await page.getByRole('checkbox', { name: 'Path', exact: true }).check();
	await page.getByRole('button', { name: 'Move Path left', exact: true }).click();
	await expect(table.getByRole('columnheader').nth(2)).toHaveText('Path');
	await page.getByRole('button', { name: 'Configure table columns', exact: true }).click();
	await table.getByRole('columnheader', { name: /^Size/ }).getByRole('button').click();
	await expect(table.getByRole('columnheader', { name: /^Size/ })).toHaveAttribute('aria-sort', 'ascending');
	await page.reload();
	await page.getByRole('button', { name: 'Add assets', exact: true }).click();
 await page.getByRole('button', { name: 'import', exact: true }).click();
	await expect(table.getByRole('columnheader', { name: 'Modified' })).toHaveCount(0);
	await expect(table.getByRole('columnheader').nth(2)).toHaveText('Path');
	await expect(table.getByRole('columnheader', { name: /^Size/ })).toHaveAttribute('aria-sort', 'ascending');
	await page.getByRole('button', { name: 'Configure table columns', exact: true }).click();
	await page.getByRole('button', { name: 'Reset table', exact: true }).click();
	await page.getByRole('button', { name: 'Configure table columns', exact: true }).click();

	const folder = table.getByRole('button', { name: 'Source microscopy-sequence', exact: true });
	await folder.click();
	await expect(folder).toHaveAttribute('aria-pressed', 'false');
	await folder.click();
	await expect(folder).toHaveAttribute('aria-pressed', 'true');
	const image = table.getByRole('button', { name: 'Source standalone.png', exact: true });
	const imagePath = await image.getAttribute('title');
	if (!imagePath) throw new Error('The fixture source path was not available.');
	await image.dblclick();
	await expect(image).toHaveAttribute('aria-pressed', 'true');
	await image.click();
	await expect(image).toHaveAttribute('aria-pressed', 'false');
	await image.press('Space');
	await expect(image).toHaveAttribute('aria-pressed', 'true');
	await folder.press('Space');
	await folder.press('Space');
	await folder.press('Shift+ArrowDown');
	const rangedFolder = table.getByRole('button', { name: 'Source nested', exact: true });
	await expect(rangedFolder).toHaveAttribute('aria-pressed', 'true');
	await rangedFolder.press('Space');
	await expect(rangedFolder).toHaveAttribute('aria-pressed', 'false');
	await table.getByRole('columnheader', { name: /^Name/ }).getByRole('button').click();
	await expect(folder).toHaveAttribute('aria-pressed', 'true');
	await expect(image).toHaveAttribute('aria-pressed', 'true');
	await page.getByRole('button', { name: 'Open nested', exact: true }).click();
	const nested = table.getByRole('button', { name: 'Source sequence-b', exact: true });
	await nested.focus();
	await page.keyboard.press('Space');
	await expect(nested).toHaveAttribute('aria-pressed', 'true');
	const basket = page.getByRole('region', { name: 'Import selection', exact: true });
	await expect(basket.getByRole('list', { name: 'Selected import paths' }).getByRole('listitem')).toHaveCount(3);
	await basket.getByLabel('Include subfolders').uncheck();
	await page.getByLabel('Scan type', { exact: true }).selectOption('area_scan');
	await page.getByLabel('Source polarity', { exact: true }).selectOption('bright');
	await basket.getByRole('button', { name: 'Preview selected', exact: true }).click();
	await expect(basket.getByText('0 registered · 3 ready · 0 errors. Registration creates source records; extraction is separate.')).toBeVisible();
	await expect(basket.getByRole('list', { name: 'Import preview results' }).getByRole('listitem').filter({ hasText: 'standalone.png' })).toContainText('image · 1 items');
	await setTheme(page, 'light');
	await capture(page, 'import-multiselect-light-1440x900');
	await setTheme(page, 'dark');
	await capture(page, 'import-multiselect-dark-1440x900');
	let committedAsset = '';
	await page.route('**/api/v2/imports', async (route) => {
		const response = await route.fetch();
		expect(response.status()).toBe(201);
		committedAsset = (await response.json()).asset_id;
		await route.abort('failed');
	}, { times: 1 });
	await basket.getByRole('button', { name: 'Register 3 ready sources', exact: true }).click();
	await expect(basket.getByText('2 registered · 1 ready · 1 errors. Registration creates source records; extraction is separate.')).toBeVisible();
	const retried = page.waitForResponse((response) => response.url().endsWith('/api/v2/imports') && response.request().method() === 'POST');
	await basket.getByRole('button', { name: 'Register 1 ready sources', exact: true }).click();
	expect((await (await retried).json()).asset_id).toBe(committedAsset);
	await expect(basket.getByText('3 registered · 0 ready · 0 errors. Registration creates source records; extraction is separate.')).toBeVisible();
	await nav.getByRole('link', { name: 'Process' }).click();
	await expect(page.getByRole('table', { name: 'Project assets' }).getByRole('button', { name: 'standalone.png', exact: true })).toBeVisible();
	await page.getByRole('button', { name: 'Configure table columns', exact: true }).click();
	await page.getByRole('checkbox', { name: 'Size', exact: true }).uncheck();
	await page.getByRole('button', { name: 'Move Kind left', exact: true }).click();
	await expect(page.getByRole('table', { name: 'Project assets' }).getByRole('columnheader').first()).toHaveText('Kind');
	await expect(page.getByRole('table', { name: 'Project assets' }).getByRole('columnheader', { name: 'Size' })).toHaveCount(0);
	await page.getByRole('button', { name: 'Configure table columns', exact: true }).click();
	await nav.getByRole('link', { name: 'Import' }).click();
	await expect(basket.getByRole('list', { name: 'Selected import paths' }).getByRole('listitem')).toHaveCount(3);
	await expect(basket.getByLabel('Include subfolders')).not.toBeChecked();
	await expect(basket.getByText('3 registered · 0 ready · 0 errors. Registration creates source records; extraction is separate.')).toBeVisible();
	await basket.getByRole('button', { name: 'Remove standalone.png from import selection', exact: true }).click();
	await basket.getByRole('button', { name: 'Preview selected', exact: true }).click();
	await expect(basket.getByText('2 registered · 0 ready · 0 errors. Registration creates source records; extraction is separate.')).toBeVisible();
	await page.getByLabel('Server path', { exact: true }).fill(imagePath);
	await page.getByRole('button', { name: 'Add path to selection', exact: true }).click();
	await basket.getByRole('button', { name: 'Preview selected', exact: true }).click();
	await expect(basket.getByText('3 registered · 0 ready · 0 errors. Registration creates source records; extraction is separate.')).toBeVisible();
	// Alter only the isolated fixture: PNG trailing bytes preserve decodability
	// while changing the source hash. A new preview must expose a new input.
	await appendFile(imagePath, '\nfixture-source-revision\n');
	await basket.getByRole('button', { name: 'Preview selected', exact: true }).click();
	await expect(basket.getByText('2 registered · 1 ready · 0 errors. Registration creates source records; extraction is separate.')).toBeVisible();
	const revised = page.waitForResponse((response) => response.url().endsWith('/api/v2/imports') && response.request().method() === 'POST');
	await basket.getByRole('button', { name: 'Register 1 ready sources', exact: true }).click();
	expect((await (await revised).json()).asset_id).not.toBe(committedAsset);
	await expect(basket.getByText('3 registered · 0 ready · 0 errors. Registration creates source records; extraction is separate.')).toBeVisible();
	await page.setViewportSize({ width: 1280, height: 800 });
	await capture(page, 'import-multiselect-dark-1280x800');
	await expect(page.evaluate(() => document.documentElement.scrollHeight <= window.innerHeight + 1)).resolves.toBe(true);
	await page.setViewportSize({ width: 390, height: 820 });
	await page.getByRole('button', { name: 'Configure table columns', exact: true }).click();
	const menuBounds = await page.locator('.column-menu:popover-open').boundingBox();
	expect(menuBounds && menuBounds.x >= 0 && menuBounds.x + menuBounds.width <= 390).toBe(true);
	await page.keyboard.press('Escape');
	await expect(page.locator('.column-menu:popover-open')).toHaveCount(0);
	await capture(page, 'import-multiselect-dark-390x820');
	await page.setViewportSize({ width: 1440, height: 900 });
	const exportFixtures = [
		{ id: 'artifact-a', status: 'succeeded', created_at: '2026-12-01T00:00:00Z', artifact_size_bytes: null },
		{ id: 'artifact-b', status: 'succeeded', created_at: '2026-12-02T00:00:00Z', artifact_size_bytes: 2048 },
		{ id: 'artifact-c', status: 'succeeded', created_at: '2026-12-03T00:00:00Z', artifact_size_bytes: 512 },
	];
	await page.route('**/exports?**', (route) => {
		const url = new URL(route.request().url());
		const sort = url.searchParams.get('sort') ?? 'created_at';
		const direction = url.searchParams.get('direction') === 'asc' ? 1 : -1;
		const exports = [...exportFixtures].sort((left, right) => {
			if (sort === 'byte_size') {
				if (left.artifact_size_bytes === null) return 1;
				if (right.artifact_size_bytes === null) return -1;
				return direction * (left.artifact_size_bytes - right.artifact_size_bytes);
			}
			return direction * left.created_at.localeCompare(right.created_at);
		});
		return route.fulfill({ json: { exports } });
	});
	await nav.getByRole('link', { name: 'Export' }).click();
	const showHistory = page.getByRole('button', { name: 'Show history', exact: true });
	if (await showHistory.isVisible()) await showHistory.click();
	const history = page.getByRole('table', { name: 'Export history', exact: true });
	await expect(history).toBeVisible();
	await page.getByRole('button', { name: 'Configure table columns', exact: true }).click();
	await page.getByRole('checkbox', { name: 'Size (bytes)', exact: true }).check();
	await page.keyboard.press('Escape');
	await history.getByRole('columnheader', { name: /^Size \(bytes\)/ }).getByRole('button').click();
	await expect(history.locator('tbody tr').first()).toContainText('artifact-c');
	await expect(history.locator('tbody tr').last()).toContainText('artifact-a');
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('button', { name: 'Log out', exact: true }).click();
	await signIn(page);
	await nav.getByRole('link', { name: 'Import' }).click();
	await expect(basket.getByRole('list', { name: 'Selected import paths' }).getByRole('listitem')).toHaveCount(0);
});

test('scientific Review workbench preserves selection through configurable table ordering', async ({ page }) => {
	test.skip(baseline, 'Requires current table controls.');
	await signIn(page);
	await page.getByRole('navigation', { name: 'Workspace modes' }).getByRole('link', { name: 'Review' }).click();
	await page.getByRole('button', { name: 'Table', exact: true }).click();
	const table = page.getByRole('table', { name: 'Observation table' });
	await expect(table.getByRole('button', { name: /^ROI / })).toHaveCount(100);
	let queryRequests = 0;
	page.on('request', (request) => { if (request.url().endsWith('/v2/query/observations')) queryRequests++; });
	await page.getByRole('button', { name: 'Configure table columns', exact: true }).click();
	await page.getByRole('checkbox', { name: 'Source', exact: true }).uncheck();
	await page.getByRole('button', { name: 'Move Area (px²) left', exact: true }).click();
	await page.getByRole('button', { name: 'Configure table columns', exact: true }).click();
	await expect(table.getByRole('columnheader').nth(1)).toContainText('Area');
	await table.getByRole('columnheader', { name: /Area/ }).getByRole('button').click();
	await table.getByRole('columnheader', { name: /Area/ }).getByRole('button').click();
	await expect(table.getByRole('columnheader', { name: /Area/ })).toHaveAttribute('aria-sort', 'descending');
	const buttons = table.getByRole('button', { name: /^ROI / });
	const expected = await buttons.evaluateAll((rows) => rows.slice(0, 3).map((row) => row.getAttribute('aria-label')));
	await buttons.first().press('Space');
	await buttons.nth(2).press('Shift+Space');
	await expect(table.getByRole('button', { pressed: true })).toHaveCount(3);
	for (const label of expected) await expect(table.getByRole('button', { name: label!, exact: true })).toHaveAttribute('aria-pressed', 'true');
	expect(queryRequests).toBe(0);
});

test('scientific Review workbench searches the whole Production project', async ({ page }) => {
	test.skip(baseline || !offPage, 'Requires the two-asset microscopy fixture.');
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	let queryRequests = 0;
	page.on('request', (request) => {
		if (request.url().endsWith('/v2/query/observations')) queryRequests += 1;
	});
	const started = performance.now();
	await page.getByRole('navigation', { name: 'Workspace modes' }).getByRole('link', { name: 'Review' }).click();
	await expect(page).toHaveURL(new RegExp(`/projects/${project}/review$`));
	await expect(page.getByRole('heading', { name: 'Retained ROIs' })).toBeVisible();
	const tiles = page.getByRole('region', { name: 'ROI gallery', exact: true }).getByRole('button', { name: /^ROI / });
	await expect(tiles).toHaveCount(100);
	await page.getByRole('region', { name: 'ROI gallery', exact: true }).locator('img').first().evaluate(async (image) => {
		await (image as HTMLImageElement).decode();
	});
	const firstCropMs = Math.round(performance.now() - started);
	await expect(page.getByRole('button', { name: `ROI ${offPage}`, exact: true })).toHaveCount(0);
	await expect(page.getByRole('region', { name: 'ROI gallery', exact: true }).getByText('microscopy-validation-frame.png').first()).toBeVisible();
	await expect(page.getByRole('region', { name: 'ROI gallery' }).getByText('diatoms-mosaic-mirrored.png').first()).toBeVisible();
	await setTheme(page, 'light');
	await capture(page, 'project-review-light-1440x900');
	await setTheme(page, 'dark');
	await capture(page, 'project-review-dark-1440x900');
	const requestsBeforeSwitch = queryRequests;
	await page.getByRole('button', { name: 'Table', exact: true }).click();
	await expect(page.getByRole('table', { name: 'Observation table' })).toBeVisible();
	await page.getByRole('button', { name: 'Gallery', exact: true }).click();
	await expect(tiles).toHaveCount(100);
	expect(queryRequests).toBe(requestsBeforeSwitch);
	await page.getByRole('button', { name: 'Next page', exact: true }).click();
	await expect(tiles).toHaveCount(100);

	const searchStarted = performance.now();
	await page.getByLabel('Search observations').fill(offPage!);
	await expect(tiles).toHaveCount(1);
	await expect(page.getByRole('button', { name: `ROI ${offPage}`, exact: true })).toBeVisible();
	console.log(`240-ROI loopback fixture, first decoded crop ${firstCropMs} ms, off-page UUID search ${Math.round(performance.now() - searchStarted)} ms including debounce`);
	await page.getByRole('button', { name: 'Clear filters' }).click();
	await page.getByLabel('Production source').selectOption({ label: 'microscopy-validation-frame.png' });
	await expect(page).toHaveURL(/\?asset=/);
	await expect(tiles).toHaveCount(36);
	await page.getByRole('button', { name: 'Order view', exact: true }).click();
	await page.getByRole('group', { name: 'View order', exact: true }).getByRole('button', { name: 'Area', exact: true }).click();
	await page.getByRole('button', { name: 'Table', exact: true }).click();
	const table = page.getByRole('table', { name: 'Observation table' });
	await expect(table.getByRole('row')).toHaveCount(37);
	await expect.poll(async () => {
		const areas = await table.locator('tbody td:last-child').evaluateAll((cells) => cells.map((cell) => Number(cell.getAttribute('data-area') ?? NaN)));
		return areas.length === 36 && areas.every((area, index) => Number.isFinite(area) && (index === 0 || areas[index - 1] >= area));
	}).toBe(true);
});

test('scientific Review workbench links scatter, Annotate and annotation', async ({ page }) => {
	test.skip(baseline || !offPage, 'Requires the two-asset microscopy fixture.');
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	await page.getByRole('navigation', { name: 'Workspace modes' }).getByRole('link', { name: 'Review' }).click();
	const gallery = page.getByRole('region', { name: 'ROI gallery', exact: true });
	const tiles = gallery.locator('button[aria-label^="ROI "]');
	await expect(tiles).toHaveCount(100);
	const switcher = page.locator('[aria-label="Review view"]');
	await switcher.getByRole('button', { name: 'Plot' }).click();
	const plots = page.getByRole('region', { name: 'Linked plot filters' });
	await expect(plots).toBeVisible();
	const plot = plots.getByRole('region', { name: 'Plot filter', exact: true }).first();
	const points = plot.locator('[data-plot-point]');
	await expect(points).toHaveCount(240);
	await expect(plot.getByRole('status')).toContainText('240 displayed');
	// The fixture includes overlapping markers. Use an isolated point for an exact pointer target.
	const targetPoint = await points.evaluateAll((nodes) => {
		const centers = nodes.map((node) => {
			const bounds = node.getBoundingClientRect();
			return { id: node.getAttribute('data-plot-point'), x: bounds.x + bounds.width / 2, y: bounds.y + bounds.height / 2 };
		});
		const separated = centers.map((point) => {
			const distances = centers.filter((other) => other.id !== point.id)
				.map((other) => Math.hypot(point.x - other.x, point.y - other.y));
			return { ...point, separation: Math.min(...distances) };
		});
		return separated.sort((left, right) => right.separation - left.separation)[0];
	});
	await page.mouse.click(targetPoint.x, targetPoint.y);
	await expect(page.getByRole('img', { name: `ROI preview for observation ${targetPoint.id}` })).toBeVisible();
	await plot.getByRole('button', { name: 'Edit X axis' }).click();
	await plot.getByLabel('X axis', { exact: true }).selectOption('bbox_width_px');
	await page.keyboard.press('Escape');
	await plot.getByText('Set rectangle bounds', { exact: true }).click();
	await plot.getByRole('button', { name: 'Start with displayed bounds', exact: true }).click();
	await expect(plot.getByRole('button', { name: 'Clear rectangle', exact: true })).toBeVisible();
	await setTheme(page, 'light');
	await capture(page, 'review-plot-light-1440x900');
	await page.setViewportSize({ width: 1280, height: 800 });
	await setTheme(page, 'dark');
	await capture(page, 'review-plot-dark-1280x800');
	await plot.getByRole('button', { name: 'Clear rectangle', exact: true }).click();
	await switcher.getByRole('button', { name: 'Gallery' }).click();
	await expect(gallery).toBeVisible();
	await switcher.getByRole('button', { name: 'Plot' }).click();
	await expect(points).toHaveCount(240);
	await expect(plot.getByRole('button', { name: 'Edit X axis' })).toContainText('Detection width');

	await switcher.getByRole('button', { name: 'Annotate' }).click();
	const registry = page.getByRole('region', { name: 'ROI gallery', exact: true });
	const registryPreview = registry.locator('button[id^="observation-tile-"]').nth(1);
	await expect(registryPreview).toBeVisible();
	await registryPreview.click();
	await expect(page.getByRole('complementary').getByRole('img', { name: /^ROI preview for observation / })).toBeVisible();
	await expect(registryPreview).toHaveAttribute('aria-pressed', 'false');
	await registryPreview.dblclick();
	await expect(registryPreview).toHaveAttribute('aria-pressed', 'true');
	await capture(page, 'review-annotate-tiles-dark-1280x800');
	await registryPreview.dblclick();
	await expect(registryPreview).toHaveAttribute('aria-pressed', 'false');
	await expect(registry.getByRole('checkbox')).toHaveCount(0);
	const annotation = page.locator('details.annotation-panel').filter({ has: page.getByText('Annotation history', { exact: true }) });
	await annotation.getByText('Annotation history', { exact: true }).click();
	await annotation.getByText('Add project label', { exact: true }).click();
	await annotation.getByLabel('New label name').fill('Second fixture label');
	const creating = page.waitForResponse((response) => response.url().includes('/v2/labels') && response.request().method() === 'POST');
	await annotation.getByRole('button', { name: 'Create label' }).click();
	const created = await creating;
	expect(created.status()).toBe(201);
	await expect(annotation.getByLabel('Label', { exact: true })).toHaveValue((await created.json()).id);
	const recording = page.waitForResponse((response) => response.url().endsWith('/annotations') && response.request().method() === 'POST');
	await annotation.getByRole('button', { name: 'Record label' }).click();
	expect((await recording).status()).toBe(201);
	await expect(annotation.locator('.annotation-history')).toContainText('Second fixture label');
	await expect(page.locator('.inspector[aria-label="Selected observation"]')).toContainText('Second fixture label');
	const filtering = page.waitForResponse((response) => response.url().endsWith('/v2/query/observations') && response.request().postDataJSON()?.annotation_state === 'annotated');
	await page.getByRole('region', { name: 'Annotation state' }).getByRole('button', { name: 'Labeled', exact: true }).click();
	const filtered = await filtering;
	expect(filtered.status()).toBe(200);
	expect((await filtered.json()).observations.map((item: { current_annotation: { label_name: string } }) => item.current_annotation.label_name).sort()).toEqual(['Diatom validation sample', 'Second fixture label']);
	await expect(registry.locator('button[id^="observation-tile-"]')).toHaveCount(2);
	await capture(page, 'review-annotate-dark-1280x800');
	await page.setViewportSize({ width: 1440, height: 900 });
	await setTheme(page, 'light');
	await capture(page, 'review-annotate-light-1440x900');
	await page.setViewportSize({ width: 390, height: 820 });
	await capture(page, 'review-annotate-light-390x820');
	await switcher.getByRole('button', { name: 'Plot' }).click();
	await expect(points).toHaveCount(2);
	await expect(plot.getByRole('status')).toContainText('2 displayed');
	await capture(page, 'review-plot-light-390x820');
});

test('scientific Review workbench scales table thumbnails and classifies from Annotate images', async ({ page }) => {
	test.skip(baseline || !offPage, 'Requires the two-asset microscopy fixture.');
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	await page.getByRole('navigation', { name: 'Workspace modes' }).getByRole('link', { name: 'Review' }).click();
	const switcher = page.locator('[aria-label="Review view"]');
	await switcher.getByRole('button', { name: 'Table', exact: true }).click();
	const table = page.getByRole('table', { name: 'Observation table' });
	const previews = table.locator('tbody button');
	const firstImage = previews.first().locator('img');
	await expect(firstImage).toBeVisible();
	await expect.poll(() => firstImage.evaluate((image) => (image as HTMLImageElement).naturalWidth)).toBeGreaterThan(0);
	const firstSrc = await firstImage.getAttribute('src');
	const firstStage = previews.first().locator('.thumbnail');
	const initialWidth = (await firstStage.boundingBox())?.width;
	expect(initialWidth).toBe(56);
	await setTheme(page, 'light');
	await capture(page, 'review-table-light-1440x900');
	const scale = page.getByRole('slider', { name: 'Table thumbnail scale' });
	await scale.fill('1.5');
	await expect.poll(async () => (await firstStage.boundingBox())?.width).toBe(84);
	await expect(firstImage).toHaveAttribute('src', firstSrc!);
	await setTheme(page, 'dark');
	await page.setViewportSize({ width: 1280, height: 800 });
	await capture(page, 'review-table-dark-1280x800');
	const sourceCell = table.locator('tbody tr').first().locator('td').nth(1);
	await sourceCell.click();
	await expect(previews.first()).toHaveAttribute('aria-pressed', 'false');
	await sourceCell.dblclick();
	await expect(previews.first()).toHaveAttribute('aria-pressed', 'true');
	await sourceCell.dblclick();
	await expect(previews.first()).toHaveAttribute('aria-pressed', 'false');
	await expect(table.getByRole('checkbox')).toHaveCount(0);
	await previews.first().focus();
	await page.keyboard.press('Shift+ArrowDown');
	await expect(previews.nth(1)).toBeFocused();
	await expect(table.getByRole('button', { pressed: true })).toHaveCount(2);
	await page.keyboard.press('Enter');
	const viewer = page.getByRole('dialog', { name: /^Scientific image viewer for / });
	await expect(viewer).toBeVisible();
	await page.keyboard.press('Escape');
	await expect(viewer).toHaveCount(0);

	await switcher.getByRole('button', { name: 'Annotate' }).click();
	const gallery = page.getByRole('region', { name: 'ROI gallery', exact: true });
	const tiles = gallery.locator('button[id^="observation-tile-"]');
	await expect(tiles).toHaveCount(100);
	await expect(page.getByRole('button', { name: 'Clear observation selection' })).toContainText('2 selected');
	const tools = page.getByRole('region', { name: 'Classification tools' });
	await expect(tools).toBeVisible();
	await page.getByRole('button', { name: 'Expand Microscopy fixture labels' }).click();
	await page.getByRole('button', { name: 'Use Diatom validation sample for the pending annotation' }).click();
	await expect(tools.getByRole('button', { name: 'Apply label' })).toBeEnabled();
	const stages = gallery.locator('.image-stage');
	await expect(gallery.getByLabel('Normalize height', { exact: true })).toHaveCount(0);
	await expect(gallery.locator('.scale-bar').first()).toBeVisible();
	await expect(gallery.locator('.scale-bar').first()).toContainText(/px$/);
	await tools.getByRole('button', { name: 'Shortcuts', exact: true }).click();
	const shortcuts = page.getByRole('dialog', { name: 'Classification shortcuts' });
	await shortcuts.getByLabel('Assign shortcut 1').selectOption({ label: 'Diatom validation sample' });
	await shortcuts.getByRole('button', { name: 'Close classification shortcuts' }).click();
	await expect(tools.getByLabel('Auto-advance')).toBeChecked();
	await capture(page, 'review-annotate-images-dark-1280x800');
	await tiles.first().focus();
	await tiles.first().click();
	const saving = page.waitForResponse((response) => response.url().endsWith('/annotations') && response.request().method() === 'POST');
	await page.keyboard.press('1');
	expect((await saving).status()).toBe(201);
	await expect(tools.getByRole('status')).toContainText('Diatom validation sample recorded');
	await expect(tiles.nth(1)).toBeFocused();
	await expect(page.getByRole('button', { name: 'Clear observation selection' })).toContainText('2 selected');

	const search = tools.getByRole('combobox', { name: 'Search classifications' });
	await search.fill('microscopy fixture');
	await expect(tools.getByRole('option', { name: 'Microscopy fixture labels' })).toBeVisible();
	await search.press('Escape');
	await page.getByRole('button', { name: 'Annotate', exact: true }).focus();
	await page.setViewportSize({ width: 1440, height: 900 });
	await setTheme(page, 'light');
	await capture(page, 'review-annotate-images-light-1440x900');
	await page.setViewportSize({ width: 390, height: 820 });
	await expect.poll(() => page.evaluate(() => document.documentElement.scrollHeight <= innerHeight + 1)).toBe(true);
	await gallery.getByRole('slider', { name: 'Gallery scale' }).click({ position: { x: 28, y: 10 } });
	await gallery.getByRole('slider', { name: 'Gallery scale' }).fill('1');
	await expect(page.getByRole('heading', { name: 'ROIs', exact: true })).toBeInViewport();
	await expect(stages.first()).toBeInViewport({ ratio: .25 });
	await capture(page, 'review-annotate-images-light-390x820');
	await switcher.getByRole('button', { name: 'Table', exact: true }).click();
	await expect(scale).toHaveValue('1.5');
	await page.getByRole('button', { name: 'Reset table thumbnail scale' }).click();
	await expect(scale).toHaveValue('1');
	await setTheme(page, 'dark');
	await expect.poll(() => page.evaluate(() => document.documentElement.scrollHeight <= innerHeight + 1)).toBe(true);
	await capture(page, 'review-table-dark-390x820');
});

test('scientific Review workbench account administration and advanced project options', async ({ page }) => {
	test.setTimeout(60_000);
	test.skip(baseline, 'Current account and administration UI.');
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await expect(page.getByRole('link', { name: 'Administration', exact: true })).toBeVisible();
	await page.getByRole('button', { name: 'Preferences', exact: true }).click();
	const preferences = page.getByRole('dialog', { name: 'Preferences' });
	await expect(preferences).toBeVisible();
	await preferences.getByLabel('Color theme').selectOption('dark');
	await preferences.getByLabel('Invert images').check();
	await page.keyboard.press('Escape');
	await expect(preferences).not.toBeVisible();
	await expect(page.getByRole('button', { name: 'User menu', exact: true })).toBeFocused();
	await page.reload();
	await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('button', { name: 'Preferences', exact: true }).click();
	await expect(preferences.getByLabel('Invert images')).toBeChecked();
	await preferences.getByLabel('Invert images').uncheck();
	await preferences.getByRole('button', { name: 'Close preferences' }).click();
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('link', { name: 'Administration', exact: true }).click();
	await expect(page.getByRole('heading', { name: 'System overview' })).toBeVisible();
	await expect(page.getByRole('region', { name: 'System health' })).toBeVisible();
	await capture(page, 'administration-overview-dark-1440x900');
	await setTheme(page, 'light');
	await capture(page, 'administration-overview-light-1440x900');
	const sections = page.getByRole('navigation', { name: 'Administration sections' });
	await sections.getByRole('button', { name: 'Projects', exact: true }).click();
	const projectsTable = page.getByRole('region', { name: 'Project administration', exact: true }).getByRole('table');
	const projectStateSort = page.waitForResponse((response) => {
		const url = new URL(response.url());
		return url.pathname.endsWith('/v2/administration/projects') && url.searchParams.get('sort') === 'is_active' && url.searchParams.get('direction') === 'asc';
	});
	const projectStateHeader = projectsTable.getByRole('columnheader', { name: /^State/ });
	await projectStateHeader.getByRole('button').click();
	await projectStateSort;
	await expect(projectStateHeader).toHaveAttribute('aria-sort', 'ascending');
	const details = page.getByRole('complementary', { name: 'Project details' });
	const projectRow = projectsTable.locator('tbody tr').filter({ hasText: project! });
	await projectRow.getByRole('cell').nth(1).click();
	await expect(projectRow).toHaveClass(/focused/);
	await expect(details.getByLabel('Project name', { exact: true })).toHaveValue(project!);
	await details.getByLabel('Description', { exact: true }).fill('Administration browser fixture description');
	await details.getByRole('button', { name: 'Save project details' }).click();
	await expect(details.getByText('Project details saved.')).toBeVisible();
	await page.getByRole('button', { name: 'Refresh projects' }).click();
	await page.getByRole('button', { name: project!, exact: true }).click();
	await expect(details.getByLabel('Description', { exact: true })).toHaveValue('Administration browser fixture description');
	await capture(page, 'administration-projects-light-1440x900');
	await sections.getByRole('button', { name: 'People', exact: true }).click();
	const peopleTable = page.getByRole('table', { name: 'People' });
	await expect(peopleTable).toBeVisible();
	const accountSort = page.waitForResponse((response) => {
		const url = new URL(response.url());
		return url.pathname.endsWith('/users') && url.searchParams.get('sort') === 'is_active' && url.searchParams.get('direction') === 'asc';
	});
	const accountHeader = peopleTable.getByRole('columnheader', { name: /^Account status/ });
	await accountHeader.getByRole('button').click();
	await accountSort;
	await expect(accountHeader).toHaveAttribute('aria-sort', 'ascending');
	const viewerRow = peopleTable.locator('tbody tr').filter({ hasText: 'review-visual-viewer' });
	await viewerRow.getByRole('cell').last().click();
	await expect(viewerRow).toHaveClass(/selected/);
	await capture(page, 'administration-people-initial');
	const membership = page.getByRole('group', { name: 'Project membership' });
	await membership.getByLabel('Role', { exact: true }).selectOption('editor');
	await membership.getByRole('button', { name: 'Save membership' }).click();
	await expect(page.getByText('Membership saved.', { exact: true })).toBeVisible();
	await expect(membership.getByLabel('Role', { exact: true })).toHaveValue('editor');
	const newPerson = page.locator('form.new-person');
	const username = `administration-browser-${Date.now()}`;
	await newPerson.getByLabel('Username', { exact: true }).fill(username);
	await newPerson.getByLabel('Display name', { exact: true }).fill('Browser fixture scientist');
	await newPerson.getByLabel('Initial password', { exact: true }).fill('initial-fixture-password');
	await newPerson.getByLabel('Role', { exact: true }).selectOption('editor');
	await newPerson.getByRole('button', { name: 'Create user', exact: true }).click();
	await expect(page.getByText(`Created ${username}.`, { exact: true })).toBeVisible();
	await expect(newPerson.getByLabel('Initial password', { exact: true })).toHaveValue('');
	const reset = page.getByRole('group', { name: 'Reset password', exact: true });
	await expect(reset.getByLabel('New password', { exact: true })).toBeVisible();
	await reset.getByLabel('New password', { exact: true }).fill('changed-fixture-password');
	await reset.getByRole('button', { name: 'Reset password', exact: true }).click();
	await expect(page.getByText('Password reset recorded.', { exact: true })).toBeVisible();
	await expect(reset.getByLabel('New password', { exact: true })).toHaveValue('');
	const login = await page.request.post('/api/auth/login', { data: { username, password: 'changed-fixture-password', project_selection: true } });
	await expect(login).toBeOK();
	await capture(page, 'administration-people-light-1440x900');
	await setTheme(page, 'dark');
	await page.setViewportSize({ width: 1280, height: 800 });
	await capture(page, 'administration-people-dark-1280x800');
	await expectViewportWidth(page);
	await page.setViewportSize({ width: 390, height: 820 });
	await capture(page, 'administration-people-dark-390x820');
	await expectViewportWidth(page);
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('link', { name: 'New project', exact: true }).click();
	const createForm = page.getByRole('form', { name: 'Create a project' });
	await expect(createForm.getByLabel('Description')).not.toBeVisible();
	await page.getByText('Advanced options', { exact: true }).click();
	await createForm.getByLabel('Scientific metadata').fill('[]');
	await createForm.getByLabel('Project key', { exact: true }).fill(`advanced-fixture-${Date.now()}`);
	await createForm.getByRole('button', { name: 'Create project', exact: true }).click();
	await expect(page.getByText('Scientific metadata must be a JSON object.', { exact: true })).toBeVisible();
	await createForm.getByLabel('Scientific metadata').fill('{"instrument":"microscopy fixture","calibration_note":"validation only"}');
	await createForm.getByLabel('Description').fill('Advanced scientific context');
	await createForm.getByLabel('Frame encoding', { exact: true }).selectOption('png');
	await createForm.getByLabel('Frame quality', { exact: true }).fill('93');
	await createForm.getByLabel('Large ROI cutoff (px²)', { exact: true }).fill('64000');
	await createForm.getByLabel('Mask encoding', { exact: true }).selectOption('zstd');
	await capture(page, 'advanced-project-dark-390x820');
	await page.setViewportSize({ width: 1280, height: 800 });
	await setTheme(page, 'light');
	await capture(page, 'advanced-project-light-1280x800');
	const createdResponse = page.waitForResponse((response) => response.url().endsWith('/api/projects') && response.request().method() === 'POST');
	await createForm.getByRole('button', { name: 'Create project', exact: true }).click();
	const created = await createdResponse;
	expect(created.ok()).toBe(true);
	const body = await created.json();
	expect(body.project.description).toBe('Advanced scientific context');
	expect(body.project.metadata.instrument).toBe('microscopy fixture');
	expect(body.project.settings.storage.frame).toEqual({ encoding: 'png', quality: 93 });
	expect(body.project.settings.storage.roi).toEqual({ large_min_pixels: 64000, mask_encoding: 'zstd' });
	await expect(page).toHaveURL(`/projects/${body.project.project_key}`);
	await page.reload();
	await expect(page.getByLabel('Active project')).toHaveValue(body.project.project_key);
});

test('scientific Review workbench administration permission boundaries', async ({ page }) => {
	test.skip(baseline, 'Current account permissions UI.');
	for (const role of ['viewer', 'manager']) {
		await page.goto('/');
		await expect(page.getByRole('heading', { name: 'Sign in to Pelagia' })).toBeVisible();
		await page.getByLabel('Username').fill(`review-visual-${role}`);
		await page.getByLabel('Password').fill('fixture-password');
		await page.getByRole('button', { name: 'Sign in', exact: true }).click();
		await page.getByRole('group', { name: 'Available projects' }).getByText(project!, { exact: true }).click();
		await page.getByRole('button', { name: 'User menu', exact: true }).click();
		await expect(page.getByRole('button', { name: 'Preferences', exact: true })).toBeVisible();
		await expect(page.getByRole('link', { name: 'New project', exact: true })).toHaveCount(0);
		if (role === 'viewer') await expect(page.getByRole('link', { name: 'Administration', exact: true })).toHaveCount(0);
		else await expect(page.getByRole('link', { name: 'Administration', exact: true })).toBeVisible();
		await page.keyboard.press('Escape');
		await page.goto('/administration');
		if (role === 'viewer') await expect(page.getByRole('heading', { name: 'Administration unavailable' })).toBeVisible();
		else {
			await expect(page.getByRole('heading', { name: 'Projects', exact: true })).toBeVisible();
			await expect(page.getByRole('button', { name: 'Overview', exact: true })).toHaveCount(0);
			await page.getByRole('navigation', { name: 'Administration sections' }).getByRole('button', { name: 'People', exact: true }).click();
			await page.getByRole('table', { name: 'People' }).getByRole('button', { name: /review-visual-admin/ }).click();
			await expect(page.getByRole('group', { name: 'Project membership' }).getByRole('combobox').first()).toBeDisabled();
			const newUser = page.locator('form.new-person');
			await expect(newUser.getByLabel('Role', { exact: true }).locator('option')).toHaveCount(2);
		}
		await page.getByRole('button', { name: 'User menu', exact: true }).click();
		await page.getByRole('button', { name: 'Log out', exact: true }).click();
		await expect(page.getByRole('heading', { name: 'Sign in to Pelagia' })).toBeVisible();
	}
});

test('scientific Review workbench projectless administrator access', async ({ page }) => {
	test.skip(baseline, 'Current projectless administration UI.');
	await page.goto('/');
	await page.getByLabel('Username').fill('review-visual-admin');
	await page.getByLabel('Password').fill('fixture-password');
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
	await expect(page.getByRole('heading', { name: 'Choose a project' })).toBeVisible();
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('link', { name: 'Administration', exact: true }).click();
	await expect(page.getByRole('heading', { name: 'System overview' })).toBeVisible();
	await expect(page.getByRole('region', { name: 'System health' })).toBeVisible();
	await page.route('**/api/v2/administration/overview', (route) => route.fulfill({ status: 503, contentType: 'application/json', body: JSON.stringify({ detail: 'Temporary fixture outage' }) }), { times: 1 });
	await page.getByRole('button', { name: 'Refresh status', exact: true }).click();
	await expect(page.getByRole('alert')).toHaveText('Temporary fixture outage');
	await page.getByRole('button', { name: 'Refresh status', exact: true }).click();
	await expect(page.getByRole('region', { name: 'System health' })).toBeVisible();
	await page.getByRole('navigation', { name: 'Administration sections' }).getByRole('button', { name: 'People', exact: true }).click();
	await expect(page.getByRole('table', { name: 'People' })).toBeVisible();
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('link', { name: 'Projects', exact: true }).click();
	await expect(page.getByRole('heading', { name: 'Choose a project' })).toBeVisible();
});

test('scientific Review workbench imports collection scan and polarity context', async ({ page }) => {
	test.skip(baseline, 'Current typed source-context workflow.');
	test.setTimeout(60_000);
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	const nav = page.getByRole('navigation', { name: 'Workspace modes' });
	await nav.getByRole('link', { name: 'import', exact: true }).click();
	await page.getByRole('button', { name: 'Add assets', exact: true }).click();
 await page.getByRole('button', { name: 'import', exact: true }).click();
	const template = await page.getByRole('table', { name: 'Import source table' }).getByRole('button', { name: 'Source standalone.png', exact: true }).getAttribute('title');
	if (!template || !template.includes('test_review_ui_visual_acceptan')) throw new Error('Source-context acceptance requires the isolated fixture directory.');
	const group = join(dirname(template), `context-${Date.now()}`);
	const sequence = join(group, 'line-sequence');
	const area = join(dirname(template), `area-context-${Date.now()}.png`);
	await mkdir(sequence, { recursive: true });
	await copyFile(template, join(sequence, 'frame-0001.png'));
	await copyFile(template, join(sequence, 'frame-0002.png'));
	await copyFile(template, area);

	const collections = page.getByLabel('Collections', { exact: true });
	const scan = page.getByLabel('Scan type', { exact: true });
	const polarity = page.getByLabel('Source polarity', { exact: true });
	await expect(scan).toHaveValue('');
	await expect(polarity).toHaveValue('');
	await page.getByLabel('Server path', { exact: true }).fill(group);
	await page.getByRole('button', { name: 'Add path to selection', exact: true }).click();
	await collections.fill('cruise-validation, microscopy, cruise-validation');
	await scan.selectOption('line_scan');
	await page.getByLabel('Line scan axis', { exact: true }).selectOption('y');
	await polarity.selectOption('dark');
	const basket = page.getByRole('region', { name: 'Import selection', exact: true });
	await expect(basket.getByLabel('Include subfolders')).toBeChecked();
	await basket.getByRole('button', { name: 'Preview selected', exact: true }).click();
	await expect(basket.getByRole('button', { name: 'Register 1 ready sources', exact: true })).toBeEnabled();
	const row = basket.getByRole('list', { name: 'Import preview results' }).getByRole('listitem');
	await expect(row).toHaveCount(1);
	await expect(row).toContainText('cruise-validation');
	await expect(row).toContainText('line_scan');
	await expect(row).toContainText('dark');
	await setTheme(page, 'light');
	await capture(page, 'import-context-light-1440x900');
	await setTheme(page, 'dark');
	await page.setViewportSize({ width: 1280, height: 800 });
	await capture(page, 'import-context-dark-1280x800');
	await expectViewportWidth(page);
	await page.setViewportSize({ width: 390, height: 820 });
	await page.getByRole('button', { name: 'Open registration', exact: true }).click();
	await expect(scan).toBeVisible();
	await scan.scrollIntoViewIfNeeded();
	await expectViewportWidth(page);
	await capture(page, 'import-context-dark-390x820');
	await page.setViewportSize({ width: 1440, height: 900 });
	await nav.getByRole('link', { name: 'process', exact: true }).click();
	await nav.getByRole('link', { name: 'import', exact: true }).click();
	await expect(scan).toHaveValue('line_scan');
	await expect(page.getByLabel('Line scan axis', { exact: true })).toHaveValue('y');
	await expect(polarity).toHaveValue('dark');
	await expect(collections).toHaveValue('cruise-validation, microscopy');
	await expect(basket.getByRole('list', { name: 'Selected import paths' }).getByRole('listitem')).toHaveCount(1);
	let committedAsset = '';
	let requestId = '';
	await page.route('**/api/v2/imports', async (route) => {
		const sent = route.request().postDataJSON();
		requestId = sent.request_id;
		expect(sent.scan_mode).toBe('line_scan');
		expect(sent.line_scan_axis).toBe('y');
		expect(sent.collections).toEqual(['cruise-validation', 'microscopy']);
		expect(sent.source_foreground_polarity).toBe('dark');
		const reply = await route.fetch();
		expect(reply.status()).toBe(201);
		const registered = await reply.json();
		committedAsset = registered.asset_id;
		expect(registered.preview.scan_mode).toBe('line_scan');
		expect(registered.preview.source_foreground_polarity).toBe('dark');
		await route.abort('failed');
	}, { times: 1 });
	await basket.getByRole('button', { name: 'Register 1 ready sources', exact: true }).click();
	await expect(basket.getByText('0 registered · 1 ready · 1 errors. Registration creates source records; extraction is separate.')).toBeVisible();
	await polarity.selectOption('bright');
	await expect(basket.getByRole('button', { name: 'Register 1 ready sources', exact: true })).toBeDisabled();
	await polarity.selectOption('dark');
	await basket.getByRole('button', { name: 'Preview selected', exact: true }).click();
	const retried = page.waitForResponse((response) => response.url().endsWith('/api/v2/imports') && response.request().method() === 'POST');
	await basket.getByRole('button', { name: 'Register 1 ready sources', exact: true }).click();
	const retry = await retried;
	expect(retry.status()).toBe(201);
	expect(retry.request().postDataJSON().request_id).toBe(requestId);
	expect((await retry.json()).asset_id).toBe(committedAsset);
	await expect(basket.getByText('1 registered · 0 ready · 0 errors. Registration creates source records; extraction is separate.')).toBeVisible();

	await nav.getByRole('link', { name: 'process', exact: true }).click();
	await nav.getByRole('link', { name: 'import', exact: true }).click();
	await expect(page.locator('datalist option[value="cruise-validation"]')).toHaveCount(1);
	await basket.getByRole('button', { name: 'Clear selection', exact: true }).click();
	await page.getByLabel('Server path', { exact: true }).fill(area);
	await collections.fill('area-validation');
	await scan.selectOption('area_scan');
	await expect(page.getByLabel('Line scan axis', { exact: true })).toHaveCount(0);
	await polarity.selectOption('bright');
	await page.getByRole('button', { name: 'Preview source', exact: true }).click();
	await expect(page.getByRole('heading', { name: 'Verified preview', exact: true })).toBeVisible();
	await polarity.selectOption('dark');
	await expect(page.getByRole('button', { name: 'Confirm registration', exact: true })).toHaveCount(0);
	await polarity.selectOption('bright');
	await page.getByRole('button', { name: 'Preview source', exact: true }).click();
	await expect(page.getByRole('button', { name: 'Confirm registration', exact: true })).toBeEnabled();
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('button', { name: 'Preferences', exact: true }).click();
	const preferences = page.getByRole('dialog', { name: 'Preferences', exact: true });
	await preferences.getByLabel('Invert images').check();
	await preferences.getByRole('button', { name: 'Close preferences', exact: true }).click();
	await expect(preferences).not.toBeVisible();
	await expect(polarity).toHaveValue('bright');
	const areaResult = page.waitForResponse((response) => response.url().endsWith('/api/v2/imports') && response.request().method() === 'POST');
	await page.getByRole('button', { name: 'Confirm registration', exact: true }).click();
	const areaReply = await areaResult;
	expect(areaReply.status()).toBe(201);
	const registeredArea = await areaReply.json();
	expect(registeredArea.preview.collections).toEqual(['area-validation']);
	expect(registeredArea.preview.scan_mode).toBe('area_scan');
	expect(registeredArea.preview.line_scan_axis).toBeNull();
	expect(registeredArea.preview.source_foreground_polarity).toBe('bright');
	expect(registeredArea.job_count).toBe(0);
	await expect(page.getByRole('heading', { name: 'Source registered', exact: true })).toBeVisible();
	await polarity.selectOption('dark');
	await page.getByRole('button', { name: 'Preview source', exact: true }).click();
	await page.getByRole('button', { name: 'Confirm registration', exact: true }).click();
	await expect(page.getByRole('alert')).toContainText('already registered');
});

test('scientific Review workbench shared left rails across modes', async ({ page }) => {
 test.setTimeout(60_000);
 test.skip(baseline, 'Current shared workspace rails.');
 await page.setViewportSize({ width: 1440, height: 900 });
 await signIn(page);
 const nav = page.getByRole('navigation', { name: 'Workspace modes' });
 for (const mode of ['Import', 'Process', 'Export']) {
  await nav.getByRole('link', { name: mode }).click();
  await expect(page).toHaveURL(new RegExp(`/${mode.toLowerCase()}(?:[?#].*)?$`));
  await expect(page.getByRole('heading', { name: `${mode} workspace`, exact: true })).toBeVisible();
  const rail = page.getByRole('complementary', { name: 'Filters', exact: true });
  await expect(rail).toBeVisible();
  if (mode === 'Process') {
   const asset = page.getByRole('table', { name: 'Project assets' }).getByRole('button', { name: 'microscopy-validation-frame.png', exact: true });
   await asset.dblclick();
   const query = page.waitForResponse((response) => response.url().includes('/v2/assets?') && response.url().includes('search=no-matching-fixture'));
   await rail.getByRole('searchbox').fill('no-matching-fixture');
   expect((await (await query).json()).matching_count).toBe(0);
   await expect(asset).toHaveCount(0);
   await expect(rail.getByText(/1 selected asset is outside/)).toBeVisible();
   await rail.getByRole('button', { name: 'Clear asset filters' }).click();
   await expect(asset).toHaveAttribute('aria-pressed', 'true');
   await asset.dblclick();
   await page.route('**/api/v2/assets?*', (route) => route.fulfill({ json: { assets: [], next_after_id: null } }), { times: 1 });
   await rail.getByRole('searchbox').fill('legacy-response');
   await expect(page.getByRole('alert')).toContainText('does not support complete-population asset queries');
   await rail.getByRole('button', { name: 'Clear asset filters' }).click();
   await expect(asset).toBeVisible();
  }
  await rail.getByRole('button', { name: 'Close sidebar', exact: true }).click();
  await expect(rail).toHaveCount(0);
  await page.getByRole('button', { name: 'Open sidebar', exact: true }).click();
  await expect(rail).toBeVisible();
  const footer = rail.locator('.sidebar-footer');
  await expect(footer.getByLabel('Sidebar theme', { exact: true })).toHaveCount(0);
  await expect(footer.getByLabel('Sidebar image inversion', { exact: true })).toHaveCount(0);
  await setTheme(page, 'dark');
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  await setTheme(page, 'light');
  await capture(page, `left-rail-${mode.toLowerCase()}-light-1440x900`);
  await page.setViewportSize({ width: 1280, height: 800 });
  await setTheme(page, 'dark');
  await expectViewportWidth(page);
  await capture(page, `left-rail-${mode.toLowerCase()}-dark-1280x800`);
  await page.setViewportSize({ width: 390, height: 820 });
  await expect(page.getByRole('button', { name: 'Open sidebar', exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Open sidebar', exact: true }).click();
  await expect(rail).toBeVisible();
  await expectViewportWidth(page);
  await capture(page, `left-rail-${mode.toLowerCase()}-dark-390x820`);
  await rail.getByRole('button', { name: 'Close sidebar', exact: true }).click();
  await page.setViewportSize({ width: 1440, height: 900 });
 }
 await nav.getByRole('link', { name: 'Review' }).click();
 await expect(page.getByRole('complementary', { name: 'Filters', exact: true })).toBeVisible();
});

test('scientific Review workbench requires an explicit preset before processing', async ({ page }) => {
 test.skip(baseline, 'Preset-driven workflow replaces automatic preparation.');
 await page.setViewportSize({ width: 1440, height: 900 }); await signIn(page);
 const nav = page.getByRole('navigation', { name: 'Workspace modes' });
 await page.getByRole('table', { name: 'Project assets' }).locator('button.asset-name').first().dblclick();
 await expect(page.getByRole('button', { name: 'Prepare source assets', exact: true })).toHaveCount(0);
 await expect(page.getByRole('button', { name: 'Preview run', exact: true })).toBeDisabled();
 await page.getByRole('link', { name: 'Open Explorer', exact: true }).click();
 await page.getByRole('button', { name: /^Preprocessing/ }).click();
 await page.getByLabel('Correction mode', { exact: true }).selectOption('none');
 const presetName = 'Explicit scientific recipe';
 await page.getByRole('region', { name: 'Explorer presets', exact: true }).getByRole('textbox').first().fill(presetName);
 const creating = page.waitForResponse((r) => r.url().endsWith('/api/v2/presets') && r.request().method() === 'POST');
 await page.getByRole('button', { name: 'Save preset', exact: true }).click();
 expect(await page.getByRole('alert').allTextContents()).toEqual([]);
 const created = await creating; expect(created.ok(), await created.text()).toBeTruthy();
 expect((await created.json()).name).toBe(presetName);
 await capture(page, 'preset-explorer-light');
 await page.getByRole('link', { name: /Back to Process/ }).click();
 const preset = page.getByLabel('Processing preset', { exact: true });
 await preset.selectOption({ label: presetName });
 const revisions = page.getByLabel('Preset revision', { exact: true });
 await expect(revisions.locator('option')).toHaveCount(2);
 await revisions.selectOption({ index: 1 });
 await expect(page.getByText('Processes every source frame through this exact recipe.', { exact: false })).toBeVisible();
 await expect(page.getByRole('button', { name: 'Preview run', exact: true })).toBeEnabled();
 await capture(page, 'preset-process-explicit');
});

test('scientific Review workbench selects displayed ranges with Shift-click', async ({ page }) => {
 test.skip(baseline, 'Current shared range-selection behavior.');
 await page.setViewportSize({ width: 1440, height: 900 });
 await signIn(page);
 const nav = page.getByRole('navigation', { name: 'Workspace modes' });
 const assets = page.getByRole('table', { name: 'Project assets' }).locator('button.asset-name');
 await expect(assets.first()).toBeVisible();
 const last = Math.min(2, (await assets.count()) - 1);
 expect(last).toBeGreaterThan(0);
 await assets.first().click();
 await expect(assets.first()).toHaveAttribute('aria-pressed', 'false');
 await assets.nth(last).click({ modifiers: ['Shift'] });
 await expect(page.getByRole('region', { name: 'Run basket' }).locator('li')).toHaveCount(last + 1);
 await assets.first().click({ modifiers: ['Shift'] });
 await expect(page.getByRole('region', { name: 'Run basket' }).locator('li')).toHaveCount(last + 1);
 await capture(page, 'shift-click-process-light');

 await nav.getByRole('link', { name: 'Review' }).click();
 const tiles = page.getByRole('region', { name: 'ROI gallery', exact: true }).getByRole('button', { name: /^ROI / });
 await expect(tiles).toHaveCount(100);
 await tiles.nth(4).dblclick();
 await tiles.first().click();
 await tiles.nth(2).click({ modifiers: ['Shift'] });
 for (const index of [0, 1, 2, 4]) await expect(tiles.nth(index)).toHaveAttribute('aria-pressed', 'true');
 await expect(page.getByRole('button', { name: 'Clear observation selection' })).toContainText('4 selected');
 await page.getByRole('button', { name: 'Clear observation selection' }).click();
 await page.getByRole('button', { name: 'Table', exact: true }).click();
 const table = page.getByRole('table', { name: 'Observation table', exact: true });
 await table.getByRole('columnheader', { name: /Area/ }).getByRole('button').click();
 const rois = table.getByRole('button', { name: /^ROI / });
 await rois.first().click();
 await rois.nth(2).click({ modifiers: ['Shift'] });
 await expect(table.getByRole('button', { pressed: true })).toHaveCount(3);
 await rois.first().click({ modifiers: ['Shift'] });
 await expect(table.getByRole('button', { pressed: true })).toHaveCount(3);

 await setTheme(page, 'dark');
 await capture(page, 'shift-click-table-dark');
 await page.getByRole('button', { name: 'Clear observation selection' }).click();
 await page.locator('[aria-label="Review view"]').getByRole('button', { name: 'Annotate' }).click();
 await page.getByRole('button', { name: 'List', exact: true }).click();
 const registry = page.getByRole('table', { name: 'Annotation registry table' });
 const registryRows = registry.locator('tbody .preview button');
 await registryRows.first().click();
 await registryRows.nth(2).click({ modifiers: ['Shift'] });
 await expect(registry.getByRole('button', { pressed: true })).toHaveCount(3);

 await nav.getByRole('link', { name: 'Import' }).click();
 await page.getByRole('button', { name: 'Add assets', exact: true }).click();
 await page.getByRole('button', { name: 'import', exact: true }).click();
 const sources = page.getByRole('table', { name: 'Import source table' }).getByRole('button', { name: /^Source / });
 await expect(sources.nth(2)).toBeVisible();
 await sources.first().click();
 await sources.nth(2).click({ modifiers: ['Shift'] });
 for (const index of [0, 1, 2]) await expect(sources.nth(index)).toHaveAttribute('aria-pressed', 'true');
 await nav.getByRole('link', { name: 'Process' }).click();
 await expect(page.getByRole('region', { name: 'Run basket' }).locator('li')).toHaveCount(last + 1);
 await nav.getByRole('link', { name: 'Import' }).click();
 await page.getByRole('button', { name: 'Add assets', exact: true }).click();
 await page.getByRole('button', { name: 'import', exact: true }).click();
 for (const index of [0, 1, 2]) await expect(sources.nth(index)).toHaveAttribute('aria-pressed', 'true');
});

test('scientific Review workbench keeps large selections and sends query populations', async ({ page }) => {
 test.skip(baseline, 'Scalable Process selection contract.');
 await page.setViewportSize({ width: 1440, height: 900 });
 await page.route('**/api/v2/assets?*', async (route) => {
  const response = await route.fetch(); const original = await response.json();
  if (!original.assets?.length) return route.fulfill({ response });
  const assets = Array.from({ length: 25 }, (_, index) => ({ ...original.assets[0], id: `00000000-0000-4000-8000-${String(index + 1).padStart(12, '0')}`, filename: `selection-scale-${String(index).padStart(3, '0')}.png` }));
  await route.fulfill({ response, json: { ...original, assets, next_after_id: null, matching_count: 1000000, facets: { kinds: [{ kind: 'image', count: 1000000 }] } } });
 });
 await signIn(page);
 const rows = page.getByRole('table', { name: 'Project assets' }).locator('button.asset-name');
 await expect(rows).toHaveCount(25);
 await rows.first().click(); await rows.last().click({ modifiers: ['Shift'] });
 const basket = page.getByRole('region', { name: 'Run basket' });
 await expect(basket).toContainText('25 selected');
 await page.reload();
 await expect(basket).toContainText('25 selected');
 await expect(basket.getByRole('button', { name: 'Preview run', exact: true })).toBeDisabled();
 await page.getByRole('button', { name: 'Select all 1000000 matching assets', exact: true }).click();
 await expect(basket).toContainText('1000000 matching');
 await expect(basket.getByRole('button', { name: 'Prepare source assets', exact: true })).toHaveCount(0);

});

test('scientific Review workbench manages registered assets without erasing history', async ({ page }) => {
 test.skip(baseline, 'Registered-asset lifecycle controls.');
 await page.setViewportSize({ width: 1440, height: 900 }); await signIn(page);
 await page.getByRole('navigation', { name: 'Workspace modes' }).getByRole('link', { name: 'Import' }).click();
 const table = page.getByRole('table', { name: 'Registered assets' });
 await expect(table).toBeVisible();
 const assetNames = table.locator('button.asset-name');
 await assetNames.first().click(); await assetNames.nth(1).click({ modifiers: ['Shift'] });
 await expect(table.getByRole('button', { pressed: true })).toHaveCount(2);
 const nav = page.getByRole('navigation', { name: 'Workspace modes' });
 await nav.getByRole('link', { name: 'Process' }).click(); await nav.getByRole('link', { name: 'Import' }).click();
 await expect(table.getByRole('button', { pressed: true })).toHaveCount(2);
 const row = table.getByRole('row').filter({ hasText: 'microscopy-validation-frame.png' });
 await row.getByRole('button', { name: 'Edit', exact: true }).click();
 const edit = page.getByRole('dialog', { name: 'Edit registration', exact: true });
 await expect(edit.getByRole('button', { name: 'Save registration' })).toBeEnabled();
 await edit.getByLabel('Collections', { exact: true }).fill('selection-lifecycle-check');
 await edit.getByRole('button', { name: 'Save registration' }).click();
 await expect(edit).not.toBeVisible();
 await expect(row).toContainText('selection-lifecycle-check');
 await row.getByRole('button', { name: 'Remove', exact: true }).click();
 const archive = page.getByRole('dialog', { name: 'Archive asset', exact: true });
 await expect(archive).toContainText('preserving processing and scientific history');
 await archive.getByLabel('Confirm registered asset filename').fill('microscopy-validation-frame.png');
 await archive.getByRole('button', { name: 'Archive asset', exact: true }).click();
 await expect(archive).not.toBeVisible();
 await expect(row).toHaveCount(0);
 await page.getByLabel('Show archived assets', { exact: true }).check();
 await expect(row).toBeVisible();
 await row.getByRole('button', { name: 'Inspect', exact: true }).click();
 await page.getByRole('button', { name: 'Restore asset', exact: true }).click();
 await expect(row).toHaveCount(0);
 await page.getByLabel('Show archived assets', { exact: true }).uncheck();
 await expect(row).toBeVisible();
 await capture(page, 'registered-assets-light');
 await setTheme(page, 'dark');
 await row.getByRole('button', { name: 'Edit', exact: true }).click();
 await expect(page.getByRole('dialog', { name: 'Edit registration', exact: true })).toBeVisible();
 await capture(page, 'registered-asset-edit-dark');
 await page.setViewportSize({ width: 390, height: 820 });
 await expectViewportWidth(page);
 await capture(page, 'registered-asset-edit-narrow');
});


test('scientific Review workbench aligns the basket with the center pane', async ({ page }) => {
 test.skip(baseline, 'Shared layout cleanup.');
 await page.setViewportSize({ width: 1440, height: 900 }); await signIn(page);
 const badge = page.getByRole('button', { name: 'User menu', exact: true });
 expect((await badge.innerText()).trim().length).toBeLessThanOrEqual(3);
 const bounds = await page.evaluate(() => {
  const rect = (selector: string) => { const r = document.querySelector(selector)!.getBoundingClientRect(); return { left:r.left,right:r.right,bottom:r.bottom,top:r.top }; };
  return { left:rect('.filter-pane'), right:rect('.inspector-pane'), center:rect('.workbench-content'), tray:rect('[aria-label="Workspace tray"]'), workbench:rect('.workbench-panes'), header:rect('.workspace-header') };
 });
 expect(Math.abs(bounds.left.bottom - bounds.workbench.bottom)).toBeLessThan(2);
 expect(Math.abs(bounds.right.bottom - bounds.workbench.bottom)).toBeLessThan(2);
 expect(Math.abs(bounds.tray.left - bounds.center.left)).toBeLessThan(2);
 expect(Math.abs(bounds.tray.right - bounds.center.right)).toBeLessThan(2);
 expect(bounds.workbench.top - bounds.header.bottom).toBeLessThan(3);
 await capture(page, 'workspace-alignment-light-1440');
 await setTheme(page, 'dark'); await page.setViewportSize({ width: 1280, height: 800 });
 await capture(page, 'workspace-alignment-dark-1280');
 await page.setViewportSize({ width:390,height:820 }); await expectViewportWidth(page);
 await page.getByRole('button', { name:'Open sidebar',exact:true }).click();
 await expect(page.getByRole('complementary',{name:'Filters',exact:true})).toBeVisible();
 await capture(page, 'workspace-sidebar-narrow');
});

test('scientific Review workbench pages registered Explorer sources in a persistent picker', async ({ page }) => {
 test.skip(baseline, 'Registered-source Explorer asset selection.');
 await page.setViewportSize({ width: 1440, height: 900 }); await signIn(page);
 const firstAsset = '11111111-1111-4111-8111-111111111111';
 const secondAsset = '22222222-2222-4222-8222-222222222222';
 const previewBodies: { registered_asset_id: string; frame_index: number }[] = [];
 const png = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScL8+QAAAABJRU5ErkJggg==';
 await page.route('**/api/v2/assets?**', async (route) => {
  const url = new URL(route.request().url());
  const after = url.searchParams.get('after_id');
  const search = url.searchParams.get('search');
  const pageBody = search === 'first'
   ? { assets: [{ id: firstAsset, filename: 'processed-first.avi', kind: 'video' }], next_after_id: null, matching_count: 1 }
   : after ? { assets: [{ id: secondAsset, filename: 'processed-second.avi', kind: 'video' }], next_after_id: null, matching_count: 2 }
   : { assets: [{ id: firstAsset, filename: 'processed-first.avi', kind: 'video' }], next_after_id: firstAsset, matching_count: 2 };
  await route.fulfill({ contentType: 'application/json', body: JSON.stringify(pageBody) });
 });
 await page.route('**/api/v2/explorer/processing-preview', async (route) => {
  const body = route.request().postDataJSON();
  expect(body.target_stage).toBe('source');
  previewBodies.push({ registered_asset_id: body.registered_asset_id, frame_index: body.frame_index });
  await route.fulfill({ contentType: 'application/json', body: JSON.stringify({
   source: { registered_asset_id: body.registered_asset_id, filename: body.registered_asset_id === secondAsset ? 'processed-second.avi' : 'processed-first.avi', kind: 'video', checksum: 'sha256:' + '0'.repeat(64), size_bytes: 12, frame_index: body.frame_index, frame_count: 3, width_px: 1, height_px: 1, channels: 3, dtype: 'uint8', scan_mode: 'area_scan', line_scan_axis: null, source_foreground_polarity: 'dark' },
   preview: { stages: [{id:'source',label:'Source',available:true,image_data_url:png,width_px:1,height_px:1,coordinate_space:'source_pixels',status:'current'}], candidates:[], refinements:[], counts:{}, timings_ms:{}, effective_preprocessing:{}, coordinate_system:{origin_in_source_pixels:{x:0,y:0}} },
   provenance: {settings_hash:'source-only',source_array_hash:'0'.repeat(64),source_revision:null,resolved_settings:{},compatibility:{scan_modes:[],foreground_polarities:[]},draft:false},
   reuse:{preview_session_id:body.preview_session_id,cache_status:'cold',source:false},
  }) });
 });
 await page.goto(`/projects/${project}/explorer`);
 await expect(page.getByText('1 registered assets', { exact: true })).toBeVisible();
 await page.getByRole('button', { name: 'Load more assets', exact: true }).click();
 await expect(page.getByText('2 registered assets', { exact: true })).toBeVisible();
 await page.getByRole('combobox', {name:'Asset',exact:true}).selectOption(secondAsset);
 await expect.poll(() => previewBodies).toEqual([{ registered_asset_id: secondAsset, frame_index: 0 }]);
 await expect(page.getByRole('img', { name: 'Source frame', exact: true })).toBeVisible();
 await expect(page.getByRole('button', { name: 'Inspector', exact: true })).toHaveCount(0);
 await expect(page.getByLabel('Find registered assets', { exact: true })).toHaveCount(0);
 await expect(page.getByRole('button', { name: 'Search assets', exact: true })).toHaveCount(0);
 await expect(page.getByRole('combobox', {name:'Asset',exact:true})).toHaveValue(secondAsset);
});
