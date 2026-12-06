import { expect, test, type Page } from '@playwright/test';
import { copyFile, mkdir } from 'node:fs/promises';
import { dirname, join } from 'node:path';

const project = process.env.PELAGIA_REVIEW_PROJECT_KEY;
const baseline = process.env.PELAGIA_REVIEW_BASELINE === '1';
const captureDirectory = process.env.PELAGIA_REVIEW_SCREENSHOTS;

async function signIn(page: Page) {
	await page.goto('/');
	await page.getByLabel('Username').fill('review-visual-admin');
	await page.getByLabel('Password').fill('fixture-password');
	if (baseline) await page.getByLabel('Project key').fill(project!);
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
	if (!baseline) await page.getByRole('group', { name: 'Available projects' }).getByText(project!, { exact: true }).click();
	if (!baseline) {
		await expect(page).toHaveURL(`/projects/${project}`);
		await page.goto(`/projects/${project}/process`);
	} else await expect(page).toHaveURL(`/projects/${project}/process`);
}
async function setTheme(page: Page, theme: 'light' | 'dark') {
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('button', { name: 'Preferences', exact: true }).click();
	await page.getByLabel('Color theme').selectOption(theme);
	await page.getByRole('button', { name: 'Close preferences' }).click();
}
async function capture(page: Page, name: string) {
	if (!captureDirectory) return;
	await mkdir(captureDirectory, { recursive: true });
	await page.evaluate(() => new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
	await page.screenshot({ path: join(captureDirectory, `${name}.png`) });
}
async function activeAssetCount(page: Page): Promise<number> {
	const login = await page.request.post('/api/auth/login', {
		data: { username: 'review-visual-admin', password: 'fixture-password', project_key: project },
	});
	expect(login.ok(), await login.text()).toBeTruthy();
	const { token } = await login.json() as { token: string };
	const response = await page.request.get('/api/v2/assets?limit=1', {
		headers: { Authorization: `Bearer ${token}` },
	});
	expect(response.ok(), await response.text()).toBeTruthy();
	return Number((await response.json()).matching_count);
}

test.skip(!project, 'Run from tests/test_review_ui.py or supply its isolated fixture environment.');

test('import tree keeps sticky selection and requires verified source context', async ({ page }) => {
	test.skip(baseline, 'The detached baseline has a separate import implementation.');
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	const nav = page.getByRole('navigation', { name: 'Workspace modes' });
	await nav.locator('a[href$="/import"]').click();
	await page.getByRole('button', { name: 'Add raw sources', exact: true }).click();
	await page.getByRole('button', { name: 'import', exact: true }).click();

	const table = page.getByRole('table', { name: 'Import source table' });
	const sequence = table.getByRole('button', { name: 'Source microscopy-sequence', exact: true });
	await expect(sequence).toBeVisible();
	await page.getByRole('button', { name: 'Expand microscopy-sequence', exact: true }).click();
	await expect(table.getByRole('button', { name: 'Source frame-0001.png', exact: true }).first()).toBeVisible();
	await page.getByRole('button', { name: 'Collapse microscopy-sequence', exact: true }).click();
	await expect(table.getByRole('button', { name: 'Source frame-0001.png', exact: true })).toHaveCount(0);

	const standalone = table.getByRole('button', { name: 'Source standalone.png', exact: true });
	const standalonePath = await standalone.getAttribute('title');
	if (!standalonePath) throw new Error('The import fixture did not expose standalone.png.');
	const isolatedName = `tree-import-${Date.now()}.png`;
	await copyFile(standalonePath, join(dirname(standalonePath), isolatedName));
	await page.getByRole('button', { name: 'Refresh', exact: true }).click();
	const isolated = table.getByRole('button', { name: `Source ${isolatedName}`, exact: true });
	await expect(isolated).toBeVisible();
	await isolated.dblclick();
	await expect(page.getByRole('region', { name: 'Import selection summary', exact: true })).toContainText('1 paths selected');

	// Shift extends over the visible tree; clearing proves that selection stays
	// independent from the focused table row and can be re-established cleanly.
	await isolated.click();
	await sequence.click({ modifiers: ['Shift'] });
	await expect(page.getByRole('region', { name: 'Import selection summary', exact: true })).toContainText(/paths selected/);
	await page.getByRole('region', { name: 'Import selection summary', exact: true }).getByRole('button', { name: 'Clear', exact: true }).click();
	await page.getByRole('button', { name: `Add ${isolatedName}`, exact: true }).click();
	const summary = page.getByRole('region', { name: 'Import selection summary', exact: true });
	await expect(summary).toContainText('1 paths selected');
	expect((await page.getByRole('complementary', { name: 'Workspace tray' }).boundingBox())!.height).toBeLessThanOrEqual(113);
	await expect(summary).not.toContainText(isolatedName);

	await summary.getByRole('button', { name: 'Review selected sources', exact: true }).click();
	const preview = page.getByRole('region', { name: 'Import selection', exact: true });
	await expect(preview.getByLabel('Scan type', { exact: true })).toBeVisible();
	await expect(preview.getByRole('button', { name: 'Register 1 ready sources', exact: true })).toHaveCount(0);
	await expect(preview.getByLabel('Scan type')).not.toHaveText(/Unspecified/);

	await preview.getByLabel('Collections', { exact: true }).fill('tree-acceptance');
	await preview.getByLabel('Scan type', { exact: true }).selectOption('area_scan');
	await preview.getByLabel('Source polarity', { exact: true }).selectOption('dark');
	await expect(preview.getByRole('button', { name: 'Register 1 ready sources', exact: true })).toBeEnabled();
	await setTheme(page, 'light');
	await capture(page, 'import-tree-light-1440x900');
	await setTheme(page, 'dark');
	await capture(page, 'import-tree-dark-1440x900');
	await page.setViewportSize({ width: 390, height: 820 });
	await expect(page.locator('.workspace-header')).toHaveCount(1);
	expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
	await capture(page, 'import-tree-dark-390x820');
	await page.setViewportSize({ width: 1440, height: 900 });
	await preview.getByRole('button', { name: 'Edit details', exact: true }).click();
	const itemContext = preview.locator('.item-context');
	await itemContext.getByLabel('Source polarity', { exact: true }).selectOption('bright');
	await preview.getByRole('button', { name: 'Verify source', exact: true }).click();
	await expect(preview.getByRole('button', { name: 'Register 1 ready sources', exact: true })).toBeEnabled();

	let registration: unknown;
	await page.route('**/api/v2/imports', async (route) => {
		if (route.request().method() === 'POST') registration = route.request().postDataJSON();
		await route.continue();
	});
	await preview.getByRole('button', { name: 'Register 1 ready sources', exact: true }).click();
		await expect(preview.getByText('1 registered · 0 duplicates skipped · 0 ready · 0 errors.')).toBeVisible();
	expect(registration).toMatchObject({ source_foreground_polarity: 'bright', scan_mode: 'area_scan', collections: ['tree-acceptance'] });
});

test('import preview skips exact source identities and keeps warning dismissal per batch', async ({ page }) => {
	test.skip(baseline, 'The detached baseline has a separate import implementation.');
	await signIn(page);
	await page.getByRole('navigation', { name: 'Workspace modes' }).locator('a[href$="/import"]').click();
	await page.getByRole('button', { name: 'Add raw sources', exact: true }).click();
	await page.getByRole('button', { name: 'import', exact: true }).click();
	const table = page.getByRole('table', { name: 'Import source table' });
	const standalone = table.getByRole('button', { name: 'Source standalone.png', exact: true });
	const sourcePath = await standalone.getAttribute('title');
	if (!sourcePath) throw new Error('The import fixture did not expose standalone.png.');
	const before = await activeAssetCount(page);
	const token = `exact-sha-${Date.now()}`;
	const firstName = `${token}-first.png`;
	const secondName = `${token}-second.png`;
	await copyFile(sourcePath, join(dirname(sourcePath), firstName));
	await copyFile(sourcePath, join(dirname(sourcePath), secondName));
	await page.getByRole('button', { name: 'Refresh', exact: true }).click();
	await expect(table.getByRole('button', { name: `Source ${firstName}`, exact: true })).toBeVisible();
	await page.getByRole('button', { name: `Add ${firstName}`, exact: true }).click();
	await page.getByRole('button', { name: `Add ${secondName}`, exact: true }).click();
	await page.getByRole('region', { name: 'Import selection summary', exact: true }).getByRole('button', { name: 'Review selected sources', exact: true }).click();
	const preview = page.getByRole('region', { name: 'Import selection', exact: true });
	await preview.getByLabel('Scan type', { exact: true }).selectOption('area_scan');
	await preview.getByLabel('Source polarity', { exact: true }).selectOption('dark');
	await expect(preview.getByRole('button', { name: 'Register 2 ready sources', exact: true })).toBeEnabled();
	const warning = preview.locator('p.warning').filter({ hasText: '1 exact source identity duplicate will be skipped' });
	await expect(warning).toBeVisible();
	await warning.getByRole('button', { name: 'Dismiss', exact: true }).click();
	await expect(warning).toHaveCount(0);
	await preview.getByRole('button', { name: 'Register 2 ready sources', exact: true }).click();
	await expect(preview.getByText('1 registered · 1 duplicates skipped · 0 ready · 0 errors.')).toBeVisible();
	await expect(warning).toHaveCount(0);
	expect(await activeAssetCount(page)).toBe(before + 1);

	// A new preview component is a new batch: its warning must be visible
	// again rather than inheriting a prior batch's dismissal.
	const summary = page.getByRole('region', { name: 'Import selection summary', exact: true });
	await summary.getByRole('button', { name: 'Clear', exact: true }).click();
	await page.getByRole('button', { name: `Add ${firstName}`, exact: true }).click();
	await page.getByRole('button', { name: `Add ${secondName}`, exact: true }).click();
	await summary.getByRole('button', { name: 'Review selected sources', exact: true }).click();
	const nextBatch = page.getByRole('region', { name: 'Import selection', exact: true });
	await expect(nextBatch.locator('p.warning').filter({ hasText: '2 exact source identity duplicates will be skipped' })).toBeVisible();
});
