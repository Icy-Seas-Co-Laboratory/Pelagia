import { expect, test, type Page } from '@playwright/test';

const project = process.env.PELAGIA_REVIEW_PROJECT_KEY;
const offPage = process.env.PELAGIA_REVIEW_OFF_PAGE_ID;
const archivedId = '4e4f5a60-7a8b-4c9d-a1b2-123456789abc';

test.skip(!project || !offPage, 'Requires the isolated Review fixture with a record outside the first result page.');

async function signIn(page: Page): Promise<void> {
	await page.goto('/');
	await page.getByLabel('Username').fill('review-visual-admin');
	await page.getByLabel('Password').fill('fixture-password');
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
	await page.getByRole('group', { name: 'Available projects' }).getByText(project!, { exact: true }).click();
	await expect(page).toHaveURL(`/projects/${project}`);
}

async function openUuidSearch(page: Page): Promise<void> {
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('link', { name: 'Find by UUID', exact: true }).click();
	await expect(page).toHaveURL('/search');
	await expect(page.getByRole('heading', { name: 'Find by UUID', exact: true })).toBeVisible();
}

async function assertNoHorizontalOverflow(page: Page): Promise<void> {
	const width = await page.evaluate(() => ({ viewport: innerWidth, content: document.documentElement.scrollWidth }));
	expect(width.content).toBeLessThanOrEqual(width.viewport + 1);
}

test('UUID search presents offline archive breadcrumbs and opens a live off-page ROI in Review', async ({ page }) => {
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	await openUuidSearch(page);

	// Archive metadata is intentionally mocked. The live lookup below verifies the
	// actual isolated fixture and the UUID-to-Review transition separately.
	await page.route(`**/v2/search/uuid/${archivedId}`, async (route) => {
		await route.fulfill({
			contentType: 'application/json',
			body: JSON.stringify({
				archive_index: 'ready',
				matches: [{
					id: archivedId,
					kind: 'observation',
					project_id: 'b8a1e59b-0bb8-47c8-9cfe-ef4fd1da6d6b',
					project_key: 'detached-project',
					project_name: 'Detached project',
					state: 'archived',
					archive: {
						id: 'd44ae8f5-f9ce-4327-8f09-9d67553a24ea',
						copy_id: '0fd42e01-3bf8-4bb8-99da-8798164ef824',
						artifact_name: 'detached-project-2025-07-14.tar.gz',
						exported_at: '2025-07-14T10:30:00Z',
						locator: '/network/archive/detached-project-2025-07-14.tar.gz',
						availability: 'offline',
						checked_at: '2025-07-15T08:00:00Z'
					}
				}]
			})
		});
	});
	await page.getByLabel('Record UUID', { exact: true }).fill(archivedId);
	await page.getByRole('button', { name: 'Search', exact: true }).click();
	const archived = page.getByRole('article').filter({ hasText: 'detached-project-2025-07-14.tar.gz' });
	await expect(archived).toContainText('Archived');
	await expect(archived).toContainText('Exported');
	await expect(archived).toContainText('2025');
	await expect(archived).toContainText('Archive availability: offline.');
	await expect(archived).toContainText('Last checked');
	await archived.getByText('Archive reference', { exact: true }).click();
	await expect(archived).toContainText('/network/archive/detached-project-2025-07-14.tar.gz');

	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('button', { name: 'Preferences', exact: true }).click();
	await page.getByLabel('Color theme', { exact: true }).selectOption('dark');
	await page.getByRole('button', { name: 'Close preferences', exact: true }).click();
	await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
	await page.setViewportSize({ width: 390, height: 820 });
	await assertNoHorizontalOverflow(page);

	await page.setViewportSize({ width: 1440, height: 900 });
	const liveRequest = page.waitForResponse((response) => response.request().method() === 'GET'
		&& new URL(response.url()).pathname.endsWith(`/v2/search/uuid/${offPage}`));
	await page.getByLabel('Record UUID', { exact: true }).fill(offPage!);
	await page.getByRole('button', { name: 'Search', exact: true }).click();
	expect((await liveRequest).ok()).toBeTruthy();
	const live = page.getByRole('article').filter({ hasText: offPage! });
	await expect(live).toContainText('Online');
	await live.getByRole('button', { name: 'Open in project', exact: true }).click();
	await expect(page).toHaveURL(new RegExp(`/projects/${project}/review\\?observation_id=${offPage}`));
	const selectedId = page.getByRole('complementary', { name: 'Selected observation' }).getByText(offPage!, { exact: true });
	// The Review layout may persist a collapsed inspector preference. Attachment
	// proves the query selected and resolved the off-page record independently of
	// that display preference.
	await expect(selectedId).toBeAttached();
});
