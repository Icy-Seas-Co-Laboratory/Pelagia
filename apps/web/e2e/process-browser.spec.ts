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
	await expect(page).toHaveURL(`/projects/${project}`);
	await page.goto(`/projects/${project}/process`);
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
				segmentation: { threshold_method: 'manual', manual_threshold: 100, mask_augmentation_layers: [], roi_assembly_method: 'connected_components', roi_assembly_connectivity: 8, min_area: 20, padding: 8 },
				roi_refinement: { method: 'identity', allow_frame_expansion: false },
			},
			compatibility: { scan_modes: [], foreground_polarities: [] },
		},
	});
	expect(response.ok(), await response.text()).toBeTruthy();
	return name;
}

async function createIsolatedProject(page: Page, sourceProject: string): Promise<string> {
	const login = await page.request.post('/api/auth/login', {
		data: { username: 'review-visual-admin', password: 'fixture-password', project_key: sourceProject },
	});
	expect(login.ok(), await login.text()).toBeTruthy();
	const projectKey = `process-recipe-browser-${Date.now()}`;
	const created = await page.request.post('/api/projects', {
		headers: { Authorization: `Bearer ${(await login.json() as { token: string }).token}` },
		data: { project_key: projectKey, project_name: 'Process recipe browser isolation' },
	});
	expect(created.ok(), await created.text()).toBeTruthy();
	expect((await created.json() as { project: { project_key: string } }).project.project_key).toBe(projectKey);

	// Reload the authenticated workspace so its project switcher sees the newly
	// granted admin membership, then switch through the normal UI flow.
	await page.reload();
	await page.getByLabel('Active project', { exact: true }).selectOption(projectKey);
	await expect(page).toHaveURL(`/projects/${projectKey}`);
	await page.goto(`/projects/${projectKey}/process`);
	return projectKey;
}

async function importCopiedPng(page: Page): Promise<string> {
	const nav = page.getByRole('navigation', { name: 'Workspace modes' });
	await nav.getByRole('link', { name: /^Import$/i }).click();
	await page.getByRole('button', { name: 'Add raw sources', exact: true }).click();
	await page.getByRole('button', { name: 'import', exact: true }).click();
	const source = page.getByRole('button', { name: 'Source standalone.png', exact: true });
	const sourcePath = await source.getAttribute('title');
	expect(sourcePath).toBeTruthy();
	const filename = `process-browser-${Date.now()}.png`;
	const copiedPath = join(dirname(sourcePath!), filename);
	await copyFile(sourcePath!, copiedPath);
	await page.getByRole('button', { name: 'Refresh', exact: true }).click();
	await page.getByRole('button', { name: `Add ${filename}`, exact: true }).click();
	const addPath = page.getByRole('dialog', { name: 'Add import path' });
	await addPath.getByLabel('Scan type').selectOption('area_scan');
	await addPath.getByLabel('Source polarity').selectOption('dark');
	await addPath.getByRole('button', { name: 'Add to import queue' }).click();
	const selectionSummary = page.getByRole('region', { name: 'Import queue summary' });
	await expect(selectionSummary).toBeVisible();
	await selectionSummary.getByRole('button', { name: 'Review import queue', exact: true }).click();
	await expect(page.getByRole('list', { name: 'Import preview results' })).toContainText(filename);
	await page.getByRole('button', { name: /Register 1 ready sources/ }).click();
	await expect(page.getByText(/1 registered · 0 duplicates skipped · 0 ready · 0 errors/)).toBeVisible();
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
	await expect(page.getByRole('region', { name: 'Source filmstrip' })).toBeVisible();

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
	const basketCount = basket.getByRole('button', { name: /selected$/ });
	await basketCount.focus();
	const basketTooltip = page.getByRole('tooltip');
	await expect(basketTooltip).toBeVisible();
	const [tooltipBox, countBox, viewport] = await Promise.all([
		basketTooltip.boundingBox(), basketCount.boundingBox(), page.evaluate(() => ({ width: window.innerWidth, height: window.innerHeight })),
	]);
	expect(tooltipBox!.x).toBeGreaterThanOrEqual(0);
	expect(tooltipBox!.y).toBeGreaterThanOrEqual(0);
	expect(tooltipBox!.x + tooltipBox!.width).toBeLessThanOrEqual(viewport.width);
	expect(tooltipBox!.y + tooltipBox!.height).toBeLessThanOrEqual(countBox!.y);
	await page.keyboard.press('Tab');
	await expect(basketTooltip).toBeHidden();
	await setTheme(page, 'dark');
	await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
	await capture(page, 'process-browser-dark');
	await page.setViewportSize({ width: 390, height: 820 });
	expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
	await capture(page, 'process-browser-narrow');
});

