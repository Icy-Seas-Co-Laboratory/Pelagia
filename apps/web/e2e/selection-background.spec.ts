import { expect, test, type Page } from '@playwright/test';
import { mkdir } from 'node:fs/promises';
import { join } from 'node:path';

const project = process.env.PELAGIA_REVIEW_PROJECT_KEY;
const generation = process.env.PELAGIA_REVIEW_GENERATION_ID;
async function theme(page: Page, value: 'light' | 'dark') {
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('button', { name: 'Preferences', exact: true }).click();
	await page.getByLabel('Color theme').selectOption(value);
	await page.getByRole('button', { name: 'Close preferences' }).click();
}
async function capture(page: Page, name: string) {
	const directory = process.env.PELAGIA_REVIEW_SCREENSHOTS;
	if (!directory) return;
	await mkdir(directory, { recursive: true });
	await page.screenshot({ path: join(directory, `${name}.png`) });
}

test('Scientific selection uses distinct background fills and retains keyboard focus', async ({ page }) => {
	test.skip(!project || !generation, 'Requires the isolated scientific workbench fixture.');
	await page.setViewportSize({ width: 1440, height: 900 });
	await page.goto('/');
	await page.getByLabel('Username').fill('review-visual-admin');
	await page.getByLabel('Password').fill('fixture-password');
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
	await page.getByRole('group', { name: 'Available projects' }).getByText(project!, { exact: true }).click();
	await page.goto(`/projects/${project}/process`);
	const row = page.getByRole('table', { name: 'Project assets', exact: true }).locator('tbody tr').first();
	await row.click();
	const focused = await row.evaluate((element) => getComputedStyle(element).backgroundColor);
	await row.click();
	await expect(row).toHaveClass(/chosen/);
	const selected = await row.evaluate((element) => getComputedStyle(element).backgroundColor);
	expect(selected).not.toBe(focused);
	await expect(row).toHaveCSS('outline-style', 'none');
	await capture(page, 'selection-process-background-light');
	await page.goto(`/projects/${project}/review?generation=${generation}`);
	const tiles = page.getByRole('region', { name: 'ROI gallery', exact: true }).getByRole('button', { name: /^ROI / });
	await expect(tiles.first()).toBeVisible();
	for (const mode of ['light', 'dark'] as const) {
		await theme(page, mode);
		const ordinary = await tiles.nth(1).evaluate((element) => getComputedStyle(element).backgroundColor);
		await tiles.first().click();
		if (await tiles.first().getAttribute('aria-pressed') !== 'true') await tiles.first().dblclick();
		await expect(tiles.first()).toHaveAttribute('aria-pressed', 'true');
		const fill = await tiles.first().evaluate((element) => getComputedStyle(element).backgroundColor);
		expect(fill).not.toBe(ordinary);
		await expect(tiles.first()).toHaveCSS('outline-style', 'none');
		await expect(tiles.first()).toHaveCSS('box-shadow', 'none');
		await capture(page, `selection-review-background-${mode}`);
	}
	// Keyboard focus remains a separate accessible cue, even on selected items.
	await tiles.first().focus();
	await page.keyboard.press('Tab');
	await page.keyboard.press('Shift+Tab');
	await expect(tiles.first()).toHaveCSS('outline-style', 'solid');
});
