import { expect, test, type Page } from '@playwright/test';
import { mkdir } from 'node:fs/promises';
import { join } from 'node:path';

const project = process.env.PELAGIA_REVIEW_PROJECT_KEY;
const captures = process.env.PELAGIA_REVIEW_SCREENSHOTS;
test.skip(!project, 'Requires the isolated managed Review fixture.');

async function signIn(page: Page) {
	await page.goto('/');
	await page.getByLabel('Username').fill('review-visual-admin');
	await page.getByLabel('Password').fill('fixture-password');
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
	await page.getByRole('group', { name: 'Available projects' }).getByText(project!, { exact: true }).click();
	await expect(page).toHaveURL(`/projects/${project}`);
	await page.goto(`/projects/${project}/review`);
	await expect(page.getByRole('region', { name: 'ROI gallery', exact: true })).toBeVisible();
}
async function capture(page: Page, name: string) {
	if (!captures) return;
	await mkdir(captures, { recursive: true });
	await page.screenshot({ path: join(captures, `${name}.png`) });
}
async function theme(page: Page, color: 'light' | 'dark') {
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('button', { name: 'Preferences', exact: true }).click();
	await page.getByLabel('Color theme').selectOption(color);
	await page.getByRole('button', { name: 'Close preferences' }).click();
}

test('scientific Review v2 global pages, linked filters and finalized analysis lifecycle', async ({ page }) => {
	test.setTimeout(150_000);
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	await expect(page.getByText(/240 matching ROIs/)).toBeVisible();
	await expect(page.getByText('Page 1 · 100 shown', { exact: true })).toBeVisible();
	await page.getByRole('button', { name: 'Next page', exact: true }).click();
	await expect(page.getByText('Page 2 · 100 shown', { exact: true })).toBeVisible();
	await page.getByRole('button', { name: 'Previous page', exact: true }).click();
	await page.getByLabel('ROIs per page').selectOption('250');
	await expect(page.getByText('Page 1 · 240 shown', { exact: true })).toBeVisible();
	await page.getByRole('button', { name: 'Table', exact: true }).click();
	const sorted = page.waitForRequest((request) => {
		if (request.method() !== 'POST' || !new URL(request.url()).pathname.endsWith('/v2/query/observations')) return false;
		return request.postDataJSON().sort === 'area';
	}, { timeout: 10_000 });
	await page.getByRole('columnheader').getByRole('button', { name: /^Area \(px²\)/ }).click();
	await sorted;
	await expect(page.getByRole('columnheader').filter({ has: page.getByRole('button', { name: /^Area \(px²\)/ }) })).toHaveAttribute('aria-sort', 'ascending');
	await page.getByRole('button', { name: 'Shuffle matching ROIs', exact: true }).click();
	await page.getByLabel('Random seed').fill('42');
	await page.getByRole('button', { name: 'Plot', exact: true }).click();
	await expect(page.getByRole('region', { name: 'Linked plot filters' })).toBeVisible();
	await expect(page.getByRole('region', { name: 'ROI gallery', exact: true })).toBeVisible();
	await page.getByRole('button', { name: 'Add plot filter' }).click();
	await expect(page.getByRole('region', { name: 'Plot filter', exact: true })).toHaveCount(2);
	await page.getByRole('button', { name: 'Edit X axis' }).first().click();
	await page.getByLabel('X transform', { exact: true }).first().selectOption('log10');
	await page.keyboard.press('Escape');
	await page.getByText('Set rectangle bounds', { exact: true }).first().click();
	const rectangle = page.waitForRequest((request) => request.url().endsWith('/v2/query/observations') && request.method() === 'POST' && request.postDataJSON().plot_filters?.length === 2);
	await page.getByRole('button', { name: 'Start with displayed bounds' }).first().click();
	await rectangle;
	await theme(page, 'light');
	await capture(page, 'review-v2-light-1440-plots');
	await theme(page, 'dark');
	await capture(page, 'review-v2-dark-1440-plots');
	await page.getByRole('button', { name: 'Clear rectangle', exact: true }).click();
	await page.getByRole('button', { name: 'Remove plot 2' }).click();
	await page.getByRole('button', { name: 'Annotate', exact: true }).click();
	await page.getByRole('button', { name: 'Select all matching (240)', exact: true }).click();
	await expect(page.getByLabel('Batch target')).toContainText('All matching (240)');
	await page.getByLabel('Batch label', { exact: true }).selectOption({ index: 1 });
	await page.getByRole('button', { name: 'Apply to 240 ROIs', exact: true }).click();
	await expect(page.getByRole('region', { name: 'Batch annotation tools' }).getByRole('status')).toContainText('240/240 processed', { timeout: 45_000 });
	await capture(page, 'review-v2-dark-1440-registry');
	const projectLifecycle = page.getByRole('button', { name: 'Project lifecycle actions', exact: true });
	await projectLifecycle.click();
	const dialog = page.getByRole('dialog', { name: 'Finalize project', exact: true });
	await expect(dialog).toBeVisible();
	await dialog.getByRole('button', { name: 'Finalize project and queue postprocessing', exact: true }).click();
	await expect(projectLifecycle).toHaveText('Revert to Processing', { timeout: 45_000 });
	await page.getByRole('button', { name: 'Plot', exact: true }).click();
	await expect(page.getByLabel('Stored analysis')).toHaveText('Native measurements');
	await expect(page.getByText('No query-backed stored analysis is available.')).toBeVisible();
	await expect(page.getByRole('region', { name: 'ROI gallery', exact: true })).toBeVisible();
	await capture(page, 'review-v2-finalized');
	await projectLifecycle.click();
	await page.getByRole('button', { name: 'Revert to Processing', exact: true }).click();
	await expect(projectLifecycle).toHaveText('Finalize project', { timeout: 45_000 });
	await page.getByRole('button', { name: 'Annotate', exact: true }).click();
	await page.setViewportSize({ width: 1280, height: 800 });
	await capture(page, 'review-v2-dark-1280-registry');
	expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth && document.documentElement.scrollHeight <= innerHeight + 1)).toBe(true);
	await page.setViewportSize({ width: 390, height: 820 });
	await capture(page, 'review-v2-dark-390');
	expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
	await expect(page.getByRole('region', { name: 'ROI gallery', exact: true })).toBeVisible();
	await page.setViewportSize({ width: 1440, height: 900 });
	await page.getByRole('button', { name: 'Export 240 selected', exact: true }).click();
	await expect(page).toHaveURL(/\/export\?selection=/);
	await page.getByRole('button', { name: 'Queue selected-ROI geometry export', exact: true }).click();
	await expect(page.getByRole('status').filter({ hasText: /Export succeeded/ })).toBeVisible({ timeout: 30_000 });
	// Exercise the bounded cross-browser download path with this small fixture.
	await page.evaluate(() => Object.defineProperty(window, 'showSaveFilePicker', { value: undefined, configurable: true }));
	const downloaded = page.waitForEvent('download');
	await page.getByRole('button', { name: 'Download selected-ROI geometry ZIP', exact: true }).click();
	expect(await (await downloaded).failure()).toBeNull();
});

