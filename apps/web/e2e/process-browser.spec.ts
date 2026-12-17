import { expect, test, type Page } from '@playwright/test';
import { randomUUID } from 'node:crypto';
import { appendFile, copyFile, mkdir } from 'node:fs/promises';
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

async function importCopiedPng(page: Page, fixtureProject?: string): Promise<string> {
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
	await appendFile(copiedPath, filename);
	if (fixtureProject) {
		// Seed the isolated processing test through the API so asynchronous
		// import discovery is exercised by the dedicated Import acceptance.
		const login = await page.request.post('/api/auth/login', {
			data: { username: 'review-visual-admin', password: 'fixture-password', project_key: fixtureProject },
		});
		expect(login.ok(), await login.text()).toBeTruthy();
		const headers = { Authorization: `Bearer ${(await login.json()).token}` };
		const source = { source_path: copiedPath, kind: 'image', scan_mode: 'area_scan', source_foreground_polarity: 'dark' };
		const verified = await page.request.post('/api/v2/imports/preview', { headers, data: source });
		expect(verified.ok(), await verified.text()).toBeTruthy();
		const registered = await page.request.post('/api/v2/imports', {
			headers, data: { ...source, checksum: (await verified.json()).checksum, request_id: randomUUID() },
		});
		expect(registered.ok(), await registered.text()).toBeTruthy();
		return filename;
	}

	await page.getByRole('button', { name: 'Refresh', exact: true }).click();
	await page.getByRole('button', { name: `Add ${filename}`, exact: true }).click();
	const addPath = page.getByRole('dialog', { name: 'Add import path' });
	await addPath.getByLabel('Scan type').selectOption('area_scan');
	await addPath.getByLabel('Source polarity').selectOption('dark');
	await addPath.getByRole('button', { name: 'Add to import queue' }).click();
	const selectionSummary = page.getByRole('region', { name: 'Import queue summary' });
	await expect(selectionSummary).toBeVisible();
	await selectionSummary.getByRole('button', { name: 'Review import queue', exact: true }).click();
	await expect(page.getByRole('list', { name: 'Import preview results' })).toContainText(filename, { timeout: 30_000 });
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
	await expect(basket).toContainText('1 selected');
	await expect(basket.getByRole('button')).toHaveCount(1);
	await expect(basket).not.toContainText(importedFilename);
	const previewButton = basket.getByRole('button', { name: 'Preview run', exact: true });
	await previewButton.click();
	const preview = page.getByRole('dialog', { name: 'Preview run' });
	await expect(preview.getByRole('list', { name: 'Selected assets' })).toContainText(importedFilename);
	await expect(preview.getByRole('button', { name: 'Queue run' })).toBeDisabled();
	await preview.getByRole('button', { name: 'Close', exact: true }).click();
	await expect(previewButton).toBeFocused();
	await setTheme(page, 'dark');
	await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
	await capture(page, 'process-browser-dark');
	await page.setViewportSize({ width: 390, height: 820 });
	expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
	await capture(page, 'process-browser-narrow');
});

