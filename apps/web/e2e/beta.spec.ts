import { expect, test, type Page } from '@playwright/test';

async function signIn(page: Page, project?: string) {
	await expect(page.getByRole('heading', { name: 'Sign in to Pelagia' })).toBeVisible();
	await expect(page.getByText('Server availability: available', { exact: true })).toBeVisible();
	await page.getByLabel('Username').fill('beta-admin');
	await page.getByLabel('Password').fill('fixture-password');
	if (project) await page.getByLabel('Project key').fill(project);
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
}

test('onboard a projectless admin', async ({ page }) => {
	await page.goto('/');
	await signIn(page);
	await expect(page.getByRole('heading', { name: /create.*project/i })).toBeVisible();
	await page.getByLabel('Project key').fill('beta-first');
	await page.getByLabel('Project name').fill('Beta first project');
	await page.route('**/api/auth/switch-project', (route) => route.abort(), { times: 1 });
	await page.getByRole('button', { name: /create.*project/i }).click();
	await expect(page.getByRole('alert')).toContainText('beta-first was created');
	await page.getByRole('button', { name: 'Open Beta first project' }).click();
	await expect(page).toHaveURL('/projects/beta-first/process');
	await expect(page.getByText('This project has no available assets yet.')).toBeVisible();
});

test('register a source and review a completed refinement', async ({ page }) => {
	const project = process.env.PELAGIA_BETA_PROJECT_KEY!;
	const nav = page.getByRole('navigation', { name: 'Workspace modes' });
	await page.goto('/');
	await signIn(page, project);
	await expect(page).toHaveURL(`/projects/${project}/process`);

	await nav.getByRole('link', { name: 'Import' }).click();
	await page.getByLabel('Server path').fill(process.env.PELAGIA_BETA_SOURCE_PATH!);
	await page.getByRole('button', { name: 'Preview source' }).click();
	await expect(page.getByRole('heading', { name: 'Verified preview' })).toBeVisible();
	await page.getByRole('button', { name: 'Confirm registration' }).click();
	await expect(page.getByRole('heading', { name: 'Source registered' })).toBeVisible();

	await nav.getByRole('link', { name: 'Process' }).click();
	await page.getByRole('checkbox', { name: 'Select incremental.avi' }).check();
	await page.getByRole('button', { name: 'Build run', exact: true }).click();
	await page.getByRole('button', { name: 'Confirm build' }).click();
	await expect(page.getByText('All generation metadata is complete and every job succeeded.')).toBeVisible();
	await page.getByRole('link', { name: /^Generation / }).click();
	const preview = page.getByRole('img', { name: /^ROI preview/ });
	await expect(preview).toBeVisible();
	await expect(preview).toHaveJSProperty('naturalWidth', 2);

	const reviewUrl = page.url();
	await page.reload();
	await signIn(page, project);
	await expect(page).toHaveURL(reviewUrl);
	await expect(preview).toHaveJSProperty('naturalWidth', 2);
	await page.getByRole('link', { name: 'Export geometry' }).click();
	await expect(page.getByRole('heading', { name: /export/i, level: 1 })).toBeVisible();
	await page.getByRole('button', { name: 'Preview geometry' }).click();
	await expect(page.getByText('1 observations. 0 missing area values.')).toBeVisible();
	const downloading = page.waitForEvent('download');
	await page.getByRole('button', { name: 'Download geometry ZIP' }).click();
	const archive = await downloading;
	expect(archive.suggestedFilename()).toMatch(/^refinement-[\da-f-]+\.zip$/);
	expect(await archive.failure()).toBeNull();

	await page.getByLabel('Active project').selectOption('beta-empty');
	await expect(page).toHaveURL('/projects/beta-empty/process');
	await expect(page.getByText('This project has no available assets yet.')).toBeVisible();
	await page.getByRole('button', { name: 'Log out' }).click();
	await expect(page.getByRole('heading', { name: 'Sign in to Pelagia' })).toBeVisible();
});
