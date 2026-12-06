import { expect, test, type Page } from '@playwright/test';
import { mkdir } from 'node:fs/promises';
import { join } from 'node:path';

const project = process.env.PELAGIA_REVIEW_PROJECT_KEY;
const filmstripProject = process.env.PELAGIA_REVIEW_FILMSTRIP_PROJECT_KEY;
const captures = process.env.PELAGIA_REVIEW_SCREENSHOTS;

test.skip(!project, 'Run from tests/test_review_ui.py or supply its isolated Review fixture environment.');

async function signIn(page: Page): Promise<void> {
	await page.goto('/');
	await page.getByLabel('Username').fill('review-visual-admin');
	await page.getByLabel('Password').fill('fixture-password');
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
	await page.getByRole('group', { name: 'Available projects' }).getByText(project!, { exact: true }).click();
	await expect(page).toHaveURL(`/projects/${project}`);
	await page.goto(`/projects/${project}/review`);
	await expect(page.getByRole('region', { name: 'ROI gallery', exact: true })).toBeVisible();
}

async function capture(page: Page, name: string): Promise<void> {
	if (!captures) return;
	await mkdir(captures, { recursive: true });
	await page.screenshot({ path: join(captures, `${name}.png`) });
}

async function setTheme(page: Page, color: 'light' | 'dark'): Promise<void> {
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('button', { name: 'Preferences', exact: true }).click();
	await page.getByLabel('Color theme').selectOption(color);
	await page.getByRole('button', { name: 'Close preferences', exact: true }).click();
}

async function openConfiguration(page: Page) {
	await page.getByRole('button', { name: 'Project configuration', exact: true }).click();
	const dialog = page.getByRole('dialog');
	await expect(dialog).toBeVisible();
	return dialog;
}