test('scientific Review descriptors queue local comma entries without a published vocabulary', async ({ page }) => {
	await signIn(page);
	await page.getByRole('button', { name: /^ROI / }).first().click();
	const descriptors = page.getByRole('region', { name: 'Controlled descriptor tags', exact: true });
	const image = descriptors.getByLabel('Image descriptors', { exact: true });
	let delayed = true;
	await page.route('**/v2/observations/*/descriptors', async (route) => {
		if (delayed) { delayed = false; await new Promise((resolve) => setTimeout(resolve, 250)); }
		await route.continue();
	});
	await image.fill('Local blue');
	await image.press(',');
	await image.fill('Local green');
	await image.press('Enter');
	await expect(descriptors.getByRole('button', { name: 'Remove Local blue', exact: true })).toBeVisible();
	await expect(descriptors.getByRole('button', { name: 'Remove Local green', exact: true })).toBeVisible();
	await image.evaluate((node) => {
		const input = node as HTMLInputElement;
		input.value = 'Local paste one, Local paste two';
		input.dispatchEvent(new Event('input', { bubbles: true }));
		input.dispatchEvent(new ClipboardEvent('paste', { bubbles: true }));
	});
	await expect(descriptors.getByRole('button', { name: 'Remove Local paste one', exact: true })).toBeVisible();
	await expect(descriptors.getByRole('button', { name: 'Remove Local paste two', exact: true })).toBeVisible();
	await page.setViewportSize({ width: 1440, height: 900 });
	await theme(page, 'light');
	await capture(page, 'review-descriptor-chips-light-1440x900');
	const target = descriptors.getByLabel('Target descriptors', { exact: true });
	await target.fill('Local target');
	await image.focus();
	await expect(target).toHaveValue('Local target');
	await target.press('Enter');
	await expect(descriptors.getByRole('button', { name: 'Remove Local target', exact: true })).toBeVisible();
	await theme(page, 'dark');
	await page.setViewportSize({ width: 1280, height: 800 });
	await capture(page, 'review-descriptor-chips-dark-1280x800');
	await descriptors.getByRole('button', { name: 'Remove Local blue', exact: true }).click();
	await expect(descriptors.getByRole('button', { name: 'Remove Local blue', exact: true })).toHaveCount(0);
	await page.unroute('**/v2/observations/*/descriptors');
	let conflict = true;
	await page.route('**/v2/observations/*/descriptors', async (route) => {
		if (conflict) { conflict = false; await route.fulfill({ status: 409, contentType: 'application/json', body: JSON.stringify({ detail: 'stale descriptors' }) }); }
		else await route.continue();
	});
	await image.fill('Conflict retry');
	await image.press('Enter');
	await expect(descriptors.getByRole('alert')).toContainText('Descriptors changed; review chips and retry.');
	await expect(image).toHaveValue('Conflict retry');
	await image.press('Enter');
	await expect(descriptors.getByRole('button', { name: 'Remove Conflict retry', exact: true })).toBeVisible();
	await image.fill('Uncommitted prior ROI draft');
	await page.getByRole('button', { name: /^ROI / }).nth(1).click();
	await expect(descriptors.getByLabel('Image descriptors', { exact: true })).toHaveValue('');
	await page.setViewportSize({ width: 390, height: 820 });
	await page.getByRole('button', { name: 'Open inspector', exact: true }).click();
	await expect(descriptors).toBeVisible();
	await capture(page, 'review-descriptor-chips-dark-390x820');
});

