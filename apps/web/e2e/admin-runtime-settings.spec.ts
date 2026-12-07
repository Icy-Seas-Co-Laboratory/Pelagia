import { expect, test, type Page } from '@playwright/test';
import { mkdir } from 'node:fs/promises';
import { join } from 'node:path';

const project = process.env.PELAGIA_REVIEW_PROJECT_KEY;
const captures = process.env.PELAGIA_REVIEW_SCREENSHOTS;

test.skip(!project, 'Run with the isolated tests/test_review_ui.py fixture.');

async function capture(page: Page, name: string) {
	if (!captures) return;
	await mkdir(captures, { recursive: true });
	await page.screenshot({ path: join(captures, `${name}.png`) });
}

async function setTheme(page: Page, value: 'light' | 'dark') {
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('button', { name: 'Preferences', exact: true }).click();
	await page.getByLabel('Color theme').selectOption(value);
	await page.getByRole('button', { name: 'Close preferences', exact: true }).click();
	await expect(page.locator('html')).toHaveAttribute('data-theme', value);
}

async function expectNoHorizontalOverflow(page: Page) {
	const geometry = await page.evaluate(() => ({ viewport: innerWidth, content: document.documentElement.scrollWidth }));
	expect(geometry.content).toBeLessThanOrEqual(geometry.viewport + 1);
}

async function waitForOracleSettings(page: Page) {
	const dialog = page.getByRole('dialog', { name: 'Oracle Builder' });
	const baseUrl = dialog.getByLabel('Base URL');
	await expect(baseUrl).toBeVisible();
	await expect(baseUrl).toHaveValue('http://oracle-draft.test');
	await expect(dialog.getByText('Loading settings…', { exact: true })).toHaveCount(0);
	await dialog.locator('details').evaluate((details) => { (details as HTMLDetailsElement).open = true; });
	await expect(dialog.getByText('32.0 MiB')).toBeVisible();
	return dialog;
}

