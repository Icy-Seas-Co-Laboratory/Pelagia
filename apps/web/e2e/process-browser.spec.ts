import { expect, test, type Page } from '@playwright/test';
import { copyFile, mkdir } from 'node:fs/promises';
import { dirname, join } from 'node:path';

const captureDirectory = process.env.PELAGIA_REVIEW_SCREENSHOTS;

async function signIn(page: Page, project: string) {
	await page.goto('/');
	await page.getByLabel('Username').fill('review-visual-admin');
	await page.getByLabel('Password').fill('fixture-password');
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
	await page.getByRole('group', { name: 'Available projects' }).getByText(project, { exact: true }).click();
}

async function createPreset(page: Page, project: string): Promise<string> {
	const login = await page.request.post('/api/auth/login', {
		data: { username: 'review-visual-admin', password: 'fixture-password', project_key: project },
	});
	expect(login.ok(), await login.text()).toBeTruthy();
	const name = `Process browser recipe ${Date.now()}`;
	const response = await page.request.post('/api/v2/presets', {
		headers: { Authorization: `Bearer ${(await login.json() as { token: string }).token}` },
		data: {
			name,
			settings: {
				preprocessing: { correction_mode: 'none', crop_enabled: false, apply_mask: false },
				segmentation: { threshold_method: 'manual', manual_threshold: 100, mask_augmentation_layers: [], roi_assembly_method: 'connected_components', roi_assembly_connectivity: 8, min_area: 1, padding: 0 },
				roi_refinement: { method: 'identity', allow_frame_expansion: false },
			},
			compatibility: { scan_modes: [], foreground_polarities: [] },
		},
	});
	expect(response.ok(), await response.text()).toBeTruthy();
	return name;
}

async function importCopiedPng(page: Page): Promise<string> {
	const nav = page.getByRole('navigation', { name: 'Workspace modes' });
	await nav.getByRole('link', { name: /^Import$/i }).click();
	await page.getByRole('button', { name: 'Add assets', exact: true }).click();
	await page.getByRole('button', { name: 'import', exact: true }).click();
	const source = page.getByRole('button', { name: 'Source standalone.png', exact: true });
	const sourcePath = await source.getAttribute('title');
	expect(sourcePath).toBeTruthy();
	const filename = `process-browser-${Date.now()}.png`;
	const copiedPath = join(dirname(sourcePath!), filename);
	await copyFile(sourcePath!, copiedPath);
	await page.getByRole('button', { name: 'Refresh', exact: true }).click();
	await page.getByRole('button', { name: `Add ${filename}`, exact: true }).click();
	const selectionSummary = page.getByRole('region', { name: 'Import selection summary' });
	await expect(selectionSummary).toBeVisible();
	await selectionSummary.getByRole('button', { name: 'Preview selection', exact: true }).click();
	await page.getByLabel('Scan type', { exact: true }).selectOption('area_scan');
	await page.getByLabel('Source polarity', { exact: true }).selectOption('dark');
	await page.getByRole('button', { name: 'Preview selected', exact: true }).click();
	await expect(page.getByRole('list', { name: 'Import preview results' })).toContainText(filename);
	await page.getByRole('button', { name: /Register 1 ready sources/ }).click();
	await expect(page.getByText(/1 registered · 0 ready · 0 errors/)).toBeVisible();
	return filename;
}

