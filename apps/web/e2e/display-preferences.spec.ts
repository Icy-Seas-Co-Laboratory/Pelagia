import { expect, test, type Page } from '@playwright/test';

const project = process.env.PELAGIA_REVIEW_PROJECT_KEY;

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

async function openPreferences(page: Page): Promise<void> {
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('button', { name: 'Preferences', exact: true }).click();
	await expect(page.getByRole('dialog', { name: 'Preferences' })).toBeVisible();
}

async function rootFontSize(page: Page): Promise<string> {
	return page.locator('html').evaluate((node) => getComputedStyle(node).fontSize);
}

test('scientific Review workbench keeps display preferences in account menu', async ({ page }) => {
	await page.setViewportSize({ width: 1280, height: 800 });
	await signIn(page);

	const railFooter = page.getByLabel('Scientific workspace status');
	await expect(railFooter).toBeVisible();
	await expect(railFooter.locator('select, input[type="checkbox"]')).toHaveCount(0);
	await expect(railFooter.getByText(/sidebar theme|invert images/i)).toHaveCount(0);
	await expect(page.getByLabel('Active project')).toBeVisible();
	await expect(page.getByRole('navigation', { name: 'Workspace modes' })).toBeVisible();
	await expect(page.getByLabel('Application status')).toBeVisible();

	await openPreferences(page);
	const dialog = page.getByRole('dialog', { name: 'Preferences' });
	const colorTheme = dialog.getByLabel('Color theme');
	const textSize = dialog.getByLabel('Text size');
	await expect(colorTheme).toBeVisible();
	await expect(textSize.locator('option')).toHaveText(['Small', 'Medium', 'Large']);
	await textSize.selectOption('small');
	await expect(page.locator('html')).toHaveAttribute('data-text-size', 'small');
	expect(await rootFontSize(page)).toBe('14px');
	await textSize.selectOption('medium');
	await expect(page.locator('html')).toHaveAttribute('data-text-size', 'medium');
	expect(await rootFontSize(page)).toBe('16px');

	await colorTheme.selectOption('dark');
	await textSize.selectOption('large');
	await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
	await expect(page.locator('html')).toHaveAttribute('data-text-size', 'large');
	expect(await rootFontSize(page)).toBe('18px');
	const desktopGeometry = await page.evaluate(() => ({ width: window.innerWidth, scrollWidth: document.documentElement.scrollWidth }));
	expect(desktopGeometry.scrollWidth).toBeLessThanOrEqual(desktopGeometry.width);
	await dialog.getByRole('button', { name: 'Close preferences', exact: true }).click();

	await page.reload();
	await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
	await expect(page.locator('html')).toHaveAttribute('data-text-size', 'large');
	expect(await rootFontSize(page)).toBe('18px');
	await expect(page).toHaveURL(`/projects/${project}/process`);
	await page.getByRole('navigation', { name: 'Workspace modes' }).getByRole('link', { name: /^Review$/i }).click();
	await expect(page).toHaveURL(`/projects/${project}/review`);
	await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
	await expect(page.locator('html')).toHaveAttribute('data-text-size', 'large');

	await openPreferences(page);
	await dialog.getByLabel('Text size').selectOption('medium');
	await dialog.getByLabel('Color theme').selectOption('light');
	await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
	await expect(page.locator('html')).toHaveAttribute('data-text-size', 'medium');
	expect(await rootFontSize(page)).toBe('16px');
	await dialog.getByRole('button', { name: 'Close preferences', exact: true }).click();
});
