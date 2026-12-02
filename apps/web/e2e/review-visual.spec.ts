import { expect, test, type Page } from '@playwright/test';
import { mkdir } from 'node:fs/promises';
import { join } from 'node:path';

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
	await expect(page).toHaveURL(returnTo ?? `/projects/${project}/process`);
}

async function setTheme(page: Page, theme: 'light' | 'dark') {
	const menu = page.getByRole('button', { name: 'Menu', exact: true });
	const openMenu = await menu.isVisible() && await menu.getAttribute('aria-expanded') === 'false';
	if (openMenu) await menu.click();
	await page.getByLabel('Color theme').selectOption(theme);
	await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
	if (openMenu) await menu.click();
}

async function capture(page: Page, name: string) {
	if (!captureDirectory) return;
	await mkdir(captureDirectory, { recursive: true });
	await page.screenshot({ path: join(captureDirectory, `${name}.png`) });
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
	await expect(page.getByRole('heading', { name: 'Import sources' })).toBeVisible();
	await page.getByRole('button', { name: 'import', exact: true }).click();
	await page.getByRole('button', { name: 'Use microscopy-sequence' }).click();
	await page.getByRole('button', { name: 'Preview source' }).click();
	await expect(page.getByRole('heading', { name: 'Verified preview' })).toBeVisible();
	await capture(page, 'import-dark-1440x900');
	await nav.getByRole('link', { name: 'Process' }).click();
	await expect(assetButton).toHaveAttribute('aria-pressed', 'true');
	await source.getByRole('link', { name: 'View preferred' }).click();
	await expect(page.getByRole('heading', { name: 'Retained ROIs' })).toBeVisible();
	await expect(page.getByRole('region', { name: 'ROI gallery', exact: true })).toBeVisible();
	await expect(page.getByRole('button', { name: /^ROI / }).first()).toBeVisible();
	await expect(page.getByRole('listitem').getByText('Diatom validation sample', { exact: true })).toBeVisible();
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
	await page.getByLabel('Original pixels').check();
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
	await tiles.nth(1).dblclick();
	await expect(tiles.nth(1)).toHaveAttribute('aria-pressed', 'true');
	await expect(viewer).toHaveCount(0);
	await expect(page.getByRole('region', { name: 'ROI gallery', exact: true }).getByRole('checkbox')).toHaveCount(0);
	await page.getByRole('button', { name: 'Table', exact: true }).click();
	await expect(page.getByRole('table', { name: 'Observation table' }).getByRole('button', { name: `ROI ${selectedId}`, exact: true })).toHaveAttribute('aria-pressed', 'true');
	await page.getByRole('button', { name: 'Gallery', exact: true }).click();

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

	await page.getByRole('link', { name: 'Export 1 selected' }).click();
	await expect(page.getByRole('radio', { name: 'Selected ROIs (1)' })).toBeChecked();
	await expect(page.getByRole('radio', { name: 'Whole generation (36)' })).toBeVisible();
	await page.getByRole('button', { name: 'Preview geometry' }).click();
	await expect(page.getByText('1 observation. 0 missing area values.')).toBeVisible();
	await page.setViewportSize({ width: 1280, height: 800 });
	await capture(page, 'export-dark-1280x800-selected');
	const zip = page.waitForEvent('download');
	await page.getByRole('button', { name: 'Download geometry ZIP' }).click();
	const selectedExport = await zip;
	expect(selectedExport.suggestedFilename()).toMatch(/-selected\.zip$/);
	expect(await selectedExport.failure()).toBeNull();
	await page.getByRole('radio', { name: 'Whole generation (36)' }).check();
	await expect(page.getByRole('button', { name: 'Download geometry ZIP' })).toHaveCount(0);
	await page.getByRole('button', { name: 'Preview geometry' }).click();
	await expect(page.getByText('36 observations. 0 missing area values.')).toBeVisible();

	// A fresh tab cannot recover the old session's selected observation IDs.
	const otherTab = await page.context().newPage();
	await signIn(otherTab, page.url());
	await expect(otherTab.getByRole('radio', { name: 'Selected ROIs (0)' })).toBeChecked();
	await expect(otherTab.getByRole('button', { name: 'Preview geometry' })).toBeDisabled();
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
	await expect(page.getByRole('heading', { name: 'Project observations' })).toBeVisible();
	const tiles = page.getByRole('region', { name: 'ROI gallery', exact: true }).getByRole('button', { name: /^ROI / });
	await expect(tiles).toHaveCount(50);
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
	await expect(tiles).toHaveCount(50);
	expect(queryRequests).toBe(requestsBeforeSwitch);
	await page.getByRole('button', { name: 'Load more observations' }).click();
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
	await page.getByLabel('Sort observations', { exact: true }).selectOption('area');
	await page.getByRole('button', { name: 'Table', exact: true }).click();
	const table = page.getByRole('table', { name: 'Observation table' });
	await expect(table.getByRole('row')).toHaveCount(37);
	await expect.poll(async () => {
		const areas = await table.locator('tbody td:last-child').evaluateAll((cells) => cells.map((cell) => Number(cell.getAttribute('data-area') ?? NaN)));
		return areas.length === 36 && areas.every((area, index) => Number.isFinite(area) && (index === 0 || areas[index - 1] >= area));
	}).toBe(true);
});