test('scientific Review v2 project vocabulary and controlled chips', async ({ page }) => {
	await signIn(page);
	await page.getByRole('button', { name: 'Project configuration', exact: true }).click();
	await page.getByRole('button', { name: 'Vocabulary', exact: true }).click();
	await expect(page.getByRole('heading', { name: 'Project vocabulary', exact: true })).toBeVisible();
	await page.getByRole('combobox', { name: 'Source', exact: true }).selectOption('custom');
	await page.getByLabel('Name', { exact: true }).fill('Browser descriptor catalog');
	await page.getByRole('button', { name: 'Create vocabulary draft', exact: true }).click();
	await expect(page.getByRole('heading', { name: 'Add concept', exact: true })).toBeVisible();
	const form = page.getByRole('heading', { name: 'Add concept', exact: true }).locator('..');
	await form.getByLabel('Name', { exact: true }).fill('Blurred');
	await form.getByLabel('Stable concept ID', { exact: true }).fill('image:blurred');
	await form.getByLabel('Kind', { exact: true }).selectOption('image_tag');
	await page.getByRole('button', { name: 'Save draft concept', exact: true }).click();
	await expect(page.getByRole('cell', { name: 'Blurred image:blurred', exact: true })).toBeVisible();
	await page.getByRole('button', { name: 'Validate and publish', exact: true }).click();
	await expect(page.getByText('Vocabulary published. Historical revisions remain available.', { exact: true })).toBeVisible();
	await page.getByRole('button', { name: 'Close project configuration', exact: true }).click();
	await page.getByRole('button', { name: /^ROI / }).first().click();
	const descriptors = page.getByRole('region', { name: 'Controlled descriptor tags', exact: true });
	await descriptors.getByLabel('Image descriptors', { exact: true }).fill('Blurred');
	await descriptors.getByLabel('Image descriptors', { exact: true }).press('Enter');
	await expect(descriptors.getByRole('button', { name: 'Remove Blurred', exact: true })).toBeVisible();
	await descriptors.getByRole('button', { name: 'Remove Blurred', exact: true }).click();
	await page.getByRole('button', { name: 'Project configuration', exact: true }).click();
	await page.getByRole('button', { name: 'Vocabulary', exact: true }).click();
	await page.getByRole('button', { name: /^Browser descriptor catalog/ }).click();
	await page.getByRole('button', { name: 'Create editable revision', exact: true }).click();
	await expect(page.getByText('Editable draft created from this revision.', { exact: true })).toBeVisible();
	await page.getByRole('row').filter({ hasText: 'image:blurred' }).getByRole('button', { name: 'Edit', exact: true }).click();
	const editing = page.getByRole('heading', { name: 'Edit concept', exact: true }).locator('..');
	await editing.getByLabel('Name', { exact: true }).fill('Soft focus');
	await editing.getByLabel('Aliases (comma separated)', { exact: true }).fill('blurred, out of focus');
	await page.getByRole('button', { name: 'Save draft concept', exact: true }).click();
	await expect(page.getByRole('cell', { name: 'Soft focus image:blurred', exact: true })).toBeVisible();
	await page.getByRole('button', { name: 'Validate and publish', exact: true }).click();
	await expect(page.getByText('Vocabulary published. Historical revisions remain available.', { exact: true })).toBeVisible();
	await page.getByRole('button', { name: 'Close project configuration', exact: true }).click();
	await page.getByRole('button', { name: /^ROI / }).first().click();
	await descriptors.getByLabel('Image descriptors', { exact: true }).fill('Soft focus');
	await expect(descriptors.getByRole('option', { name: 'Soft focus', exact: true })).toBeVisible();
	let descriptorPosts = 0;
	await page.route('**/v2/observations/*/descriptors', async (route) => {
		descriptorPosts++;
		await route.fulfill({ status: 500, contentType: 'application/json', body: JSON.stringify({ detail: 'suggestions must use concept IDs' }) });
	});
	const conceptAdd = page.waitForRequest((request) => request.method() === 'PUT'
		&& new URL(request.url()).pathname.includes('/v2/observations/')
		&& new URL(request.url()).pathname.endsWith('/tags')
		&& request.postDataJSON()?.action === 'add');
	await descriptors.getByRole('option', { name: 'Soft focus', exact: true }).click();
	expect((await conceptAdd).postDataJSON().concept_ids).toHaveLength(1);
	await expect(descriptors.getByRole('button', { name: 'Remove Soft focus', exact: true })).toBeVisible();
	expect(descriptorPosts).toBe(0);
});
