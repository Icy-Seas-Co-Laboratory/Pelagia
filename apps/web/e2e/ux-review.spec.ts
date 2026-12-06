import { expect, test, type Page } from '@playwright/test';
import { mkdir } from 'node:fs/promises';
import { join } from 'node:path';

const project = process.env.PELAGIA_REVIEW_PROJECT_KEY;
test.skip(!project, 'Run with the isolated tests/test_review_ui.py fixture.');

async function capture(page: Page, name: string) {
	const directory = process.env.PELAGIA_REVIEW_SCREENSHOTS;
	if (directory) { await mkdir(directory, { recursive: true }); await page.screenshot({ path: join(directory, `${name}.png`) }); }
}
async function theme(page: Page, value: 'light' | 'dark') {
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('button', { name: 'Preferences', exact: true }).click();
	await page.getByLabel('Color theme').selectOption(value);
	await page.getByRole('button', { name: 'Close preferences', exact: true }).click();
}
test('UX review export starts from ROI selection and preserves exact-result access', async ({ page }) => {
	await page.setViewportSize({ width: 1440, height: 900 });
	await page.goto('/');
	await page.getByLabel('Username').fill('review-visual-admin');
	await page.getByLabel('Password').fill('fixture-password');
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
	await page.getByRole('group', { name: 'Available projects' }).getByText(project!, { exact: true }).click();
	await page.goto(`/projects/${project}/export`);
	await expect(page.getByRole('heading', { name: 'Choose ROIs to export', exact: true })).toBeVisible();
	const review = page.getByRole('link', { name: 'Choose ROIs in Review', exact: true });
	await expect(review).toHaveAttribute('href', `/projects/${project}/review`);
	await expect(page.getByLabel('Generation UUID', { exact: true })).toHaveCount(0);
	await theme(page, 'light');
	await capture(page, 'ux-export-light-1440x900');
	await page.getByRole('button', { name: 'Export a specific processing result…', exact: true }).click();
	await expect(page.getByLabel('Generation UUID', { exact: true })).toBeVisible();
	await expect(page.getByRole('button', { name: 'Preview geometry', exact: true })).toBeDisabled();
	await theme(page, 'dark');
	await page.setViewportSize({ width: 1280, height: 800 });
	await capture(page, 'ux-export-dark-1280x800');
	await page.setViewportSize({ width: 390, height: 820 });
	await capture(page, 'ux-export-dark-390x820');
	expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(1);
	await review.click();
	await expect(page.getByRole('region', { name: 'ROI gallery', exact: true })).toBeVisible();
});
