import { expect, test, type Page, type Request } from '@playwright/test';

const project = process.env.PELAGIA_REVIEW_PROJECT_KEY;
const baseline = process.env.PELAGIA_REVIEW_BASELINE === '1';

async function signIn(page: Page): Promise<void> {
	await page.goto('/');
	await page.getByLabel('Username').fill('review-visual-admin');
	await page.getByLabel('Password').fill('fixture-password');
	if (baseline) await page.getByLabel('Project key').fill(project!);
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
	if (!baseline) await page.getByRole('group', { name: 'Available projects' }).getByText(project!, { exact: true }).click();
	await expect(page).toHaveURL(`/projects/${project}`);
}

function observationPopulation(request: Request): string | undefined {
	return JSON.parse(request.postData() ?? '{}').population as string | undefined;
}

function isObservationQuery(request: Request): boolean {
	return request.method() === 'POST' && new URL(request.url()).pathname.endsWith('/v2/query/observations');
}

test.skip(!project, 'Requires the managed Pelagia Review fixture project.');

test('scientific Review defaults to retained results and persists the production choice', async ({ page }) => {
	await signIn(page);
	const retainedQuery = page.waitForRequest((request) => isObservationQuery(request) && observationPopulation(request) === 'retained');
	const retainedSources = page.waitForRequest((request) => request.method() === 'GET'
		&& new URL(request.url()).pathname.endsWith('/v2/assets')
		&& !new URL(request.url()).searchParams.has('preferred_only'));
	await page.goto(`/projects/${project}/review`);
	await retainedQuery;
	await retainedSources;
	await expect(page).toHaveURL(`/projects/${project}/review`);
	await page.getByRole('tab', { name: 'Source', exact: true }).click();
	await expect(page.getByRole('radio', { name: 'All completed retained results', exact: true })).toBeChecked();
	await expect(page.getByLabel('Source asset', { exact: true })).toContainText('All sources');
	await expect(page.getByText('All completed retained generations', { exact: true })).toBeVisible();

	const productionQuery = page.waitForRequest((request) => isObservationQuery(request) && observationPopulation(request) === 'production');
	const productionSources = page.waitForRequest((request) => request.method() === 'GET'
		&& new URL(request.url()).pathname.endsWith('/v2/assets')
		&& new URL(request.url()).searchParams.get('preferred_only') === 'true');
	await page.getByRole('radio', { name: 'Production-preferred results', exact: true }).check();
	await productionQuery;
	await productionSources;
	await expect(page).toHaveURL(`/projects/${project}/review?population=production`);
	await expect(page.getByLabel('Source asset', { exact: true })).toContainText('All sources');
	await expect(page.getByText('Production-preferred generations', { exact: true })).toBeVisible();

	const freezeTask = page.waitForResponse((response) => response.request().method() === 'POST'
		&& new URL(response.url()).pathname.endsWith('/v2/selections/observations/async')
		&& JSON.parse(response.request().postData() ?? '{}').population === 'production');
	await page.getByRole('button', { name: 'Select all matching (240)', exact: true }).click();
	expect((await freezeTask).status()).toBe(202);
	await expect(page.getByRole('button', { name: 'Clear observation selection' })).toContainText('240 selected', { timeout: 30_000 });
});
