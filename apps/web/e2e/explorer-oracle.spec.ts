import { expect, test, type Page, type Request } from '@playwright/test';
import { mkdir } from 'node:fs/promises';
import { join } from 'node:path';

const project = process.env.PELAGIA_REVIEW_PROJECT_KEY;
const assetId = process.env.PELAGIA_REVIEW_ORACLE_ASSET;
const captureDirectory = process.env.PELAGIA_REVIEW_SCREENSHOTS;

test.use({ actionTimeout: 12_000 });
test.skip(!project || !assetId, 'Run from tests/test_review_ui.py with the isolated Oracle fixture enabled.');

async function signIn(page: Page): Promise<void> {
	await page.goto('/');
	await page.getByLabel('Username').fill('review-visual-admin');
	await page.getByLabel('Password').fill('fixture-password');
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
	await page.getByRole('group', { name: 'Available projects' }).getByText(project!, { exact: true }).click();
	await expect(page).toHaveURL(`/projects/${project}/process`);
}

async function setTheme(page: Page, theme: 'light' | 'dark'): Promise<void> {
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('button', { name: 'Preferences', exact: true }).click();
	await page.getByLabel('Color theme').selectOption(theme);
	await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
	await page.getByRole('button', { name: 'Close preferences', exact: true }).click();
}

async function expectNoHorizontalOverflow(page: Page): Promise<void> {
	const geometry = await page.evaluate(() => ({
		viewport: window.innerWidth,
		content: document.documentElement.scrollWidth,
		overflow: [...document.querySelectorAll('body *')]
			.filter((element) => element.getBoundingClientRect().right > window.innerWidth + 1)
			.slice(0, 12)
			.map((element) => `${element.tagName}.${element.className}`),
	}));
	expect(geometry.content, JSON.stringify(geometry.overflow)).toBeLessThanOrEqual(geometry.viewport);
}