test('Process basket uses the pinned production revision and keeps its compact tooltip in view', async ({ page }) => {
	const project = process.env.PELAGIA_REVIEW_PROJECT_KEY;
	test.skip(!project, 'Requires the managed Pelagia review fixture project.');
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page, project!);
	const login = await page.request.post('/api/auth/login', {
		data: { username: 'review-visual-admin', password: 'fixture-password', project_key: project },
	});
	expect(login.ok(), await login.text()).toBeTruthy();
	const headers = { Authorization: `Bearer ${(await login.json() as { token: string }).token}` };
	const settings = {
		preprocessing: { correction_mode: 'none', crop_enabled: false, apply_mask: false },
		segmentation: { threshold_method: 'manual', manual_threshold: 100, mask_augmentation_layers: [], roi_assembly_method: 'connected_components', roi_assembly_connectivity: 8, min_area: 20, padding: 8 },
		roi_refinement: { method: 'identity', allow_frame_expansion: false },
	};
	const created = await page.request.post('/api/v2/presets', { headers, data: { name: `Pinned basket ${Date.now()}`, settings, compatibility: { scan_modes: [], foreground_polarities: [] } } });
	expect(created.ok(), await created.text()).toBeTruthy();
	const preset = await created.json() as { id: string; current_revision: { id: string; revision_number: number } };
	const r1 = preset.current_revision.id;
	const r2Response = await page.request.post(`/api/v2/presets/${preset.id}/revisions`, { headers, data: { expected_current_revision_id: r1, settings: { ...settings, segmentation: { ...settings.segmentation, manual_threshold: 101 } }, compatibility: { scan_modes: [], foreground_polarities: [] } } });
	expect(r2Response.ok(), await r2Response.text()).toBeTruthy();
	const target = await page.request.get('/api/v2/project-preset-targets/production', { headers });
	expect(target.ok(), await target.text()).toBeTruthy();
	const targetState = await target.json() as { revision: number };
	const pinned = await page.request.patch('/api/v2/project-preset-targets/production', { headers, data: { preset_revision_id: r1, expected_revision: targetState.revision } });
	expect(pinned.ok(), await pinned.text()).toBeTruthy();

	await page.goto(`/projects/${project}/process`);
	await expect(page.getByLabel('Processing preset', { exact: true })).toHaveValue(preset.id);
	await expect(page.getByLabel('Preset revision', { exact: true })).toHaveValue(r1);
	const row = page.getByRole('table', { name: 'Project assets', exact: true }).locator('tbody tr').first();
	await row.dblclick();
	const basket = page.getByRole('region', { name: 'Run basket' });
	const line = basket.locator('.basket-line');
	const toolsBounds = await page.locator('.process-rail-tools').boundingBox();
	const statusBounds = await page.locator('.sidebar-footer').boundingBox();
	expect(toolsBounds!.y + toolsBounds!.height).toBeGreaterThanOrEqual(statusBounds!.y - 2);
	expect(toolsBounds!.y + toolsBounds!.height).toBeLessThanOrEqual(statusBounds!.y + 2);
	// One row plus its compact tray padding; no expanded member/detail panel.
	expect((await line.boundingBox())!.height).toBeLessThanOrEqual(56);
	const count = basket.getByRole('button', { name: /1 selected$/ });
	await count.focus();
	const tooltip = page.getByRole('tooltip');
	await expect(tooltip).toBeVisible();
	await expect.poll(async () => {
		const popup = await tooltip.boundingBox(), anchor = await count.boundingBox();
		return Boolean(popup && anchor && popup.y + popup.height <= anchor.y);
	}).toBe(true);
	const [tooltipBox, countBox, viewport] = await Promise.all([tooltip.boundingBox(), count.boundingBox(), page.evaluate(() => ({ width: innerWidth, height: innerHeight }))]);
	expect(tooltipBox!.x).toBeGreaterThanOrEqual(0);
	expect(tooltipBox!.x + tooltipBox!.width).toBeLessThanOrEqual(viewport.width);
	expect(tooltipBox!.y).toBeGreaterThanOrEqual(0);
	expect(tooltipBox!.y + tooltipBox!.height).toBeLessThanOrEqual(countBox!.y);
	await setTheme(page, 'dark');
	await capture(page, 'process-basket-pinned-dark');
	await page.setViewportSize({ width: 390, height: 820 });
	expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
	await capture(page, 'process-basket-pinned-narrow');
	await expect.poll(async () => {
		const previewBounds = await basket.getByRole('button', { name: 'Preview run', exact: true }).boundingBox();
		const appFooter = await page.locator('.workspace-status').boundingBox();
		return Boolean(previewBounds && appFooter && previewBounds.y + previewBounds.height <= appFooter.y);
	}).toBe(true);
});

