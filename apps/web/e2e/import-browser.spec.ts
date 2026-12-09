import { expect, test, type Locator, type Page } from '@playwright/test';
import { mkdir } from 'node:fs/promises';
import { join } from 'node:path';

const project = process.env.PELAGIA_REVIEW_FILMSTRIP_PROJECT_KEY;
const captures = process.env.PELAGIA_REVIEW_SCREENSHOTS;

async function signIn(page: Page) {
	await page.goto('/');
	await page.getByLabel('Username').fill('review-visual-admin');
	await page.getByLabel('Password').fill('fixture-password');
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
	await page.getByRole('button', { name: `Open ${project}`, exact: true }).click();
	await expect(page).toHaveURL(new RegExp(`/projects/${project}(?:/|$|\\?)`));
}
async function capture(page: Page, name: string) {
	if (!captures) return;
	await mkdir(captures, { recursive: true });
	await page.screenshot({ path: join(captures, `${name}.png`) });
}
async function theme(page: Page, value: 'light' | 'dark') {
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('button', { name: 'Preferences', exact: true }).click();
	await page.getByLabel('Color theme').selectOption(value);
	await page.getByRole('button', { name: 'Close preferences', exact: true }).click();
}
async function expectDecodedImages(scope: Locator, count: number) {
	const images = scope.locator('img');
	await expect(images).toHaveCount(count, { timeout: 10_000 });
	await expect.poll(
		() => images.evaluateAll((items) => items.every((item) => (item as HTMLImageElement).naturalWidth > 16)),
		{ timeout: 10_000 },
	).toBe(true);
}
test.skip(!project, 'Requires filmstrip acceptance fixture.');

test('Import assets decode in list, gallery and filmstrip views', async ({ page }) => {
	await signIn(page); await page.setViewportSize({ width: 1440, height: 900 });
	await page.goto(`/projects/${project}/import`);
	await expect(page.getByRole('heading', { name: 'Registered assets' })).toBeVisible();
	await expect(page.getByRole('table', { name: 'Registered assets' })).toBeVisible();
	await page.getByLabel('Asset view').selectOption('gallery');
	await expectDecodedImages(page.locator('.asset-gallery'), 3);
	await page.getByLabel('Asset view').selectOption('filmstrip');
	const strip = page.getByRole('region', { name: 'Registered asset filmstrip' });
	await expect(strip).toBeVisible();
	await expectDecodedImages(strip.locator('.thumbnail-strip'), 3);
	await expectDecodedImages(strip.locator('.focused-preview'), 1);
	const inspector = page.getByRole('region', { name: 'Registered asset details', exact: true });
	await expect(inspector).toContainText('filmstrip-first.avi');
	await expect(inspector.getByText('Source frames', { exact: true }).locator('..')).toContainText('3');
	await expect(inspector.getByText('Stored frames', { exact: true }).locator('..')).toContainText('0');
	await strip.getByLabel('Frame slider').fill('2');
	await expect(strip.locator('.focused-preview img')).toHaveAttribute('alt', /frame 2$/);
	await expectDecodedImages(strip.locator('.focused-preview'), 1);
	await capture(page, 'import-assets-light-1440');
	await theme(page, 'dark'); await page.setViewportSize({ width: 1280, height: 820 }); await capture(page, 'import-assets-dark-1280');
	await page.setViewportSize({ width: 390, height: 820 });
	expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
	await capture(page, 'import-assets-dark-390');
});

