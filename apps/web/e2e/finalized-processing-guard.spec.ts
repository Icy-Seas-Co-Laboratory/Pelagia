import { expect, test, type Page } from '@playwright/test';
import { mkdir } from 'node:fs/promises';
import { join } from 'node:path';

const project = process.env.PELAGIA_REVIEW_PROJECT_KEY;
const captures = process.env.PELAGIA_REVIEW_SCREENSHOTS;
test.skip(!project, 'Requires the isolated Review fixture.');

async function capture(page: Page, name: string): Promise<void> {
	if (!captures) return;
	await mkdir(captures, { recursive: true });
	await page.screenshot({ path: join(captures, `${name}.png`) });
}
async function theme(page: Page, color: 'light' | 'dark'): Promise<void> {
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('button', { name: 'Preferences', exact: true }).click();
	await page.getByLabel('Color theme').selectOption(color);
	await page.getByRole('button', { name: 'Close preferences', exact: true }).click();
}

test('finalized projects block new processing while Review remains available', async ({ page }) => {
	await page.setViewportSize({ width: 1440, height: 900 });
	await page.goto('/');
	await page.getByLabel('Username').fill('review-visual-admin');
	await page.getByLabel('Password').fill('fixture-password');
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
	await page.getByRole('group', { name: 'Available projects' }).getByText(project!, { exact: true }).click();
	await expect(page).toHaveURL(new RegExp(`/projects/${project}(?:/|$)`));
	const finalization = '00000000-0000-4000-8000-000000000111';
	await page.route('**/v2/project-finalization', async (route) => {
		await route.fulfill({ json: { lifecycle: { state: 'finalized', revision: 9, active_finalization_id: finalization }, finalization: { id: finalization, status: 'completed', observation_count: 240, asset_count: 1, evidence_count: 0 } } });
	});
	await page.route(`**/v2/project-finalizations/${finalization}/products`, async (route) => route.fulfill({ json: { products: [] } }));
	await page.goto(`/projects/${project}/process`);
	const guard = page.getByRole('region', { name: 'Processing unavailable', exact: true });
	await expect(guard).toBeVisible();
	await expect(guard).toContainText('Choose Revert to Processing to run new processing steps.');
	await capture(page, 'finalized-processing-guard-light-1440x900');
	await theme(page, 'dark');
	await capture(page, 'finalized-processing-guard-dark-1440x900');
	await guard.getByRole('button', { name: 'Revert to Processing', exact: true }).click();
	await expect(page.getByRole('dialog', { name: 'Revert to Processing', exact: true })).toBeVisible();
	await page.getByRole('dialog', { name: 'Revert to Processing', exact: true }).getByRole('button', { name: 'Cancel', exact: true }).click();
	await page.goto(`/projects/${project}/import/archive`);
	await expect(guard).toBeVisible();
	await expect(page.locator('.archive-form')).toHaveCount(1);
	expect(await page.locator('.archive-form').evaluate((element) => Boolean(element.closest('[inert]')))).toBe(true);
	await page.goto(`/projects/${project}/review`);
	await expect(page.getByRole('heading', { name: 'ROIs', exact: true })).toBeVisible();
	await page.setViewportSize({ width: 390, height: 820 });
	await page.goto(`/projects/${project}/process`);
	await expect(guard).toBeVisible();
	expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
	await capture(page, 'finalized-processing-guard-dark-390x820');
});
