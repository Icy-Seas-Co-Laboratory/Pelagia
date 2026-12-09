import { expect, test, type Locator, type Page, type Request, type Route } from '@playwright/test';
import { appendFile, copyFile, mkdir } from 'node:fs/promises';
import { basename, dirname, join } from 'node:path';

const project = process.env.PELAGIA_REVIEW_PROJECT_KEY;
const captureDirectory = process.env.PELAGIA_REVIEW_SCREENSHOTS;

test.use({ actionTimeout: 10_000 });

test.skip(!project, 'Run from tests/test_review_ui.py or supply its isolated Review fixture environment.');

async function signIn(page: Page): Promise<void> {
	await page.goto('/');
	await expect(page.getByRole('heading', { name: 'Sign in to Pelagia' })).toBeVisible();
	await page.getByLabel('Username').fill('review-visual-admin');
	await page.getByLabel('Password').fill('fixture-password');
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
	await page.getByRole('group', { name: 'Available projects' }).getByText(project!, { exact: true }).click();
	await expect(page).toHaveURL(`/projects/${project}`);
	await page.goto(`/projects/${project}/process`);
}

async function capture(page: Page, name: string): Promise<void> {
	if (!captureDirectory) return;
	await mkdir(captureDirectory, { recursive: true });
	// A viewport resize can leave a single composited frame from the previous
	// layout in the capture even after DOM geometry has settled. Wait for two
	// paints so visual evidence reflects the current workbench viewport.
	await page.evaluate(() => new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
	await page.screenshot({ path: join(captureDirectory, `${name}.png`) });
}

async function setTheme(page: Page, theme: 'light' | 'dark'): Promise<void> {
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('button', { name: 'Preferences', exact: true }).click();
	await page.getByLabel('Color theme').selectOption(theme);
	await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
	await page.getByRole('button', { name: 'Close preferences', exact: true }).click();
}

async function expectNoHorizontalOverflow(page: Page): Promise<void> {
	const geometry = await page.evaluate(() => ({ width: window.innerWidth, scrollWidth: document.documentElement.scrollWidth }));
	expect(geometry.scrollWidth).toBeLessThanOrEqual(geometry.width);
}

async function expectWorkbenchViewportFit(page: Page): Promise<void> {
	await expect(page.locator('.workspace-header')).toHaveCount(1);
	const geometry = await page.evaluate(() => ({ height: window.innerHeight, scrollHeight: document.body.scrollHeight }));
	expect(geometry.scrollHeight).toBeLessThanOrEqual(geometry.height + 1);
}

async function importAsset(page: Page, filename: string, path?: string): Promise<{ asset_id: string; checksum: string }> {
	const nav = page.getByRole('navigation', { name: 'Workspace modes' });
	await nav.locator('a[href$="/import"]').click();
	await page.getByRole('button', { name: 'Add raw sources', exact: true }).click();
	await page.getByRole('button', { name: 'import', exact: true }).click();
	const suppliedPath = path;
	if (!path) {
		const source = page.getByRole('button', { name: `Source ${filename}`, exact: true });
		path = await source.getAttribute('title') ?? undefined;
	}
	expect(path).toBeTruthy();
	if (suppliedPath) await page.getByRole('button', { name: 'Refresh', exact: true }).click();
	const sourceName = suppliedPath ? basename(path!) : filename;
	const summary = page.getByRole('region', { name: 'Import queue summary', exact: true });
	const clear = summary.getByRole('button', { name: 'Clear', exact: true });
	if (await clear.count() && await clear.isEnabled()) await clear.click();
	await page.getByRole('button', { name: `Add ${sourceName}`, exact: true }).click();
	const addPath = page.getByRole('dialog', { name: 'Add import path' });
	await addPath.getByLabel('Scan type').selectOption('area_scan');
	await addPath.getByLabel('Source polarity').selectOption('dark');
	await addPath.getByRole('button', { name: 'Add to import queue' }).click();
	await expect(summary).toContainText('1 path queued');
	await summary.getByRole('button', { name: 'Review import queue', exact: true }).click();
	const preview = page.getByRole('region', { name: 'Import queue', exact: true });
	const registered = page.waitForResponse((response) => response.url().endsWith('/api/v2/imports') && response.request().method() === 'POST');
	await preview.getByRole('button', { name: 'Register 1 ready sources', exact: true }).click();
	const response = await registered;
	expect(response.ok(), await response.text()).toBeTruthy();
	const registration = await response.json() as { asset_id: string; preview: { checksum: string } };
	return { asset_id: registration.asset_id, checksum: registration.preview.checksum };
}

async function createExplorerPreset(page: Page, headers: Record<string, string>): Promise<{ id: string; current_revision: { id: string } }> {
	const response = await page.request.post('/api/v2/presets', {
		headers,
		data: {
			name: `Explorer scientific recipe ${Date.now()}`,
			settings: {
				preprocessing: { correction_mode: 'none', crop_enabled: false, apply_mask: false },
				segmentation: {
					threshold_method: 'manual', manual_threshold: 108,
					roi_assembly_method: 'connected_components', roi_assembly_connectivity: 8,
					min_area: 1, padding: 0,
				},
				roi_refinement: { method: 'identity', allow_frame_expansion: false },
			},
			// Deliberately mismatched: Explorer warns without changing acquisition facts.
			compatibility: { scan_modes: ['line_scan'], foreground_polarities: ['bright'] },
		},
	});
	expect(response.ok(), await response.text()).toBeTruthy();
	return response.json() as Promise<{ id: string; current_revision: { id: string } }>;
}

test('Explorer loads source imagery and Review adds a plot without native randomUUID', async ({ page }) => {
	await page.addInitScript(() => {
		Object.defineProperty(Crypto.prototype, 'randomUUID', { value: undefined });
	});
	await page.setViewportSize({ width: 1440, height: 900 });
	const pageErrors: Error[] = [];
	page.on('pageerror', (error) => pageErrors.push(error));
	await signIn(page);
	expect(await page.evaluate(() => typeof crypto.randomUUID)).toBe('undefined');
	const { asset_id } = await importAsset(page, 'preparation-video.avi');
	const sourceRequest = page.waitForRequest((request) =>
		request.url().endsWith('/api/v2/explorer/processing-preview') && request.postDataJSON()?.target_stage === 'source');
	await page.goto(`/projects/${project}/explorer?asset_id=${asset_id}`);
	const uuidV4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
	expect((await sourceRequest).postDataJSON().preview_session_id).toMatch(uuidV4);
	const presets = page.getByRole('region', { name: 'Explorer presets', exact: true });
	await expect(presets.getByRole('textbox').first()).toHaveValue('Configuration A');
	const configurationIds = await page.evaluate(() => {
		const key = Object.keys(sessionStorage).find((item) => item.startsWith('pelagia.explorer.v2:'))!;
		return JSON.parse(sessionStorage.getItem(key)!).definition.configurations.map((item: { id: string }) => item.id);
	});
	expect(configurationIds).toHaveLength(1);
	expect(configurationIds[0].replace(/^configuration-/, '')).toMatch(uuidV4);
	await expect(page.getByRole('img', { name: /source frame/i })).toBeVisible();
	await setTheme(page, 'light');
	await capture(page, 'explorer-no-random-uuid-light-1440');
	await setTheme(page, 'dark');
	await capture(page, 'explorer-no-random-uuid-dark-1440');
	await page.setViewportSize({ width: 390, height: 820 });
	await expectNoHorizontalOverflow(page);
	await capture(page, 'explorer-no-random-uuid-dark-390');

	await page.setViewportSize({ width: 1440, height: 900 });
	await page.goto(`/projects/${project}/review`);
	await page.getByRole('button', { name: 'Plot', exact: true }).click();
	await page.getByRole('button', { name: 'Add plot filter' }).click();
	await expect(page.getByRole('button', { name: 'Remove plot 2' })).toBeVisible();
	expect(pageErrors).toEqual([]);
});

test('Explorer keeps earlier previews current and recovers a failed later stage', async ({ page }) => {
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	const { asset_id } = await importAsset(page, 'preparation-video.avi');
	const previewUrl = '**/api/v2/explorer/processing-preview';
	const stageReply = (stage: string) => page.waitForResponse((response) =>
		response.url().endsWith('/v2/explorer/processing-preview') && response.request().postDataJSON()?.target_stage === stage);
	const stageNav = page.getByRole('navigation', { name: 'Processing stage', exact: true });
	const stageButton = (stage: string) => stageNav.getByRole('button', { name: new RegExp(`^${stage}:`) });
	await page.goto(`/projects/${project}/explorer?asset_id=${asset_id}`);
	await expect(page.getByRole('img', { name: /source frame/i })).toBeVisible();
	await expect(page.getByRole('combobox', { name: 'Asset', exact: true })).toBeVisible();

	const requests: string[] = [];
	page.on('request', (request) => {
		if (request.url().endsWith('/v2/explorer/processing-preview')) requests.push(request.postDataJSON().target_stage);
	});
	await stageButton('Preprocessing').click();
	await expect(page.getByRole('combobox', { name: 'Asset', exact: true })).toHaveCount(0);
	await expect(page.getByRole('spinbutton', { name: 'Source frame', exact: true })).toHaveCount(0);
	await expect(page.getByRole('button', { name: 'Next frame', exact: true })).toHaveCount(0);
	const preprocessing = stageReply('preprocessing');
	await page.getByLabel('Correction mode', { exact: true }).selectOption('none');
	const preprocessingReply = await preprocessing;
	expect(preprocessingReply.ok(), await preprocessingReply.text()).toBeTruthy();
	expect(Object.keys(preprocessingReply.request().postDataJSON().settings_draft)).toEqual(['preprocessing']);
	await expect(stageNav.getByRole('button', { name: 'Preprocessing: ready', exact: true })).toBeVisible();

	const segmentation = stageReply('segmentation');
	await stageButton('Segmentation').click();
	const segmentationReply = await segmentation;
	expect(segmentationReply.ok(), await segmentationReply.text()).toBeTruthy();
	expect(Object.keys(segmentationReply.request().postDataJSON().settings_draft)).toEqual(['preprocessing', 'segmentation']);
	await expect(stageNav.getByRole('button', { name: 'Segmentation: ready', exact: true })).toBeVisible();

	let failNextRefinement = true;
	await page.route(previewUrl, async (route) => {
		if (failNextRefinement && route.request().postDataJSON()?.target_stage === 'roi_refinement') {
			failNextRefinement = false;
			return route.fulfill({ status: 503, json: { detail: 'Fixture preview temporarily unavailable.' } });
		}
		await route.continue();
	});
	await stageButton('ROI refinement').click();
	await expect(page.getByRole('alert').filter({ hasText: 'Fixture preview temporarily unavailable.' })).toBeVisible();
	const retry = stageReply('roi_refinement');
	await page.getByRole('button', { name: 'Retry preview', exact: true }).click();
	expect((await retry).ok()).toBeTruthy();
	await expect(stageNav.getByRole('button', { name: 'ROI refinement: ready', exact: true })).toBeVisible();

	const changedRefinement = stageReply('roi_refinement');
	await page.getByRole('combobox', { name: 'Refinement Method', exact: true }).selectOption({ label: 'Keep candidate mask' });
	expect((await changedRefinement).ok()).toBeTruthy();
	await expect(stageNav.getByRole('button', { name: 'Preprocessing: ready', exact: true })).toBeVisible();
	await expect(stageNav.getByRole('button', { name: 'Segmentation: ready', exact: true })).toBeVisible();
	await stageButton('Preprocessing').click();
	await expect(page.getByRole('img', { name: /preprocessed/i })).toBeVisible();
	await stageButton('Segmentation').click();
	await expect(stageNav.getByRole('button', { name: 'Segmentation: ready', exact: true })).toBeVisible();
	expect(requests.filter((stage) => stage === 'preprocessing' || stage === 'segmentation')).toEqual(['preprocessing', 'segmentation']);
	await expect(page.getByRole('combobox', { name: 'Asset', exact: true })).toHaveCount(0);
	await capture(page, 'explorer-stage-cache-light-1440');
	await setTheme(page, 'dark');
	await page.setViewportSize({ width: 390, height: 820 });
	await expectNoHorizontalOverflow(page);
	await capture(page, 'explorer-stage-cache-dark-390');
});

test('scientific Review workbench Explorer v2 saves exact source/configuration state without durable previews', async ({ page }) => {
	test.setTimeout(90_000);
	await page.setViewportSize({ width: 1440, height: 900 });
	const pageErrors: Error[] = [];
	page.on('pageerror', (error) => pageErrors.push(error));
	await signIn(page);
	const login = await page.request.post('/api/auth/login', {
		data: { username: 'review-visual-admin', password: 'fixture-password', project_key: project },
	});
	expect(login.ok(), await login.text()).toBeTruthy();
	const headers = { Authorization: `Bearer ${(await login.json()).token}` };
	const video = await importAsset(page, 'preparation-video.avi');

	// Get a permitted fixture path from Import, then use an independent physical
	// copy so this Explorer source does not share another test's lifecycle.
	await page.getByRole('button', { name: 'Add raw sources', exact: true }).click();
	await page.getByRole('button', { name: 'import', exact: true }).click();
	const stillSource = page.getByRole('button', { name: 'Source standalone.png', exact: true });
	const stillPath = await stillSource.getAttribute('title');
	expect(stillPath).toBeTruthy();
	const copiedStill = join(dirname(stillPath!), `explorer-v2-${Date.now()}.png`);
	await copyFile(stillPath!, copiedStill);
	await appendFile(copiedStill, 'pelagia-explorer-v2-still');
	const still = await importAsset(page, 'standalone.png', copiedStill);
	const preset = await createExplorerPreset(page, headers);

	const nav = page.getByRole('navigation', { name: 'Workspace modes' });
	await expect(nav.getByRole('link')).toHaveCount(5);
	await expect(nav.getByRole('link', { name: 'Status', exact: true })).toBeVisible();
	await expect(nav.getByRole('link', { name: /^Explorer$/i })).toHaveCount(0);
	await nav.getByRole('link', { name: /^Process$/i }).click();
	await expect(page.getByRole('navigation', { name: 'Processing tools' }).getByRole('link', { name: 'Explorer', exact: true })).toBeVisible();
	const framesBefore = await page.request.get(`/api/assets/${video.asset_id}/frames?limit=2`, { headers });
	expect((await framesBefore.json()).frames).toHaveLength(0);
	const frameRequests: string[] = [];
	page.on('request', (request) => {
		if (request.url().includes(`/api/assets/${video.asset_id}/frames`)) frameRequests.push(request.url());
	});

	const sourceOne = page.waitForRequest((request) => (request.url().endsWith('/api/v2/explorer/source-preview') || (request.url().endsWith('/api/v2/explorer/processing-preview') && request.postDataJSON()?.target_stage === 'source')));
	await page.goto(`/projects/${project}/explorer?asset_id=${video.asset_id}&preset_revision_id=${preset.current_revision.id}`);
	await sourceOne;
	await expect(page.getByRole('heading', { name: 'Presets', exact: true })).toBeVisible();
	await expect(page.getByRole('combobox', { name: 'Asset', exact: true })).toBeVisible();
	await expect(page.locator('details.source-details')).toHaveCount(0);
	await expect(page.getByLabel('Find registered assets', { exact: true })).toHaveCount(0);
	await expect(page.getByRole('button', { name: /^Overview$/i })).toHaveCount(0);
	await expect(page.getByRole('button', { name: 'Inspector', exact: true })).toHaveCount(0);
	await expect(page.getByText('Preview state', { exact: true })).toHaveCount(0);
	await expect(page.getByLabel('Experiment name', { exact: true })).toHaveCount(0);
	await expect(page.getByRole('button', { name: 'Save experiment', exact: true })).toHaveCount(0);
	await expect(page.getByRole('img', { name: /source frame/i })).toBeVisible();
	await page.getByLabel('Source frame', { exact: true }).fill('2');
	const sourceTwo = page.waitForRequest((request) => (request.url().endsWith('/api/v2/explorer/source-preview') || (request.url().endsWith('/api/v2/explorer/processing-preview') && request.postDataJSON()?.target_stage === 'source')) && request.postDataJSON()?.frame_index === 1);
	await page.getByRole('button', { name: 'Load frame', exact: true }).click();
	expect(JSON.parse((await sourceTwo).postData() ?? '{}')).toMatchObject({ registered_asset_id: video.asset_id, frame_index: 1 });
	await expect(page.getByRole('img', { name: /source frame/i })).toHaveJSProperty('naturalWidth', 32);
	const framesAfter = await page.request.get(`/api/assets/${video.asset_id}/frames?limit=2`, { headers });
	expect((await framesAfter.json()).frames).toHaveLength(0);
	expect(frameRequests).toEqual([]);

	await page.getByRole('combobox', { name: 'Asset', exact: true }).selectOption(still.asset_id);
	await expect(page.getByRole('img', { name: /source frame/i })).toHaveJSProperty('naturalWidth', 480);

	// Valid correction limits must not look like missing inputs. Returning to
	// no correction must also clear inactive limits rather than trap the editor.
	await page.getByRole('button', { name: /^Preprocessing/ }).click();
	await page.getByLabel('Correction mode', { exact: true }).selectOption('flatfield_profile');
	await page.getByLabel('Minimum Field Value', { exact: true }).fill('20');
	await page.getByLabel('Maximum Field Value', { exact: true }).fill('255');
	await expect(page.getByText('A correction mode requires a minimum field value below.', { exact: true })).toHaveCount(0);
	await expect(page.getByText('A correction mode requires an explicit minimum field value.', { exact: true })).toHaveCount(0);
	const uncorrected = page.waitForResponse((response) => response.url().endsWith('/api/v2/explorer/processing-preview') && response.request().postDataJSON()?.target_stage === 'preprocessing' && response.request().postDataJSON()?.settings_draft?.preprocessing?.correction_mode === 'none');
	await page.getByLabel('Correction mode', { exact: true }).selectOption('none');
	expect((await uncorrected).ok()).toBeTruthy();
	await expect(page.getByText('No correction cannot include correction bounds.', { exact: true })).toHaveCount(0);

	// Live preview must react to real settings without a separate Preview click.
	await page.getByRole('button', { name: /^Segmentation/ }).click();
	const firstLivePreview = page.waitForResponse((response) => response.url().endsWith('/api/v2/explorer/processing-preview') && response.request().postDataJSON()?.target_stage === 'segmentation' && (response.request().postDataJSON()?.settings_draft ?? response.request().postDataJSON()?.settings)?.segmentation?.manual_threshold === 111);
	await page.getByLabel('Manual threshold', { exact: true }).fill('111');
	const liveResponse = await firstLivePreview;
	expect(liveResponse.ok(), await liveResponse.text()).toBeTruthy();
	const previewBody = liveResponse.request().postDataJSON();
	const liveResult = await liveResponse.json();
	expect(liveResult.reuse.source).toBe(true);
	expect(liveResult.warnings.map((warning: {field:string}) => warning.field).sort()).toEqual(['foreground_polarity', 'scan_mode']);
	expect(liveResult.source.source_foreground_polarity).toBe('dark');
	expect(liveResult.preview.effective_preprocessing.intensity_inverted).toBe(true);
	expect(previewBody).toMatchObject({ registered_asset_id: still.asset_id, frame_index: 0, preset_revision_id: preset.current_revision.id });
	expect((previewBody.settings_draft ?? previewBody.settings).segmentation.manual_threshold).toBe(111);
	await expect(page.locator('.image-warnings')).toContainText(liveResult.warnings[0].message);
	await expect(page.getByRole('navigation', { name: 'Processing stage' }).getByRole('button', { name: 'Preprocessing: ready', exact: true })).toBeVisible();
	await page.getByLabel('ROI Padding', { exact: true }).fill('');
	await expect(page.getByRole('button', { name: 'Preview now', exact: true })).toHaveCount(0);
	await page.getByRole('button', { name: /^Preprocessing/ }).click();
	await expect(page.getByRole('button', { name: 'Preview now', exact: true })).toHaveCount(0);
	await page.getByRole('button', { name: /^Segmentation/ }).click();
	await page.getByLabel('ROI Padding', { exact: true }).fill('0');
	// Primary source/preprocessed displays are originals, not a fabricated mask overlay.
	await page.getByRole('button', { name: /^Preprocessing/ }).click();
	await expect(page.locator('.scientific-viewer img.mask')).toHaveCount(0);
	await page.getByRole('button', { name: /^Segmentation/ }).click();
	await page.getByRole('combobox', { name: 'Preview product', exact: true }).selectOption('candidates');
	await expect(page.getByRole('img', { name: /^ROI 1$/ })).toBeVisible();
	await expect(page.getByRole('img', { name: /^Candidate mask 1$/ })).toBeVisible();
	await page.getByRole('button', { name: 'Inspect ROI 1', exact: true }).click();
	const roiViewer = page.getByRole('dialog', { name: 'Scientific image viewer for Candidate ROI 1', exact: true });
	await expect(roiViewer).toBeVisible();
	await expect(roiViewer.locator('img.mask')).toBeVisible();
	await roiViewer.getByRole('button', { name: '1:1', exact: true }).click();
	await roiViewer.getByRole('button', { name: 'Close viewer', exact: true }).click();
	await expect(page.getByRole('button', { name: 'Inspect ROI 1', exact: true })).toBeFocused();
	await page.getByRole('button', { name: /^ROI refinement/ }).click();
	await page.getByRole('combobox', { name: 'Preview product', exact: true }).selectOption('refinements');
	await expect(page.getByRole('img', { name: /^ROI 1$/ })).toBeVisible();

	// A locked baseline is cloned before editing; the diff remains inspectable.
	await page.getByRole('button', { name: 'Lock', exact: true }).first().click();
	await page.getByRole('button', { name: 'Clone', exact: true }).first().click();
	await page.getByRole('button', { name: /^Segmentation/ }).click();
	const clonePreview = page.waitForResponse((response) => response.url().endsWith('/api/v2/explorer/processing-preview') && response.request().postDataJSON()?.settings_draft?.segmentation?.min_area === 2);
	await page.getByLabel('Min Area', { exact: true }).fill('2');
	await page.getByLabel('Min Area', { exact: true }).press('Tab');
	await clonePreview;
	let matrixRuns = 0;
	const countMatrixRun = (request: { url(): string }) => { if (request.url().endsWith('/api/v2/explorer/processing-preview')) matrixRuns += 1; };
	page.on('request', countMatrixRun);
	await page.getByRole('button', { name: /^Compare$/i }).click();
	await expect(page.getByRole('region', { name: 'Configuration comparison', exact: true })).toBeVisible();
	await page.getByRole('button', { name: /^Develop$/i }).click();
	await expect(page.getByLabel('Manual threshold', { exact: true })).toHaveValue('111');
	expect(matrixRuns).toBe(0);
	page.off('request', countMatrixRun);
	const reopenedPreview = page.waitForResponse((response) => response.url().endsWith('/api/v2/explorer/processing-preview') && response.request().postDataJSON()?.target_stage === 'segmentation' && response.request().postDataJSON()?.settings_draft?.segmentation?.manual_threshold === 110);
	await page.getByLabel('Manual threshold', { exact: true }).fill('110');
	await reopenedPreview;

	await expect(page.getByRole('button', { name: 'Preview now', exact: true })).toHaveCount(0);
	await page.getByRole('button', { name: /^ROI refinement/ }).click();
	await page.getByRole('button', { name: 'Disable stage', exact: true }).click();
	await page.getByRole('dialog', { name: 'Confirm action' }).getByRole('button', { name: 'Continue', exact: true }).click();
	await expect(page.getByRole('button', { name: 'Enable stage', exact: true })).toBeVisible();
	await expect(page.getByRole('button', { name: 'Preview now', exact: true })).toHaveCount(0);
	const disabledStageRequest = await page.waitForRequest((request) => request.url().endsWith('/api/v2/explorer/processing-preview'), { timeout: 600 }).then(() => true, () => false);
	expect(disabledStageRequest).toBe(false);
	await page.getByRole('button', { name: /^Segmentation/ }).click();
	await page.setViewportSize({ width: 1440, height: 900 });
	await setTheme(page, 'light');
	const configurationBounds = await page.getByRole('region', { name: 'Explorer presets' }).evaluate((element) => {
		const bounds = element.getBoundingClientRect();
		return [...element.querySelectorAll('button')].map((button) => ({ left: button.getBoundingClientRect().left, right: button.getBoundingClientRect().right, min: bounds.left, max: bounds.right }));
	});
	for (const bounds of configurationBounds) {
		expect(bounds.left).toBeGreaterThanOrEqual(bounds.min);
		expect(bounds.right).toBeLessThanOrEqual(bounds.max + 1);
	}
	await capture(page, 'explorer-v2-light-1440');
	await page.setViewportSize({ width: 1280, height: 800 });
	await setTheme(page, 'dark');
	await capture(page, 'explorer-v2-dark-1280');
	await page.setViewportSize({ width: 390, height: 820 });
	await expectNoHorizontalOverflow(page);
	for (const control of [page.getByRole('combobox', { name: 'Preview product', exact: true })]) {
		const bounds = await control.boundingBox();
		expect(bounds).not.toBeNull();
		expect(bounds!.x).toBeGreaterThanOrEqual(0);
		expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(390);
	}
	await capture(page, 'explorer-v2-dark-390');
	expect(pageErrors.map((error) => error.message)).toEqual([]);

	// Ensure the still can reopen without a materialized frame or processing run.
	await page.goto(`/projects/${project}/explorer?asset_id=${still.asset_id}&preset_revision_id=${preset.current_revision.id}`);
	await page.getByRole('button', { name: /^Source[: ]/ }).click();
	await expect(page.getByRole('img', { name: /source frame/i })).toHaveJSProperty('naturalWidth', 480);
	const stillFrames = await page.request.get(`/api/assets/${still.asset_id}/frames?limit=1`, { headers });
	expect((await stillFrames.json()).frames).toHaveLength(0);
});


test('scientific Review workbench preprocesses 2048 video frames using centered correction windows', async ({ page }) => {
	test.setTimeout(120_000);
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	await page.getByRole('navigation', { name: 'Workspace modes' }).getByRole('link', { name: /^Import$/i }).click();
	await page.getByRole('button', { name: 'Add raw sources', exact: true }).click();
	await page.getByRole('button', { name: 'import', exact: true }).click();
	const fixturePath = await page.getByRole('button', { name: 'Source correction-window.avi', exact: true }).getAttribute('title');
	expect(fixturePath).toBeTruthy();
	const correctionPath = join(dirname(fixturePath!), `explorer-window-${Date.now()}.avi`);
	await copyFile(fixturePath!, correctionPath);
	const asset = await importAsset(page, 'correction-window.avi', correctionPath);
	await page.getByRole('navigation', { name: 'Workspace modes' }).getByRole('link', { name: /^Process$/i }).click();
	await page.getByRole('navigation', { name: 'Processing tools' }).getByRole('link', { name: 'Explorer', exact: true }).click();
	await expect(page.getByRole('link', { name: 'Return to Processing presets' })).toHaveText('Pelagia Explorer');
	await expect(page.getByLabel('Active project', { exact: true })).toHaveCount(0);
	await expect(page.getByLabel('Application status', { exact: true })).toHaveCount(0);
	await page.getByRole('combobox', { name: 'Asset', exact: true }).selectOption(asset.asset_id);
	await expect(page.getByRole('img', { name: /source frame/i })).toHaveJSProperty('naturalWidth', 2048);
	await page.getByRole('button', { name: /^Preprocessing/ }).click();
	await page.getByLabel('Correction mode', { exact: true }).selectOption('mean_background');
	await expect(page.getByLabel('Minimum Field Value', { exact: true })).toHaveValue('0');
	await expect(page.getByLabel('Maximum Field Value', { exact: true })).toHaveValue('255');
	await page.getByLabel('Minimum Field Value', { exact: true }).fill('20');
	const responseFor = (method: string, frame: number, window: number) => page.waitForResponse((response) => {
		if (!response.url().endsWith('/api/v2/explorer/processing-preview')) return false;
		const body = response.request().postDataJSON();
		return body.frame_index === frame && body.correction_input?.method === method && body.correction_input?.window_size === window;
	});
	const backgroundResponse = responseFor('mean_background', 0, 3);
	await page.getByRole('spinbutton', { name: 'Correction window', exact: true }).fill('3');
	const background = await backgroundResponse;
	expect(background.ok(), await background.text()).toBeTruthy();
	const backgroundPreview = await background.json();
	expect(backgroundPreview.preview.effective_preprocessing.correction_kind).toBe('background');
	expect(backgroundPreview.provenance.correction_input.support_frames.map((item: { frame_index: number }) => item.frame_index)).toEqual([0, 1, 2]);
	await expect(page.getByRole('img', { name: /^Preprocessed$/i })).toHaveJSProperty('naturalWidth', 2048);
	await expect(page.getByRole('button', { name: 'Use current frame', exact: true })).toHaveCount(0);
	await expect(page.getByRole('button', { name: 'Use sample frames', exact: true })).toHaveCount(0);
	await expect(page.getByLabel('Flatfield direction', { exact: true })).toHaveCount(0);

	const centeredResponse = responseFor('mean_background', 1, 3);
	await page.getByRole('button', { name: /^Source:/ }).click();
	await page.getByRole('button', { name: 'Next frame', exact: true }).click();
	await page.getByRole('button', { name: /^Preprocessing:/ }).click();
	const centered = await centeredResponse;
	expect(centered.ok(), await centered.text()).toBeTruthy();
	expect((await centered.json()).provenance.correction_input.support_frames.map((item: { frame_index: number }) => item.frame_index)).toEqual([0, 1, 2]);
	const fullFirstWindow = responseFor('mean_background', 1, 5);
	await page.getByRole('spinbutton', { name: 'Correction window', exact: true }).fill('5');
	const fullWindow = await fullFirstWindow;
	expect(fullWindow.ok(), await fullWindow.text()).toBeTruthy();
	expect((await fullWindow.json()).provenance.correction_input.support_frames.map((item: { frame_index: number }) => item.frame_index)).toEqual([0, 1, 2, 3, 4]);
	const restoredThree = responseFor('mean_background', 1, 3);
	await page.getByRole('spinbutton', { name: 'Correction window', exact: true }).fill('3');
	expect((await restoredThree).ok()).toBeTruthy();
	const profileResponse = responseFor('flatfield_profile', 1, 3);
	await page.getByLabel('Correction mode', { exact: true }).selectOption('flatfield_profile');
	const profile = await profileResponse;
	expect(profile.ok(), await profile.text()).toBeTruthy();
	const profilePayload = await profile.json();
	expect(profilePayload.preview.effective_preprocessing.correction_kind).toBe('flatfield_profile');
	expect(profilePayload.warnings.filter((warning: { code: string }) => warning.code === 'correction_applicability')).toHaveLength(1);
	const windowName = page.getByRole('textbox', { name: 'Preset name for Configuration A', exact: true });
	await windowName.fill('GUI window recipe');
	await windowName.press('Tab');
	const presetResponse = page.waitForResponse((response) => response.url().endsWith('/api/v2/presets') && response.request().method() === 'POST');
	await page.getByRole('button', { name: 'Save preset', exact: true }).click();
	const preset = await presetResponse;
	expect(preset.ok(), await preset.text()).toBeTruthy();
	expect((await preset.json()).current_revision.settings.preprocessing.correction_window_size).toBe(3);
	// Saving locks the active configuration; unlock only to continue this
	// correction-window interaction test.
	await page.getByRole('button', { name: 'Unlock', exact: true }).click();
	const singleResponse = responseFor('flatfield_profile', 1, 1);
	await page.getByRole('spinbutton', { name: 'Correction window', exact: true }).fill('1');
	const single = await singleResponse;
	expect(single.ok(), await single.text()).toBeTruthy();
	expect((await single.json()).provenance.correction_input.support_frames.map((item: { frame_index: number }) => item.frame_index)).toEqual([1]);
	await page.getByRole('spinbutton', { name: 'Correction window', exact: true }).fill('0');
	await expect(page.getByText('Correction window must be a whole number of at least 1.', { exact: true })).toBeVisible();
	await expect(page.getByRole('button', { name: 'Preview now', exact: true })).toHaveCount(0);
	const restoredWindow = responseFor('flatfield_profile', 1, 3);
	await page.getByRole('spinbutton', { name: 'Correction window', exact: true }).fill('3');
	expect((await restoredWindow).ok()).toBeTruthy();
	await capture(page, 'explorer-window-light-1440');
	await page.setViewportSize({ width: 1280, height: 800 });
	await setTheme(page, 'dark');
	await capture(page, 'explorer-window-dark-1280');
	await page.setViewportSize({ width: 390, height: 820 });
	await expectNoHorizontalOverflow(page);
	await expectWorkbenchViewportFit(page);
	await capture(page, 'explorer-window-dark-390');
});

test('scientific Review workbench switches segmentation views and edits an ordered augmentation stack', async ({ page }) => {
	test.setTimeout(120_000);
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	await page.getByRole('navigation', { name: 'Workspace modes' }).getByRole('link', { name: /^Import$/i }).click();
	await page.getByRole('button', { name: 'Add raw sources', exact: true }).click();
	await page.getByRole('button', { name: 'import', exact: true }).click();
	const fixturePath = await page.getByRole('button', { name: 'Source standalone.png', exact: true }).getAttribute('title');
	expect(fixturePath).toBeTruthy();
	const path = join(dirname(fixturePath!), `explorer-segmentation-${Date.now()}.png`);
	await copyFile(fixturePath!, path);
	const asset = await importAsset(page, 'standalone.png', path);
	await page.getByRole('navigation', { name: 'Workspace modes' }).getByRole('link', { name: /^Process$/i }).click();
	await page.getByRole('navigation', { name: 'Processing tools' }).getByRole('link', { name: 'Explorer', exact: true }).click();
	await page.getByRole('combobox', { name: 'Asset', exact: true }).selectOption(asset.asset_id);
	await expect(page.getByRole('img', { name: /source frame/i })).toHaveJSProperty('naturalWidth', 480);
	await page.getByRole('button', { name: /^Preprocessing/ }).click();
	await page.getByLabel('Correction mode', { exact: true }).selectOption('none');
	await page.getByRole('checkbox', { name: 'Crop', exact: true }).check();
	for (const [name, value] of [['Crop X', '12'], ['Crop Y', '8'], ['Crop Width', '420'], ['Crop Height', '280']]) await page.getByRole('spinbutton', { name, exact: true }).fill(value);
	await page.getByRole('button', { name: /^Segmentation/ }).click();
	await page.getByRole('combobox', { name: 'Threshold Method', exact: true }).selectOption('manual');
	const segmentationResponse = page.waitForResponse((response) => response.url().endsWith('/api/v2/explorer/processing-preview') && response.request().postDataJSON()?.target_product === 'segmentation_frame' && response.request().postDataJSON()?.settings_draft?.segmentation?.manual_threshold === 111);
	await page.getByRole('spinbutton', { name: /^Manual threshold$/i }).fill('111');
	const response = await segmentationResponse;
	expect(response.ok(), await response.text()).toBeTruthy();
	const accepted = await response.json();
	expect(accepted.preview.candidates.length).toBeGreaterThan(0);
	const viewer = page.locator('.scientific-viewer.embedded');
	await expect(viewer.getByRole('img', { name: 'Segmentation · bounding boxes', exact: true })).toHaveJSProperty('naturalWidth', 420);
	await expect(viewer.locator('svg.overlay rect')).toHaveCount(accepted.preview.candidates.length * 2);
	const paddedIndex = accepted.preview.candidates.findIndex(({ bbox, crop_bbox }: { bbox: { w: number; h: number }; crop_bbox: { w: number; h: number } }) => crop_bbox.w > bbox.w && crop_bbox.h > bbox.h);
	expect(paddedIndex).toBeGreaterThanOrEqual(0);
	const { bbox: firstBox, crop_bbox: firstCrop } = accepted.preview.candidates[paddedIndex];
	const cropOutline = viewer.locator('svg.overlay rect').nth(paddedIndex);
	const detectionOutline = viewer.locator('svg.overlay rect').nth(accepted.preview.candidates.length + paddedIndex);
	for (const [outline, box, color] of [[cropOutline, firstCrop, 'rgb(179, 143, 0)'], [detectionOutline, firstBox, 'rgb(255, 0, 0)']] as const) {
		await expect(outline).toHaveAttribute('x', String(box.x - 12));
		await expect(outline).toHaveAttribute('y', String(box.y - 8));
		await expect(outline).toHaveAttribute('width', String(box.w));
		await expect(outline).toHaveAttribute('height', String(box.h));
		await expect(outline).toHaveCSS('stroke', color);
		await expect(outline).toHaveCSS('stroke-dasharray', 'none');
	}
	await expect(page.getByLabel('Segmentation outlines', { exact: true })).toHaveText('DetectionCrop including padding');
	await capture(page, 'explorer-segmentation-outlines-light-1440');
	const augmentation = page.getByRole('region', { name: 'Mask augmentation stack', exact: true });
	await expect(augmentation.getByText('No augmentation layers are configured.', { exact: true })).toBeVisible();
	await expect(augmentation.getByRole('button', { name: 'Add layer', exact: true })).toBeDisabled();
	await expect(page.getByLabel('Dilate Kernel Width', { exact: true })).toHaveCount(0);

	let scienceRequests = 0;
	page.on('request', (request) => { if (request.url().endsWith('/api/v2/explorer/processing-preview')) scienceRequests++; });
	const product = page.getByRole('combobox', { name: 'Preview product', exact: true });
	await product.selectOption('threshold_mask');
	await expect(viewer.getByRole('img', { name: 'Threshold · binary', exact: true })).toBeVisible();
	await expect(viewer.locator('img.mask, svg.overlay rect')).toHaveCount(0);
	await capture(page, 'explorer-segmentation-binary-light-1440');
	await product.selectOption('threshold_overlay');
	await expect(viewer.getByRole('img', { name: 'Threshold · red overlay', exact: true })).toBeVisible();
	await expect(viewer.locator('img.mask')).toBeVisible();
	const redPixels = await viewer.locator('img.mask').evaluate((node) => {
		const image = node as HTMLImageElement;
		const canvas = document.createElement('canvas'); canvas.width = image.naturalWidth; canvas.height = image.naturalHeight;
		const context = canvas.getContext('2d')!; context.drawImage(image, 0, 0);
		const pixels = context.getImageData(0, 0, canvas.width, canvas.height).data;
		let foreground = 0, transparent = 0, nonRed = 0;
		for (let i = 0; i < pixels.length; i += 4) { if (!pixels[i + 3]) transparent++; else { foreground++; if (pixels[i] !== 255 || pixels[i + 1] !== 0 || pixels[i + 2] !== 0) nonRed++; } }
		return { foreground, transparent, nonRed };
	});
	expect(redPixels.foreground).toBeGreaterThan(0); expect(redPixels.transparent).toBeGreaterThan(0); expect(redPixels.nonRed).toBe(0);
	await expect(viewer.locator('img.mask')).toHaveCSS('opacity', '0.42');
	await product.selectOption('segmentation');
	await expect(viewer.locator('svg.overlay rect')).toHaveCount(accepted.preview.candidates.length * 2);
	await page.waitForTimeout(500); // Observe the automatic preview debounce as well as immediate rendering.
	expect(scienceRequests).toBe(0);
	// Display changes must also preserve useful work while its result is pending.
	let releaseRequest!: () => void;
	let markStarted!: () => void;
	const held = new Promise<void>((resolve) => { releaseRequest = resolve; });
	const started = new Promise<void>((resolve) => { markStarted = resolve; });
	let heldCount = 0;
	const holdSegmentation = async (route: Route) => {
		if (route.request().postDataJSON()?.settings_draft?.segmentation?.manual_threshold === 112) {
			heldCount++; markStarted();
			if (heldCount === 1) await held;
		}
		await route.continue().catch(() => undefined);
	};
	await page.route('**/api/v2/explorer/processing-preview', holdSegmentation);
	const resumedPreview = page.waitForResponse((candidate) => candidate.url().endsWith('/api/v2/explorer/processing-preview') && candidate.request().postDataJSON()?.settings_draft?.segmentation?.manual_threshold === 112);
	await page.getByRole('spinbutton', { name: /^Manual threshold$/i }).fill('112');
	await started;
	await product.selectOption('threshold_overlay');
	await page.waitForTimeout(500);
	expect(heldCount).toBe(1);
	await expect(page.getByRole('button', { name: 'Cancel preview', exact: true })).toBeVisible();
	releaseRequest();
	expect((await resumedPreview).ok()).toBeTruthy();
	await page.unroute('**/api/v2/explorer/processing-preview', holdSegmentation);
	await product.selectOption('segmentation');

	type Layer = { id: string; operation: string; enabled: boolean; parameters: Record<string, unknown> };
	const layerResponse = (predicate: (layers: Layer[]) => boolean) => page.waitForResponse((candidate) => candidate.url().endsWith('/api/v2/explorer/processing-preview') && predicate(candidate.request().postDataJSON()?.settings_draft?.segmentation?.mask_augmentation_layers ?? []));
	await augmentation.getByRole('combobox', { name: 'Augmentation operation', exact: true }).selectOption('dilate');
	const added = layerResponse((layers) => layers.length === 1 && layers[0].operation === 'dilate');
	await augmentation.getByRole('button', { name: 'Add layer', exact: true }).click();
	expect((await added).ok()).toBeTruthy();
	await augmentation.getByRole('button', { name: 'Edit dilate layer parameters', exact: true }).first().click();
	const layerDialog = page.getByRole('dialog', { name: 'Augmentation layer parameters', exact: true });
	await expect(layerDialog).toBeVisible();
	const changed = layerResponse((layers) => layers.length === 1 && layers[0].parameters.iterations === 2);
	await layerDialog.getByRole('spinbutton', { name: 'Iterations', exact: true }).fill('2');
	expect((await changed).ok()).toBeTruthy();
	await page.keyboard.press('Escape');
	await expect(layerDialog).not.toBeVisible();
	const repeated = layerResponse((layers) => layers.length === 2);
	await augmentation.getByRole('button', { name: 'Add layer', exact: true }).click();
	expect((await repeated).ok()).toBeTruthy();
	const rows = augmentation.getByRole('list', { name: 'Configured augmentation layers' }).getByRole('listitem');
	const disabled = layerResponse((layers) => layers.length === 2 && layers[0].enabled === false);
	await rows.nth(0).getByRole('checkbox').uncheck();
	expect((await disabled).ok()).toBeTruthy();
	const reordered = layerResponse((layers) => layers.length === 2 && layers[0].enabled === true && layers[1].parameters.iterations === 2);
	await rows.nth(1).getByRole('button', { name: /^Reorder dilate layer/ }).dragTo(rows.nth(0));
	expect((await reordered).ok()).toBeTruthy();
	const removed = layerResponse((layers) => layers.length === 1 && layers[0].parameters.iterations === 1);
	await rows.nth(1).getByRole('button', { name: 'Remove dilate layer', exact: true }).click();
	const augmentedResponse = await removed;
	expect(augmentedResponse.ok()).toBeTruthy();
	const augmentedResult = await augmentedResponse.json();
	const thresholdImage = augmentedResult.preview.stages.find((stage: { id: string }) => stage.id === 'threshold_mask').image_data_url;
	const augmentedImage = augmentedResult.preview.stages.find((stage: { id: string }) => stage.id === 'augmented_mask').image_data_url;
	expect(augmentedImage).not.toBe(thresholdImage);
	await expect(rows).toHaveCount(1);
	await product.selectOption('augmented_mask');
	const binaryImage = viewer.getByRole('img', { name: 'Augmented mask · binary', exact: true });
	await expect(binaryImage).toBeVisible();
	await expect(binaryImage).toHaveCSS('filter', 'none');
	const binaryPixels = await binaryImage.getAttribute('src');
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('button', { name: 'Preferences', exact: true }).click();
	await expect(page.getByRole('dialog', { name: 'Preferences' }).getByRole('checkbox', { name: /^Invert images/ })).toBeChecked();
	await page.getByRole('button', { name: 'Close preferences', exact: true }).click();
	await expect(binaryImage).toHaveCSS('filter', 'none');
	await expect(binaryImage).toHaveAttribute('src', binaryPixels!);
	// Display inversion is a derived-image preference. The immutable source
	// frame must remain unfiltered even when that preference is enabled.
	await page.getByRole('button', { name: /^Source/ }).click();
	await expect(page.getByRole('img', { name: /source frame/i })).toHaveCSS('filter', 'none');
	await page.getByRole('button', { name: /^Segmentation/ }).click();
	await product.selectOption('threshold_mask');
	await expect(viewer.getByRole('img', { name: 'Threshold · binary', exact: true })).toHaveCSS('filter', 'none');
	await product.selectOption('segmentation');
	await expect(viewer.getByRole('img', { name: 'Segmentation · bounding boxes', exact: true })).toHaveCSS('filter', 'invert(1)');
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('button', { name: 'Preferences', exact: true }).click();
	await page.getByRole('dialog', { name: 'Preferences' }).getByRole('checkbox', { name: /^Invert images/ }).uncheck();
	await page.getByRole('button', { name: 'Close preferences', exact: true }).click();
	const savedLayers = await page.evaluate(() => {
		const key = Object.keys(sessionStorage).find((item) => item.startsWith('pelagia.explorer.v2:'))!;
		return JSON.parse(sessionStorage.getItem(key)!).definition.configurations[0].settings.segmentation.mask_augmentation_layers;
	});
	expect(savedLayers).toHaveLength(1);
	const augmentationName = page.getByRole('textbox', { name: 'Preset name for Configuration A', exact: true });
	await augmentationName.fill('GUI augmentation recipe');
	await augmentationName.press('Tab');
	const presetSaved = page.waitForResponse((candidate) => candidate.url().endsWith('/api/v2/presets') && candidate.request().method() === 'POST');
	await page.getByRole('button', { name: 'Save preset', exact: true }).click();
	const presetResult = await presetSaved;
	expect(presetResult.ok(), await presetResult.text()).toBeTruthy();
	expect((await presetResult.json()).current_revision.settings.segmentation.mask_augmentation_layers).toEqual(savedLayers);
	await page.getByRole('button', { name: 'Unlock', exact: true }).click();
	await expect(rows).toHaveCount(1);
	await product.selectOption('threshold_overlay');
	await expect(viewer.locator('img.mask')).toBeVisible();
	await capture(page, 'explorer-segmentation-overlay-light-1440');
	await page.setViewportSize({ width: 1280, height: 800 }); await setTheme(page, 'dark');
	await product.selectOption('segmentation');
	await capture(page, 'explorer-segmentation-boxes-dark-1280');
	await augmentation.getByRole('button', { name: 'Edit dilate layer parameters', exact: true }).first().click();
	await expect(layerDialog).toBeVisible();
	await capture(page, 'explorer-augmentation-layer-dark-1280');
	await page.keyboard.press('Escape');
	await page.setViewportSize({ width: 390, height: 820 });
	await expectNoHorizontalOverflow(page); await capture(page, 'explorer-segmentation-dark-390');

	// Older browser drafts could retain flat morphology defaults after the
	// layer editor was introduced. Restoring one must retain the explicit stack.
	await page.setViewportSize({ width: 1440, height: 900 }); await setTheme(page, 'light');
	const legacyKeys = ['mask_augmentation_enabled', 'mask_augmentation_steps', 'dilate_kernel_w', 'dilate_kernel_h', 'dilate_iterations', 'erode_kernel_w', 'erode_kernel_h', 'erode_iterations', 'open_kernel_w', 'open_kernel_h', 'open_iterations', 'close_kernel_w', 'close_kernel_h', 'close_iterations', 'fill_holes', 'remove_small_components', 'min_component_area', 'clear_border'];
	const sessionKey = await page.evaluate(() => {
		const key = Object.keys(sessionStorage).find((key) => key.startsWith('pelagia.explorer.v2:'))!;
		const state = JSON.parse(sessionStorage.getItem(key)!);
		Object.assign(state.definition.configurations[0].settings.segmentation, {
			mask_augmentation_enabled: true, mask_augmentation_steps: ['erode'],
			dilate_kernel_w: 99, dilate_kernel_h: 99, dilate_iterations: 9,
			erode_kernel_w: 9, erode_kernel_h: 9, erode_iterations: 2,
			open_kernel_w: 3, open_kernel_h: 3, open_iterations: 1,
			close_kernel_w: 3, close_kernel_h: 3, close_iterations: 1,
			fill_holes: true, remove_small_components: false, min_component_area: 0, clear_border: false,
		});
		sessionStorage.setItem(key, JSON.stringify(state)); return key;
	});
	const restoredPreview = page.waitForResponse((response) => response.url().endsWith('/api/v2/explorer/processing-preview') && response.request().postDataJSON()?.target_stage === 'segmentation');
	await page.reload();
	const restored = await restoredPreview; expect(restored.ok(), await restored.text()).toBeTruthy();
	const restoredSettings = restored.request().postDataJSON().settings_draft.segmentation;
	await expect(viewer.getByRole('img', { name: 'Segmentation · bounding boxes', exact: true })).toHaveCSS('filter', 'none');
	for (const key of legacyKeys) expect(restoredSettings).not.toHaveProperty(key);
	expect(restoredSettings.mask_augmentation_layers).toEqual(savedLayers);
	await expect(rows).toHaveCount(1);

	// A saved source identity can legitimately differ after acquisition facts
	// change. Recovery must keep the prior binding until it succeeds.
	const frozenInput = await page.evaluate((key) => {
		const state = JSON.parse(sessionStorage.getItem(key)!);
		state.definition.focused_input.source_revision.stat.mtime_ns = '0';
		sessionStorage.setItem(key, JSON.stringify(state)); return state.definition.focused_input;
	}, sessionKey);
	await page.reload();
	const recovery = page.getByRole('alert', { name: 'Source preview requires attention' });
	await expect(recovery).toContainText('registered source revision differs');
	await expect(page.getByRole('button', { name: 'Preview now', exact: true })).toHaveCount(0);
	await capture(page, 'explorer-source-binding-recovery-light-1440');
	let failRefresh = true;
	await page.route('**/api/v2/explorer/processing-preview', async (route) => {
		const body = route.request().postDataJSON();
		if (failRefresh && body.target_stage === 'source' && !body.expected_source_revision) {
			failRefresh = false; await route.fulfill({ status: 503, json: { detail: 'Temporary source read failure' } }); return;
		}
		await route.continue();
	});
	await recovery.getByRole('button', { name: 'Refresh input binding', exact: true }).click();
	await expect(recovery).toContainText('Temporary source read failure');
	expect(await page.evaluate((key) => JSON.parse(sessionStorage.getItem(key)!).definition.focused_input, sessionKey)).toEqual(frozenInput);
	const reboundPreview = page.waitForResponse((response) => response.url().endsWith('/api/v2/explorer/processing-preview') && response.request().postDataJSON()?.target_stage === 'segmentation' && response.ok());
	await recovery.getByRole('button', { name: 'Refresh input binding', exact: true }).click();
	await expect(recovery).toHaveCount(0);
	expect((await reboundPreview).ok()).toBeTruthy();
	const afterRefresh = await page.evaluate((key) => JSON.parse(sessionStorage.getItem(key)!).definition, sessionKey);
	expect(afterRefresh.focused_input.source_revision.stat.mtime_ns).not.toBe('0');
	await expect(page.getByRole('alert')).toHaveCount(0);
});

test('scientific Review workbench corrects frozen acquisition facts without rewriting history', async ({ page }) => {
	test.skip(!process.env.PELAGIA_REVIEW_CONTEXT_CORRECTION_ASSET, 'Run with PELAGIA_REVIEW_CONTEXT_CORRECTION=1 to seed the retained-history fixture.');
	test.setTimeout(90_000);
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	await page.getByRole('navigation', { name: 'Workspace modes' }).getByRole('link', { name: /^Import$/i }).click();
	const filename = 'polarity-correction-light-field.png';
	const row = page.getByRole('table', { name: 'Registered assets' }).getByRole('row').filter({ has: page.getByRole('button', { name: filename, exact: true }) });
	await row.getByRole('button', { name: 'Select ' + filename, exact: true }).click();
	await row.getByRole('button', { name: 'Edit', exact: true }).click();
	const dialog = page.getByRole('dialog', { name: 'Edit registration', exact: true });
	await expect(dialog.getByLabel('Source polarity', { exact: true })).toBeDisabled();
	await expect(dialog.getByLabel('Source polarity', { exact: true })).toHaveValue('bright');
	await dialog.getByRole('button', { name: 'Correct acquisition facts', exact: true }).click();
	const correction = page.getByRole('dialog', { name: 'Correct acquisition facts', exact: true });
	await correction.getByLabel('Source polarity', { exact: true }).selectOption('dark');
	await expect(correction.getByLabel('Collections', { exact: true })).toBeDisabled();
	await correction.getByLabel('Acquisition correction reason', { exact: true }).fill('Light-field specimen was registered as dark-field. Preserve the retained raw frame.');
	await capture(page, 'import-acquisition-correction-light-1440');
	const correctedResponse = page.waitForResponse((response) => response.url().includes('/registration/context-correction') && response.request().method() === 'POST');
	await correction.getByRole('button', { name: 'Create corrected registration', exact: true }).click();
	const corrected = await correctedResponse;
	expect(corrected.ok(), await corrected.text()).toBeTruthy();
	const saved = await corrected.json();
	expect(saved.archived_asset_id).toBe(process.env.PELAGIA_REVIEW_CONTEXT_CORRECTION_ASSET);
	expect(saved.replacement_asset_id).not.toBe(saved.archived_asset_id);
	expect(saved.previous_context.source_foreground_polarity).toBe('bright');
	expect(saved.corrected_context.source_foreground_polarity).toBe('dark');
	await expect(correction).not.toBeVisible();
	await expect(page.getByRole('button', { name: 'Select ' + filename, exact: true })).toHaveAttribute('aria-pressed', 'true');
	const openExplorer = page.getByRole('link', { name: 'Open in Explorer', exact: true });
	await expect(openExplorer).toHaveAttribute('href', `/projects/${project}/explorer?asset_id=${saved.replacement_asset_id}`);
	await openExplorer.click();
	await expect(page.getByRole('img', { name: /source frame/i })).toHaveJSProperty('naturalWidth', 96);
	await page.getByRole('button', { name: /^Preprocessing/ }).click();
	const normalizedResponse = page.waitForResponse((response) => response.url().endsWith('/api/v2/explorer/processing-preview') && response.request().postDataJSON()?.settings_draft?.preprocessing?.correction_mode === 'none');
	await page.getByLabel('Correction mode', { exact: true }).selectOption('none');
	const normalized = await normalizedResponse; expect(normalized.ok(), await normalized.text()).toBeTruthy();
	const pixels = await normalized.json();
	expect(pixels.source.source_foreground_polarity).toBe('dark');
	expect(pixels.preview.effective_preprocessing.intensity_inverted).toBe(true);
	await expect(page.getByText('Light-field: inversion follows correction, before thresholding.', { exact: true })).toBeVisible();
	await expect(page.getByRole('checkbox', { name: /Invert intensity when source polarity is unknown/ })).toHaveCount(0);
	await page.getByRole('link', { name: /Back to Process/ }).click();
	await page.getByRole('navigation', { name: 'Workspace modes' }).getByRole('link', { name: /^Import$/i }).click();
	await page.getByLabel('Show archived assets', { exact: true }).check();
	const archived = page.getByRole('table', { name: 'Registered assets' }).getByRole('row').filter({ has: page.getByRole('button', { name: filename, exact: true }) });
	await archived.getByRole('button', { name: filename, exact: true }).click();
	await expect(page.getByText(/superseded to preserve history and cannot be restored/)).toBeVisible();
	await expect(page.getByRole('button', { name: /^Restore(?: asset)?$/, exact: true })).toHaveCount(0);
});

test('Explorer ROI refinement overlays retain a single scientific image and recorded lineage evidence', async ({ page }) => {
	test.setTimeout(90_000);
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	await page.getByRole('navigation', { name: 'Workspace modes' }).getByRole('link', { name: /^Import$/i }).click();
	await page.getByRole('button', { name: 'Add raw sources', exact: true }).click();
	await page.getByRole('button', { name: 'import', exact: true }).click();
	const fixturePath = await page.getByRole('button', { name: 'Source standalone.png', exact: true }).getAttribute('title');
	expect(fixturePath).toBeTruthy();
	const path = join(dirname(fixturePath!), `explorer-roi-overlay-${Date.now()}.png`);
	await copyFile(fixturePath!, path);
	const asset = await importAsset(page, 'standalone.png', path);
	await page.getByRole('navigation', { name: 'Workspace modes' }).getByRole('link', { name: /^Process$/i }).click();
	await page.getByRole('navigation', { name: 'Processing tools' }).getByRole('link', { name: 'Explorer', exact: true }).click();
	await page.getByRole('combobox', { name: 'Asset', exact: true }).selectOption(asset.asset_id);
	await expect(page.getByRole('img', { name: /source frame/i })).toBeVisible();
	await page.getByRole('button', { name: /^Preprocessing/ }).click();
	await page.getByLabel('Correction mode', { exact: true }).selectOption('none');
	await page.getByRole('button', { name: /^ROI refinement/ }).click();
	const refinementMethod = page.getByRole('combobox', { name: 'Refinement Method', exact: true });
	await expect(refinementMethod).toHaveValue('heuristic_v2b');
	await expect(refinementMethod.locator('option:checked')).toHaveText('Heuristic v2b (optimized)');
	await page.getByRole('button', { name: 'ROI refinement help', exact: true }).click();
	const help = page.getByRole('dialog', { name: 'Choose an ROI refinement method', exact: true });
	await expect(help).toBeVisible();
	await help.getByRole('button', { name: 'Close help', exact: true }).click();
	await expect(page.getByText(/Parameters for other refinement methods/)).toHaveCount(0);
	const realRefinement = page.waitForResponse((response) => response.url().endsWith('/api/v2/explorer/processing-preview') && response.request().postDataJSON()?.target_stage === 'roi_refinement' && response.request().postDataJSON()?.settings_draft?.roi_refinement?.method === 'heuristic_v2');
	await refinementMethod.selectOption('heuristic_v2');
	await expect(refinementMethod.locator('option:checked')).toHaveText('Heuristic v2 (historical)');
	const realResponse = await realRefinement;
	expect(realResponse.ok(), await realResponse.text()).toBeTruthy();
	const real = await realResponse.json();
	expect(real.preview.refinements.length).toBeGreaterThan(0);
	const measuredRefinement = real.preview.refinements[0];
	expect(measuredRefinement.roi_data_url).toBeTruthy();
	expect(measuredRefinement.mask_data_url).toBeTruthy();
	expect(measuredRefinement.change_overlay_data_url).toBeTruthy();
	const changePixels = await page.evaluate(async (url) => {
		const response = await fetch(url); const blob = await response.blob();
		const bitmap = await createImageBitmap(blob); const canvas = document.createElement('canvas'); canvas.width = bitmap.width; canvas.height = bitmap.height;
		const context = canvas.getContext('2d')!; context.drawImage(bitmap, 0, 0); const data = context.getImageData(0, 0, canvas.width, canvas.height).data;
		let green = 0, red = 0, otherOpaque = 0;
		for (let index = 0; index < data.length; index += 4) {
			if (!data[index + 3]) continue;
			if (data[index] === 0 && data[index + 1] === 255 && data[index + 2] === 0 && data[index + 3] === 255) green++;
			else if (data[index] === 255 && data[index + 1] === 0 && data[index + 2] === 0 && data[index + 3] === 255) red++;
			else otherOpaque++;
		}
		return { green, red, otherOpaque };
	}, measuredRefinement.change_overlay_data_url);
	expect(changePixels).toEqual({ green: measuredRefinement.mask_change.added_pixels, red: measuredRefinement.mask_change.removed_pixels, otherOpaque: 0 });
	await expect(page.getByRole('img', { name: 'ROI 1', exact: true })).toBeVisible();
	await capture(page, 'explorer-roi-refinement-real-light-1440');
	await page.setViewportSize({ width: 1280, height: 800 }); await setTheme(page, 'dark');
	await capture(page, 'explorer-roi-refinement-real-dark-1280');
	await page.setViewportSize({ width: 390, height: 820 }); await expectNoHorizontalOverflow(page);
	await capture(page, 'explorer-roi-refinement-real-dark-390');
	await page.setViewportSize({ width: 1440, height: 900 }); await setTheme(page, 'light');

	// Preserve all measured imagery and masks from the real response. This
	// synthetic lineage record changes only explicit, recorded relationship
	// metadata; the browser must not derive split/merge claims from geometry.
	let refinementRequests = 0;
	await page.route('**/api/v2/explorer/processing-preview', async (route) => {
		const body = route.request().postDataJSON();
		if (body.target_stage !== 'roi_refinement' || body.target_product !== 'refinements') return route.continue();
		refinementRequests++;
		const response = await route.fetch();
		const fixture = await response.json();
		fixture.preview.refinements[0].relationships = { split_parent_candidate_id: 'candidate-parent', split_child_candidate_ids: ['child-a', 'child-b'], merged_candidate_ids: ['candidate-left', 'candidate-right'], candidate_component_count: 2, refined_component_count: 1, component_evidence_kind: 'within_roi_component_counts_not_lineage' };
		await route.fulfill({ response, body: JSON.stringify(fixture) });
	});
	const refined = page.waitForResponse((response) => response.url().endsWith('/api/v2/explorer/processing-preview') && response.request().postDataJSON()?.target_stage === 'roi_refinement' && response.request().postDataJSON()?.target_product === 'refined_mask');
	await page.getByRole('combobox', { name: 'Preview product', exact: true }).selectOption('refined_mask');
	expect((await refined).ok()).toBeTruthy();
	await page.reload();
	const lineageResponse = page.waitForResponse((response) => response.url().endsWith('/api/v2/explorer/processing-preview') && response.request().postDataJSON()?.target_product === 'refinements');
	await page.getByRole('combobox', { name: 'Preview product', exact: true }).selectOption('refinements');
	expect((await lineageResponse).ok()).toBeTruthy();

	const overlay = page.getByLabel('ROI overlay', { exact: true });
	await expect(overlay).toHaveValue('changes');
	const tile = page.getByRole('button', { name: 'Inspect ROI 1', exact: true });
	await expect(tile.getByRole('img', { name: 'ROI 1', exact: true })).toBeVisible();
	await expect(tile.getByRole('img', { name: 'Refinement changes 1', exact: true })).toBeVisible();
	await expect(tile.getByRole('img', { name: 'Candidate mask 1', exact: true })).toHaveCount(0);
	await expect(page.getByText('Added pixels', { exact: true })).toBeVisible();
	await expect(page.getByText('Removed pixels', { exact: true })).toBeVisible();
	await expect(page.getByText('Unchanged pixels remain visible · compared with each primary candidate', { exact: true })).toBeVisible();
	await expect(page.getByText('Split from candidate candidate-parent', { exact: true })).toBeVisible();
	await expect(page.getByText('Split into 2 recorded children', { exact: true })).toBeVisible();
	await expect(page.getByText('Merge reconciliation · 2 consumed', { exact: true })).toBeVisible();
	await expect(page.getByText('Components 2 → 1 (within ROI)', { exact: true })).toBeVisible();

	const scienceBeforeDisplayChanges = refinementRequests;
	for (const value of ['mask', 'candidate', 'image']) {
		await overlay.selectOption(value);
		await page.waitForTimeout(100);
		expect(refinementRequests).toBe(scienceBeforeDisplayChanges);
	}
	await overlay.selectOption('changes');
	await tile.click();
	const viewer = page.getByRole('dialog', { name: 'Scientific image viewer for Refined ROI 1', exact: true });
	await expect(viewer).toBeVisible();
	await expect(viewer.locator('img.mask')).toBeVisible();
	const displayedOverlay = await viewer.locator('img.mask').getAttribute('src');
	expect(await page.evaluate(async ({ displayed, expected }) => {
		const a = new Uint8Array(await (await fetch(displayed!)).arrayBuffer());
		const b = new Uint8Array(await (await fetch(expected)).arrayBuffer());
		return a.length === b.length && a.every((value, index) => value === b[index]);
	}, { displayed: displayedOverlay, expected: measuredRefinement.change_overlay_data_url })).toBe(true);
	await expect(viewer.getByRole('button', { name: 'Download masked ROI', exact: true })).toBeDisabled();
	await expect(viewer.getByRole('button', { name: 'Download change overlay', exact: true })).toBeEnabled();
	await viewer.getByRole('button', { name: 'Close viewer', exact: true }).click();
	await page.unroute('**/api/v2/explorer/processing-preview');
});

test('Explorer saves a named preset copy and locks only after the server accepts it', async ({ page }) => {
	test.setTimeout(60_000);
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	const login = await page.request.post('/api/auth/login', {
		data: { username: 'review-visual-admin', password: 'fixture-password', project_key: project },
	});
	expect(login.ok(), await login.text()).toBeTruthy();
	const headers = { Authorization: `Bearer ${(await login.json()).token}` };
	await page.getByRole('navigation', { name: 'Workspace modes' }).getByRole('link', { name: /^Process$/i }).click();
	await page.getByRole('navigation', { name: 'Processing tools' }).getByRole('link', { name: 'Explorer', exact: true }).click();
	await page.getByRole('button', { name: /^Preprocessing/ }).click();
	await page.getByLabel('Correction mode', { exact: true }).selectOption('none');
	await expect(page.getByRole('button', { name: 'Save preset', exact: true })).toBeVisible();
	const inlineName = page.getByRole('region', { name: 'Explorer presets', exact: true }).getByRole('textbox').first();
	await expect(inlineName).toHaveValue('Configuration A');
	await inlineName.click();
	await inlineName.fill('Temporary name');
	await inlineName.press('Escape');
	await expect(inlineName).toHaveValue('Configuration A');
	await capture(page, 'explorer-save-preset-light-1440');
	await setTheme(page, 'dark'); await page.setViewportSize({ width: 390, height: 820 });
	await expectNoHorizontalOverflow(page); await capture(page, 'explorer-save-preset-dark-390');
	await page.setViewportSize({ width: 1440, height: 900 }); await setTheme(page, 'light');

	await inlineName.fill(`Rejected Explorer preset ${Date.now()}`);
	await inlineName.press('Tab');
	await page.route('**/api/v2/presets', async (route) => {
		if (route.request().method() === 'POST') await route.fulfill({ status: 503, contentType: 'application/json', body: JSON.stringify({ detail: 'Preset service temporarily unavailable' }) });
		else await route.continue();
	});
	await page.getByRole('button', { name: 'Save preset', exact: true }).click();
	await expect(page.getByRole('alert')).toContainText('Preset service temporarily unavailable');
	const rejected = await page.evaluate(() => {
		const key = Object.keys(sessionStorage).find((item) => item.startsWith('pelagia.explorer.v2:'))!;
		return JSON.parse(sessionStorage.getItem(key)!).definition.configurations[0];
	});
	expect(rejected.locked).toBe(false);
	expect(rejected.base_preset_revision_id).toBeNull();
	await page.unroute('**/api/v2/presets');

	const name = `Accepted Explorer preset ${Date.now()}`;
	await inlineName.fill(name);
	await inlineName.press('Tab');
	const savedResponse = page.waitForResponse((response) => response.url().endsWith('/api/v2/presets') && response.request().method() === 'POST');
	await page.getByRole('button', { name: 'Save preset', exact: true }).click();
	const savedResponseBody = await savedResponse;
	expect(savedResponseBody.ok(), await savedResponseBody.text()).toBeTruthy();
	const saved = await savedResponseBody.json();
	expect(saved.name).toBe(name);
	expect(saved.current_revision.settings.preprocessing.correction_mode).toBe('none');
	await page.getByRole('button', { name: /^Preprocessing/ }).click();
	await expect(page.getByLabel('Correction mode', { exact: true })).toBeDisabled();
	const sessionAfterSave = await page.evaluate(() => {
		const key = Object.keys(sessionStorage).find((item) => item.startsWith('pelagia.explorer.v2:'))!;
		return JSON.parse(sessionStorage.getItem(key)!).definition.configurations[0];
	});
	expect(sessionAfterSave).toMatchObject({ name, locked: true, base_preset_revision_id: saved.current_revision.id });
	const targetBeforeSet = await page.request.get('/api/v2/project-preset-targets/production', { headers });
	expect(targetBeforeSet.ok(), await targetBeforeSet.text()).toBeTruthy();
	const targetSet = await page.request.patch('/api/v2/project-preset-targets/production', {
		headers,
		data: { preset_revision_id: saved.current_revision.id, expected_revision: (await targetBeforeSet.json()).revision },
	});
	expect(targetSet.ok(), await targetSet.text()).toBeTruthy();
	const pinned = await targetSet.json();
	// Saving the same bound name appends an immutable revision, rather than
	// creating a duplicate preset container.
	const appendedRevision = page.waitForResponse((response) => new RegExp(`/api/v2/presets/${saved.id}/revisions$`).test(new URL(response.url()).pathname) && response.request().method() === 'POST');
	await page.getByRole('button', { name: 'Save preset', exact: true }).click();
	const appended = await appendedRevision;
	expect(appended.ok(), await appended.text()).toBeTruthy();
	const appendedBody = await appended.json();
	expect(appendedBody.id).not.toBe(saved.current_revision.id);
	const keepPrompt = page.getByRole('alertdialog', { name: 'Update Production target?', exact: true });
	await expect(keepPrompt.getByRole('button', { name: 'Update Production target', exact: true })).toBeFocused();
	await expect(keepPrompt).toContainText(`still pinned to revision ${saved.current_revision.revision_number}`);
	await capture(page, 'production-target-save-prompt-1440');
	await keepPrompt.getByRole('button', { name: `Keep revision ${saved.current_revision.revision_number}`, exact: true }).click();
	await expect(keepPrompt).toHaveCount(0);
	const afterKeep = await page.request.get('/api/v2/project-preset-targets/production', { headers });
	expect(afterKeep.ok(), await afterKeep.text()).toBeTruthy();
	expect((await afterKeep.json()).preset_revision_id).toBe(saved.current_revision.id);

	const nextRevisionResponse = page.waitForResponse((response) => new RegExp(`/api/v2/presets/${saved.id}/revisions$`).test(new URL(response.url()).pathname) && response.request().method() === 'POST');
	await page.getByRole('button', { name: 'Save preset', exact: true }).click();
	const nextRevision = await nextRevisionResponse;
	expect(nextRevision.ok(), await nextRevision.text()).toBeTruthy();
	const nextRevisionBody = await nextRevision.json();
	const updatePrompt = page.getByRole('alertdialog', { name: 'Update Production target?', exact: true });
	await expect(updatePrompt.getByRole('button', { name: 'Update Production target', exact: true })).toBeFocused();
	await page.setViewportSize({ width: 390, height: 820 });
	await expectNoHorizontalOverflow(page);
	await capture(page, 'production-target-save-prompt-390');
	await page.setViewportSize({ width: 1440, height: 900 });
	const updateRequest = page.waitForRequest((request) => request.url().endsWith('/api/v2/project-preset-targets/production') && request.method() === 'PATCH');
	const updateResponse = page.waitForResponse((response) => response.url().endsWith('/api/v2/project-preset-targets/production') && response.request().method() === 'PATCH');
	await updatePrompt.getByRole('button', { name: 'Update Production target', exact: true }).click();
	const targetRequest = await updateRequest;
	expect(targetRequest.postDataJSON()).toEqual({ preset_revision_id: nextRevisionBody.id, expected_revision: pinned.revision });
	const targetResponse = await updateResponse;
	expect(targetResponse.ok(), await targetResponse.text()).toBeTruthy();
	expect((await targetResponse.json()).preset_revision_id).toBe(nextRevisionBody.id);
	await capture(page, 'explorer-preset-locked-light-1440');
	await page.reload();
	await expect(page.getByRole('textbox', { name: `Preset name for ${name}`, exact: true })).toHaveValue(name);
	await page.getByRole('button', { name: /^Preprocessing/ }).click();
	await expect(page.getByLabel('Correction mode', { exact: true })).toBeDisabled();
	await page.getByRole('button', { name: 'Clone', exact: true }).click();
	await expect(page.getByLabel('Correction mode', { exact: true })).toBeEnabled();
	const cloned = await page.evaluate(() => {
		const key = Object.keys(sessionStorage).find((item) => item.startsWith('pelagia.explorer.v2:'))!;
		return JSON.parse(sessionStorage.getItem(key)!).definition.configurations;
	});
	expect(cloned).toHaveLength(2);
	expect(cloned[0]).toMatchObject({ name, locked: true });
	expect(cloned[1]).toMatchObject({ name: `${name} copy`, locked: false });
	const renamedCopy = `Renamed Explorer copy ${Date.now()}`;
	const copyName = page.getByRole('textbox', { name: `Preset name for ${name} copy`, exact: true });
	await copyName.fill(renamedCopy);
	await copyName.press('Tab');
	const savedRenamedCopy = page.waitForResponse((response) => response.url().endsWith('/api/v2/presets') && response.request().method() === 'POST');
	await page.getByRole('button', { name: 'Save preset', exact: true }).click();
	const renamedResult = await savedRenamedCopy;
	expect(renamedResult.ok(), await renamedResult.text()).toBeTruthy();
	expect((await renamedResult.json()).name).toBe(renamedCopy);
	const newestRevisionResponse = await page.request.post(`/api/v2/presets/${saved.id}/revisions`, {
		headers,
		data: {
			pipeline_version: nextRevisionBody.pipeline_version,
			settings: nextRevisionBody.settings,
			compatibility: nextRevisionBody.compatibility,
			expected_current_revision_id: nextRevisionBody.id,
		},
	});
	expect(newestRevisionResponse.ok(), await newestRevisionResponse.text()).toBeTruthy();
	const newestRevision = await newestRevisionResponse.json();
	await page.goto(`/projects/${project}/process?browse=presets`);
	await expect(page.getByRole('heading', { name: 'Presets', exact: true })).toBeVisible();
	await expect(page.getByRole('region', { name: 'Production target', exact: true })).toContainText(`${name} · revision ${nextRevisionBody.revision_number}`);
	await expect(page.getByText(`Production remains pinned to revision ${nextRevisionBody.revision_number}; revision ${newestRevision.revision_number} is now current.`, { exact: false })).toBeVisible();
	await page.getByRole('button', { name: `Keep revision ${nextRevisionBody.revision_number}`, exact: true }).click();
	const presetPageKeep = await page.request.get('/api/v2/project-preset-targets/production', { headers });
	expect((await presetPageKeep.json()).preset_revision_id).toBe(nextRevisionBody.id);
	const laterRevisionResponse = await page.request.post(`/api/v2/presets/${saved.id}/revisions`, {
		headers,
		data: {
			pipeline_version: newestRevision.pipeline_version,
			settings: newestRevision.settings,
			compatibility: newestRevision.compatibility,
			expected_current_revision_id: newestRevision.id,
		},
	});
	expect(laterRevisionResponse.ok(), await laterRevisionResponse.text()).toBeTruthy();
	const laterRevision = await laterRevisionResponse.json();
	await page.getByRole('button', { name: 'Refresh', exact: true }).click();
	await expect(page.getByText(`Production remains pinned to revision ${nextRevisionBody.revision_number}; revision ${laterRevision.revision_number} is now current.`, { exact: false })).toBeVisible();
	await page.getByRole('button', { name: `Keep revision ${nextRevisionBody.revision_number}`, exact: true }).click();
	await page.reload();
	await setTheme(page, 'light');
	await page.setViewportSize({ width: 1440, height: 900 });
	await expectNoHorizontalOverflow(page);
	await capture(page, 'production-target-presets-light-1440');
	await setTheme(page, 'dark');
	await page.setViewportSize({ width: 1280, height: 800 });
	await expectNoHorizontalOverflow(page);
	await capture(page, 'production-target-presets-dark-1280');
	await page.setViewportSize({ width: 390, height: 820 });
	await expectNoHorizontalOverflow(page);
	await capture(page, 'production-target-presets-dark-390');
	await page.setViewportSize({ width: 1440, height: 900 });
	const presetPageUpdate = page.waitForResponse((response) => response.url().endsWith('/api/v2/project-preset-targets/production') && response.request().method() === 'PATCH');
	await page.getByRole('button', { name: 'Update Production target', exact: true }).click();
	expect((await (await presetPageUpdate).json()).preset_revision_id).toBe(laterRevision.id);
	await page.goto(`/projects/${project}/process`);
	await page.getByRole('navigation', { name: 'Process entities' }).getByRole('button', { name: 'Presets', exact: true }).click();
	await page.getByRole('combobox', { name: 'Preset view', exact: true }).selectOption('list');
	await expect(page.getByRole('table', { name: 'Processing presets' }).getByRole('button', { name: renamedCopy, exact: true })).toBeVisible();
});

test('Explorer comparison reruns stale locked configurations against the current source independently', async ({ page }) => {
	test.setTimeout(90_000);
	async function chooseSource(id: string, resumeSegmentation = false) {
		await page.getByRole('navigation', { name: 'Processing stage' }).getByRole('button', { name: /^Source:/ }).click();
		await page.getByRole('combobox', { name: 'Asset', exact: true }).selectOption(id);
		if (resumeSegmentation) await page.getByRole('button', { name: /^Segmentation:/ }).click();
	}
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	await page.getByRole('navigation', { name: 'Workspace modes' }).getByRole('link', { name: /^Import$/i }).click();
	await page.getByRole('button', { name: 'Add raw sources', exact: true }).click();
	await page.getByRole('button', { name: 'import', exact: true }).click();
	const fixturePath = await page.getByRole('button', { name: 'Source standalone.png', exact: true }).getAttribute('title');
	expect(fixturePath).toBeTruthy();
	const firstPath = join(dirname(fixturePath!), `explorer-compare-a-${Date.now()}.png`);
	const secondPath = join(dirname(fixturePath!), `explorer-compare-b-${Date.now()}.png`);
	await copyFile(fixturePath!, firstPath); await copyFile(fixturePath!, secondPath);
	await appendFile(firstPath, 'pelagia-browser-compare-a');
	await appendFile(secondPath, 'pelagia-browser-compare-b');
	const first = await importAsset(page, 'standalone.png', firstPath);
	const second = await importAsset(page, 'standalone.png', secondPath);
	await page.getByRole('navigation', { name: 'Workspace modes' }).getByRole('link', { name: /^Process$/i }).click();
	await page.getByRole('navigation', { name: 'Processing tools' }).getByRole('link', { name: 'Explorer', exact: true }).click();
	await chooseSource(first.asset_id);
	await expect(page.getByRole('img', { name: /source frame/i })).toBeVisible();
	await page.getByRole('button', { name: /^Preprocessing/ }).click();
	await page.getByLabel('Correction mode', { exact: true }).selectOption('none');
	await page.getByRole('button', { name: /^Segmentation/ }).click();
	await page.getByRole('combobox', { name: 'Threshold Method', exact: true }).selectOption('manual');
	const firstRun = page.waitForResponse((response) => response.url().endsWith('/api/v2/explorer/processing-preview') && response.request().postDataJSON()?.target_stage === 'segmentation' && response.request().postDataJSON()?.settings_draft?.segmentation?.manual_threshold === 103);
	await page.getByLabel('Manual threshold', { exact: true }).fill('103');
	expect((await firstRun).ok()).toBeTruthy();
	await page.getByRole('button', { name: 'Clone', exact: true }).first().click();
	await page.getByLabel('Manual threshold', { exact: true }).fill('113');
	await page.getByRole('textbox', { name: 'Preset name for Configuration A', exact: true }).click();
	await page.getByRole('button', { name: 'Lock', exact: true }).click();
	await page.getByRole('textbox', { name: 'Preset name for Configuration A copy', exact: true }).click();
	await page.getByRole('checkbox', { name: 'Show Configuration A copy in comparison', exact: true }).check();
	await page.getByRole('button', { name: /^Compare$/i }).click();
	const baselinePanel = page.getByRole('region', { name: 'Comparison for Configuration A', exact: true });
	const copyPanel = page.getByRole('region', { name: 'Comparison for Configuration A copy', exact: true });
	await expect(baselinePanel.getByRole('status')).toHaveText('Current result');
	await expect(copyPanel.getByRole('status')).toHaveText('Current result');
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('button', { name: 'Preferences', exact: true }).click();
	await page.getByRole('dialog', { name: 'Preferences' }).getByRole('checkbox', { name: /^Invert images/ }).check();
	await page.getByRole('button', { name: 'Close preferences', exact: true }).click();
	// Source comparison is an original-pixel display: it may load a source
	// frame, but it must not enqueue another derived processing stage or apply
	// the user display-inversion preference.
	const sourceProductStages: string[] = [];
	const recordSourceProductRequest = (request: Request) => {
		if (request.url().endsWith('/api/v2/explorer/processing-preview')) sourceProductStages.push(request.postDataJSON().target_stage ?? '');
	};
	page.on('request', recordSourceProductRequest);
	await page.getByRole('button', { name: /^Source/ }).click();
	const baselineSource = baselinePanel.locator('.scientific-viewer .image-plane > img');
	const copySource = copyPanel.locator('.scientific-viewer .image-plane > img');
	await expect(baselineSource).toBeVisible();
	await expect(copySource).toBeVisible();
	await expect(baselineSource).toHaveCSS('filter', 'none');
	await expect(copySource).toHaveCSS('filter', 'none');
	await page.waitForTimeout(100);
	expect(sourceProductStages.every((stage) => stage === 'source')).toBe(true);
	page.off('request', recordSourceProductRequest);
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('button', { name: 'Preferences', exact: true }).click();
	await page.getByRole('dialog', { name: 'Preferences' }).getByRole('checkbox', { name: /^Invert images/ }).uncheck();
	await page.getByRole('button', { name: 'Close preferences', exact: true }).click();
	await page.getByRole('button', { name: /^Segmentation/ }).click();
	await expect(baselinePanel.getByRole('status')).toHaveText('Current result');
	await expect(copyPanel.getByRole('status')).toHaveText('Current result');
	// Comparison cells share source-coordinate viewport state. Exercise the
	// actual pointer controls rather than a toolbar shortcut: the follower must
	// receive both a wheel zoom and a drag pan from the leader.
	const baselineStage = baselinePanel.getByRole('application', { name: /Scientific image stage/i });
	const copyWindow = copyPanel.locator('.viewport-window');
	const sourceBounds = async (window: Locator) => Promise.all(['data-source-x', 'data-source-y', 'data-source-width', 'data-source-height'].map((name) => window.getAttribute(name)));
	const beforeWheel = await sourceBounds(copyWindow);
	await baselineStage.hover();
	await page.mouse.wheel(0, -420);
	await expect.poll(() => sourceBounds(copyWindow)).not.toEqual(beforeWheel);
	expect(await sourceBounds(baselinePanel.locator('.viewport-window'))).toEqual(await sourceBounds(copyWindow));
	const beforePan = await sourceBounds(copyWindow);
	const bounds = await baselineStage.boundingBox();
	expect(bounds).not.toBeNull();
	await page.mouse.move(bounds!.x + bounds!.width / 2, bounds!.y + bounds!.height / 2);
	await page.mouse.down();
	await page.mouse.move(bounds!.x + bounds!.width / 2 + 30, bounds!.y + bounds!.height / 2 + 18);
	await page.mouse.up();
	await expect.poll(() => sourceBounds(copyWindow)).not.toEqual(beforePan);
	expect(await sourceBounds(baselinePanel.locator('.viewport-window'))).toEqual(await sourceBounds(copyWindow));
	await capture(page, 'explorer-compare-locked-light-1440');
	const beforeSourceChange = await page.evaluate(() => {
		const key = Object.keys(sessionStorage).find((item) => item.startsWith('pelagia.explorer.v2:'))!;
		const state = JSON.parse(sessionStorage.getItem(key)!);
		return { active: state.definition.configurations.find((configuration: { id: string }) => configuration.id === state.definition.active_configuration_id), baseline: state.definition.configurations.find((configuration: { name: string }) => configuration.name === 'Configuration A') };
	});
	expect(beforeSourceChange.active).toMatchObject({ name: 'Configuration A copy', locked: false });
	expect(beforeSourceChange.baseline).toMatchObject({ locked: true, is_baseline: true });
	const rerunBodies: Array<{ registered_asset_id: string; threshold: number }> = [];
	page.on('request', (request) => {
		if (!request.url().endsWith('/api/v2/explorer/processing-preview')) return;
		const body = request.postDataJSON();
		if (body.target_stage === 'segmentation' && body.registered_asset_id === second.asset_id) rerunBodies.push({ registered_asset_id: body.registered_asset_id, threshold: body.settings_draft?.segmentation?.manual_threshold });
	});
	await chooseSource(second.asset_id, true);
	await expect.poll(() => rerunBodies.map((item) => item.threshold).sort()).toEqual([103, 113]);
	await expect(baselinePanel.getByRole('status')).toHaveText('Current result');
	await expect(copyPanel.getByRole('status')).toHaveText('Current result');
	const baselineRunsBeforeCopyEdit = rerunBodies.filter((item) => item.threshold === 103).length;
	const copyEdit = page.waitForResponse((response) => response.url().endsWith('/api/v2/explorer/processing-preview') && response.request().postDataJSON()?.registered_asset_id === second.asset_id && response.request().postDataJSON()?.settings_draft?.segmentation?.manual_threshold === 114);
	await page.getByLabel('Manual threshold', { exact: true }).fill('114');
	expect((await copyEdit).ok()).toBeTruthy();
	expect(rerunBodies.filter((item) => item.threshold === 103)).toHaveLength(baselineRunsBeforeCopyEdit);
	await expect(page.getByRole('button', { name: 'Preview compared', exact: true })).toHaveCount(0);

	let failedBaselineRuns = 0;
	const failBaseline = async (route: Route) => {
		const body = route.request().postDataJSON();
		if (body.target_stage === 'segmentation' && body.registered_asset_id === first.asset_id && body.settings_draft?.segmentation?.manual_threshold === 103) {
			failedBaselineRuns++; await route.fulfill({ status: 503, json: { detail: 'Comparison baseline temporarily unavailable' } }); return;
		}
		await route.continue();
	};
	await page.route('**/api/v2/explorer/processing-preview', failBaseline);
	await chooseSource(first.asset_id, true);
	await expect(baselinePanel.getByRole('alert')).toContainText('Comparison baseline temporarily unavailable');
	await expect(copyPanel.getByRole('status')).toHaveText('Current result');
	await page.waitForTimeout(800);
	expect(failedBaselineRuns).toBe(1);
	await page.unroute('**/api/v2/explorer/processing-preview', failBaseline);
	const retryBaseline = page.waitForResponse((response) => response.url().endsWith('/api/v2/explorer/processing-preview') && response.request().postDataJSON()?.registered_asset_id === first.asset_id && response.request().postDataJSON()?.settings_draft?.segmentation?.manual_threshold === 103);
	await baselinePanel.getByRole('button', { name: 'Retry preview for Configuration A', exact: true }).click();
	expect((await retryBaseline).ok()).toBeTruthy();
	await expect(baselinePanel.getByRole('status')).toHaveText('Current result');

	let releaseHeld!: () => void;
	let signalHeld!: () => void;
	const held = new Promise<void>((resolve) => releaseHeld = resolve);
	const entered = new Promise<void>((resolve) => signalHeld = resolve);
	let heldRuns = 0, queuedCopyRuns = 0;
	const holdBaseline = async (route: Route) => {
		const body = route.request().postDataJSON();
		if (body.target_stage === 'segmentation' && body.registered_asset_id === second.asset_id && body.settings_draft?.segmentation?.manual_threshold === 103) {
			heldRuns++; signalHeld(); await held;
		}
		if (body.target_stage === 'segmentation' && body.registered_asset_id === second.asset_id && body.settings_draft?.segmentation?.manual_threshold === 114) queuedCopyRuns++;
		await route.continue().catch(() => undefined);
	};
	await page.route('**/api/v2/explorer/processing-preview', holdBaseline);
	await chooseSource(second.asset_id, true);
	await entered;
	await baselinePanel.getByRole('button', { name: 'Cancel preview for Configuration A', exact: true }).click();
	releaseHeld();
	await expect(baselinePanel.getByRole('alert')).toContainText('Preview cancelled');
	await expect(copyPanel.getByRole('alert')).toContainText('Preview cancelled');
	await expect(copyPanel.getByRole('button', { name: 'Cancel preview for Configuration A copy', exact: true })).toHaveCount(0);
	await expect(copyPanel.getByText('Waiting to update', { exact: true })).toHaveCount(0);
	await page.waitForTimeout(800);
	expect(heldRuns).toBe(1); expect(queuedCopyRuns).toBe(0);
	await page.unroute('**/api/v2/explorer/processing-preview', holdBaseline);
	const resumedBodies: number[] = [];
	page.on('request', (request) => {
		if (!request.url().endsWith('/api/v2/explorer/processing-preview')) return;
		const body = request.postDataJSON();
		if (body.target_stage === 'segmentation' && body.registered_asset_id === second.asset_id) resumedBodies.push(body.settings_draft?.segmentation?.manual_threshold);
	});
	await baselinePanel.getByRole('button', { name: 'Retry preview for Configuration A', exact: true }).click();
	await expect.poll(() => resumedBodies.sort()).toEqual([103, 114]);
	await expect(baselinePanel.getByRole('status')).toHaveText('Current result');
	await expect(copyPanel.getByRole('status')).toHaveText('Current result');
	const activeAfterRerun = await page.evaluate(() => {
		const key = Object.keys(sessionStorage).find((item) => item.startsWith('pelagia.explorer.v2:'))!;
		const state = JSON.parse(sessionStorage.getItem(key)!);
		return state.definition.configurations.find((configuration: { id: string }) => configuration.id === state.definition.active_configuration_id);
	});
	expect(activeAfterRerun).toMatchObject({ name: 'Configuration A copy', locked: false });
	await page.setViewportSize({ width: 1280, height: 800 }); await setTheme(page, 'dark');
	await capture(page, 'explorer-compare-locked-dark-1280');
	await page.setViewportSize({ width: 390, height: 820 }); await expectNoHorizontalOverflow(page);
	await capture(page, 'explorer-compare-locked-dark-390');
});
