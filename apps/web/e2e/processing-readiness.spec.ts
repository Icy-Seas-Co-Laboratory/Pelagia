import { expect, test } from '@playwright/test';
import { mkdir } from 'node:fs/promises';
import { join } from 'node:path';

const project = process.env.PELAGIA_REVIEW_PROJECT_KEY;
test.skip(!project, 'Requires the isolated Review project.');

test('Processing steps summarizes complete project and collection populations', async ({ page }) => {
	test.skip(!process.env.PELAGIA_REVIEW_DASHBOARD_JOBS, 'Requires the collection-tagged dashboard fixture.');
	await page.setViewportSize({ width: 1440, height: 900 });
	await page.goto('/');
	await page.getByLabel('Username').fill('review-visual-admin');
	await page.getByLabel('Password').fill('fixture-password');
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
	await page.getByRole('group', { name: 'Available projects' }).getByText(project!, { exact: true }).click();
	await page.getByRole('navigation', { name: 'Workspace modes' }).getByRole('link', { name: 'Process', exact: true }).click();
	await page.getByRole('navigation', { name: 'Process entities' }).getByRole('button', { name: 'Processing steps', exact: true }).click();
	const view = page.getByLabel('Processing steps view', { exact: true });
	await expect(view).toHaveValue('asset');
	await page.getByLabel('Search', { exact: true }).fill('no-source-matches-this-name');
	await expect(page.getByRole('region', { name: 'Processing completion', exact: true })).toContainText('0 matching');

	let summaryRequests = 0;
	page.on('request', (request) => { if (new URL(request.url()).pathname.endsWith('/v2/dashboard/processing-summary')) summaryRequests++; });
	await page.route(/\/v2\/dashboard\/processing-summary(?:\?.*)?$/, async (route) => {
		const url = new URL(route.request().url());
		url.searchParams.set('limit', '1');
		await route.fulfill({ response: await route.fetch({ url: url.href }) });
	});
	await view.selectOption('collection');
	const table = page.getByRole('table', { name: 'Processing steps by collection', exact: true });
	const collection = table.getByRole('row').filter({ hasText: 'dashboard-science' });
	await expect(collection.getByRole('cell').first()).toHaveText('2');
	await expect(collection.getByRole('cell').nth(3)).toHaveText('2 / 2');
	expect(summaryRequests).toBe(2);
	const captures = process.env.PELAGIA_REVIEW_SCREENSHOTS;
	if (captures) {
		await mkdir(captures, { recursive: true });
		await page.screenshot({ path: join(captures, 'processing-collection-summary-light-1440.png') });
	}

	const completedRequests = summaryRequests;
	await view.selectOption('project');
	const summary = page.getByRole('region', { name: 'Project processing summary', exact: true });
	await expect(summary.getByText('Registered source frames', { exact: true }).locator('..').locator('dd')).toHaveText('2');
	await expect(summary.getByText('Production ROIs', { exact: true }).locator('..').locator('dd')).toHaveText('240');
	await expect(summary.getByText('Registered assets', { exact: true }).locator('..')).toHaveText('Registered assets2');
	await expect(summary.getByText('Refine ROIs', { exact: true }).locator('..')).toHaveText('Refine ROIs2 / 2');
	expect(summaryRequests).toBe(completedRequests);
	await summary.getByRole('button', { name: 'Refresh totals', exact: true }).click();
	await expect(summary.getByText('Registered assets', { exact: true })).toBeVisible();
	await expect(summary.getByText('Production ROIs', { exact: true })).toBeVisible();
	expect(summaryRequests).toBeGreaterThan(completedRequests);
	if (captures) await page.screenshot({ path: join(captures, 'processing-project-summary-light-1440.png') });

	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('button', { name: 'Preferences', exact: true }).click();
	await page.getByLabel('Color theme').selectOption('dark');
	await page.getByRole('button', { name: 'Close preferences', exact: true }).click();
	await page.setViewportSize({ width: 1280, height: 800 });
	if (captures) await page.screenshot({ path: join(captures, 'processing-project-summary-dark-1280.png') });
	await page.setViewportSize({ width: 390, height: 820 });
	await expect(summary.getByText('Ready for Review', { exact: true })).toBeVisible();
	expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
	if (captures) await page.screenshot({ path: join(captures, 'processing-project-summary-dark-390.png') });
});

