import { expect, test, type Page } from '@playwright/test';
import { dirname, join } from 'node:path';
import { mkdir, writeFile } from 'node:fs/promises';

const project = process.env.PELAGIA_REVIEW_ROI_IMPORT_PROJECT;
const targetProject = process.env.PELAGIA_REVIEW_ROI_REIMPORT_PROJECT;
const source = process.env.PELAGIA_REVIEW_ROI_SOURCE;
const captures = process.env.PELAGIA_REVIEW_SCREENSHOTS;
test.skip(!project || !targetProject || !source, 'Requires the isolated ROI exchange fixture.');

test.afterEach(async ({ page }, info) => { if (captures && info.status !== info.expectedStatus) { await mkdir(captures, { recursive: true }); await page.screenshot({path:join(captures,'roi-archive-failure.png')}); await writeFile(join(captures,'roi-archive-failure.txt'), await page.locator('body').innerText()); } });

async function capture(page: Page, name: string) {
	if (!captures) return;
	await mkdir(captures, { recursive: true });
	await page.screenshot({ path: join(captures, `${name}.png`) });
}
async function importRois(page: Page, projectKey: string, sourcePath: string, collection: string) {
	await page.goto(`/projects/${projectKey}/import/archive`);
	await expect(page.getByRole('heading', { name: 'Import Image Archive', exact: true })).toBeVisible();
	await expect(page.getByRole('dialog', { name: 'Import ROI collection' })).toHaveCount(0);
	const dialog = page.getByRole('region', { name: 'Image archive import', exact: true });
	await dialog.getByLabel('ROI dataset server path').fill(sourcePath);
	await dialog.getByRole('button', { name: 'Inspect ROI dataset', exact: true }).click();
	await expect(dialog.getByText('3', { exact: true }).first()).toBeVisible();
	await capture(page, collection.startsWith('Roundtrip') ? 'roi-archive-page-roundtrip-dark' : 'roi-archive-page-initial-light');
	await dialog.getByRole('combobox', { name: 'Import collection', exact: true }).fill(collection);
	await dialog.getByRole('combobox', { name: 'Import collection', exact: true }).press('Escape');
	await dialog.getByRole('button', { name: 'Queue ROI import', exact: true }).click();
	await expect(dialog.getByRole('status')).toContainText('completed · 3 imported', { timeout: 45_000 });
	await dialog.getByRole('button', { name: 'Show imported collection', exact: true }).click();
	await expect(page).toHaveURL(/collection_id=[0-9a-f-]+/);
	await expect(page.getByRole('button', { name: `Collection: ${collection} ×`, exact: true })).toBeVisible();
	await expect(page.getByText(/3 matching ROIs/)).toBeVisible();
}

test('ROI archive picker stages a server-owned SQLite path without queueing an import', async ({ page }) => {
	test.setTimeout(60_000);
	await page.goto('/');
	await page.getByLabel('Username').fill('review-visual-admin');
	await page.getByLabel('Password').fill('fixture-password');
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
	await page.getByRole('group', { name: 'Available projects' }).getByText(project!, { exact: true }).click();
	await page.goto(`/projects/${project}/import/archive`);
	const dialog = page.getByRole('region', { name: 'Image archive import', exact: true });
	await dialog.getByLabel('SQLite archive from this computer').setInputFiles(source!);
	await expect(dialog.getByText(/From this computer/i)).toBeVisible();
	await dialog.getByRole('button', { name: 'Upload to this project', exact: true }).click();
	const serverPath = dialog.getByLabel('ROI dataset server path');
	await expect(serverPath).toHaveValue(/registry-uploads/, { timeout: 45_000 });
	await expect(dialog.getByRole('button', { name: 'Queue ROI import', exact: true })).toHaveCount(0);
});

test('ROI archive imports through Collections and exports a trainable roundtrip', async ({ page }) => {
	test.setTimeout(120_000);
	await page.setViewportSize({ width: 1440, height: 900 });
	await page.goto('/');
	await page.getByLabel('Username').fill('review-visual-admin');
	await page.getByLabel('Password').fill('fixture-password');
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
	await page.getByRole('group', { name: 'Available projects' }).getByText(project!, { exact: true }).click();
	await expect(page).toHaveURL(new RegExp(`/projects/${project}/?$`));
	await expect(page.getByRole('combobox', { name: 'Active project', exact: true })).toHaveValue(project!);
	await importRois(page, project!, source!, 'Imported microscopy');
	await expect(page.getByRole('button', { name: /^ROI / })).toHaveCount(3);
	await page.getByRole('button', { name: /^ROI / }).first().click();
	const inspector = page.getByRole('complementary', { name: 'Selected observation' });
	await expect(inspector.getByRole('region', { name: 'Imported ROI metadata' })).toBeVisible();
	await expect(inspector.getByRole('button', { name: 'Mask', exact: true })).toBeDisabled();
	await capture(page, 'roi-import-light-1440');
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('button', { name: 'Preferences', exact: true }).click();
	await page.getByLabel('Color theme').selectOption('dark');
	await page.getByRole('button', { name: 'Close preferences', exact: true }).click();
	await capture(page, 'roi-import-dark-1440');
	await page.getByRole('button', { name: 'Annotate', exact: true }).click();
	await page.getByRole('button', { name: 'Select all matching (3)', exact: true }).click();
	await page.getByLabel('Batch action').selectOption('set_review_status');
	await page.getByLabel('Batch review decision').selectOption('verified');
	await page.getByRole('button', { name: 'Apply to 3 ROIs', exact: true }).click();
	await expect(page.getByRole('region', { name: 'Batch annotation tools' }).getByRole('status')).toContainText('3/3 processed', { timeout: 30_000 });
	await page.getByRole('button', { name: 'Export 3 selected', exact: true }).click();
	await expect(page).toHaveURL(/\/export\?selection=/);
	const training = page.getByRole('region', { name: 'Oracle Builder training dataset', exact: true });
	await training.getByLabel('Require verified human review decisions').uncheck();
	await training.getByRole('button', { name: 'Validate training population', exact: true }).click();
	await expect(training.getByRole('button', { name: 'Queue Oracle training archive', exact: true })).toBeEnabled();
	await training.getByRole('button', { name: 'Queue Oracle training archive', exact: true }).click();
	await expect(training.getByRole('status')).toContainText('Training export completed', { timeout: 45_000 });
	await capture(page, 'roi-training-export-dark-1440');
	await page.evaluate(() => Object.defineProperty(window, 'showSaveFilePicker', { value: undefined, configurable: true }));
	const downloaded = page.waitForEvent('download');
	await training.getByRole('button', { name: 'Download Oracle training SQLite', exact: true }).click();
	const download = await downloaded;
	expect(await download.failure()).toBeNull();
	const roundtripPath = join(dirname(source!), 'browser-training-roundtrip.sqlite');
	await download.saveAs(roundtripPath);
	await page.getByRole('combobox', { name: 'Active project', exact: true }).selectOption(targetProject!);
	await expect(page.getByRole('combobox', { name: 'Active project', exact: true })).toHaveValue(targetProject!);
	await expect(page.getByRole('combobox', { name: 'Active project', exact: true })).toBeEnabled();
	await expect(page).toHaveURL(new RegExp(`/projects/${targetProject}/?$`));
	await importRois(page, targetProject!, roundtripPath, 'Roundtrip microscopy');
	await expect(page.getByRole('button', { name: /^ROI / })).toHaveCount(3);
	await page.setViewportSize({ width: 390, height: 820 });
	await capture(page, 'roi-reimport-dark-390');
	expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});