test('project configuration stays global while Review selection and collection tools remain contextual', async ({ page }) => {
	test.setTimeout(90_000);
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);

	const firstId = await page.getByRole('region', { name: 'ROI gallery', exact: true }).getByRole('button', { name: /^ROI / }).first().getAttribute('id');
	const firstRoi = page.locator(`[id="${firstId}"]`);
	await firstRoi.click();
	await firstRoi.press('Space');
	await expect(firstRoi).toHaveAttribute('aria-pressed', 'true');

	await setTheme(page, 'light');
	let dialog = await openConfiguration(page);
	await expect(dialog.getByRole('button', { name: 'Vocabulary', exact: true })).toBeVisible();
	await expect(dialog.getByRole('button', { name: 'Collections', exact: true })).toBeVisible();
	await expect(dialog.getByRole('button', { name: 'Storage codecs', exact: true })).toBeVisible();
	await expect(dialog.getByRole('heading', { name: 'Project vocabulary', exact: true })).toBeVisible();
	await expect(dialog.getByRole('button', { name: 'Save all matching', exact: true })).toHaveCount(0);
	await expect(dialog.getByRole('button', { name: /Apply to .*ROIs/ })).toHaveCount(0);
	await capture(page, 'project-configuration-vocabulary-light-1440x900');
	await dialog.getByRole('button', { name: 'Postprocessing', exact: true }).click();
	const lightPostprocessing = dialog.getByRole('region', { name: 'Postprocessing settings', exact: true });
	await expect(lightPostprocessing.getByLabel('Projection dimensions', { exact: true })).toHaveValue('32');
	await capture(page, 'project-configuration-postprocessing-light-1440x900');
	await dialog.getByRole('button', { name: 'Close project configuration', exact: true }).click();
	await expect(dialog).toHaveCount(0);
	await expect(page.getByRole('button', { name: 'Project configuration', exact: true })).toBeFocused();
	await expect(firstRoi).toHaveAttribute('aria-pressed', 'true');

	await setTheme(page, 'dark');
	dialog = await openConfiguration(page);
	await dialog.getByRole('button', { name: 'Collections', exact: true }).click();
	const catalog = dialog.getByRole('region', { name: 'Collection catalog', exact: true });
	await expect(catalog).toBeVisible();
	const collectionName = `Configuration catalog ${Date.now()}`;
	await catalog.getByLabel('New empty collection', { exact: true }).fill(collectionName);
	await catalog.getByRole('button', { name: 'Create collection', exact: true }).click();
	const collection = catalog.getByText(collectionName, { exact: true }).locator('..');
	await expect(collection).toContainText('0 source assets · 0 frames · 0 ROIs');
	await capture(page, 'project-configuration-collections-dark-1440x900');

	await dialog.getByRole('button', { name: 'Storage codecs', exact: true }).click();
	const storage = dialog.getByRole('region', { name: 'Storage codecs', exact: true });
	await expect(storage.getByLabel('Large ROI cutoff', { exact: true })).toBeVisible();
	await expect(storage.getByText(/System default|Project override/).first()).toBeVisible();
	await page.setViewportSize({ width: 1280, height: 800 });
	await capture(page, 'project-configuration-storage-dark-1280x800');
	await storage.getByLabel('Large ROI cutoff', { exact: true }).fill('4096');
	const saved = page.waitForRequest((request) => request.method() === 'PATCH'
		&& new URL(request.url()).pathname.endsWith('/storage-settings')
		&& request.postDataJSON()?.large_roi_min_pixels === 4096);
	await storage.getByRole('button', { name: 'Save overrides', exact: true }).click();
	const request = await saved;
	expect(request.postDataJSON()).toMatchObject({ large_roi_min_pixels: 4096 });
	await expect(storage.getByRole('status')).toContainText('Storage policy saved for newly created products.');

	await dialog.getByRole('button', { name: 'Postprocessing', exact: true }).click();
	const postprocessing = dialog.getByRole('region', { name: 'Postprocessing settings', exact: true });
	await expect(postprocessing.getByLabel('Postprocessing neighbors', { exact: true }).locator('..')).toHaveAttribute('title', 'Euclidean · 32-D projection; approximate neighbors for large cohorts.');
	await expect(postprocessing.getByLabel('Projection dimensions', { exact: true })).toHaveValue('32');
	expect(await postprocessing.getByLabel('Projection dimensions', { exact: true }).isEditable()).toBe(false);
	await expect(postprocessing.getByLabel('Postprocessing sample size', { exact: true })).toHaveValue('10000');
	await expect(postprocessing.getByLabel('Postprocessing neighbors', { exact: true })).toHaveValue('15');
	await postprocessing.getByLabel('Postprocessing sample size', { exact: true }).fill('12000');
	await postprocessing.getByLabel('Postprocessing neighbors', { exact: true }).fill('19');
	const savedPostprocessing = page.waitForRequest((request) => request.method() === 'PATCH'
		&& new URL(request.url()).pathname.endsWith('/project-settings/postprocessing')
		&& request.postDataJSON()?.pca_sample_count === 12000
		&& request.postDataJSON()?.neighbors === 19);
	await postprocessing.getByRole('button', { name: 'Save postprocessing settings', exact: true }).click();
	expect((await savedPostprocessing).postDataJSON()).toMatchObject({ pca_sample_count: 12000, neighbors: 19, seed: 42 });
	await expect(postprocessing.getByRole('status')).toContainText('Postprocessing settings saved.');
	await capture(page, 'project-configuration-postprocessing-dark-1280x800');

	await dialog.getByRole('button', { name: 'Close project configuration', exact: true }).click();
	await expect(page).toHaveURL(new RegExp(`/projects/${project}/review$`));
	await page.goto(`/projects/${project}/review?project_settings=storage`);
	dialog = page.getByRole('dialog');
	await expect(dialog).toBeVisible();
	const reopenedStorage = dialog.getByRole('region', { name: 'Storage codecs', exact: true });
	await expect(reopenedStorage.getByLabel('Large ROI cutoff', { exact: true })).toHaveValue('4096');
	await expect(reopenedStorage.getByLabel('Large ROI cutoff', { exact: true }).locator('xpath=..').getByText('Project override', { exact: true })).toBeVisible();
	await page.setViewportSize({ width: 390, height: 820 });
	await capture(page, 'project-configuration-storage-dark-390x820');
	await expect(dialog.evaluate((element) => element.scrollWidth <= element.clientWidth + 1)).resolves.toBe(true);
	const [dialogBox, closeBox, cutoffBox] = await Promise.all([
		dialog.boundingBox(),
		dialog.getByRole('button', { name: 'Close project configuration', exact: true }).boundingBox(),
		reopenedStorage.getByLabel('Large ROI cutoff', { exact: true }).boundingBox()
	]);
	if (!dialogBox || !closeBox || !cutoffBox) throw new Error('Project configuration geometry is unavailable.');
	expect(closeBox.x + closeBox.width).toBeLessThanOrEqual(dialogBox.x + dialogBox.width + 1);
	expect(cutoffBox.x + cutoffBox.width).toBeLessThanOrEqual(dialogBox.x + dialogBox.width + 1);
	await dialog.getByRole('button', { name: 'Postprocessing', exact: true }).click();
	const narrowPostprocessing = dialog.getByRole('region', { name: 'Postprocessing settings', exact: true });
	await expect(narrowPostprocessing.getByLabel('Projection dimensions', { exact: true })).toHaveValue('32');
	await expect(dialog.evaluate((element) => element.scrollWidth <= element.clientWidth + 1)).resolves.toBe(true);
	for (const name of ['Vocabulary', 'Collections', 'Storage codecs', 'Postprocessing']) await expect(dialog.getByRole('button', { name, exact: true })).toBeInViewport();
	await capture(page, 'project-configuration-postprocessing-dark-390x820');
	await dialog.getByRole('button', { name: 'Close project configuration', exact: true }).click();
	await expect(page).toHaveURL(new RegExp(`/projects/${project}/review$`));

	if (filmstripProject) {
		await page.setViewportSize({ width: 1440, height: 900 });
		const activeProject = page.getByLabel('Active project', { exact: true });
		await Promise.all([
			page.waitForURL(`/projects/${filmstripProject}`),
			activeProject.selectOption(filmstripProject, { noWaitAfter: true })
		]);
		await Promise.all([
			page.waitForURL(`/projects/${project}`),
			page.getByLabel('Active project', { exact: true }).selectOption(project!, { noWaitAfter: true })
		]);
	}
});