test('scientific Review workbench links scatter, Registry and annotation', async ({ page }) => {
	test.skip(baseline || !offPage, 'Requires the two-asset microscopy fixture.');
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	await page.getByRole('navigation', { name: 'Workspace modes' }).getByRole('link', { name: 'Review' }).click();
	const gallery = page.getByRole('region', { name: 'ROI gallery', exact: true });
	const tiles = gallery.locator('button[aria-label^="ROI "]');
	await expect(tiles).toHaveCount(50);
	const loaded = new Set(await tiles.evaluateAll((buttons) => buttons.map((button) => button.getAttribute('aria-label')?.slice(4))));
	const switcher = page.locator('[aria-label="Review layout"]');
	let requests = 0;
	page.on('request', (request) => { if (request.url().endsWith('/v2/analysis/scatter')) requests++; });
	await switcher.getByRole('button', { name: 'Plot' }).click();
	const plot = page.getByRole('region', { name: 'Scientific scatter plot' });
	const stage = plot.getByRole('group', { name: /^Plot points/ });
	const points = plot.locator('[data-plot-point]');
	await expect(points).toHaveCount(240);
	await expect(plot.getByText('240 points', { exact: true })).toBeVisible();
	await expect.poll(() => stage.evaluate((element) => {
		const svg = element.querySelector('svg')!;
		return svg.viewBox.baseVal.width === Math.max(300, element.clientWidth - 18);
	})).toBe(true);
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
	await expect(page.getByRole('button', { name: 'Clear observation selection' })).toHaveCount(0);
	const focusedPoint = await plot.locator(`[data-plot-point="${targetPoint.id}"]`).boundingBox();
	if (!focusedPoint) throw new Error('The focused point has no screen position.');
	await page.mouse.dblclick(focusedPoint.x + focusedPoint.width / 2, focusedPoint.y + focusedPoint.height / 2);
	await expect(page.getByRole('button', { name: 'Clear observation selection' })).toContainText('1 selected');
	await expect(page.getByRole('dialog')).toHaveCount(0);
	await page.getByRole('button', { name: 'Clear observation selection' }).click();
	await plot.getByLabel('X axis', { exact: true }).selectOption('bbox_width_px');
	await plot.getByLabel('Y axis', { exact: true }).selectOption('mean_gray_value');
	await plot.getByLabel('Plot color').selectOption('cluster');
	await expect(plot.getByText('Cluster 3', { exact: true })).toBeVisible();
	await expect(points).toHaveCount(240);
	await setTheme(page, 'light');
	await capture(page, 'review-plot-light-1440x900');
	await page.setViewportSize({ width: 1280, height: 800 });
	await setTheme(page, 'dark');
	await capture(page, 'review-plot-dark-1280x800');
	const ids = await points.evaluateAll((dots) => dots.map((dot) => dot.getAttribute('data-plot-point')!));
	const offPagePosition = ids.findIndex((id) => !loaded.has(id));
	expect(offPagePosition).toBeGreaterThanOrEqual(0);
	await stage.press('Home');
	for (let i = 0; i < offPagePosition; i++) await stage.press('ArrowRight');
	await expect(page.getByRole('img', { name: `ROI preview for observation ${ids[offPagePosition]}` })).toBeVisible();
	await stage.press('Enter');
	const viewer = page.getByRole('dialog', { name: /^Scientific image viewer for / });
	await expect(viewer).toBeVisible();
	await page.keyboard.press('Escape');
	await expect(viewer).toHaveCount(0);
	const frame = await plot.locator('.grid-frame').boundingBox();
	if (!frame) throw new Error('The scatter plot has no drawing area.');
	await page.mouse.move(frame.x + 3, frame.y + 3);
	await page.mouse.down();
	await page.mouse.move(frame.x + frame.width - 3, frame.y + frame.height - 3, { steps: 8 });
	await page.mouse.up();
	await expect(page.getByRole('button', { name: 'Clear observation selection' })).toHaveText('240 selected · 190 hidden ×');
	await switcher.getByRole('button', { name: 'Gallery' }).click();
	await expect(gallery).toBeVisible();
	await expect(page.getByRole('button', { name: 'Clear observation selection' })).toHaveText('240 selected · 190 hidden ×');
	const requestsBeforeSwitch = requests;
	await switcher.getByRole('button', { name: 'Plot' }).click();
	await expect(points).toHaveCount(240);
	await expect(plot.getByLabel('Plot color')).toHaveValue('cluster');
	expect(requests).toBe(requestsBeforeSwitch);
	await page.getByRole('button', { name: 'Clear observation selection' }).click();

	await switcher.getByRole('button', { name: 'Registry' }).click();
	await page.getByRole('button', { name: 'List', exact: true }).click();
	const registry = page.getByRole('table', { name: 'Observation registry' });
	await expect(registry.getByText('Diatom validation sample', { exact: false }).first()).toBeVisible();
	const unannotated = registry.getByRole('row').filter({ hasText: 'No human label' }).first();
	const registryPreview = unannotated.getByRole('button', { name: /^ROI / });
	await expect.poll(() => registryPreview.locator('img').evaluate((image) => (image as HTMLImageElement).naturalWidth)).toBeGreaterThan(0);
	const registryId = (await registryPreview.getAttribute('aria-label'))!.slice(4);
	await unannotated.getByRole('cell').filter({ hasText: 'No human label' }).click();
	await expect(page.getByRole('img', { name: `ROI preview for observation ${registryId}` })).toBeVisible();
	await expect(registryPreview).toHaveAttribute('aria-pressed', 'false');
	await registryPreview.dblclick();
	await expect(registryPreview).toHaveAttribute('aria-pressed', 'true');
	await expect(viewer).toHaveCount(0);
	await capture(page, 'review-registry-thumbnail-list-dark-1280x800');
	await registryPreview.dblclick();
	await expect(registryPreview).toHaveAttribute('aria-pressed', 'false');
	await expect(registry.getByRole('checkbox')).toHaveCount(0);
	await unannotated.getByRole('button', { name: 'Annotate' }).click();
	const annotation = page.getByRole('region', { name: 'Human annotation' });
	await expect(annotation.getByRole('heading', { name: 'Human annotation' })).toBeFocused();
	await annotation.getByText('Add project label', { exact: true }).click();
	await annotation.getByLabel('New label name').fill('Second fixture label');
	const creating = page.waitForResponse((response) => response.url().includes('/v2/labels') && response.request().method() === 'POST');
	await annotation.getByRole('button', { name: 'Create label' }).click();
	const created = await creating;
	expect(created.status()).toBe(201);
	await expect(annotation.getByLabel('Label', { exact: true })).toHaveValue((await created.json()).id);
	await annotation.getByLabel('Notes').fill('Reviewed from Registry.');
	const recording = page.waitForResponse((response) => response.url().endsWith('/annotations') && response.request().method() === 'POST');
	await annotation.getByRole('button', { name: 'Record label' }).click();
	expect((await recording).status()).toBe(201);
	await expect(annotation.getByText('Reviewed from Registry.')).toBeVisible();
	await expect(registry.getByText('Second fixture label · accepted', { exact: true })).toBeVisible();
	const filtering = page.waitForResponse((response) => response.url().endsWith('/v2/query/observations') && response.request().postDataJSON()?.annotation_state === 'annotated');
	await page.getByLabel('Human annotation state').selectOption('annotated');
	const filtered = await filtering;
	expect(filtered.status()).toBe(200);
	expect((await filtered.json()).observations.map((item: { current_annotation: { label_name: string } }) => item.current_annotation.label_name).sort()).toEqual(['Diatom validation sample', 'Second fixture label']);
	await expect(registry.getByRole('row').filter({ has: page.getByRole('button', { name: /^ROI / }) })).toHaveCount(2);
	await capture(page, 'review-registry-dark-1280x800');
	await page.setViewportSize({ width: 1440, height: 900 });
	await setTheme(page, 'light');
	await capture(page, 'review-registry-light-1440x900');
	await page.setViewportSize({ width: 390, height: 820 });
	await capture(page, 'review-registry-light-390x820');
	await switcher.getByRole('button', { name: 'Plot' }).click();
	await expect(points).toHaveCount(2);
	await expect(plot.getByText('2 points', { exact: true })).toBeVisible();
	await capture(page, 'review-plot-light-390x820');
});

