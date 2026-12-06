import { expect, test, type Page } from '@playwright/test';
import { mkdir } from 'node:fs/promises';
import { join } from 'node:path';

const project = process.env.PELAGIA_REVIEW_PROJECT_KEY;
const captures = process.env.PELAGIA_REVIEW_SCREENSHOTS;
test.skip(!project, 'Requires the managed Pelagia Review fixture.');

async function signIn(page: Page) {
	await page.goto('/');
	await page.getByLabel('Username').fill('review-visual-admin');
	await page.getByLabel('Password').fill('fixture-password');
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
	await page.getByRole('group', { name: 'Available projects' }).getByText(project!, { exact: true }).click();
	await page.goto(`/projects/${project}/review`);
	await expect(page.getByRole('region', { name: 'ROI gallery', exact: true })).toBeVisible();
}
async function capture(page: Page, name: string) { if (captures) { await mkdir(captures, { recursive: true }); await page.screenshot({ path: join(captures, `${name}.png`) }); } }
async function theme(page: Page, color: 'light' | 'dark') {
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('button', { name: 'Preferences', exact: true }).click();
	await page.getByLabel('Color theme').selectOption(color);
	await page.getByRole('button', { name: 'Close preferences', exact: true }).click();
}

test('Review collection working sets', async ({ page }) => {
	test.setTimeout(120_000);
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	const tiles = page.getByRole('button', { name: /^ROI / });
	const first = tiles.nth(0), second = tiles.nth(1);
	const originalFocusId = await first.getAttribute('id');
	await first.click();
	const inspector = page.getByRole('complementary', { name: 'Selected observation' });
	const annotationBefore = await inspector.getByRole('heading', { name: 'Human annotation' }).locator('..').innerText();
	const add = inspector.getByRole('combobox', { name: 'Add ROI to collection' });
	await add.fill('Focused collection');
	await add.press('Enter');
	await expect(inspector.getByRole('button', { name: 'Focused collection ×', exact: true })).toBeVisible();
	await inspector.getByRole('button', { name: 'Focused collection ×', exact: true }).click();
	await expect(inspector.getByText('Unfiled', { exact: true })).toBeVisible();

	// The first double-click focuses and toggles selection; the second gives an
	// exact two-ROI frozen operation without relying on loaded-page breadth.
	await first.dblclick();
	await second.dblclick();
	await expect(page.getByRole('button', { name: 'Clear observation selection', exact: true })).toHaveText('2 selected ×');
	await page.getByRole('button', { name: 'Collection actions', exact: true }).click();
	const manager = page.getByRole('region', { name: 'Manage ROI collections' });
	const destination = manager.getByRole('combobox', { name: 'Destination collection' });
	await destination.fill('Batch collection');
	await destination.press('Enter');
	await manager.getByLabel('Collection operation target').selectOption('selected');
	await manager.getByLabel('Collection membership action').selectOption('add');
	await manager.getByRole('button', { name: 'Apply collection action', exact: true }).click();
	await expect(manager.getByRole('status')).toContainText('2/2 processed', { timeout: 45_000 });
	await manager.getByRole('button', { name: 'Show collection', exact: true }).click();
	await expect(page.getByText(/2 matching ROIs/)).toBeVisible();
	await expect(page.getByRole('button', { name: /^ROI / })).toHaveCount(2);
	await page.locator(`[id="${originalFocusId}"]`).click();
	await expect.poll(async () => (await inspector.getByRole('heading', { name: 'Human annotation' }).locator('..').innerText()).replace(/\s+/g, '')).toBe(annotationBefore.replace(/\s+/g, ''));
	await theme(page, 'light'); await capture(page, 'review-collections-light-1440');
	await theme(page, 'dark'); await capture(page, 'review-collections-dark-1440');
	await page.setViewportSize({ width: 390, height: 820 }); await capture(page, 'review-collections-dark-390');
	await expect(page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).resolves.toBe(true);
});
