import { expect, test, type Page } from '@playwright/test';
import { mkdir } from 'node:fs/promises';
import { join } from 'node:path';

const project = process.env.PELAGIA_REVIEW_PROJECT_KEY;
test.skip(!project, 'Run from tests/test_review_ui.py with the isolated project fixture.');

async function capture(page: Page, name: string): Promise<void> {
	const directory = process.env.PELAGIA_REVIEW_SCREENSHOTS;
	if (!directory) return;
	await mkdir(directory, { recursive: true });
	await page.screenshot({ path: join(directory, `${name}.png`) });
}

async function theme(page: Page, color: 'light' | 'dark'): Promise<void> {
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('button', { name: 'Preferences', exact: true }).click();
	await page.getByLabel('Color theme').selectOption(color);
	await page.getByRole('button', { name: 'Close preferences', exact: true }).click();
}

async function signIn(page: Page): Promise<void> {
	await page.goto('/');
	await page.getByLabel('Username').fill('review-visual-admin');
	await page.getByLabel('Password').fill('fixture-password');
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
	await page.getByRole('group', { name: 'Available projects' }).getByText(project!, { exact: true }).click();
	await expect(page).toHaveURL(`/projects/${project}`);
}

test('Import and Process list tables use headers for server sorting and a column gear', async ({ page }) => {
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	const nav = page.getByRole('navigation', { name: 'Workspace modes' });
	await nav.getByRole('link', { name: 'Import', exact: true }).click();
	await page.getByRole('button', { name: 'Add assets', exact: true }).click();
	await page.getByRole('button', { name: 'import', exact: true }).click();

	const sourceTable = page.getByRole('table', { name: 'Import source table', exact: true });
	await expect(sourceTable).toBeVisible();
	await page.getByRole('button', { name: 'Configure table columns', exact: true }).click();
	await page.getByRole('checkbox', { name: 'Modified', exact: true }).uncheck();
	await page.keyboard.press('Escape');
	await expect(sourceTable.getByRole('columnheader', { name: 'Modified', exact: true })).toHaveCount(0);
	const sourceSort = page.waitForResponse((response) => {
		const url = new URL(response.url());
		return url.pathname.endsWith('/v2/imports/browse') && url.searchParams.get('sort') === 'size' && url.searchParams.get('direction') === 'asc';
	});
	const sourceSize = sourceTable.getByRole('columnheader', { name: /^Size/ });
	await sourceSize.getByRole('button').click();
	await sourceSort;
	await expect(sourceSize).toHaveAttribute('aria-sort', 'ascending');

	await nav.getByRole('link', { name: 'Process', exact: true }).click();
	const assetTable = page.getByRole('table', { name: 'Project assets', exact: true });
	await expect(assetTable).toBeVisible();
	const assetSort = page.waitForResponse((response) => {
		const url = new URL(response.url());
		return url.pathname.endsWith('/v2/assets') && url.searchParams.get('sort') === 'size' && url.searchParams.get('direction') === 'asc';
	});
	const assetSize = assetTable.getByRole('columnheader', { name: /^Size/ });
	await assetSize.getByRole('button').click();
	await assetSort;
	await expect(assetSize).toHaveAttribute('aria-sort', 'ascending');
	await theme(page, 'light');
	await capture(page, 'list-headers-light-1440x900');
	await theme(page, 'dark');
	await page.getByRole('button', { name: 'Configure table columns', exact: true }).click();
	await capture(page, 'list-columns-dark-1440x900');
	await page.getByRole('checkbox', { name: 'Size', exact: true }).uncheck();
	await page.keyboard.press('Escape');
	await expect(assetTable.getByRole('columnheader', { name: /^Size/ })).toHaveCount(0);
	await page.setViewportSize({ width: 390, height: 820 });
	expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
	await page.getByRole('button', { name: 'Configure table columns', exact: true }).click();
	await expect(page.getByRole('checkbox', { name: 'Size', exact: true })).toBeInViewport();
	await capture(page, 'list-columns-dark-390x820');
});