async function capture(page: Page, name: string): Promise<void> {
	if (!captureDirectory) return;
	await mkdir(captureDirectory, { recursive: true });
	await page.evaluate(() => new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
	await page.screenshot({ path: join(captureDirectory, `${name}.png`) });
}

async function createPreset(page: Page): Promise<{ revisionId: string; headers: { Authorization: string } }> {
	const login = await page.request.post('/api/auth/login', {
		data: { username: 'review-visual-admin', password: 'fixture-password', project_key: project },
	});
	expect(login.ok(), await login.text()).toBeTruthy();
	const response = await page.request.post('/api/v2/presets', {
		headers: { Authorization: `Bearer ${(await login.json()).token}` },
		data: {
			name: `Oracle Explorer acceptance ${Date.now()}`,
			settings: {
				preprocessing: { correction_mode: 'none', crop_enabled: false, apply_mask: false },
				segmentation: {
					threshold_method: 'manual', manual_threshold: 90,
					roi_assembly_method: 'connected_components', roi_assembly_connectivity: 8,
					min_area: 10, padding: 4,
				},
				roi_refinement: { method: 'identity', allow_frame_expansion: false },
			},
			compatibility: { scan_modes: [], foreground_polarities: [] },
		},
	});
	expect(response.ok(), await response.text()).toBeTruthy();
	return {
		revisionId: (await response.json()).current_revision.id as string,
		headers: { Authorization: `Bearer ${(await login.json()).token}` },
	};
}

test('Explorer Oracle Builder evidence runs only on demand and withholds stale replies', async ({ page }) => {
	test.setTimeout(90_000);
	await page.setViewportSize({ width: 1440, height: 900 });
	const pageErrors: Error[] = [];
	page.on('pageerror', (error) => pageErrors.push(error));
	await signIn(page);
	await setTheme(page, 'light');
	const { revisionId, headers } = await createPreset(page);
	const evidenceRequests: Request[] = [];
	page.on('request', (request) => {
		if (request.url().endsWith('/api/v2/explorer/oracle-evidence')) evidenceRequests.push(request);
	});

	const catalogResponse = page.waitForResponse((response) => response.url().endsWith('/api/v2/explorer/oracle-models'));
	await page.goto(`/projects/${project}/explorer?asset_id=${assetId}&preset_revision_id=${revisionId}`);
	await expect(page.getByRole('img', { name: /source frame/i })).toBeVisible();
	const refinementResponse = page.waitForResponse((response) => {
		if (!response.url().endsWith('/api/v2/explorer/processing-preview')) return false;
		const body = response.request().postDataJSON();
		return body?.target_stage === 'roi_refinement' && body?.registered_asset_id === assetId;
	});
	await page.getByRole('button', { name: /^ROI refinement/ }).click();
	const classical = await refinementResponse;
	expect(classical.ok(), await classical.text()).toBeTruthy();
	const classicalPayload = await classical.json();
	expect(classicalPayload.preview.refinements.length).toBeGreaterThan(0);
	await expect(page.getByRole('heading', { name: 'ML evidence', exact: true })).toBeVisible();
	const catalog = await catalogResponse;
	expect(catalog.ok(), await catalog.text()).toBeTruthy();
	expect((await catalog.json()).models.map((model: { artifact_id: string }) => model.artifact_id)).toEqual([
		'classifier', 'bad-contract',
	]);
	// Classical processing remains automatic, while the ML boundary remains
	// completely idle until the scientist explicitly asks for evidence.
	expect(evidenceRequests).toHaveLength(0);
	await expect(page.getByRole('button', { name: 'Preview now', exact: true })).toHaveCount(0);

	const framesBefore = await page.request.get(`/api/assets/${assetId}/frames?limit=1`, { headers });
	expect(framesBefore.ok(), await framesBefore.text()).toBeTruthy();
	expect((await framesBefore.json()).frames).toHaveLength(0);
	const evidenceResponse = page.waitForResponse((response) => response.url().endsWith('/api/v2/explorer/oracle-evidence'));
	await page.getByRole('button', { name: 'Run model', exact: true }).click();
	const evidence = await evidenceResponse;
	expect(evidence.ok(), await evidence.text()).toBeTruthy();
	const evidencePayload = await evidence.json();
	expect(evidencePayload.status).toBe('complete');
	expect(evidencePayload.counts.succeeded).toBeGreaterThan(0);
	expect(evidencePayload.provenance).toMatchObject({
		registered_asset_id: assetId,
		model_artifact_id: 'classifier',
		model_fingerprint_sha256: 'f'.repeat(64),
		durable_writes: false,
	});
	await expect(page.getByText('copepod', { exact: true }).first()).toBeVisible();
	await expect(page.locator('.evidence-gallery article').first()).toBeVisible();
	const evidencePanel = page.getByRole('region', { name: 'Oracle Builder ROI evidence', exact: true });
	await expect(evidencePanel.getByRole('button', { name: 'Run model', exact: true })).toBeVisible();
	await expectNoHorizontalOverflow(page);
	await capture(page, 'explorer-oracle-evidence-light-1440x900');

	await page.setViewportSize({ width: 1280, height: 800 });
	await setTheme(page, 'dark');
	await evidencePanel.scrollIntoViewIfNeeded();
	await expect(evidencePanel.getByRole('button', { name: 'Run model', exact: true })).toBeVisible();
	await expectNoHorizontalOverflow(page);
	await capture(page, 'explorer-oracle-evidence-dark-1280x800');

	await page.setViewportSize({ width: 390, height: 820 });
	// Wait for the responsive media-query transition before inspecting the
	// drawer; its desktop close control can detach during this transition.
	await expect(page.locator('.filter-pane')).toHaveCount(0);
	await expect(page.locator('.filter-drawer')).toHaveCount(0);
	await evidencePanel.scrollIntoViewIfNeeded();
	await expect(evidencePanel.getByRole('button', { name: 'Run model', exact: true })).toBeVisible();
	await expectNoHorizontalOverflow(page);
	await capture(page, 'explorer-oracle-evidence-dark-390x820');
	await page.setViewportSize({ width: 1440, height: 900 });
	await expect(page.locator('.filter-pane')).toHaveCount(1);
	const framesAfter = await page.request.get(`/api/assets/${assetId}/frames?limit=1`, { headers });
	expect(framesAfter.ok(), await framesAfter.text()).toBeTruthy();
	expect((await framesAfter.json()).frames).toHaveLength(0);

	// A catalog entry with an incompatible detail contract is rejected by the
	// real Pelagia route. The prior result is withheld as soon as the selected
	// model no longer matches its sealed provenance.
	await page.getByRole('combobox', { name: 'Model', exact: true }).selectOption('bad-contract');
	await expect(page.getByText('The last evidence belongs to another input or processing configuration and is withheld.', { exact: true })).toBeVisible();
	const rejectedResponse = page.waitForResponse((response) => response.url().endsWith('/api/v2/explorer/oracle-evidence'));
	await page.getByRole('button', { name: 'Run model', exact: true }).click();
	const rejected = await rejectedResponse;
	expect(rejected.status()).toBe(422);
	await expect(page.getByRole('alert')).toContainText('requires a classification, embedding, or clustering image model');

	// Start another valid request, then switch configurations while the fake
	// remote runtime is deliberately delayed. The browser aborts its request and
	// never attaches the late reply to the newly active configuration.
	await page.getByRole('combobox', { name: 'Model', exact: true }).selectOption('classifier');
	const lateRequest = page.waitForRequest((request) => request.url().endsWith('/api/v2/explorer/oracle-evidence'));
	await page.getByRole('button', { name: 'Run model', exact: true }).click();
	await lateRequest;
	await page.getByRole('region', { name: 'Explorer presets', exact: true }).getByRole('button', { name: 'New preset', exact: true }).click();
	await expect(page.getByText('Input or processing settings changed. Run the selected model again.', { exact: true })).toBeVisible();
	await expect(page.getByText('The last evidence belongs to another input or processing configuration and is withheld.', { exact: true })).toBeVisible();
	await page.waitForTimeout(800);
	expect(evidenceRequests).toHaveLength(3);
	await expect(page.locator('.evidence-gallery article')).toHaveCount(0);
	expect(pageErrors.map((error) => error.message)).toEqual([]);
});