test('Process preview uses the pinned production revision and keeps the basket compact', async ({ page }) => {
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
	const row = page.getByRole('table', { name: 'Project assets', exact: true }).locator('tbody tr').first();
	await row.dblclick();
	const basket = page.getByRole('region', { name: 'Run basket' });
	const toolsBounds = await page.locator('.process-rail-tools').boundingBox();
	const statusBounds = await page.locator('.sidebar-footer').boundingBox();
	expect(toolsBounds!.y + toolsBounds!.height).toBeGreaterThanOrEqual(statusBounds!.y - 2);
	expect(toolsBounds!.y + toolsBounds!.height).toBeLessThanOrEqual(statusBounds!.y + 2);
	expect((await basket.boundingBox())!.height).toBeLessThanOrEqual(48);
	await expect(basket).toContainText('1 selected');
	const previewButton = basket.getByRole('button', { name: 'Preview run', exact: true });
	await previewButton.click();
	const preview = page.getByRole('dialog', { name: 'Preview run' });
	await expect(preview.getByLabel('Processing preset', { exact: true })).toHaveValue(preset.id);
	await expect(preview.getByLabel('Preset revision', { exact: true })).toHaveValue(r1);
	await preview.getByRole('button', { name: 'Close', exact: true }).click();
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
	const importedFilename = await importCopiedPng(page, project);
	await page.getByRole('navigation', { name: 'Workspace modes' }).getByRole('link', { name: /^Process$/i }).click();
	const assetRow = page.getByRole('button', { name: importedFilename, exact: true }).locator('xpath=ancestor::tr');
	await assetRow.click();
	await assetRow.click();
	const apply = page.getByRole('button', { name: 'Preview run', exact: true });
	await expect(apply).toBeEnabled();
	await apply.click();
	const preview = page.getByRole('dialog', { name: 'Preview run' });
	await preview.getByLabel('Processing preset', { exact: true }).selectOption({ label: presetName });
	await expect(preview.getByLabel('Preset revision', { exact: true })).not.toHaveValue('');
	await expect(preview.getByRole('heading', { name: 'Selected assets · 1' })).toBeVisible();
	await preview.getByRole('button', { name: 'Queue run', exact: true }).click();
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


test('Process adds paged collection assets to the basket and queues the edited set', async ({ page }) => {
	const project = process.env.PELAGIA_REVIEW_FILMSTRIP_PROJECT_KEY;
	test.skip(!project, 'Requires the managed collection fixture.');
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page, project!);
	const preset = await createPreset(page, project!);
	await page.reload();

	const basket = page.getByRole('region', { name: 'Run basket' });
	await page.getByRole('button', { name: 'filmstrip-first.avi', exact: true }).dblclick();
	await expect(basket).toContainText('1 selected');
	await page.getByRole('button', { name: /^Collections/ }).click();

	await page.route('**/api/v2/collections/*/members/assets?*', async (route) => {
		const url = new URL(route.request().url());
		url.searchParams.set('limit', '1');
		await route.fulfill({ response: await route.fetch({ url: url.href }) });
	});
	const add = page.getByRole('button', { name: 'Add to run basket', exact: true });
	await add.click();
	await expect(basket).toContainText('3 selected');
	await add.click();
	await expect(add).toBeEnabled();
	await expect(basket).toContainText('3 selected');
	await expect(basket).not.toContainText('filmstrip-first.avi');

	await page.reload();
	await expect(basket).toContainText('3 selected');
	const previewButton = basket.getByRole('button', { name: 'Preview run', exact: true });
	const preview = page.getByRole('dialog', { name: 'Preview run' });
	const list = preview.getByRole('list', { name: 'Selected assets' });
	const memberIds = new Map<string, string>();
	await page.route('**/api/v2/processing-populations/preview?*', async (route) => {
		const url = new URL(route.request().url());
		url.searchParams.set('limit', '1');
		const response = await route.fetch({ url: url.href });
		const result = await response.json();
		for (const asset of result.sample ?? []) memberIds.set(asset.filename, asset.asset_id);
		await route.fulfill({ response, json: result });
	});
	await previewButton.click();
	await expect(list.getByRole('listitem')).toHaveCount(1);
	await preview.getByRole('button', { name: 'Load more assets' }).click();
	await expect(list.getByRole('listitem')).toHaveCount(2);
	await preview.getByRole('button', { name: 'Load more assets' }).click();
	await expect(list.getByRole('listitem')).toHaveCount(3);
	for (const filename of ['filmstrip-first.avi', 'filmstrip-second.avi', 'filmstrip-still.png']) {
		await expect(list).toContainText(filename);
	}
	await capture(page, 'process-collection-preview-light-1440');
	await preview.getByRole('button', { name: 'Remove filmstrip-second.avi', exact: true }).click();
	await expect(preview.getByRole('heading', { name: 'Selected assets · 2' })).toBeVisible();
	await expect(list).not.toContainText('filmstrip-second.avi');
	await page.keyboard.press('Escape');
	await expect(preview).toBeHidden();
	await expect(previewButton).toBeFocused();
	await expect(basket).toContainText('2 selected');

	await setTheme(page, 'dark');
	await page.setViewportSize({ width: 390, height: 820 });
	await previewButton.click();
	await preview.getByLabel('Processing preset', { exact: true }).selectOption({ label: preset });
	await expect(preview.getByRole('button', { name: 'Queue run' })).toBeEnabled();
	const geometry = await preview.boundingBox();
	expect(geometry!.x).toBeGreaterThanOrEqual(0);
	expect(geometry!.x + geometry!.width).toBeLessThanOrEqual(390);
	await capture(page, 'process-collection-preview-dark-390');

	const submitted = page.waitForResponse((response) => response.url().endsWith('/api/v2/processing-populations') && response.request().method() === 'POST');
	await preview.getByRole('button', { name: 'Queue run' }).click();
	const response = await submitted;
	expect(response.status(), await response.text()).toBe(202);
	const selection = response.request().postDataJSON().selection;
	expect(selection.mode).toBe('explicit');
	expect(new Set(selection.asset_ids)).toEqual(new Set([memberIds.get('filmstrip-first.avi'), memberIds.get('filmstrip-still.png')]));
	const status = page.getByRole('dialog', { name: 'Run status' });
	await expect(status.getByRole('region', { name: 'Population processing status' })).toContainText('2 frozen assets', { timeout: 15_000 });
	await status.getByRole('button', { name: 'Close', exact: true }).click();
	await page.getByRole('button', { name: 'Run status', exact: true }).click();
	await expect(status).toBeVisible();
	await page.reload();
	await page.getByRole('button', { name: 'Run status', exact: true }).click();
	await expect(status).toContainText('2 frozen assets');
});

test('Run status pages through the entire frozen population after reopening', async ({ page }) => {
	const project = process.env.PELAGIA_REVIEW_PROJECT_KEY;
	test.skip(!project, 'Requires the isolated Process browser fixture.');
	const runId = randomUUID();
	const total = 5488;
	await page.route('**/api/processing/submissions?**', (route) => {
		expect(new URL(route.request().url()).searchParams.get('kind')).toBe('versioned_population');
		return route.fulfill({ json: { submissions: [{ id: runId, kind: 'versioned_population' }] } });
	});
	await page.route(`**/api/v2/processing-populations/${runId}?**`, (route) => {
		const query = new URL(route.request().url()).searchParams;
		const after = Number(query.get('child_after'));
		const end = Math.min(total, after + Number(query.get('child_limit')));
		const child_runs = Array.from({ length: end - after }, (_, index) => {
			const position = after + index + 1;
			return { position, filename: `Asset ${position}`, status: position <= 32 ? 'queued' : 'pending' };
		});
		return route.fulfill({ json: {
			id: runId, status: 'planning', member_count: total, planned_count: 32,
			blocked_count: 0, child_runs, next_child_after: end < total ? end : null,
		} });
	});
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page, project!);
	await page.getByRole('button', { name: 'Run status', exact: true }).click();
	const dialog = page.getByRole('dialog', { name: 'Run status' });
	const assets = dialog.getByRole('list', { name: 'Run assets' });
	await expect(dialog).toContainText('5,456 waiting to be scheduled');
	await expect(dialog).toContainText('Showing 1–50 of 5,488 assets');
	await expect(assets.getByRole('listitem')).toHaveCount(50);
	await expect(assets.getByRole('listitem').filter({ hasText: 'Waiting to be scheduled' })).toHaveCount(18);
	await capture(page, 'run-population-light-1440');

	const pager = dialog.getByRole('navigation', { name: 'Run asset pages' });
	await pager.getByRole('button', { name: 'Last', exact: true }).click();
	await expect(pager).toContainText('Showing 5,451–5,488 of 5,488 assets');
	await expect(assets.getByRole('listitem')).toHaveCount(38);
	await expect(assets.getByText('Asset 5488', { exact: true })).toBeVisible();
	await pager.getByRole('button', { name: 'Previous', exact: true }).click();
	await expect(pager).toContainText('Showing 5,401–5,450 of 5,488 assets');
	await pager.getByRole('button', { name: 'First', exact: true }).click();
	await expect(pager).toContainText('Showing 1–50 of 5,488 assets');
	await pager.getByRole('button', { name: 'Next', exact: true }).click();
	await expect(pager).toContainText('Showing 51–100 of 5,488 assets');
	await dialog.getByRole('button', { name: 'Close', exact: true }).click();
	await setTheme(page, 'dark');
	await page.setViewportSize({ width: 1280, height: 800 });
	await page.reload();
	await page.getByRole('button', { name: 'Run status', exact: true }).click();
	await expect(pager).toContainText('Showing 1–50 of 5,488 assets');
	await capture(page, 'run-population-dark-1280');
});
