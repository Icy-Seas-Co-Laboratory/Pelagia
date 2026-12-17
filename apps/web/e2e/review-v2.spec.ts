import { expect, test, type Page } from '@playwright/test';
import { mkdir } from 'node:fs/promises';
import { join } from 'node:path';

const project = process.env.PELAGIA_REVIEW_PROJECT_KEY;
const captures = process.env.PELAGIA_REVIEW_SCREENSHOTS;
test.skip(!project, 'Requires the isolated managed Review fixture.');

async function signIn(page: Page) {
	await page.goto('/');
	await page.getByLabel('Server', { exact: true }).selectOption('/api');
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

test('Review orders by ROI image size across pages and shares one compact gallery footer', async ({ page }) => {
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	const footer = page.getByLabel('ROI gallery controls', { exact: true });
	const pages = footer.getByRole('navigation', { name: 'Observation pages', exact: true });
	await expect(pages.getByText('Page 1 · 100 shown', { exact: true })).toBeVisible();
	const mode = (await footer.getByLabel('Fit tiles').boundingBox())!;
	const paging = (await pages.getByLabel('ROIs per page').boundingBox())!;
	expect(Math.abs(mode.y + mode.height / 2 - paging.y - paging.height / 2)).toBeLessThan(5);

	const sizeResponse = (direction: 'asc' | 'desc', afterCursor = false) => page.waitForResponse((response) => {
		const request = response.request();
		if (request.method() !== 'POST' || !new URL(request.url()).pathname.endsWith('/v2/query/observations')) return false;
		const query = request.postDataJSON();
		return query.sort === 'image_area' && query.direction === direction && Boolean(query.cursor) === afterCursor;
	});
	const sizes = (data: { observations: { image_width: number; image_height: number }[] }) =>
		data.observations.map((roi) => roi.image_width * roi.image_height);
	const first = sizeResponse('asc');
	await page.getByRole('button', { name: 'Order view', exact: true }).click();
	await page.getByRole('button', { name: 'ROI image size', exact: true }).click();
	const ascending = sizes(await (await first).json());
	expect(new Set(ascending).size).toBeGreaterThan(1);
	expect(ascending).toEqual([...ascending].sort((a, b) => a - b));
	await expect(page.getByTitle('ROI image size (width × height)', { exact: true }).first()).toHaveText(`${ascending[0].toLocaleString()} px²`);
	const next = sizeResponse('asc', true);
	await pages.getByRole('button', { name: 'Next page', exact: true }).click();
	const second = sizes(await (await next).json());
	expect(second[0]).toBeGreaterThanOrEqual(ascending.at(-1)!);
	expect(second).toEqual([...second].sort((a, b) => a - b));
	await expect(pages.getByText('Page 2 · 100 shown', { exact: true })).toBeVisible();
	await theme(page, 'light');
	await capture(page, 'review-compact-footer-light-1440');

	await page.getByRole('button', { name: 'Table', exact: true }).click();
	const sizeHeader = page.getByRole('columnheader', { name: /^ROI image size/ });
	const reversed = sizeResponse('desc');
	await sizeHeader.getByRole('button').click();
	const descending = sizes(await (await reversed).json());
	expect(descending).toEqual([...descending].sort((a, b) => b - a));
	await expect(sizeHeader).toHaveAttribute('aria-sort', 'descending');

	await page.getByRole('button', { name: 'Gallery', exact: true }).click();
	await theme(page, 'dark');
	await page.setViewportSize({ width: 1280, height: 800 });
	await expect(pages.getByLabel('ROIs per page')).toBeVisible();
	const darkMode = (await footer.getByLabel('Fit tiles').boundingBox())!;
	const darkPaging = (await pages.getByLabel('ROIs per page').boundingBox())!;
	expect(Math.abs(darkMode.y + darkMode.height / 2 - darkPaging.y - darkPaging.height / 2)).toBeLessThan(5);
	await capture(page, 'review-compact-footer-dark-1280');
	await page.setViewportSize({ width: 390, height: 820 });
	await expect(pages.getByRole('button', { name: 'Next page', exact: true })).toBeVisible();
	expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
	await capture(page, 'review-compact-footer-dark-390');
});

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
	await page.getByRole('columnheader').getByRole('button', { name: /^Mask area \(px²\)/ }).click();
	await sorted;
	await expect(page.getByRole('columnheader').filter({ has: page.getByRole('button', { name: /^Mask area \(px²\)/ }) })).toHaveAttribute('aria-sort', 'ascending');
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
	await expect(page.getByRole('region', { name: 'Batch annotation tools' })).toContainText('240 matching ROIs');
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
	await page.getByText('Unavailable UMAP / HDBSCAN analyses (1)', { exact: true }).click();
	await expect(page.getByText(/No persisted compatible embedding source/)).toBeVisible();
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

test('Review discovers finalized UMAP and sends cluster and rectangle filters', async ({ page }) => {
	const finalization = '00000000-0000-4000-8000-000000000111';
	const product = '00000000-0000-4000-8000-000000000112';
	let completed = false;
	await page.route('**/v2/project-finalization', (route) => route.fulfill({ json: {
		lifecycle: { state: completed ? 'finalized' : 'postprocessing', revision: 9, active_finalization_id: finalization },
		finalization: { id: finalization, status: completed ? 'ready' : 'postprocessing', observation_count: 240, asset_count: 1, evidence_count: 240 },
	} }));
	await page.route(`**/v2/project-finalizations/${finalization}/products`, (route) => route.fulfill({ json: {
		products: [{ id: product, kind: 'embedding_umap_hdbscan', status: completed ? 'ready' : 'working', point_count: 240,
			manifest: { model_selector: 'Fixture embeddings', cluster_count: 2, noise_count: 40 } }],
	} }));
	await page.route('**/v2/query/observations', async (route) => {
		const request = route.request().postDataJSON();
		if (request.analysis_product_id !== product) return route.continue();
		const response = await route.fetch({ postData: { ...request, analysis_product_id: null, analysis_cluster_labels: [], plot_filters: [] } });
		await route.fulfill({ response });
	});
	await page.route('**/v2/analysis/scatter', async (route) => {
		const request = route.request().postDataJSON();
		if (request.scope.analysis_product_id !== product) return route.continue();
		const response = await route.fetch({ postData: { ...request, x: 'area_px2', y: 'perimeter_px',
			scope: { ...request.scope, analysis_product_id: null, analysis_cluster_labels: [], plot_filters: [] } } });
		const result = await response.json();
		const points = result.points.map((point: { x: number; y: number }, index: number) => ({
			...point, x: (index % 20) / 2, y: Math.sin(index) + Math.floor(index / 20), cluster: index % 3 - 1,
		})).filter((point: { cluster: number }) => !request.scope.analysis_cluster_labels.length || request.scope.analysis_cluster_labels.includes(point.cluster));
		await route.fulfill({ response, json: { ...result, points } });
	});
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	await page.getByRole('button', { name: 'Plot', exact: true }).click();
	await expect(page.getByText('Preparing finalized analyses…')).toBeVisible();
	await page.getByRole('button', { name: 'Gallery', exact: true }).click();
	completed = true;
	await page.getByRole('button', { name: 'UMAP / HDBSCAN', exact: true }).click();
	await expect(page.getByLabel('Stored analysis')).toHaveValue(product);
	await expect(page.getByRole('button', { name: 'Edit X axis' })).toHaveText('X: UMAP 1');
	const cluster = page.getByRole('combobox', { name: 'HDBSCAN cluster', exact: true });
	const queried = (predicate: (request: { analysis_product_id?: string; analysis_cluster_labels?: number[]; plot_filters?: unknown[] }) => boolean) =>
		page.waitForRequest((request) => request.method() === 'POST' && request.url().endsWith('/v2/query/observations')
			&& request.postDataJSON().analysis_product_id === product && predicate(request.postDataJSON()));
	const group = queried((request) => request.analysis_cluster_labels?.[0] === 0);
	await cluster.selectOption({ label: 'Cluster 1' });
	await group;
	await expect(page.getByRole('button', { name: 'HDBSCAN cluster 1 ×', exact: true })).toBeVisible();
	await expect(page.locator('[data-plot-point] title').first()).toContainText('Cluster 1');
	const noise = queried((request) => request.analysis_cluster_labels?.[0] === -1);
	await cluster.selectOption({ label: 'Noise' });
	await noise;
	await expect(page.locator('[data-plot-point] title').first()).toContainText('Noise');
	await page.getByText('Set rectangle bounds', { exact: true }).click();
	const brush = queried((request) => request.analysis_cluster_labels?.[0] === -1 && request.plot_filters?.length === 2);
	await page.getByRole('button', { name: 'Start with displayed bounds' }).click();
	await brush;
	await page.getByText('Rectangle bounds · full dataset filter', { exact: true }).click();
	await page.getByRole('region', { name: 'Linked plot filters' }).evaluate((panel) => panel.scrollTop = 0);
	await theme(page, 'light');
	await capture(page, 'review-umap-light-1440');
	await theme(page, 'dark');
	await capture(page, 'review-umap-dark-1440');
	await page.setViewportSize({ width: 1280, height: 800 });
	await capture(page, 'review-umap-dark-1280');
	await page.setViewportSize({ width: 390, height: 820 });
	await expect(cluster).toBeInViewport();
	await expect(page.getByLabel('Stored analysis')).toBeInViewport();
	expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
	const galleryControls = await page.locator('.gallery-footer').boundingBox();
	const paging = await page.getByLabel('Observation pages').boundingBox();
	expect(galleryControls!.y + galleryControls!.height).toBeLessThanOrEqual(paging!.y + 1);
	await capture(page, 'review-umap-dark-390');
	const scatter = page.getByLabel('Scatter filter plot');
	await scatter.scrollIntoViewIfNeeded();
	await expect(scatter).toBeInViewport({ ratio: 0.9 });
	await capture(page, 'review-umap-dark-390-plot');
	await page.getByLabel('Stored analysis').selectOption('');
	await expect(page.getByRole('button', { name: 'HDBSCAN noise ×', exact: true })).toHaveCount(0);
	await expect(page.getByRole('button', { name: 'Edit X axis' })).toContainText('Area');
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