async function capture(page: Page, name: string): Promise<void> {
	if (!captureDirectory) return;
	await mkdir(captureDirectory, { recursive: true });
	await page.evaluate(() => new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
	await page.screenshot({ path: join(captureDirectory, `${name}.png`) });
}

async function setTheme(page: Page, theme: 'light' | 'dark'): Promise<void> {
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('button', { name: 'Preferences', exact: true }).click();
	await page.getByLabel('Color theme').selectOption(theme);
	await page.getByRole('button', { name: 'Close preferences', exact: true }).click();
}

test('Process keeps asset selection, presets, inspector, and basket in one workspace', async ({ page }) => {
	const project = process.env.PELAGIA_REVIEW_PROJECT_KEY;
	test.skip(!project, 'Requires the managed Pelagia review fixture project.');
	await signIn(page, project!);
	await createPreset(page, project!);
	const importedFilename = await importCopiedPng(page);
	await page.getByRole('navigation', { name: 'Workspace modes' }).getByRole('link', { name: /^Process$/i }).click();
	await page.setViewportSize({ width: 1440, height: 900 });

	await expect(page.getByRole('heading', { name: 'Assets', exact: true })).toBeVisible();
	const first = page.getByRole('button', { name: importedFilename, exact: true }).locator('xpath=ancestor::tr');
	await first.click();
	await expect(page.getByText('Source asset', { exact: true })).toBeVisible();
	await expect(page.locator('.inspector-image img')).toBeVisible();
	await first.click();
	await expect(first).toHaveClass(/chosen/);
	await capture(page, 'process-browser-light');
	await page.getByLabel('Asset view').selectOption('filmstrip');
	await expect(page.getByLabel('Asset cards')).toBeVisible();

	await page.getByRole('button', { name: /^Presets/ }).click();
	await expect(page.getByRole('heading', { name: 'Presets', exact: true })).toBeVisible();
	await expect(page.getByRole('radio', { name: 'Project population', exact: true })).toHaveCount(0);
	await page.getByLabel('Preset view').selectOption('list');
	await expect(page.getByRole('table', { name: 'Processing presets' })).toBeVisible();
	await page.getByLabel('Preset view').selectOption('filmstrip');
	await expect(page.getByRole('region', { name: 'Preset selection' }).getByLabel('Preset cards')).toBeVisible();
	await capture(page, 'process-presets-filmstrip-light');
	await page.getByLabel('Preset view').selectOption('thumbnail');
	await capture(page, 'process-presets-thumbnail-light');
	await page.goto(`/projects/${project}/process?browse=presets`);
	await expect(page.getByRole('heading', { name: 'Presets', exact: true })).toBeVisible();

	await expect(page.getByText('Loading saved presets…', { exact: true })).toHaveCount(0);
	await page.getByRole('button', { name: /^Assets/ }).click();
	await expect(page.getByRole('heading', { name: 'Assets', exact: true })).toBeVisible();
	await expect(page.getByRole('radio', { name: 'Project population', exact: true })).toBeVisible();
	const basket = page.getByRole('region', { name: 'Run basket' });
	await expect(basket).toBeVisible();
	expect(await basket.evaluate((element) => getComputedStyle(element).overflowY)).toMatch(/auto|scroll/);
	await setTheme(page, 'dark');
	await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
	await capture(page, 'process-browser-dark');
	await page.setViewportSize({ width: 390, height: 820 });
	expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
	await capture(page, 'process-browser-narrow');
});

test('Process applies an immutable preset revision and opens recorded products', async ({ page }) => {
	test.setTimeout(150_000);
	const project = process.env.PELAGIA_REVIEW_PROJECT_KEY;
	test.skip(!project, 'Requires the managed Pelagia review fixture project.');
	await signIn(page, project!);
	const presetName = await createPreset(page, project!);
	const importedFilename = await importCopiedPng(page);
	await page.getByRole('navigation', { name: 'Workspace modes' }).getByRole('link', { name: /^Process$/i }).click();
	const assetRow = page.getByRole('button', { name: importedFilename, exact: true }).locator('xpath=ancestor::tr');
	await assetRow.click();
	await assetRow.click();
	await page.getByLabel('Processing preset', { exact: true }).selectOption({ label: presetName });
	await expect(page.getByLabel('Preset revision', { exact: true })).not.toHaveValue('');
	const apply = page.getByRole('button', { name: 'Apply preset to selected assets', exact: true });
	await expect(apply).toBeEnabled();
	await apply.click();
	await expect(page.getByRole('heading', { name: 'Plan selected work' })).toBeVisible();
	await expect(page.getByText('1 matching assets')).toBeVisible();
	await page.getByRole('button', { name: 'Confirm operation', exact: true }).click();
	const status = page.getByRole('region', { name: 'Population processing status' });
	await expect(status).toBeVisible();
	const products = status.getByRole('link', { name: 'Open recorded products', exact: true });
	await expect(products).toBeVisible({ timeout: 60_000 });
	await products.click();
	await expect(page.getByRole('region', { name: 'Recorded recipe products' })).toBeVisible();
	await page.getByRole('combobox', { name: 'Product', exact: true }).selectOption('refined_roi_image');
	const tile = page.getByRole('button', { name: /Inspect Refined ROI / }).first();
	await expect(tile).toBeVisible();
	await capture(page, 'process-products-light');
	await tile.click();
	await expect(page.getByRole('dialog', { name: /Scientific image viewer/ })).toBeVisible();
	await page.getByRole('button', { name: 'Close viewer', exact: true }).click();
	await setTheme(page, 'dark');
	await tile.click();
	await capture(page, 'process-products-dark');
});