test('Process depicts recorded stages, selects gaps and exposes Production candidates', async ({ page }) => {
	test.setTimeout(60_000);
	await page.setViewportSize({ width: 1440, height: 900 });
	await page.goto('/');
	await page.getByLabel('Username').fill('review-visual-admin');
	await page.getByLabel('Password').fill('fixture-password');
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
	await page.getByRole('group', { name: 'Available projects' }).getByText(project!, { exact: true }).click();
	await expect(page).toHaveURL(`/projects/${project}`);
	await page.getByRole('navigation', { name: 'Workspace modes' }).getByRole('link', { name: 'Process', exact: true }).click();
	await page.getByRole('navigation', { name: 'Process entities' }).getByRole('button', { name: 'Processing steps', exact: true }).click();
	const table = page.getByRole('table', { name: 'Asset processing steps' });
	await expect(table.getByRole('row')).toHaveCount(3);
	await expect(table.getByRole('columnheader', { name: 'ML evidence', exact: true })).toBeVisible();
	await expect(table.getByRole('cell', { name: 'Not required', exact: true })).toHaveCount(2);
	await expect(table).not.toContainText('Optional');
	await expect(table.getByRole('cell', { name: '✓ Registered', exact: true })).toHaveCount(2);
	const hasActiveJob = Boolean(process.env.PELAGIA_REVIEW_DASHBOARD_JOBS);
	const refinementCells = table.locator('tbody td:nth-child(5)');
	await expect(refinementCells.filter({ hasText: '✓ Complete' })).toHaveCount(hasActiveJob ? 1 : 2);
	await expect(refinementCells.filter({ hasText: 'Scheduled' })).toHaveCount(hasActiveJob ? 1 : 0);
	const incompleteCount = hasActiveJob ? 1 : 2;
	await page.getByRole('button', { name: `Select incomplete (${incompleteCount})`, exact: true }).click();
	const selectedCount = page.getByText(`${incompleteCount} selected`, { exact: true });
	await expect(selectedCount).toBeVisible();
	const firstRow = table.getByRole('row').nth(1), secondRow = table.getByRole('row').nth(2);
	await secondRow.getByRole('cell').nth(5).click();
	await expect(secondRow).toHaveClass(/focused/);
	await expect(firstRow).not.toHaveClass(/focused/);
	await firstRow.getByRole('cell').nth(2).click();
	await expect(firstRow).toHaveClass(/focused/);
	await expect(secondRow).not.toHaveClass(/focused/);
	const sourceCell = secondRow.getByRole('cell').nth(1);
	const bounds = await sourceCell.boundingBox();
	await sourceCell.click({ position: { x: bounds!.width - 3, y: bounds!.height - 3 } });
	await expect(secondRow).toHaveClass(/focused/);
	await firstRow.getByRole('button').first().focus();
	await page.keyboard.press('Enter');
	await expect(firstRow).toHaveClass(/focused/);
	await expect(selectedCount).toBeVisible();
	await expect(page.getByLabel('Production run candidate', { exact: true })).toBeVisible();
	const inspector = page.getByRole('complementary', { name: 'Inspector', exact: true });
	if (hasActiveJob) {
		await expect(inspector.getByRole('img', { name: /^First frame of/ })).toBeVisible({ timeout: 15_000 });
	} else {
		await expect(inspector.getByTitle('First source frame unavailable')).toBeVisible({ timeout: 15_000 });
	}
	await expect(page.getByRole('region', { name: 'Processing Production result' }).getByRole('status')).toHaveText('Production preferred');
	const assetHeader = table.getByRole('columnheader', { name: /^Asset/ });
	const ordering = await assetHeader.getAttribute('aria-sort');
	await assetHeader.getByRole('button').click();
	await expect(assetHeader).toHaveAttribute('aria-sort', ordering === 'ascending' ? 'descending' : 'ascending');
	const captures = process.env.PELAGIA_REVIEW_SCREENSHOTS;
	if (captures) { await mkdir(captures, { recursive: true }); await page.screenshot({ path: join(captures, 'processing-steps-light-1440.png') }); }
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('button', { name: 'Preferences', exact: true }).click();
	await page.getByLabel('Color theme').selectOption('dark');
	await page.getByRole('button', { name: 'Close preferences', exact: true }).click();
	await page.setViewportSize({ width: 1280, height: 800 });
	if (captures) await page.screenshot({ path: join(captures, 'processing-steps-dark-1280.png') });
	await page.setViewportSize({ width: 390, height: 820 });
	expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
	if (captures) await page.screenshot({ path: join(captures, 'processing-steps-dark-390.png') });
	if (process.env.PELAGIA_REVIEW_MODEL_SOURCES?.startsWith('{')) {
		await page.setViewportSize({ width: 1440, height: 900 });
		await page.goto(`/projects/${project}/review`);
		await page.getByRole('button', { name: 'Project lifecycle actions', exact: true }).click();
		const freeze = page.getByRole('dialog', { name: 'Finalize project', exact: true });
		await expect(freeze.getByRole('status')).toContainText('ML evidence is incomplete');
		await expect(freeze.getByRole('button', { name: 'Finalize project and queue postprocessing', exact: true })).toBeDisabled();
		if (captures) await page.screenshot({ path: join(captures, 'processing-ml-freeze-blocked.png') });
	}
});