test('Import collections browse as virtual assets with one continuous frame timeline', async ({ page }) => {
	const requests: string[] = [];
	page.on('request', (request) => { if (request.url().includes('/v2/media-browser/collections/') || request.url().includes('/members/assets')) requests.push(request.url()); });
	await signIn(page); await page.setViewportSize({ width: 1440, height: 900 });
	await page.goto(`/projects/${project}/import/collections`);
	await expect(page.getByRole('heading', { name: 'Collections', exact: true })).toBeVisible();
	const inspector = page.getByRole('region', { name: 'Collection inspector' });
	await expect(inspector.getByText('Source assets', { exact: true }).locator('..')).toContainText('3');
	await expect(inspector.getByText('Source frames', { exact: true }).locator('..')).toContainText('6');
	await expect(inspector.getByText('Total file size', { exact: true }).locator('..')).not.toContainText('Unavailable');
	await expect(inspector.getByText('Total duration', { exact: true }).locator('..')).toContainText('1.25s (2 of 3 assets)');
	await page.getByLabel('Collection view').selectOption('thumbnail');
	await expectDecodedImages(page.locator('.collection-gallery'), 1);
	await expect(page.locator('.collection-gallery')).toContainText('3 source assets');
	await expect(page.locator('.collection-gallery')).toContainText('6 frames');
	await capture(page, 'virtual-collections-gallery-light-1440');
	await page.getByLabel('Collection view').selectOption('filmstrip');
	const strip = page.getByRole('region', { name: 'Collection filmstrip', exact: true });
	await expectDecodedImages(strip.locator('.thumbnail-strip'), 1);
	await expectDecodedImages(strip.locator('.focused-preview'), 1);
	await expect(strip.getByLabel('Frame slider')).toHaveAttribute('max', '6');
	await strip.getByLabel('Frame slider').fill('4');
	await expect(strip.locator('.preview-caption')).toContainText('filmstrip-second.avi');
	await expect(strip.locator('.focused-preview img')).toHaveAttribute('alt', /frame 1$/);
	await expectDecodedImages(strip.locator('.focused-preview'), 1);
	await strip.getByLabel('Frame number').fill('6');
	await strip.getByLabel('Frame number').press('Enter');
	await expect(strip.locator('.preview-caption')).toContainText('filmstrip-still.png');
	await expectDecodedImages(strip.locator('.focused-preview'), 1);
	expect(requests.some((url) => url.includes('offset=3'))).toBe(true);
	expect(requests.filter((url) => url.includes('/members/assets'))).toEqual([]);
	await capture(page, 'virtual-collections-filmstrip-light-1440');
	await theme(page, 'dark'); await page.setViewportSize({ width: 1280, height: 800 });
	await capture(page, 'virtual-collections-filmstrip-dark-1280');
	await page.setViewportSize({ width: 390, height: 820 });
	expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
	await strip.getByLabel('Frame slider').scrollIntoViewIfNeeded();
	await expect(strip.getByLabel('Frame slider')).toBeInViewport();
	await capture(page, 'virtual-collections-filmstrip-dark-390');
	await page.setViewportSize({ width: 1440, height: 900 });
	await theme(page, 'light');
	await page.getByLabel('Collection view').selectOption('list');
	const table = page.getByRole('table', { name: 'Project collections', exact: true });
	await expect(table.getByRole('row')).toHaveCount(2);
	await expect(table.getByRole('columnheader', { name: 'Assets', exact: true })).toBeVisible();
	await expect(table.getByRole('columnheader', { name: 'Frames', exact: true })).toBeVisible();
	const edit = page.getByRole('button', { name: 'Rename Filmstrip acceptance' });
	await edit.click(); const rename = page.getByLabel('Rename Filmstrip acceptance');
	await rename.fill('Should not persist'); await rename.press('Escape');
	await expect(page.getByRole('button', { name: 'Filmstrip acceptance', exact: true })).toBeVisible();
	await inspector.getByRole('button', { name: 'Edit name', exact: true }).click();
	const inspectorName = inspector.getByLabel('Rename Filmstrip acceptance');
	await inspectorName.fill('Filmstrip renamed');
	await inspectorName.press('Enter');
	await expect(page.getByRole('button', { name: 'Filmstrip renamed', exact: true })).toBeVisible();
	await expect(inspector).toContainText('Filmstrip renamed');
	await capture(page, 'virtual-collections-list-light-1440');
	await inspector.getByRole('button', { name: 'Delete collection tag', exact: true }).click();
	const deleteDialog = page.getByRole('dialog');
	await expect(deleteDialog.getByRole('heading', { name: 'Delete collection tag', exact: true })).toBeVisible();
	await deleteDialog.getByLabel('Confirm collection name').fill('Filmstrip renamed');
	await deleteDialog.getByRole('button', { name: 'Delete collection tag', exact: true }).click();
	await expect(deleteDialog).toBeHidden();
	await expect(page.getByRole('button', { name: 'Filmstrip renamed', exact: true })).toHaveCount(0);
});

test('Empty collections stay browsable without an invented source preview', async ({ page }) => {
	await signIn(page);
	await page.route('**/api/v2/collections?limit=100', async (route) => {
		const response = await route.fetch();
		const body = await response.json();
		await route.fulfill({ response, json: { ...body, collections: [...body.collections, { id: '00000000-0000-4000-8000-000000000919', name: 'Empty collection', asset_count: 0, source_frame_count: 0, roi_count: 0 }] } });
	});
	await page.goto(`/projects/${project}/import/collections`);
	await page.getByLabel('Collection view').selectOption('list');
	await page.getByRole('button', { name: 'Empty collection', exact: true }).click();
	await page.getByLabel('Collection view').selectOption('filmstrip');
	const strip = page.getByRole('region', { name: 'Collection filmstrip', exact: true });
	await expect(strip.locator('.focused-preview')).toContainText(/no source|no imagery/i);
	await expect(strip.getByLabel('Frame slider')).toHaveCount(0);
	await expect(strip.locator('.focused-preview img')).toHaveCount(0);
	await expect(page.getByRole('region', { name: 'Collection inspector' })).toContainText('Empty collection');
});

test('Finalized projects keep Import assets readable but block raw source registration', async ({ page }) => {
	await signIn(page);
	const finalization = '00000000-0000-4000-8000-000000000211';
	await page.route('**/v2/project-finalization', async (route) => route.fulfill({ json: { lifecycle: { state: 'finalized', revision: 1, active_finalization_id: finalization }, finalization: { id: finalization, status: 'completed', asset_count: 3, observation_count: 0, evidence_count: 0 } } }));
	await page.route(`**/v2/project-finalizations/${finalization}/products`, async (route) => route.fulfill({ json: { products: [] } }));
	await page.goto(`/projects/${project}/import`);
	await expect(page.getByRole('heading', { name: 'Registered assets' })).toBeVisible();
	await expect(page.getByRole('table', { name: 'Registered assets' })).toBeVisible();
	await expect(page.getByRole('button', { name: 'Edit' })).toHaveCount(0);
	await page.goto(`/projects/${project}/import?view=sources`);
	await expect(page.getByRole('region', { name: 'Processing unavailable' })).toBeVisible();
});
