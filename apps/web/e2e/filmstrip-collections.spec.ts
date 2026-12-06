import { expect, test, type Page } from '@playwright/test';
import { join } from 'node:path';
import { mkdir } from 'node:fs/promises';

const project = process.env.PELAGIA_REVIEW_FILMSTRIP_PROJECT_KEY ?? process.env.PELAGIA_REVIEW_PROJECT_KEY;
const captureDirectory = process.env.PELAGIA_REVIEW_SCREENSHOTS;

async function signIn(page: Page): Promise<void> {
	await page.goto('/');
	await page.getByLabel('Username').fill('review-visual-admin');
	await page.getByLabel('Password').fill('fixture-password');
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
	await page.getByRole('group', { name: 'Available projects' }).getByText(project!, { exact: true }).click();
	await expect(page).toHaveURL(new RegExp(`/projects/${project}/?$`));
	await page.goto(`/projects/${project}/process`);
}

async function capture(page: Page, name: string): Promise<void> {
	if (!captureDirectory) return;
	await mkdir(captureDirectory, { recursive: true });
	await page.screenshot({ path: join(captureDirectory, `${name}.png`) });
}

async function setTheme(page: Page, theme: 'light' | 'dark'): Promise<void> {
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('button', { name: 'Preferences', exact: true }).click();
	await page.getByLabel('Color theme').selectOption(theme);
	await page.getByRole('button', { name: 'Close preferences', exact: true }).click();
}

async function expectNoOverflow(page: Page): Promise<void> {
	const geometry = await page.evaluate(() => ({ width: window.innerWidth, scrollWidth: document.documentElement.scrollWidth }));
	expect(geometry.scrollWidth).toBeLessThanOrEqual(geometry.width);
}

async function expectDecodedPreview(page: Page, regionName: string | RegExp): Promise<void> {
	const image = page.getByRole('region', { name: regionName }).locator('.focused-preview img');
	await expect(image).toBeVisible();
	await expect.poll(() => image.evaluate((element) => (element as HTMLImageElement).naturalWidth)).toBeGreaterThan(0);
}

async function expectContainedPreview(page: Page, regionName: string | RegExp): Promise<void> {
	await expectDecodedPreview(page, regionName);
	const region = page.getByRole('region', { name: regionName });
	const stage = region.locator('.focused-preview');
	const image = stage.locator('img');
	const caption = stage.locator('.preview-caption');
	const [stageBox, imageBox, captionBox, objectFit] = await Promise.all([
		stage.boundingBox(),
		image.boundingBox(),
		caption.boundingBox(),
		image.evaluate((element) => getComputedStyle(element).objectFit),
	]);
	if (!stageBox || !imageBox || !captionBox) throw new Error('Decoded preview or focused stage did not have geometry.');
	expect(objectFit).toBe('contain');
	expect(imageBox.width).toBeLessThanOrEqual(stageBox.width + 2);
	expect(imageBox.height).toBeLessThanOrEqual(stageBox.height + 2);
	expect(imageBox.x).toBeGreaterThanOrEqual(stageBox.x - 1);
	expect(imageBox.y).toBeGreaterThanOrEqual(stageBox.y - 1);
	expect(imageBox.x + imageBox.width).toBeLessThanOrEqual(stageBox.x + stageBox.width + 1);
	expect(imageBox.y + imageBox.height).toBeLessThanOrEqual(stageBox.y + stageBox.height + 1);
	expect(captionBox.y).toBeGreaterThanOrEqual(imageBox.y + imageBox.height - 1);
}

test.skip(!project, 'Run from tests/test_review_ui.py with the managed visual fixture.');

test('Process collection renderers treat a collection as one virtual asset', async ({ page }) => {
	test.setTimeout(30_000);
	await signIn(page);
	await page.getByRole('button', { name: /^Collections/ }).click();
	await expect(page.getByRole('heading', { name: 'Collections', exact: true })).toBeVisible();
	await page.getByLabel('Collection view').selectOption('list');
	const table = page.getByRole('table', { name: 'Project collections' });
	const collection = table.getByRole('row').filter({ hasText: 'Filmstrip acceptance' });
	await expect(collection.getByRole('cell').nth(1)).toHaveText('3');
	await expect(collection.getByRole('cell').nth(2)).toHaveText('6');
	await collection.getByRole('button', { name: 'Filmstrip acceptance', exact: true }).click();
	await expect(collection).toHaveClass(/focused/);
	await page.getByLabel('Collection view').selectOption('thumbnail');
	await expect(page.getByLabel('Collection cards').getByRole('button', { name: 'Focus Filmstrip acceptance', exact: true })).toHaveCount(1);
});