test('system administrators can safely control workers and Oracle Builder settings', async ({ page }) => {
	const requests: { start?: Record<string, unknown>; stop?: Record<string, unknown>; test?: Record<string, unknown>; saves: Record<string, unknown>[] } = { saves: [] };
	const workers = [
		{ worker_id: 'worker-1', profile: 'cpu', managed: false, state: 'running', online: true, status: 'idle', leased_job_id: null, pid: 1001 },
		{ worker_id: 'worker-external', profile: 'ml', managed: false, state: 'idle', online: true, status: 'idle', leased_job_id: null, pid: 1002 }
	];
	let settings = { enabled: true, base_url: 'http://oracle.test', has_api_token: true, revision: '1', connect_timeout_seconds: 5, read_timeout_seconds: 30, max_items_per_request: 1024, max_payload_bytes: 33554432 };

	await page.route('**/v2/administration/workers**', async (route) => {
		const request = route.request();
		if (request.method() === 'GET') {
			return route.fulfill({ contentType: 'application/json', body: JSON.stringify({ control_enabled: true, profiles: [{ id: 'cpu', label: 'CPU worker', resource: 'CPU' }, { id: 'ml', label: 'ML worker', resource: 'GPU' }], capacity: { worker_limit: 4, ml_worker_limit: 1, online: workers.filter((worker) => worker.online).length, online_ml: workers.filter((worker) => worker.online && worker.profile === 'ml').length }, workers }) });
		}
		const body = request.postDataJSON() as Record<string, unknown>;
		if (request.url().endsWith('/start')) {
			requests.start = body;
			workers.push({ worker_id: 'worker-2', profile: body.profile === 'ml' ? 'ml' : 'cpu', managed: true, state: 'starting', online: true, status: 'starting', leased_job_id: null, pid: 1003 });
			return route.fulfill({ status: 202, contentType: 'application/json', body: JSON.stringify({ worker: workers.at(-1) }) });
		}
		requests.stop = body;
		const worker = workers.find((item) => request.url().includes(encodeURIComponent(item.worker_id)));
		if (worker) worker.state = 'draining';
		return route.fulfill({ status: 202, contentType: 'application/json', body: JSON.stringify({ worker }) });
	});
	await page.route('**/v2/administration/oracle-builder**', async (route) => {
		const request = route.request();
		if (request.method() === 'GET') return route.fulfill({ contentType: 'application/json', body: JSON.stringify(settings) });
		const body = request.postDataJSON() as Record<string, unknown>;
		if (request.url().endsWith('/test')) return route.fulfill({ contentType: 'application/json', body: JSON.stringify((requests.test = body, { status: 'ready', message: 'Connection succeeded.' })) });
		requests.saves.push(body);
		settings = { ...settings, revision: String(Number(settings.revision) + 1), enabled: Boolean(body.enabled), base_url: String(body.base_url), has_api_token: body.api_token_action !== 'clear' };
		return route.fulfill({ contentType: 'application/json', body: JSON.stringify(settings) });
	});

	await page.setViewportSize({ width: 1440, height: 900 });
	await page.goto('/');
	await page.getByLabel('Username').fill('review-visual-admin');
	await page.getByLabel('Password').fill('fixture-password');
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
	await page.getByRole('group', { name: 'Available projects' }).getByText(project!, { exact: true }).click();
	await page.waitForURL(/\/projects\//);
	await page.goto('/administration');
	await setTheme(page, 'light');

	const nav = page.getByRole('navigation', { name: 'Administration sections' });
	await expect(nav.getByRole('button', { name: 'Workers', exact: true })).toBeVisible();
	await expect(nav.getByRole('button', { name: 'Settings', exact: true })).toBeVisible();
	await nav.getByRole('button', { name: 'Workers', exact: true }).click();
	await expect(page.getByRole('table')).toContainText('worker-1');
	await page.getByLabel('Worker profile').selectOption('cpu');
	await page.getByRole('button', { name: 'Start worker', exact: true }).click();
	await expect.poll(() => requests.start).toMatchObject({ profile: 'cpu' });
	expect(typeof requests.start?.request_id).toBe('string');
	await page.getByRole('button', { name: 'Refresh', exact: true }).click();
	await expect(page.getByRole('table')).toContainText('worker-2');
	await expect(page.getByRole('table')).toContainText('starting');
	await page.getByRole('row', { name: /worker-1/ }).getByRole('button', { name: 'Graceful stop', exact: true }).click();
	await expect.poll(() => requests.stop).toEqual({ reason: 'Administrator requested graceful stop' });
	await page.getByRole('button', { name: 'Refresh', exact: true }).click();
	await expect(page.getByRole('row', { name: /worker-1/ })).toContainText('Draining…');
	await capture(page, 'admin-runtime-workers-light-1440x900');

	await nav.getByRole('button', { name: 'Settings', exact: true }).click();
	await page.getByRole('button', { name: 'Configure', exact: true }).click();
	const dialog = page.getByRole('dialog', { name: 'Oracle Builder' });
	await expect(dialog.getByPlaceholder('Saved token')).toHaveValue('');
	await dialog.locator('summary').click();
	await expect(dialog.getByText('32.0 MiB')).toBeVisible();
	await dialog.getByLabel('Base URL').fill('http://oracle-draft.test');
	await dialog.getByRole('button', { name: 'Test connection', exact: true }).click();
	await expect.poll(() => requests.test).toMatchObject({ base_url: 'http://oracle-draft.test', api_token_action: 'keep' });
	await expect(dialog.getByRole('status')).toContainText('Connection succeeded.');
	await dialog.getByRole('button', { name: 'Save', exact: true }).click();
	await expect.poll(() => requests.saves).toHaveLength(1);
	expect(requests.saves[0]).toMatchObject({ revision: '1', api_token_action: 'keep', base_url: 'http://oracle-draft.test' });
	expect(requests.saves[0]).not.toHaveProperty('api_token');
	await expect(dialog.getByRole('status')).toContainText('Saved.');
	await dialog.getByRole('button', { name: 'Clear saved token', exact: true }).click();
	await dialog.getByRole('button', { name: 'Save', exact: true }).click();
	await expect.poll(() => requests.saves).toHaveLength(2);
	expect(requests.saves[1]).toMatchObject({ revision: '2', api_token_action: 'clear' });
	await dialog.getByRole('button', { name: 'Close', exact: true }).click();
	await page.getByRole('button', { name: 'Configure', exact: true }).click();
	await expect(dialog.getByPlaceholder('No token')).toHaveValue('');
	await capture(page, 'admin-runtime-settings-light-1440x900');

	await dialog.getByRole('button', { name: 'Close', exact: true }).click();
	await setTheme(page, 'dark');
	await page.setViewportSize({ width: 1280, height: 800 });
	await page.getByRole('button', { name: 'Configure', exact: true }).click();
	await waitForOracleSettings(page);
	await expectNoHorizontalOverflow(page);
	await capture(page, 'admin-runtime-settings-dark-1280x800');
	await page.setViewportSize({ width: 390, height: 820 });
	await waitForOracleSettings(page);
	await expectNoHorizontalOverflow(page);
	await capture(page, 'admin-runtime-settings-dark-390x820');
	await dialog.getByRole('button', { name: 'Close', exact: true }).click();
	await nav.getByRole('button', { name: 'Workers', exact: true }).click();
	await expect(page.getByRole('table')).toContainText('worker-1');
	await expectNoHorizontalOverflow(page);
	await capture(page, 'admin-runtime-workers-dark-390x820');
});

test('project managers do not receive system worker or Oracle controls', async ({ page }) => {
	await page.goto('/');
	await page.getByLabel('Username').fill('review-visual-manager');
	await page.getByLabel('Password').fill('fixture-password');
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
	await page.getByRole('group', { name: 'Available projects' }).getByText(project!, { exact: true }).click();
	await page.waitForURL(/\/projects\//);
	await page.goto('/administration');
	const nav = page.getByRole('navigation', { name: 'Administration sections' });
	await expect(nav.getByRole('button', { name: 'Projects', exact: true })).toBeVisible();
	await expect(nav.getByRole('button', { name: 'People', exact: true })).toBeVisible();
	await expect(nav.getByRole('button', { name: 'Workers', exact: true })).toHaveCount(0);
	await expect(nav.getByRole('button', { name: 'Settings', exact: true })).toHaveCount(0);
});
