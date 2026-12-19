import { expect, test, type Page } from '@playwright/test';
import { mkdir } from 'node:fs/promises';
import { join } from 'node:path';

const project = process.env.PELAGIA_REVIEW_PROJECT_KEY;
const fixture = process.env.PELAGIA_REVIEW_MODEL_SOURCES?.startsWith('{') ? JSON.parse(process.env.PELAGIA_REVIEW_MODEL_SOURCES) as { artifact_a: string; artifact_b: string; roi_id: string; roi_a_only: string } : null;
const captures = process.env.PELAGIA_REVIEW_SCREENSHOTS;
test.skip(!project || !fixture, 'Requires the isolated model-source Review fixture.');
async function capture(page: Page, name: string) { if (captures) { await mkdir(captures, { recursive: true }); await page.screenshot({ path: join(captures, `${name}.png`) }); } }
async function theme(page: Page, color: 'light' | 'dark') {
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('button', { name: 'Preferences', exact: true }).click();
	await page.getByLabel('Color theme').selectOption(color);
	await page.getByRole('button', { name: 'Close preferences', exact: true }).click();
}
async function search(page: Page, id: string) {
	await page.getByLabel('Search observations', { exact: true }).fill(id);
	await expect(page.locator('.gallery-toolbar [role="status"]').first()).toHaveText('· 1 matching ROIs');
	await page.locator(`#observation-tile-${id}`).click();
}