test('Process filmstrips show one item per asset and scrub only the focused asset', async ({ page }) => {
	test.setTimeout(60_000);
	const previewRequests: Array<{ registered_asset_id?: string; frame_index?: number; max_edge?: number }> = [];
	const interceptedPreviewRequests: Array<{ registered_asset_id?: string; frame_index?: number; max_edge?: number }> = [];
	let retriedAssetId: string | undefined;
	let injectedCapacityRetry = false;
	page.on('request', (request) => {
		const url = request.url();
		if (url.includes('/api/v2/explorer/source-preview') && request.method() === 'POST') {
			try { previewRequests.push(JSON.parse(request.postData() ?? '{}')); } catch { /* assertion below reports a missing request */ }
		}
	});
	await page.route('**/api/v2/explorer/source-preview', async (route) => {
		let body: { registered_asset_id?: string; frame_index?: number; max_edge?: number } = {};
		try { body = JSON.parse(route.request().postData() ?? '{}'); } catch { return route.continue(); }
		interceptedPreviewRequests.push(body);
		if (body.frame_index === 0 && body.max_edge === 1024) {
			const focusedNames = await page.locator('.filmstrip .preview-caption strong').allTextContents();
			if (!injectedCapacityRetry && focusedNames.includes('filmstrip-second.avi')) {
				retriedAssetId = body.registered_asset_id;
				injectedCapacityRetry = true;
				await route.fulfill({ status: 429, json: { detail: 'Explorer preview capacity is full; wait for an active preview to finish.' } });
				return;
			}
		}
		await route.continue();
	});

	await page.setViewportSize({ width: 1280, height: 720 });
	await signIn(page);

	// The three renderers share focus and selection, but only Filmstrip adds the
	// large preview plus the asset-level strip.
	await expect(page.getByRole('table', { name: 'Project assets' })).toBeVisible();
	await page.getByLabel('Asset view').selectOption('thumbnail');
	await expect(page.getByLabel('Asset cards')).toBeVisible();
	await expect(page.getByLabel('Asset cards').getByRole('button')).toHaveCount(3);
	await page.getByLabel('Asset view').selectOption('list');
	await expect(page.getByRole('table', { name: 'Project assets' })).toBeVisible();

	const firstAsset = page.getByRole('button', { name: 'filmstrip-first.avi', exact: true }).locator('xpath=ancestor::tr');
	await firstAsset.click();
	await firstAsset.click();
	const basket = page.getByRole('region', { name: 'Run basket' });
	await expect(basket).toContainText('filmstrip-first.avi');
	await page.getByLabel('Asset view').selectOption('filmstrip');
	const filmstrip = page.getByRole('region', { name: 'Source filmstrip' });
	const assetStrip = filmstrip.locator('[aria-label="Source assets"]');
	await expect(assetStrip.getByRole('button')).toHaveCount(3);
	await expect(assetStrip.getByRole('button', { name: /filmstrip-first\.avi/ })).toBeVisible();
	await expect(assetStrip.getByRole('button', { name: /filmstrip-second\.avi/ })).toBeVisible();
	await expect(assetStrip.getByRole('button', { name: /filmstrip-still\.png/ })).toBeVisible();
	await expect(filmstrip.getByText('Frame 1 of 3')).toBeVisible();
	await expectDecodedPreview(page, 'Source filmstrip');

	const previewBox = await filmstrip.locator('.focused-preview').boundingBox();
	const thumbnailBox = await assetStrip.boundingBox();
	const basketBox = await basket.boundingBox();
	if (!previewBox || !thumbnailBox || !basketBox) throw new Error('Filmstrip or run basket did not have desktop geometry.');
	expect(previewBox.height).toBeGreaterThan(100);
	expect(previewBox.y + previewBox.height).toBeLessThanOrEqual(thumbnailBox.y + 1);
	expect(thumbnailBox.y + thumbnailBox.height).toBeLessThanOrEqual(basketBox.y + 1);
	expect(basketBox.height).toBeLessThanOrEqual(140);
	expect(await basket.evaluate((element) => getComputedStyle(element).overflowY)).toMatch(/auto|scroll/);
	expect(await page.getByRole('region', { name: 'Asset selection' }).locator('.browser-results').evaluate((element) => getComputedStyle(element).overflowY)).toMatch(/auto|scroll/);
	const desktopHeight = await page.evaluate(() => ({ viewport: innerHeight, document: document.documentElement.scrollHeight }));
	expect(desktopHeight.document).toBeLessThanOrEqual(desktopHeight.viewport + 1);

	const frameSlider = filmstrip.getByRole('slider', { name: 'Frame slider', exact: true });
	await expect(frameSlider).toHaveAttribute('max', '3');
	await frameSlider.fill('3');
	await expect(filmstrip.getByText('Frame 3 of 3')).toBeVisible();
	await expectDecodedPreview(page, 'Source filmstrip');

	// Asset focus, unlike frame focus, resets the scrubber to the beginning and
	// changes its bound to the newly focused asset's own media count.
	previewRequests.length = 0;
	await assetStrip.getByRole('button', { name: /filmstrip-second\.avi/ }).click();
	await expect(filmstrip.locator('.preview-caption strong')).toHaveText('filmstrip-second.avi');
	await expect(filmstrip.getByText('Frame 1 of 2')).toBeVisible();
	await expect(frameSlider).toHaveAttribute('max', '2');
	await expect(frameSlider).toHaveValue('1');
	await expect(basket).toContainText('filmstrip-first.avi');
	await expectDecodedPreview(page, 'Source filmstrip');
	await expect.poll(() => previewRequests.some((request) => request.frame_index === 0 && (request.max_edge ?? 0) >= 512 && Boolean(request.registered_asset_id))).toBe(true);
	const secondAssetId = retriedAssetId;
	expect(injectedCapacityRetry).toBe(true);
	await expect.poll(() => interceptedPreviewRequests.filter((request) => request.registered_asset_id === secondAssetId && request.frame_index === 0 && request.max_edge === 1024).length).toBeGreaterThanOrEqual(2);

	previewRequests.length = 0;
	await frameSlider.fill('2');
	await expect(filmstrip.getByText('Frame 2 of 2')).toBeVisible();
	await expect.poll(() => previewRequests.some((request) => request.registered_asset_id === secondAssetId && request.frame_index === 1 && (request.max_edge ?? 0) >= 512)).toBe(true);
	await expectDecodedPreview(page, 'Source filmstrip');
	const nextFrame = filmstrip.getByRole('button', { name: 'Next frame', exact: true });
	await expect(nextFrame).toBeDisabled();
	await frameSlider.focus();
	await frameSlider.press('ArrowLeft');
	await expect(frameSlider).toHaveValue('1');
	await expect(filmstrip.getByText('Frame 1 of 2')).toBeVisible();
	await nextFrame.click();
	await expect(filmstrip.getByText('Frame 2 of 2')).toBeVisible();
	await expect(nextFrame).toBeDisabled();
	await expectContainedPreview(page, 'Source filmstrip');
	await expect(assetStrip.getByRole('button')).toHaveCount(3);
	await expect(assetStrip.getByRole('button', { name: /filmstrip-first\.avi/ })).toBeVisible();
	await expect(assetStrip.getByRole('button', { name: /filmstrip-second\.avi/ })).toBeVisible();
	await capture(page, 'process-asset-filmstrip-light-1280x720');
	await page.setViewportSize({ width: 1440, height: 900 });
	await capture(page, 'process-asset-filmstrip-light-1440x900');
	await page.setViewportSize({ width: 1280, height: 800 });
	await capture(page, 'process-asset-filmstrip-light-1280x800');
	await setTheme(page, 'dark');
	await capture(page, 'process-asset-filmstrip-dark-1280x800');
	await page.setViewportSize({ width: 1440, height: 900 });
	await capture(page, 'process-asset-filmstrip-dark-1440x900');
	await page.setViewportSize({ width: 1280, height: 720 });
	await capture(page, 'process-asset-filmstrip-dark-1280x720');

});

