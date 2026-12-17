import { expect, test, type Page } from '@playwright/test';
import { mkdir } from 'node:fs/promises';
import { join } from 'node:path';

const project = process.env.PELAGIA_REVIEW_PROJECT_KEY;
const captures = process.env.PELAGIA_REVIEW_SCREENSHOTS;

test.skip(!project, 'Run with the isolated tests/test_review_ui.py fixture.');

async function signIn(page: Page): Promise<void> {
	await page.goto('/');
	await page.getByLabel('Username').fill('review-visual-admin');
	await page.getByLabel('Password').fill('fixture-password');
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
	await page.getByRole('group', { name: 'Available projects' }).getByText(project!, { exact: true }).click();
	await page.goto('/administration');
	await expect(page.getByRole('heading', { name: 'Projects', exact: true })).toBeVisible();
}

async function setTheme(page: Page, value: 'light' | 'dark'): Promise<void> {
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('button', { name: 'Preferences', exact: true }).click();
	await page.getByLabel('Color theme').selectOption(value);
	await page.getByRole('button', { name: 'Close preferences', exact: true }).click();
	await expect(page.locator('html')).toHaveAttribute('data-theme', value);
}

async function capture(page: Page, name: string): Promise<void> {
	if (!captures) return;
	await mkdir(captures, { recursive: true });
	await page.screenshot({ path: join(captures, `${name}.png`) });
}

async function expectNoHorizontalOverflow(page: Page): Promise<void> {
	const geometry = await page.evaluate(() => ({ viewport: innerWidth, content: document.documentElement.scrollWidth }));
	expect(geometry.content).toBeLessThanOrEqual(geometry.viewport + 1);
}

test('administration keeps projects and people task-focused across themes and viewports', async ({ page }) => {
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	await setTheme(page, 'light');

	const sections = page.getByRole('navigation', { name: 'Administration sections', exact: true });
	const main = page.locator('main.administration-main');
	const desktopNav = await sections.boundingBox();
	const desktopMain = await main.boundingBox();
	if (!desktopNav || !desktopMain) throw new Error('Administration desktop shell did not render.');
	expect(desktopNav.x + desktopNav.width).toBeLessThanOrEqual(desktopMain.x + 1);

	await sections.getByRole('button', { name: 'Projects', exact: true }).click();
	const projects = page.getByRole('region', { name: 'Project administration', exact: true });
	const projectTable = projects.getByRole('table');
	await expect(projectTable).toBeVisible();
	await projectTable.getByRole('button', { name: project!, exact: true }).click();
	const details = projects.getByRole('complementary', { name: 'Project details', exact: true });
	await expect(details).toContainText(project!);
	await expect(projects.getByRole('region', { name: 'Server disk space' })).toContainText('free of');
	const storage = details.getByRole('region', { name: 'Storage estimate' });
	await expect(storage.getByText('Recorded ROI and mask payloads')).toBeVisible();
	await expect(storage.getByText(/\d+ registrations/)).toBeVisible();
	const archives = details.getByRole('region', { name: 'Project archives' });
	await expect(archives.getByText('No archive copies registered.')).toBeVisible();
	await archives.getByRole('button', { name: 'Preview archive scope' }).click();
	await expect(archives.getByText('Known database rows')).toBeVisible();
	await expect(archives.getByText('Distinct payload references')).toBeVisible();
	await expectNoHorizontalOverflow(page);
	await capture(page, 'ux-administration-projects-light-1440x900');

	await sections.getByRole('button', { name: 'People', exact: true }).click();
	const people = page.getByRole('table', { name: 'People', exact: true });
	await expect(people).toBeVisible();
	await people.getByRole('button', { name: /review-visual-admin/ }).click();
	const membership = page.getByRole('group', { name: 'Project membership', exact: true });
	await expect(membership).toBeVisible();
	await expect(membership.getByLabel('Project', { exact: true })).toBeEnabled();
	await expect(page.getByText('Loading memberships…', { exact: true })).toHaveCount(0);
	await capture(page, 'ux-administration-people-light-1440x900');

	await setTheme(page, 'dark');
	await page.setViewportSize({ width: 1280, height: 800 });
	await expectNoHorizontalOverflow(page);
	await capture(page, 'ux-administration-people-dark-1280x800');

	await page.route('**/storage-usage?estimate=true', async (route) => {
		const response = await route.fetch();
		const estimate = await response.json();
		await route.fulfill({ response, json: { ...estimate, kvstore_file_bytes: null, dedicated_storage: { used_bytes: 1048576, stats_stale: false } } });
	});
	await sections.getByRole('button', { name: 'Projects', exact: true }).click();
	await projectTable.getByRole('button', { name: project!, exact: true }).click();
	await expect(storage.getByText('Recorded ROI and mask payloads')).toBeVisible();
	await expect(storage.getByText('Dedicated SkerryKV disk use')).toBeVisible();
	await expect(storage.getByText('1 MiB', { exact: true })).toBeVisible();
	await capture(page, 'ux-administration-projects-dark-1280x800');
	await page.setViewportSize({ width: 390, height: 820 });
	await expectNoHorizontalOverflow(page);
	const narrowNav = await sections.boundingBox();
	const narrowMain = await main.boundingBox();
	if (!narrowNav || !narrowMain) throw new Error('Administration narrow shell did not render.');
	expect(narrowNav.y + narrowNav.height).toBeLessThanOrEqual(narrowMain.y + 1);
	await expect(page.getByRole('button', { name: 'User menu', exact: true })).toBeVisible();
	await details.scrollIntoViewIfNeeded();
	await capture(page, 'ux-administration-projects-dark-390x820');

	await details.getByRole('button', { name: 'Deactivate project', exact: true }).click();
	await details.getByRole('button', { name: 'Cancel', exact: true }).click();
	await expect(details.getByRole('button', { name: 'Deactivate project', exact: true })).toBeEnabled();
	await details.getByRole('button', { name: 'Deactivate project', exact: true }).click();
	await details.getByRole('button', { name: 'Confirm deactivation', exact: true }).click();
	await expect(details.getByText('Project deactivated.')).toBeVisible();
	await expect(page.locator('.administration-footer')).toContainText('No active project');
	await expect(projectTable.getByRole('row', { name: new RegExp(project!) })).toContainText('Inactive');
	await details.getByRole('button', { name: 'Activate project', exact: true }).click();
	await expect(details.getByText('Project activated.')).toBeVisible();

	await sections.getByRole('button', { name: 'People', exact: true }).click();
	await expect(page.locator('form.new-person')).toBeVisible();
	await capture(page, 'ux-administration-people-dark-390x820');
});
