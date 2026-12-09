import { expect, test, type Page } from '@playwright/test';
import { appendFile, copyFile, mkdir } from 'node:fs/promises';
import { basename, dirname, join } from 'node:path';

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

async function queuePath(page: Page, name: string, collections?: string) {
	await page.getByRole('button', { name: `Add ${name}`, exact: true }).click();
	const dialog = page.getByRole('dialog', { name: 'Add import path' });
	await dialog.getByLabel('Scan type').selectOption('area_scan');
	await dialog.getByLabel('Source polarity').selectOption('dark');
	if (collections) await dialog.getByLabel('Collections').fill(collections);
	await dialog.getByRole('button', { name: 'Add to import queue' }).click();
}

test.skip(!project, 'Run from tests/test_review_ui.py or supply its isolated fixture environment.');

test('Import queue preserves mixed source context and resumes server discovery', async ({ page }) => {
	test.skip(baseline, 'The detached baseline has a separate import implementation.');
	await page.addInitScript(() => {
		Object.defineProperty(Crypto.prototype, 'randomUUID', { value: undefined });
	});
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
	await appendFile(join(dirname(standalonePath), isolatedName), `\n${isolatedName}\n`);
	await page.getByRole('button', { name: 'Refresh', exact: true }).click();
	const isolated = table.getByRole('button', { name: `Source ${isolatedName}`, exact: true });
	await expect(isolated).toBeVisible();
	const summary = page.getByRole('region', { name: 'Import queue summary', exact: true });
	await isolated.dblclick();
	await isolated.press('Space');
	await sequence.click({ modifiers: ['Shift'] });
	await expect(summary).toHaveCount(0);

	await page.getByRole('button', { name: `Add ${isolatedName}`, exact: true }).click();
	const dialog = page.getByRole('dialog', { name: 'Add import path' });
	const confirm = dialog.getByRole('button', { name: 'Add to import queue' });
	await expect(confirm).toBeDisabled();
	await dialog.getByLabel('Collections').fill('tree-area');
	await dialog.getByLabel('Scan type').selectOption('area_scan');
	await dialog.getByLabel('Source polarity').selectOption('dark');
	await capture(page, 'import-add-light-1440x900');
	await confirm.click();

	await page.getByRole('button', { name: 'Add microscopy-sequence', exact: true }).click();
	await expect(dialog.getByLabel('Scan type')).toHaveValue('area_scan');
	await expect(dialog.getByLabel('Source polarity')).toHaveValue('dark');
	await expect(dialog.getByLabel('Collections')).toHaveValue('');
	await dialog.getByLabel('Scan type').selectOption('line_scan');
	await expect(confirm).toBeDisabled();
	await dialog.getByLabel('Line scan axis').selectOption('x');
	await dialog.getByLabel('Source polarity').selectOption('bright');
	await dialog.getByLabel('Collections').fill('tree-line, survey two');
	await expect(dialog.getByLabel('Include subfolders')).toBeChecked();
	await capture(page, 'import-add-line-scan-1440x900');
	await confirm.click();
	await expect(summary).toContainText('2 paths queued');
	expect((await page.getByRole('complementary', { name: 'Workspace tray' }).boundingBox())!.height).toBeLessThanOrEqual(113);

	let submissions = 0;
	let holdDiscovery = true;
	await page.route('**/api/v2/imports/discovery-jobs', async (route) => {
		if (route.request().method() === 'POST') submissions++;
		await route.continue();
	});
	await page.route('**/api/v2/imports/discovery-jobs/*', async (route) => {
		if (!holdDiscovery) return route.continue();
		const response = await route.fetch();
		await route.fulfill({ response, json: { ...await response.json(), status: 'working', groups: null } });
	});
	await summary.getByRole('button', { name: 'Review import queue', exact: true }).click();
	const preview = page.getByRole('region', { name: 'Import queue', exact: true });
	await expect(preview.getByText('The server is discovering sources…')).toBeVisible();
	await expect(preview.getByRole('button', { name: /Register .* ready sources/ })).toHaveCount(0);
	await page.reload();
	await expect(summary).toContainText('2 paths queued');
	await summary.getByRole('button', { name: 'Review import queue', exact: true }).click();
	await expect(preview.getByText('The server is discovering sources…')).toBeVisible();
	holdDiscovery = false;
	await expect(preview.getByRole('button', { name: 'Register 2 ready sources', exact: true })).toBeEnabled();
	expect(submissions).toBe(1);

	await setTheme(page, 'light');
	await capture(page, 'import-tree-light-1440x900');
	await setTheme(page, 'dark');
	await capture(page, 'import-tree-dark-1440x900');
	await page.setViewportSize({ width: 390, height: 820 });
	expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
	await capture(page, 'import-tree-dark-390x820');
	await page.setViewportSize({ width: 1440, height: 900 });

	const registrations: unknown[] = [];
	await page.route('**/api/v2/imports', async (route) => {
		if (route.request().method() === 'POST') registrations.push(route.request().postDataJSON());
		await route.continue();
	});
	await preview.getByRole('button', { name: 'Register 2 ready sources', exact: true }).click();
	await expect(preview.getByText(/0 ready · 0 errors/)).toBeVisible();
	expect(registrations).toEqual(expect.arrayContaining([
		expect.objectContaining({ source_foreground_polarity: 'dark', scan_mode: 'area_scan', collections: ['tree-area'] }),
		expect.objectContaining({ source_foreground_polarity: 'bright', scan_mode: 'line_scan', line_scan_axis: 'x', collections: ['tree-line', 'survey two'] }),
	]));

	await preview.getByRole('button', { name: 'Back to source browser' }).click();
	await page.getByRole('button', { name: 'import', exact: true }).click();
	await page.getByRole('button', { name: 'Add nested', exact: true }).click();
	await expect(dialog.getByLabel('Scan type')).toHaveValue('line_scan');
	await expect(dialog.getByLabel('Line scan axis')).toHaveValue('x');
	await expect(dialog.getByLabel('Source polarity')).toHaveValue('bright');
	await expect(dialog.getByLabel('Collections')).toHaveValue('');
	await dialog.getByRole('button', { name: 'Cancel', exact: true }).click();
	await expect(summary).toContainText('2 paths queued');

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
	await queuePath(page, firstName);
	await queuePath(page, secondName);
	await page.getByRole('region', { name: 'Import queue summary', exact: true }).getByRole('button', { name: 'Review import queue', exact: true }).click();
	const preview = page.getByRole('region', { name: 'Import queue', exact: true });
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
	const summary = page.getByRole('region', { name: 'Import queue summary', exact: true });
	await summary.getByRole('button', { name: 'Clear', exact: true }).click();
	await queuePath(page, firstName);
	await queuePath(page, secondName);
	await summary.getByRole('button', { name: 'Review import queue', exact: true }).click();
	const nextBatch = page.getByRole('region', { name: 'Import queue', exact: true });
	await expect(nextBatch.locator('p.warning').filter({ hasText: '2 exact source identity duplicates will be skipped' })).toBeVisible();
});


