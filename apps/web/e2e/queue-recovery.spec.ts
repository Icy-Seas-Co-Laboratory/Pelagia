import { expect, test, type Page } from '@playwright/test';
import { mkdir } from 'node:fs/promises';
import { join } from 'node:path';

const project = process.env.PELAGIA_REVIEW_PROJECT_KEY;
const encoded = process.env.PELAGIA_REVIEW_DASHBOARD_JOBS;
const jobs = encoded ? JSON.parse(encoded) as { retry?: string; dead_lettered?: string; waiting?: string; leased_ml?: string } : null;
test.skip(!project || !jobs?.retry, 'Requires the isolated queue outage fixture.');

async function signIn(page: Page, username = 'review-visual-admin') {
	await page.goto('/');
	await page.getByLabel('Username').fill(username);
	await page.getByLabel('Password').fill('fixture-password');
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
	await page.getByRole('button', { name: `Open ${project}`, exact: true }).click();
	await expect(page).toHaveURL(new RegExp(`/projects/${project}(?:/|$|\\?)`));
	await expect(page.getByRole('heading', { name: 'Status', exact: true })).toBeVisible();
	await page.goto(`/projects/${project}/process/queue`);
}
async function capture(page: Page, name: string) {
	const directory = process.env.PELAGIA_REVIEW_SCREENSHOTS;
	if (!directory) return;
	await mkdir(directory, { recursive: true });
	await page.screenshot({ path: join(directory, `${name}.png`) });
}
async function theme(page: Page, value: 'light' | 'dark') {
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('button', { name: 'Preferences', exact: true }).click();
	await page.getByLabel('Color theme').selectOption(value);
	await page.getByRole('button', { name: 'Close preferences', exact: true }).click();
}

test('Queue explains dependency retries and terminal failures without opening an inspector', async ({ page }) => {
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	const indices = page.getByLabel('Current project queue', { exact: true });
	await expect(indices).toContainText('Connected');
	await expect(indices).toContainText('online');
	const failures = indices.getByText('Needs attention', { exact: true }).locator('..');
	await expect.poll(async () => Number((await failures.locator('dd').textContent())?.replaceAll(',', ''))).toBeGreaterThanOrEqual(2);
	const alert = page.getByRole('region', { name: 'Queue attention needed', exact: true });
	await expect(alert).toHaveCount(0);
	const table = page.getByRole('table', { name: 'Queue activity', exact: true });
	const leased = table.locator(`tr[data-job-id="${jobs!.leased_ml}"]`);
	await expect(leased).toContainText('Processing');
	await expect(leased).toContainText('Generating ML evidence');
	await expect(leased).toContainText('35%');
	await expect(leased).not.toContainText('Starting');
	const retry = table.locator(`tr[data-job-id="${jobs!.retry}"]`);
	await expect(retry).toContainText(/Retry scheduled|Waiting for Oracle Builder/);
	await expect(retry).toContainText('Connection refused');
	await expect(retry).toContainText('1/3');
	await expect(retry).not.toContainText('Verifying registered source');
	await expect(retry).not.toContainText('Unknown');
	await capture(page, 'queue-outage-light-1440');
	await page.setViewportSize({ width: 1280, height: 800 });
	await capture(page, 'queue-outage-light-1280');
	await theme(page, 'dark');
	await capture(page, 'queue-outage-dark-1280');
	await page.setViewportSize({ width: 1440, height: 900 });
	await capture(page, 'queue-outage-dark-1440');
	await page.setViewportSize({ width: 390, height: 820 });
	expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
	await expect(alert).toHaveCount(0);
	await capture(page, 'queue-outage-dark-390');
	await retry.scrollIntoViewIfNeeded();
	await expect(retry).toBeInViewport();
	await capture(page, 'queue-outage-table-dark-390');
});

test('Queue recovery is read-only for viewers', async ({ page }) => {
	await signIn(page, 'review-visual-viewer');
	await expect(page.getByRole('region', { name: 'Oracle Builder recovery', exact: true })).toBeVisible();
	await expect(page.getByRole('button', { name: 'Retry Oracle Builder jobs', exact: true })).toHaveCount(0);
	await expect(page.getByRole('table', { name: 'Queue activity', exact: true })).toBeVisible();
});

test('Queue recovery explains the finalized project restriction', async ({ page }) => {
	await page.route('**/oracle-builder/recovery', async (route) => {
		const response = await route.fetch();
		await route.fulfill({ response, json: { ...await response.json(), processing_open: false } });
	});
	await signIn(page);
	const button = page.getByRole('button', { name: 'Retry Oracle Builder jobs', exact: true });
	await expect(button).toBeDisabled();
	await expect(button).toHaveAttribute('title', /Revert to Processing/);
});

test('Queue notices can be acknowledged per job and return for a new failure', async ({ page }) => {
 await signIn(page);
 const row = page.locator(`tr[data-job-id="${jobs!.retry}"]`);
 const failure = row.locator('.job-error');
 await expect(failure).toContainText('Connection refused');
 await row.getByRole('button', { name: 'Dismiss this notice', exact: true }).click();
 await expect(failure).toHaveCount(0);
 await expect(row).toContainText('Retry scheduled');
 await page.reload();
 await expect(row).toBeVisible();
 await expect(failure).toHaveCount(0);
 await row.getByRole('button').first().click();
 await expect(page.getByRole('region', { name: 'Job inspector', exact: true })).toContainText('Connection refused');
 await page.route('**/v2/dashboard/activities**', async (route) => {
  const response = await route.fetch();
  const body = await response.json();
  body.items = body.items.map((item: {id:string}) => item.id === jobs!.retry ? { ...item, attempt_count: 2, error_message: 'A new transient failure' } : item);
  await route.fulfill({response,json:body});
 });
 await page.reload();
 await expect(failure).toContainText('A new transient failure');
});

test('Queue manually retries all eligible Oracle Builder jobs in the project', async ({ page }) => {
	await signIn(page);
	const action = page.getByRole('button', { name: /Retry Oracle Builder jobs/ });
	await expect(action).toBeEnabled();
	page.once('dialog', async (dialog) => {
		expect(dialog.message()).toContain('3');
		await dialog.accept();
	});
	const submission = page.waitForResponse((response) => response.request().method() === 'POST' && response.url().includes('/oracle-builder/recovery'));
	await action.click();
	const response = await submission;
	expect(response.ok()).toBe(true);
	expect((await response.json()).retried).toBe(3);
	await expect(action).toHaveCount(0);
	await expect(page.getByText('3 Oracle Builder jobs requeued.', { exact: true })).toBeVisible();
});
