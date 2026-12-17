import { expect, test, type Page } from '@playwright/test';
import { mkdir } from 'node:fs/promises';
import { join } from 'node:path';

const project = process.env.PELAGIA_REVIEW_PROJECT_KEY;
const assetId = process.env.PELAGIA_REVIEW_ORACLE_ASSET;
const captureDirectory = process.env.PELAGIA_REVIEW_SCREENSHOTS;

test.skip(!project || !assetId, 'Run from tests/test_review_ui.py with PELAGIA_REVIEW_ORACLE=1.');
test.use({ actionTimeout: 15_000 });

async function signIn(page: Page): Promise<void> {
	await page.goto('/');
	await page.getByLabel('Username').fill('review-visual-admin');
	await page.getByLabel('Password').fill('fixture-password');
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
	await page.getByRole('group', { name: 'Available projects' }).getByText(project!, { exact: true }).click();
	await expect(page).toHaveURL(`/projects/${project}`);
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

async function createPreset(page: Page): Promise<{ presetId: string; revisionId: string; name: string; headers: { Authorization: string } }> {
	const login = await page.request.post('/api/auth/login', { data: { username: 'review-visual-admin', password: 'fixture-password', project_key: project } });
	expect(login.ok(), await login.text()).toBeTruthy();
	const token = (await login.json() as { token: string }).token;
	const name = `Production ML evidence ${Date.now()}`;
	const response = await page.request.post('/api/v2/presets', {
		headers: { Authorization: `Bearer ${token}` },
		data: { name, settings: {
			preprocessing: { correction_mode: 'none', crop_enabled: false, apply_mask: false },
			segmentation: { threshold_method: 'manual', manual_threshold: 90, mask_augmentation_layers: [], roi_assembly_method: 'connected_components', roi_assembly_connectivity: 8, min_area: 10, padding: 4 },
			roi_refinement: { method: 'identity', allow_frame_expansion: false },
		}, compatibility: { scan_modes: [], foreground_polarities: [] } },
	});
	expect(response.ok(), await response.text()).toBeTruthy();
	const preset = await response.json() as { id: string; current_revision: { id: string } };
	return { presetId: preset.id, revisionId: preset.current_revision.id, name, headers: { Authorization: `Bearer ${token}` } };
}

async function applyPreset(page: Page, presetName: string, headers: { Authorization: string }, mlEnabled: boolean): Promise<string> {
	await page.goto(`/projects/${project}/process`);
	const clearSelection = page.getByRole('button', { name: 'Clear selection', exact: true });
	if (await clearSelection.isVisible()) await clearSelection.click();
	// The shared sticky selection is covered elsewhere.  Select the displayed
	// fixture cohort here so this acceptance test exercises real frozen
	// population planning rather than a browser-local row implementation.
	await page.getByRole('button', { name: /Select all \d+ matching assets/ }).click();
	await page.getByRole('button', { name: 'Preview run', exact: true }).click();
	const preview = page.getByRole('dialog', { name: 'Preview run' });
	await preview.getByLabel('Processing preset', { exact: true }).selectOption({ label: presetName });
	await expect(preview.getByText(mlEnabled ? 'ML evidence · Enabled' : 'ML evidence · Disabled for this revision', { exact: true })).toBeVisible();
	await preview.getByRole('button', { name: 'Queue run', exact: true }).click();
	const status = page.getByRole('region', { name: 'Population processing status' });
	const products = status.getByRole('link', { name: 'Open recorded products', exact: true });
	await expect(products).toBeVisible({ timeout: 90_000 });
	const href = await products.getAttribute('href');
	const jobId = new URL(href ?? '', 'http://pelagia.invalid').searchParams.get('recipe_job');
	expect(jobId).toBeTruthy();
	await expect.poll(async () => {
		const result = await page.request.get(`/api/v2/recipe-products/jobs/${jobId}`, { headers });
		return result.ok() ? (await result.json() as { status: string }).status : `http-${result.status()}`;
	}, { timeout: 90_000, message: 'wait for the recorded recipe job to finish' }).toBe('succeeded');
	return jobId!;
}

async function reviewRows(page: Page, headers: { Authorization: string }): Promise<{ id: string; generation_id: string; model_evidence?: { inference_run_id: string } | null }[]> {
	const response = await page.request.post('/api/v2/query/observations', {
		headers,
		data: { asset_id: assetId, population: 'production', limit: 250 },
	});
	expect(response.ok(), await response.text()).toBeTruthy();
	return (await response.json() as { observations: { id: string; generation_id: string; model_evidence?: { inference_run_id: string } | null }[] }).observations;
}

test('ML-only follow-up reuses recorded ROIs and Review pins its evidence run', async ({ page }) => {
	test.setTimeout(180_000);
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	const preset = await createPreset(page);
	const initialPresetResponse = await page.request.get(`/api/v2/presets/${preset.presetId}`, { headers: preset.headers });
	expect(initialPresetResponse.ok(), await initialPresetResponse.text()).toBeTruthy();
	const initialPreset = await initialPresetResponse.json() as { current_revision: { settings: Record<string, unknown> } };
	const baselineJobId = await applyPreset(page, preset.name, preset.headers, false);
	const baselineRows = await reviewRows(page, preset.headers);
	expect(baselineRows.length).toBeGreaterThan(0);
	expect(baselineRows.every((row) => !row.model_evidence)).toBeTruthy();
	const baselineIds = baselineRows.map((row) => row.id).sort();
	const baselineGeneration = baselineRows[0].generation_id;

	await page.goto(`/projects/${project}/explorer?asset_id=${assetId}&preset_revision_id=${preset.revisionId}`);
	await expect(page.getByRole('img', { name: /source frame/i })).toBeVisible();
	await page.getByRole('button', { name: /^ML evidence/ }).click();
	const artifact = page.getByRole('combobox', { name: 'Oracle model artifact', exact: true });
	await expect(artifact).toBeVisible();
	await expect(page.getByText('Saved revision · ML disabled', { exact: true })).toBeVisible();
	await artifact.selectOption('classifier');
	const unsaved = page.getByText(/Unsaved ML changes\. The saved revision has ML disabled/);
	await expect(unsaved).toBeVisible();
	await capture(page, 'production-ml-unsaved-light-1440');
	await page.setViewportSize({ width: 1280, height: 800 });
	await setTheme(page, 'dark');
	await expect(unsaved).toBeVisible();
	await capture(page, 'production-ml-unsaved-dark-1280');
	await page.setViewportSize({ width: 1440, height: 900 });
	await setTheme(page, 'light');
	await expect(page.getByLabel('Run this sealed model during production processing', { exact: true })).toBeChecked();
	await expect(page.getByRole('region', { name: 'Oracle Builder ROI evidence', exact: true }).getByText('Artifact fingerprint', { exact: false })).toContainText('f'.repeat(64));
	const saved = page.waitForResponse((response) => response.request().method() === 'POST' && response.url().includes(`/api/v2/presets/${preset.presetId}/revisions`));
	await page.getByRole('button', { name: 'Save preset', exact: true }).click();
	expect((await saved).ok()).toBeTruthy();
	await expect(page.getByText('Saved revision · ML enabled', { exact: true })).toBeVisible();
	await expect(unsaved).toHaveCount(0);
	const confirmed = await page.request.get(`/api/v2/presets/${preset.presetId}`, { headers: preset.headers });
	expect(confirmed.ok(), await confirmed.text()).toBeTruthy();
	const savedPreset = await confirmed.json() as { current_revision: { id: string; settings: Record<string, unknown> & { ml_evidence: unknown } } };
	expect(savedPreset.current_revision.settings.ml_evidence).toEqual({ enabled: true, model_ref: 'classifier', model_fingerprint_sha256: 'f'.repeat(64) });
	const { ml_evidence: _initialMlEvidence, ...initialUpstreamSettings } = initialPreset.current_revision.settings;
	const { ml_evidence: _savedMlEvidence, ...savedUpstreamSettings } = savedPreset.current_revision.settings;
	// Explorer may change the ML stage, but must not silently alter the exact
	// upstream recipe whose products the next application is allowed to reuse.
	expect(savedUpstreamSettings).toEqual(initialUpstreamSettings);
	await capture(page, 'production-ml-pinned-light');

	const splitMl = process.env.PELAGIA_REVIEW_SPLIT_ML === '1';
	if (splitMl) expect((await page.request.post('/api/fixture/oracle-state', { data: { unavailable: true } })).ok()).toBeTruthy();
	const mlJobId = await applyPreset(page, preset.name, preset.headers, true);
	const status = page.getByRole('region', { name: 'Population processing status' });
	await expect(status).toContainText('Reused:', { timeout: 30_000 });
	const mlProducts = await page.request.get(`/api/v2/recipe-products/jobs/${mlJobId}`, { headers: preset.headers });
	expect(mlProducts.ok(), await mlProducts.text()).toBeTruthy();
	const mlSummary = await mlProducts.json() as { reuse?: { mode?: string; generation_id?: string }; reused_stages?: string[]; inference_run_id?: string };
	expect(mlSummary.reuse?.mode).toBe('ml_only');
	expect(mlSummary.reuse?.generation_id).toBe(baselineGeneration);
	expect(mlSummary.reused_stages).toEqual(expect.arrayContaining(['preprocessing', 'segmentation', 'roi_refinement']));
	type MlStage = { state: string; consumer_job_id: string; inference_run_id?: string };
	async function mlStage(): Promise<MlStage> {
		const response = await page.request.get(`/api/v2/dashboard/jobs/${mlJobId}`, { headers: preset.headers });
		expect(response.ok(), await response.text()).toBeTruthy();
		return (await response.json() as { job: { ml_stage: MlStage } }).job.ml_stage;
	}
	if (splitMl) {
		await expect.poll(async () => (await mlStage()).state, { timeout: 30_000 }).toBe('waiting_for_oracle');
		const offlineRows = await reviewRows(page, preset.headers);
		expect(offlineRows.map((row) => row.id).sort()).toEqual(baselineIds);
		expect(offlineRows.every((row) => !row.model_evidence)).toBeTruthy();
		await page.goto(`/projects/${project}`);
		const parent = page.locator(`tr[data-job-id="${mlJobId}"]`);
		await expect(parent).toContainText('ROIs complete');
		await expect(parent).toContainText('Waiting for Oracle Builder');
		await parent.getByRole('button').first().click();
		await expect(page.getByRole('button', { name: 'Open ML job', exact: true })).toBeVisible();
		for (const width of [1440, 1280, 390]) {
			await page.setViewportSize({ width, height: width === 390 ? 820 : width === 1280 ? 800 : 900 });
			expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
			await capture(page, `split-ml-wait-light-${width}`);
		}
		await page.setViewportSize({ width: 1440, height: 900 });
		await setTheme(page, 'dark');
		for (const width of [1440, 1280, 390]) {
			await page.setViewportSize({ width, height: width === 390 ? 820 : width === 1280 ? 800 : 900 });
			await capture(page, `split-ml-wait-dark-${width}`);
		}
		await page.setViewportSize({ width: 1440, height: 900 });
		await page.getByRole('button', { name: 'Open ML job', exact: true }).click();
		await expect(page.getByRole('heading', { name: 'ML evidence', exact: true })).toBeVisible();
		expect((await page.request.post('/api/fixture/oracle-state', { data: { unavailable: false } })).ok()).toBeTruthy();
	}
	await expect.poll(async () => (await mlStage()).state, { timeout: 90_000 }).toBe('complete');
	const completedMl = await mlStage();
	expect(completedMl.inference_run_id).toBeTruthy();
	const mlRows = await reviewRows(page, preset.headers);
	expect(mlRows.map((row) => row.id).sort()).toEqual(baselineIds);
	expect(new Set(mlRows.map((row) => row.generation_id))).toEqual(new Set([baselineGeneration]));
	expect(new Set(mlRows.map((row) => row.model_evidence?.inference_run_id))).toEqual(new Set([completedMl.inference_run_id]));

	const beforeRepeat = await page.request.get(`/api/v2/review/inference-runs?asset_id=${assetId}&population=production`, { headers: preset.headers });
	expect(beforeRepeat.ok(), await beforeRepeat.text()).toBeTruthy();
	const beforeRuns = await beforeRepeat.json() as { inference_runs: { id: string }[] };
	const repeatedJobId = await applyPreset(page, preset.name, preset.headers, true);
	const repeatSummary = await page.request.get(`/api/v2/recipe-products/jobs/${repeatedJobId}`, { headers: preset.headers });
	expect(repeatSummary.ok(), await repeatSummary.text()).toBeTruthy();
	expect((await repeatSummary.json() as { reuse?: { mode?: string } }).reuse?.mode).toBe('ml_only');
	const afterRepeat = await page.request.get(`/api/v2/review/inference-runs?asset_id=${assetId}&population=production`, { headers: preset.headers });
	expect((await afterRepeat.json() as { inference_runs: { id: string }[] }).inference_runs.map((run) => run.id).sort()).toEqual(beforeRuns.inference_runs.map((run) => run.id).sort());

	await page.getByRole('dialog', { name: 'Run status' }).getByRole('button', { name: 'Close', exact: true }).click();
	await page.getByRole('navigation', { name: 'Workspace modes' }).getByRole('link', { name: 'Review', exact: true }).click();
	await page.getByRole('tab', { name: 'Source', exact: true }).click();
	await page.getByRole('radio', { name: 'Production-preferred results', exact: true }).check();
	await expect(page.getByText('Production-preferred generations', { exact: true })).toBeVisible();
	await page.getByLabel('Source asset', { exact: true }).selectOption({ label: 'oracle-evidence-source.png' });
	const reviewTile = page.getByRole('region', { name: 'ROI gallery', exact: true }).getByRole('button', { name: /^ROI / }).first();
	await expect(reviewTile).toBeVisible();
	await reviewTile.click();
	const inspector = page.getByRole('complementary', { name: 'Selected observation', exact: true });
	await expect(inspector.getByRole('heading', { name: 'ML evidence', exact: true })).toBeVisible({ timeout: 30_000 });
	await expect(inspector.locator('.model-evidence').getByText('copepod', { exact: true })).toBeVisible();
	await expect(inspector.getByText('Recorded model result', { exact: true })).toBeVisible();
	await setTheme(page, 'light');
	await capture(page, 'production-ml-review-light');
	await setTheme(page, 'dark');
	await capture(page, 'production-ml-review-dark');
	await page.setViewportSize({ width: 700, height: 900 });
	await capture(page, 'production-ml-review-narrow-dark');
	expect(baselineJobId).not.toBe(mlJobId);
});