test('Process applies an immutable preset revision and opens recorded products', async ({ page }) => {
	test.setTimeout(150_000);
	const sharedProject = process.env.PELAGIA_REVIEW_PROJECT_KEY;
	test.skip(!sharedProject, 'Requires the managed Pelagia review fixture project.');
	await signIn(page, sharedProject!);
	const project = await createIsolatedProject(page, sharedProject!);
	const presetName = await createPreset(page, project);
	const importedFilename = await importCopiedPng(page);
	await page.getByRole('navigation', { name: 'Workspace modes' }).getByRole('link', { name: /^Process$/i }).click();
	const assetRow = page.getByRole('button', { name: importedFilename, exact: true }).locator('xpath=ancestor::tr');
	await assetRow.click();
	await assetRow.click();
	await page.getByLabel('Processing preset', { exact: true }).selectOption({ label: presetName });
	await expect(page.getByLabel('Preset revision', { exact: true })).not.toHaveValue('');
	const apply = page.getByRole('button', { name: 'Preview run', exact: true });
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
	await expect(tile).toBeVisible({ timeout: 60_000 });
	await capture(page, 'process-products-light');
	await tile.click();
	await expect(page.getByRole('dialog', { name: /Scientific image viewer/ })).toBeVisible();
	await page.getByRole('button', { name: 'Close viewer', exact: true }).click();
	await setTheme(page, 'dark');
	await tile.click();
	await capture(page, 'process-products-dark');
	await page.getByRole('button', { name: 'Close viewer', exact: true }).click();
	await page.getByRole('navigation', { name: 'Workspace modes' }).getByRole('link', { name: 'Review', exact: true }).click();
	await page.getByRole('tab', { name: 'Source', exact: true }).click();
	await expect(page.getByRole('radio', { name: 'All completed retained results', exact: true })).toBeChecked();
	const source = page.getByLabel('Source asset', { exact: true });
	await source.selectOption({ label: importedFilename });
	const areaQuery = page.waitForResponse((response) => response.request().method() === 'POST' && new URL(response.url()).pathname.endsWith('/v2/query/observations') && JSON.parse(response.request().postData() ?? '{}').sort === 'area');
	await page.getByRole('button', { name: 'Order view', exact: true }).click();
	await page.getByRole('group', { name: 'View order', exact: true }).getByRole('button', { name: 'Area', exact: true }).click();
	expect((await areaQuery).ok()).toBeTruthy();
	const reviewImage = page.getByRole('region', { name: 'ROI gallery', exact: true }).getByRole('img', { name: /^ROI / }).first();
	await expect(reviewImage).toBeVisible({ timeout: 15_000 });
	await expect.poll(() => reviewImage.evaluate((element) => (element as HTMLImageElement).naturalWidth)).toBeGreaterThan(16);
	await capture(page, 'recipe-results-review-dark');
	// The first completed recipe also initializes Production; no manual promotion.
	await page.getByRole('radio', { name: 'Production-preferred results', exact: true }).check();
	await expect(page).toHaveURL(/population=production/);
	await expect(page.getByText('Production-preferred generations', { exact: true })).toBeVisible();
	await page.getByLabel('Source asset', { exact: true }).selectOption({ label: importedFilename });
	await expect(page.getByRole('img', { name: /^ROI / }).first()).toBeVisible();
	await setTheme(page, 'light');
	await capture(page, 'recipe-results-review-production-light');
});