test('Review registry parity uses model sources and automatic evidence', async ({ page }) => {
	test.setTimeout(90_000);
	await page.setViewportSize({ width: 1440, height: 900 });
	const requests: string[] = [];
	page.on('request', (request) => requests.push(request.url()));
	await page.goto('/');
	await page.getByLabel('Username').fill('review-visual-admin');
	await page.getByLabel('Password').fill('fixture-password');
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
	await page.getByRole('group', { name: 'Available projects' }).getByText(project!, { exact: true }).click();
	await expect(page).toHaveURL(new RegExp(`/projects/${project}(?:/|$)`));
	await page.goto(`/projects/${project}/review`);
	await page.getByRole('button', { name: 'Annotate', exact: true }).click();
	const rail = page.getByRole('complementary', { name: 'Filters', exact: true });
	await expect(rail.getByRole('region', { name: 'Annotation state' })).toBeVisible();
	for (const label of ['All', 'Unlabeled', 'Labeled']) await expect(rail.getByRole('button', { name: label, exact: true })).toBeVisible();
	await expect(rail.getByLabel('Filter by review decision')).toBeVisible();
	for (const label of ['Labels', 'Filters', 'ML', 'Source']) await expect(rail.getByRole('tab', { name: label, exact: true })).toBeVisible();
	await expect(rail.locator('.filter-rail > details')).toHaveCount(0);
	await expect(rail.getByRole('heading', { name: 'Taxonomy', exact: true })).toBeVisible();
	await expect(rail.getByRole('heading', { name: 'Taxonomy', exact: true })).toBeInViewport();
	await expect(rail).not.toContainText('Alternative generations may describe the same targets');
	await expect(page.getByLabel('Model evidence run', { exact: true })).toHaveCount(0);
	await rail.getByRole('tab', { name: 'ML', exact: true }).click();
	const coverage = rail.getByLabel('Evidence coverage', { exact: true });
	await coverage.selectOption('with');
	await expect(page.locator('.gallery-toolbar [role="status"]').first()).toHaveText('· 3 matching ROIs');
	await expect(page.locator(`#observation-tile-${fixture!.roi_id}`)).toBeVisible();
	await coverage.selectOption('any');
	await rail.getByRole('tab', { name: 'Labels', exact: true }).click();
	await search(page, fixture!.roi_id);
	const inspector = page.getByRole('complementary', { name: 'Selected observation' });
	const evidence = inspector.locator('.model-evidence');
	await expect(evidence).toBeVisible();
	await expect(evidence.locator('.decision strong')).toHaveText('Alpha');
	await expect(evidence.getByLabel('Prototype comparison')).toBeVisible();
	await expect(page.locator(`#observation-tile-${fixture!.roi_id} .caption strong`)).not.toHaveText(/^ROI /);
	await rail.getByRole('tab', { name: 'ML', exact: true }).click();
	await rail.locator('.rail-tab-panel').evaluate((panel) => { panel.scrollTop = panel.scrollHeight; });
	await expect(rail.getByRole('region', { name: 'Annotation state' })).toBeInViewport();
	const model = page.getByLabel('ML model source', { exact: true });
	await expect(model.locator('option')).toHaveCount(3);
	await expect(model.locator(`option[value="${fixture!.artifact_a}"]`)).toHaveCount(1);
	await model.selectOption(fixture!.artifact_a);
	await expect(page).toHaveURL(new RegExp(`model_source=${fixture!.artifact_a}`));
	await expect(evidence.locator('.decision strong')).toHaveText('Beta');
	await expect(evidence.getByLabel('Prototype comparison')).toContainText('Alpha');
	await expect(evidence.getByLabel('Prototype comparison')).toContainText('Disagree');
	await expect(page.locator(`#observation-tile-${fixture!.roi_id} .ml-confidence`)).toHaveText('ML 91.0%');
	const disagreementQuery = page.waitForRequest((request) => request.method() === 'POST'
		&& new URL(request.url()).pathname.endsWith('/v2/query/observations')
		&& request.postDataJSON()?.evidence_disagreement === true);
	await rail.getByLabel('Classifier differs from prototype', { exact: true }).check();
	await disagreementQuery;
	await expect(page.locator(`#observation-tile-${fixture!.roi_id} .disagreement`)).toBeVisible();
	await rail.getByLabel('Classifier differs from prototype', { exact: true }).uncheck();
	await search(page, fixture!.roi_a_only);
	await expect(evidence.locator('.decision strong')).toHaveText('Alpha');
	await search(page, fixture!.roi_id);
	await expect(evidence.locator('.decision strong')).toHaveText('Beta');
	await expect.poll(() => requests.filter((url) => url.includes('/v2/review/inference-runs')).length).toBe(0);
	await page.getByLabel('Auto-advance', { exact: true }).uncheck();
	const review = inspector.getByRole('region', { name: 'Focused ROI review actions' });
	await review.getByRole('button', { name: 'Flag', exact: true }).click();
	await expect(review.getByText('Review: Flagged', { exact: true })).toBeVisible({ timeout: 30_000 });
	await review.getByRole('button', { name: 'Verify', exact: true }).click();
	await expect(review.getByText('Review: Verified', { exact: true })).toBeVisible({ timeout: 30_000 });
	await page.getByLabel('Search classifications', { exact: true }).fill('Beta');
	await page.getByLabel('Search classifications', { exact: true }).press('Enter');
	await expect(page.locator(`#observation-tile-${fixture!.roi_id} .caption strong`)).toHaveText('Beta');
	await rail.getByRole('tab', { name: 'ML', exact: true }).click();
	await expect(review.getByRole('button', { name: 'Verify', exact: true })).toBeInViewport();
	await capture(page, 'review-registry-model-light-1440x900');
	await theme(page, 'dark');
	await capture(page, 'review-registry-model-dark-1440x900');
	await page.getByLabel('Search observations', { exact: true }).fill('');
	await expect(page.locator('.gallery-toolbar [role="status"]').first()).toHaveText('· 240 matching ROIs');
	await page.getByRole('button', { name: 'Select all matching (240)', exact: true }).click();
	await expect(page.getByRole('region', { name: 'Batch annotation tools' })).toContainText('240 matching ROIs');
	await expect(page.getByRole('button', { name: 'Export 240 selected', exact: true })).toBeVisible();
	await page.setViewportSize({ width: 1280, height: 800 });
	await capture(page, 'review-registry-model-dark-1280x800');
	await page.setViewportSize({ width: 390, height: 820 });
	expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
	await page.getByRole('button', { name: 'Open filters', exact: true }).click();
	await expect(rail.getByRole('tab', { name: 'Labels', exact: true })).toBeVisible();
	await capture(page, 'review-registry-model-dark-390x820');
});