test('Import verifies and registers four independent sources while ordering duplicates', async ({ page }) => {
	test.skip(baseline, 'The detached baseline has a separate import implementation.');
	await signIn(page);
	await page.getByRole('navigation', { name: 'Workspace modes' }).locator('a[href$="/import"]').click();
	await page.getByRole('button', { name: 'Add raw sources', exact: true }).click();
	await page.getByRole('button', { name: 'import', exact: true }).click();
	const template = await page.getByRole('button', { name: 'Source standalone.png', exact: true }).getAttribute('title');
	if (!template) throw new Error('Missing standalone fixture path');
	const prefix = `parallel-${Date.now()}`;
	const sources = ['z-first', '2', '3', '4', '5'].map((suffix) => `${prefix}-${suffix}.png`);
	const duplicate = `${prefix}-a-duplicate.png`;
	for (const source of sources) {
		const destination = join(dirname(template), source);
		await copyFile(template, destination);
		await appendFile(destination, source);
	}
	await copyFile(join(dirname(template), sources[0]), join(dirname(template), duplicate));
	await page.getByRole('button', { name: 'Refresh', exact: true }).click();
	for (const name of [sources[0], duplicate, ...sources.slice(1)]) {
		await queuePath(page, name, name === duplicate ? 'duplicate version' : 'queue winner');
	}

	let releasePreview!: () => void;
	const previewGate = new Promise<void>((resolve) => { releasePreview = resolve; });
	let activePreviews = 0, peakPreviews = 0;
	let busyPreviewResponses = 0;
	await page.route('**/api/v2/imports/preview', async (route) => {
		activePreviews++;
		peakPreviews = Math.max(peakPreviews, activePreviews);
		await previewGate;
		activePreviews--;
		if (!busyPreviewResponses++) {
			await route.fulfill({ status: 503, json: { detail: 'Import workers are busy.' } });
		} else {
			await route.continue();
		}
	});
	await page.getByRole('region', { name: 'Import queue summary' }).getByRole('button', { name: 'Review import queue' }).click();
	const preview = page.getByRole('region', { name: 'Import queue', exact: true });
	await expect.poll(() => activePreviews).toBe(4);
	releasePreview();
	const register = preview.getByRole('button', { name: 'Register 6 ready sources' });
	await expect(register).toBeEnabled();
	expect(peakPreviews).toBe(4);
	expect(busyPreviewResponses).toBe(7);

	let releaseRegistration!: () => void;
	const registrationGate = new Promise<void>((resolve) => { releaseRegistration = resolve; });
	let activeRegistrations = 0, peakRegistrations = 0;
	const results = new Map<string, { status: string; collections: string[] }>();
	await page.route('**/api/v2/imports', async (route) => {
		const name = basename(route.request().postDataJSON().source_path);
		activeRegistrations++;
		peakRegistrations = Math.max(peakRegistrations, activeRegistrations);
		if (name === duplicate) expect(results.get(sources[0])?.status).toBe('registered');
		await registrationGate;
		const response = await route.fetch();
		const result = await response.json();
		results.set(name, { status: result.status, collections: result.preview.collections });
		activeRegistrations--;
		await route.fulfill({ response });
	});
	await register.click();
	await expect.poll(() => activeRegistrations).toBe(4);
	releaseRegistration();
	await expect(preview.getByText('5 registered · 1 duplicates skipped · 0 ready · 0 errors.')).toBeVisible();
	expect(peakRegistrations).toBe(4);
	expect(results.get(sources[0])).toEqual({ status: 'registered', collections: ['queue winner'] });
	expect(results.get(duplicate)?.status).toBe('skipped_duplicate');
});