test('project finalization readiness ignores Review filters and selected populations remain distinct', async ({ page }) => {
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	await setTheme(page, 'dark');
	await expect(page.getByText('Saved selections', { exact: true })).toHaveCount(0);
	await expect(page.getByRole('button', { name: 'Select all matching (240)', exact: true })).toBeVisible();

	await page.getByLabel('Search observations', { exact: true }).fill('no-such-observation-in-review-fixture');
	await expect(page.locator('.gallery-toolbar [role="status"]').first()).toHaveText('· 0 matching ROIs');
	await page.getByRole('button', { name: 'Project lifecycle actions', exact: true }).click();
	const dialog = page.getByRole('dialog', { name: 'Finalize project', exact: true });
	await expect(dialog).toBeVisible();
	await expect(dialog).toContainText('regardless of Review filters');
	await expect(dialog.getByText('240', { exact: true })).toBeVisible();
	await expect(dialog.getByRole('button', { name: 'Finalize project and queue postprocessing', exact: true })).toBeVisible();
	await capture(page, 'project-freeze-filtered-review-dark-1440x900');
	await dialog.getByRole('button', { name: 'Cancel', exact: true }).click();
	await expect(page.getByRole('button', { name: 'Project lifecycle actions', exact: true })).toHaveText('Finalize project');
});
