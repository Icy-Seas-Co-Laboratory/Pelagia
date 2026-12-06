import { expect, test } from '@playwright/test';

const project = process.env.PELAGIA_REVIEW_PROJECT_KEY;
const generation = process.env.PELAGIA_REVIEW_GENERATION_ID;
test.skip(!project || !generation, 'Requires the isolated Review fixture.');

test('Review Source exposes an explicit revision-checked Production preference', async ({ page }) => {
	await page.goto('/');
	await page.getByLabel('Username').fill('review-visual-admin');
	await page.getByLabel('Password').fill('fixture-password');
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
	await page.getByRole('group', { name: 'Available projects' }).getByText(project!, { exact: true }).click();
	await expect(page).toHaveURL(new RegExp(`/projects/${project}(?:/|$)`));
	let saved = false;
	await page.route('**/v2/profiles/production/assets/*', async (route) => {
		const asset = new URL(route.request().url()).pathname.split('/').at(-1)!;
		if (route.request().method() === 'PUT') {
			expect(route.request().postDataJSON()).toEqual({ generation_id: generation, expected_revision: 7 });
			saved = true;
		}
		await route.fulfill({ json: { asset_id: asset, generation_id: saved ? generation : null, revision: saved ? 8 : 7 } });
	});
	await page.goto(`/projects/${project}/review?generation=${generation}`);
	await page.getByRole('tab', { name: 'Source', exact: true }).click();
	const preference = page.getByRole('region', { name: 'Production preference', exact: true });
	await expect(preference.getByText('Not preferred for Production', { exact: true })).toBeVisible();
	await preference.getByRole('button', { name: 'Use for Production', exact: true }).click();
	const confirmation = page.getByRole('dialog', { name: 'Set Production preference', exact: true });
	await expect(confirmation).toBeVisible();
	expect(saved).toBe(false);
	await confirmation.getByRole('button', { name: 'Use for Production', exact: true }).click();
	await expect(preference.getByRole('status')).toHaveText('Production preferred');
	expect(saved).toBe(true);
});