test('Process collection filmstrip scrubs the virtual collection timeline', async ({ page }) => {
	test.setTimeout(45_000);
	const collectionRequests: string[] = [];
	page.on('request', (request) => {
		const url = request.url();
		if (url.includes('/api/v2/collections/') || url.includes('/api/v2/media-browser/collections/')) collectionRequests.push(url);
	});
	await page.setViewportSize({ width: 1280, height: 720 });
	await signIn(page);
	await page.getByRole('button', { name: /^Collections/ }).click();
	await page.getByRole('button', { name: 'Filmstrip acceptance', exact: true }).click();
	await page.getByLabel('Collection view').selectOption('filmstrip');
	const strip = page.getByRole('region', { name: 'Collection filmstrip' });
	await expect(strip).toContainText('6 frames');
	const slider = strip.getByRole('slider', { name: 'Frame slider', exact: true });
	await expect(slider).toHaveAttribute('max', '6');
	await expectDecodedPreview(page, 'Collection filmstrip');
	await expect.poll(() => collectionRequests.some((url) => /\/media-browser\/collections\/[^/]+\/frames\?offset=0&limit=1/.test(url))).toBe(true);
	expect(collectionRequests.some((url) => url.includes('/members/assets'))).toBe(false);

	await slider.fill('4');
	await expect(strip.locator('.preview-caption strong')).toHaveText('filmstrip-second.avi');
	await expect(strip.getByText('Source frame 1 · Collection frame 4 of 6')).toBeVisible();
	await expectDecodedPreview(page, 'Collection filmstrip');
	await slider.fill('6');
	await expect(strip.locator('.preview-caption strong')).toHaveText('filmstrip-still.png');
	await expect(strip.getByText('Source frame 1 · Collection frame 6 of 6')).toBeVisible();
	await expectContainedPreview(page, 'Collection filmstrip');
	await expect.poll(() => collectionRequests.some((url) => /\/media-browser\/collections\/[^/]+\/frames\?offset=5&limit=1/.test(url))).toBe(true);

	await capture(page, 'process-collection-virtual-filmstrip-light-1280x720');
	await setTheme(page, 'dark');
	await page.setViewportSize({ width: 390, height: 820 });
	await expectNoOverflow(page);
	await expectContainedPreview(page, 'Collection filmstrip');
	await slider.scrollIntoViewIfNeeded();
	await expect(slider).toBeInViewport();
	await capture(page, 'process-collection-virtual-filmstrip-dark-390');
});