test('scientific Review workbench scales table thumbnails and classifies from Registry images', async ({ page }) => {
	test.skip(baseline || !offPage, 'Requires the two-asset microscopy fixture.');
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	await page.getByRole('navigation', { name: 'Workspace modes' }).getByRole('link', { name: 'Review' }).click();
	const switcher = page.locator('[aria-label="Review layout"]');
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

	await switcher.getByRole('button', { name: 'Registry' }).click();
	const gallery = page.getByRole('region', { name: 'ROI gallery', exact: true });
	const tiles = gallery.locator('button[id^="observation-tile-"]');
	await expect(tiles).toHaveCount(50);
	await expect(gallery.getByText('Diatom validation sample · accepted', { exact: true })).toBeVisible();
	await expect(page.getByRole('button', { name: 'Clear observation selection' })).toContainText('2 selected');
	const tools = page.getByRole('region', { name: 'Classification tools' });
	await expect(tools).toBeVisible();
	await page.getByRole('button', { name: 'Expand Microscopy fixture labels' }).click();
	await page.getByRole('button', { name: 'Use Diatom validation sample for the pending annotation' }).click();
	await expect(tools.getByRole('button', { name: 'Assign label' })).toBeEnabled();
	await gallery.getByLabel('Normalize height', { exact: true }).check();
	const stages = gallery.locator('.image-stage');
	await expect.poll(async () => (await stages.nth(0).boundingBox())?.height).toBe((await stages.nth(1).boundingBox())?.height);
	const widthSet = await stages.evaluateAll((elements) => new Set(elements.slice(0, 8).map((element) => element.getBoundingClientRect().width)).size);
	expect(widthSet).toBeGreaterThan(1);
	await tools.getByRole('button', { name: 'Shortcuts', exact: true }).click();
	const shortcuts = page.getByRole('dialog', { name: 'Classification shortcuts' });
	await shortcuts.getByLabel('Assign shortcut 1').selectOption({ label: 'Diatom validation sample' });
	await shortcuts.getByRole('button', { name: 'Close classification shortcuts' }).click();
	await expect(tools.getByLabel('Auto-advance')).toBeChecked();
	await capture(page, 'review-registry-images-dark-1280x800');
	await page.getByRole('button', { name: 'Close inspector', exact: true }).click();
	await tiles.first().focus();
	await tiles.first().click();
	const saving = page.waitForResponse((response) => response.url().endsWith('/annotations') && response.request().method() === 'POST');
	await page.keyboard.press('1');
	expect((await saving).status()).toBe(201);
	await expect(tools.getByRole('status')).toContainText('Diatom validation sample recorded');
	await expect(tiles.nth(1)).toBeFocused();
	await expect(page.getByRole('button', { name: 'Clear observation selection' })).toContainText('2 selected');
	await page.getByRole('button', { name: 'Open inspector', exact: true }).click();

	const search = tools.getByRole('combobox', { name: 'Search classifications' });
	await search.fill('microscopy fixture');
	await expect(tools.getByRole('option', { name: 'Microscopy fixture labels' })).toBeVisible();
	await search.press('Escape');
	await page.getByRole('button', { name: 'Images', exact: true }).focus();
	await page.setViewportSize({ width: 1440, height: 900 });
	await setTheme(page, 'light');
	await capture(page, 'review-registry-images-light-1440x900');
	await page.setViewportSize({ width: 390, height: 820 });
	await expect.poll(() => page.evaluate(() => document.documentElement.scrollHeight <= innerHeight + 1)).toBe(true);
	await gallery.getByRole('slider', { name: 'Gallery scale' }).click({ position: { x: 28, y: 10 } });
	await gallery.getByRole('slider', { name: 'Gallery scale' }).fill('1');
	await expect(page.getByRole('heading', { name: 'Project observations' })).toBeInViewport();
	await expect(stages.first()).toBeInViewport({ ratio: .25 });
	await capture(page, 'review-registry-images-light-390x820');
	await switcher.getByRole('button', { name: 'Table', exact: true }).click();
	await expect(scale).toHaveValue('1.5');
	await page.getByRole('button', { name: 'Reset table thumbnail scale' }).click();
	await expect(scale).toHaveValue('1');
	await setTheme(page, 'dark');
	await expect.poll(() => page.evaluate(() => document.documentElement.scrollHeight <= innerHeight + 1)).toBe(true);
	await capture(page, 'review-table-dark-390x820');
});
