import { expect, test, type Page } from '@playwright/test';
import { mkdir } from 'node:fs/promises';
import { join } from 'node:path';

const project = process.env.PELAGIA_REVIEW_PROJECT_KEY;

test.skip(!project, 'Run from tests/test_review_ui.py with the isolated project fixture.');

async function signIn(page: Page, username = 'review-visual-admin'): Promise<void> {
	await page.goto('/');
	await page.getByLabel('Username').fill(username);
	await page.getByLabel('Password').fill('fixture-password');
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
	await page.getByRole('group', { name: 'Available projects' }).getByText(project!, { exact: true }).click();
	await expect(page).toHaveURL(`/projects/${project}`);
}

async function expectNoHorizontalOverflow(page: Page): Promise<void> {
	expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(await page.evaluate(() => window.innerWidth));
}

async function capture(page: Page, name: string) {
	const directory = process.env.PELAGIA_REVIEW_SCREENSHOTS;
	if (!directory) return;
	await mkdir(directory, { recursive: true });
	await page.evaluate(() => new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
	await page.screenshot({ path: join(directory, `${name}.png`) });
}
async function theme(page: Page, value: 'light' | 'dark') {
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('button', { name: 'Preferences', exact: true }).click();
	await page.getByLabel('Color theme').selectOption(value);
	await page.getByRole('button', { name: 'Close preferences' }).click();
}

test('Status shows the project backlog and recent processing rates', async ({ page }) => {
	await page.setViewportSize({ width: 1440, height: 900 });
	await page.route('**/api/v2/dashboard/overview', async (route) => {
		const response = await route.fetch();
		await route.fulfill({ response, json: {
			...await response.json(),
			backlog: {
				materialized_jobs: { queued: 55, leased: 5, working: 16, paused: 0, active: 76 },
				assets_awaiting_planning: 577, planning_submissions: 3, deferred_successor_dispatches: 1,
			},
			throughput: {
				processing: { units_per_second: 42.5 },
				ml: { units_per_second: 315, window_seconds: 300 },
			},
		} });
	});
	await signIn(page);
	const queue = page.locator('dl[aria-label="Current project queue"]');
	await expect(queue).toContainText('Queued jobs55');
	await expect(queue).toContainText('Assets awaiting planning577');
	await expect(queue).toContainText('Runs being planned3');
	await expect(queue).toContainText('Deferred follow-up jobs1');
	const throughput = page.locator('dl[aria-label="Recent project throughput"]');
	await expect(throughput).toContainText('42.5 frames/s');
	await expect(throughput).toContainText('315 ROIs/s');
	await expect(throughput).toContainText('5 min');
	await expectNoHorizontalOverflow(page);
	await capture(page, 'status-backlog-light-1440x900');
	await theme(page, 'dark');
	await page.setViewportSize({ width: 1280, height: 800 });
	await expect(throughput).toBeVisible();
	await expectNoHorizontalOverflow(page);
	await capture(page, 'status-backlog-dark-1280x800');
	await page.setViewportSize({ width: 390, height: 820 });
	await expect(throughput).toBeVisible();
	await expectNoHorizontalOverflow(page);
});

test('Process Job Queue shares inspection, history and all three selection views', async ({ page }) => {
	const errors: Error[] = [];
	page.on('pageerror', (error) => errors.push(error));
	// This runs on every document creation.  Client-side route changes must not
	// increment it; a navigation to the queue should retain the workspace shell.
	await page.addInitScript(() => {
		const key = 'pelagia-e2e-document-loads';
		sessionStorage.setItem(key, String(Number(sessionStorage.getItem(key) ?? '0') + 1));
	});
	await page.addInitScript(() => {
		localStorage.setItem('pelagia.table.status.activities.v1', JSON.stringify({
			columns: ['summary', 'stage', 'status', 'asset', 'progress', 'updated'], sort: 'stage', direction: 'desc',
		}));
	});
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	await page.getByRole('navigation', { name: 'Workspace modes' }).getByRole('link', { name: 'Process', exact: true }).click();
	const documentLoadsBeforeQueue = await page.evaluate(() => Number(sessionStorage.getItem('pelagia-e2e-document-loads')));
	await page.getByRole('navigation', { name: 'Process entities' }).getByRole('link', { name: 'Job Queue', exact: true }).click();
	await expect(page).toHaveURL(`/projects/${project}/process/queue`);
	expect(await page.evaluate(() => Number(sessionStorage.getItem('pelagia-e2e-document-loads')))).toBe(documentLoadsBeforeQueue);
	await expect(page.getByRole('navigation', { name: 'Workspace modes' }).getByRole('link', { name: 'Process', exact: true })).toHaveAttribute('aria-current', 'page');
	await expect(page.getByRole('heading', { name: 'Job Queue', exact: true })).toBeVisible();
	await expect(page.getByRole('link', { name: 'Job Queue', exact: true })).toHaveAttribute('aria-current', 'page');
	const table = page.getByRole('table', { name: 'Queue activity', exact: true });
	const rows = table.locator('tr[data-job-id]');
	await expect(rows.first()).toBeVisible();
	await expect(page.getByLabel('Stage filter', { exact: true })).toHaveCount(0);
	await expect(table.getByRole('columnheader', { name: 'Stage', exact: true })).toHaveCount(0);
	await expect(table.getByRole('columnheader')).toHaveCount(5);
	await page.getByRole('button', { name: 'Configure table columns', exact: true }).click();
	await expect(page.getByRole('checkbox', { name: 'Stage', exact: true })).toHaveCount(0);
	await page.keyboard.press('Escape');
	const fixtureJobs = JSON.parse(process.env.PELAGIA_REVIEW_DASHBOARD_JOBS ?? '{}') as { queued?: string[]; working?: string };
	if (fixtureJobs.working) {
		const working = table.locator(`tr[data-job-id="${fixtureJobs.working}"]`);
		await expect(working).toContainText('≈ 12.5 frames/s');
		await expect(working.getByRole('button', { name: 'Apply Dashboard preset', exact: true })).toBeVisible();
		await expect(working).toContainText('Applying preset Dashboard preset to frame 2');
		await working.click();
		const details = page.getByRole('region', { name: 'Job inspector' });
		await expect(details).toContainText('≈ 12.5 frames/s');
		await expect(details.getByRole('heading', { name: 'Apply Dashboard preset', exact: true })).toBeVisible();
		await expect(details).toContainText('Applying preset Dashboard preset to frame 2');
		const durable = details.locator('details').filter({ has: page.getByText('Durable job record', { exact: true }) });
		await durable.locator('summary').click();
		await expect(durable.locator('pre')).not.toContainText('"stage"');
		await expect(durable.locator('pre')).not.toContainText('preprocess_frames');
	}
	const candidate = fixtureJobs.queued?.at(-1);
	const id = candidate ?? await rows.first().getAttribute('data-job-id');
	const row = table.locator(`tr[data-job-id="${id}"]`);
	await row.click();
	const inspector = page.getByRole('region', { name: 'Job inspector', exact: true });
	await expect(inspector).toContainText(id!);
	await expect(inspector.getByText('Durable job record', { exact: true })).toBeVisible();
	await expect(inspector.getByRole('heading', { name: 'Event history', exact: true })).toBeVisible();
	await expect(inspector.getByRole('button', { name: 'Pause', exact: true })).toBeVisible();
	await row.click();
	await expect(row).toHaveClass(/selected/);
	await page.getByLabel('Job view', { exact: true }).selectOption('thumbnail');
	const cards = page.getByRole('group', { name: 'Job cards', exact: true });
	const card = cards.locator(`button[data-job-id="${id}"]`);
	await expect(card).toHaveAttribute('aria-pressed', 'true');
	await card.scrollIntoViewIfNeeded();
	await expect(card.getByRole('img')).toBeVisible();
	await expect(card).not.toContainText('frames/s');
	if (fixtureJobs.working) await expect(cards.locator(`button[data-job-id="${fixtureJobs.working}"]`)).toContainText('≈ 12.5 frames/s');
	expect((await card.boundingBox())!.height).toBeGreaterThan(220);
	expect((await card.getByRole('img').boundingBox())!.height).toBeGreaterThan(150);
	await capture(page, 'process-queue-thumbnails-light-1440x900');
	await page.getByLabel('Job view', { exact: true }).selectOption('filmstrip');
	await expect(cards).toHaveClass(/filmstrip/);
	await expect(card).toHaveAttribute('aria-pressed', 'true');
	const visibleCards = cards.locator('button[data-job-id]');
	const ids = await visibleCards.evaluateAll((elements) => elements.map((element) => element.getAttribute('data-job-id')));
	const anchorIndex = ids.indexOf(id);
	expect(anchorIndex).toBeGreaterThanOrEqual(0);
	const rangeEnd = anchorIndex + 2 < ids.length ? anchorIndex + 2 : anchorIndex - 2;
	await visibleCards.nth(rangeEnd).click({ modifiers: ['Shift'] });
	await expect(page.getByLabel('Selected job actions', { exact: true })).toContainText('3 selected');
	await capture(page, 'process-queue-filmstrip-light-1440x900');
	await page.getByLabel('Job view', { exact: true }).selectOption('list');
	await expect(table.locator('tr.selected')).toHaveCount(3);
	await page.getByRole('checkbox', { name: 'Include finished jobs', exact: true }).check();
	await expect(page.getByRole('checkbox', { name: 'Include archived jobs', exact: true })).toBeVisible();
	await page.getByRole('checkbox', { name: 'Include archived jobs', exact: true }).check();
	await expect(table.locator('tr[data-job-id]').first()).toBeVisible();
	await theme(page, 'dark');
	await capture(page, 'process-queue-list-dark-1440x900');
	await page.reload();
	await expect(page.getByRole('heading', { name: 'Job Queue', exact: true })).toBeVisible();
	await page.getByRole('navigation', { name: 'Process entities' }).getByRole('link', { name: 'Presets', exact: true }).click();
	await expect(page.getByRole('heading', { name: 'Presets', exact: true })).toBeVisible();
	await page.getByRole('link', { name: 'Job Queue', exact: true }).click();
	await page.getByRole('navigation', { name: 'Process entities' }).getByRole('link', { name: 'Assets', exact: true }).click();
	await expect(page.getByRole('heading', { name: 'Assets', exact: true })).toBeVisible();
	await page.getByRole('link', { name: 'Job Queue', exact: true }).click();
	await page.setViewportSize({ width: 390, height: 820 });
	await page.getByLabel('Job view', { exact: true }).selectOption('thumbnail');
	await expect(page.getByRole('group', { name: 'Job cards' })).toBeVisible();
	expect((await page.getByRole('group', { name: 'Job cards' }).locator('button[data-job-id]').first().boundingBox())!.height).toBeGreaterThan(220);
	await expectNoHorizontalOverflow(page);
	await capture(page, 'process-queue-thumbnails-dark-390x820');
	expect(errors).toEqual([]);
});

test('Status asset and collection views retain focus when changing renderer', async ({ page }) => {
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	await page.getByRole('button', { name: 'Assets', exact: true }).click();
	const assetTable = page.getByRole('table', { name: 'Asset stage progress' });
	const assetRows = assetTable.locator('tbody tr');
	await assetRows.nth(0).click();
	await assetRows.nth(1).click({ modifiers: ['Shift'] });
	await expect(assetTable.locator('tr.selected')).toHaveCount(2);
	await assetRows.nth(0).press('Space');
	await expect(assetTable.locator('tr.selected')).toHaveCount(1);
	await expect(page.getByRole('region', { name: 'Asset metadata editor' })).toBeVisible();
	await page.getByLabel('Progress view', { exact: true }).selectOption('thumbnail');
	const assets = page.getByRole('group', { name: 'Asset progress cards' });
	await expect(assets.locator('button.focused')).toHaveCount(1);
	await expect(assets.getByRole('img').first()).toBeVisible();
	await assets.locator('button.status-card').first().click();
	await assets.locator('button.status-card').nth(1).click({modifiers:['Shift']});
	await expect(assets.locator('button.selected')).toHaveCount(2);
	await capture(page, 'status-asset-thumbnails-light-1440x900');
	await page.getByLabel('Progress view', { exact: true }).selectOption('filmstrip');
	await expect(assets).toHaveClass(/filmstrip/);
	await page.getByRole('button', { name: 'Collections', exact: true }).click();
	const collections = page.getByRole('group', { name: 'Collection progress cards' });
	await expect(collections).toContainText('dashboard-science');
	await collections.getByRole('button').first().click();
	await expect(page.getByRole('region', { name: 'Status inspector' })).toContainText('dashboard-science');
	await page.getByLabel('Progress view', { exact: true }).selectOption('list');
	await expect(page.getByRole('table', { name: 'Collection stage progress' }).locator('tr.focused')).toHaveCount(1);
});

test('Job Queue sorts by progress and displays rates only for active frame work', async ({ page }) => {
	const encoded = process.env.PELAGIA_REVIEW_DASHBOARD_JOBS;
	test.skip(!encoded, 'Requires the dashboard fixture.');
	const { working } = JSON.parse(encoded!) as { working: string };
	await signIn(page);
	await page.goto(`/projects/${project}/process/queue`);
	const table = page.getByRole('table', { name: 'Queue activity', exact: true });
	const rows = table.locator('tbody tr[data-job-id]');
	const header = table.getByRole('columnheader', { name: /^Progress/ });
	for (const direction of ['asc', 'desc']) {
		const sorted = page.waitForResponse((response) => {
			const url = new URL(response.url());
			return url.pathname.endsWith('/v2/dashboard/activities') && url.searchParams.get('sort') === 'progress' && url.searchParams.get('direction') === direction;
		});
		await header.getByRole('button').click();
		expect((await sorted).ok()).toBeTruthy();
		await expect(header).toHaveAttribute('aria-sort', direction === 'asc' ? 'ascending' : 'descending');
		await expect(rows.first()).toHaveAttribute('data-job-id', working);
	}
	await expect(rows.first()).toContainText('1% · ≈ 12.5 frames/s');
	await rows.first().click();
	const inspector = page.getByRole('region', { name: 'Job inspector' });
	await expect(inspector).toContainText('≈ 12.5 frames/s');
	await page.route('**/api/v2/dashboard/activities?**', async (route) => {
		const response = await route.fetch();
		const result = await response.json();
		const job = result.items.find((item: { id: string }) => item.id === working);
		job.progress.unit = 'observations';
		await route.fulfill({ response, json: result });
	});
	await page.getByRole('button', { name: 'Refresh', exact: true }).click();
	await expect(rows.first()).toContainText('1%');
	await expect(rows.first()).not.toContainText('frames/s');
	await expect(inspector).not.toContainText('Processing rate');
});

test('Job Queue lists every queued job before workers claim them', async ({ page }) => {
	const encoded = process.env.PELAGIA_REVIEW_DASHBOARD_JOBS;
	test.skip(!encoded || process.env.PELAGIA_REVIEW_QUEUE_FAILURES === '1', 'Requires the standard dashboard queue fixture.');
	const { queued, working } = JSON.parse(encoded!) as { queued: string[]; working: string };
	await signIn(page);
	await page.goto(`/projects/${project}/process/queue`);
	const table = page.getByRole('table', { name: 'Queue activity', exact: true });
	const rows = table.locator('tbody tr[data-job-id]');
	const scope = page.getByRole('combobox', { name: 'Show', exact: true });
	const loadMore = page.getByRole('button', { name: 'Load more jobs', exact: true });
	await expect(scope).toHaveValue('all');
	await expect(page.getByRole('heading', { name: 'Queue 50 of 53 jobs shown' })).toBeVisible();
	await expect(table.locator(`tr[data-job-id="${working}"]`)).toBeVisible();
	await loadMore.click();
	await expect(page.getByRole('heading', { name: 'Queue 53 of 53 jobs shown' })).toBeVisible();
	expect(new Set(await rows.evaluateAll((items) => items.map((item) => item.dataset.jobId)))).toEqual(new Set([...queued, working]));

	await scope.selectOption('queued');
	await expect(page.getByRole('heading', { name: 'Queued jobs 50 of 52 jobs shown' })).toBeVisible();
	await expect(table.locator(`tr[data-job-id="${working}"]`)).toHaveCount(0);
	await loadMore.click();
	await expect(page.getByRole('heading', { name: 'Queued jobs 52 of 52 jobs shown' })).toBeVisible();
	expect(new Set(await rows.evaluateAll((items) => items.map((item) => item.dataset.jobId)))).toEqual(new Set(queued));
	await expect(table.locator(`tr[data-job-id="${queued[0]}"]`)).toContainText('Waiting');

	await page.setViewportSize({ width: 390, height: 820 });
	await theme(page, 'dark');
	await expectNoHorizontalOverflow(page);
	await capture(page, 'process-queue-waiting-dark-390x820');
	await scope.selectOption('all');
	await expect(page.getByRole('heading', { name: 'Queue 50 of 53 jobs shown' })).toBeVisible();
	await expect(table.locator(`tr[data-job-id="${working}"]`)).toBeVisible();
});

test('Job Queue can hide completed jobs while keeping failures across pages', async ({ page }) => {
	const encoded = process.env.PELAGIA_REVIEW_DASHBOARD_JOBS;
	test.skip(!encoded, 'Requires the dashboard fixture.');
	const { queued, failed, warning } = JSON.parse(encoded!) as { queued: string[]; failed: string; warning: string };
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	await page.goto(`/projects/${project}/process/queue`);
	const table = page.getByRole('table', { name: 'Queue activity', exact: true });
	const scope = page.getByRole('combobox', { name: 'Show', exact: true });
	const completed = table.locator(`tr[data-job-id="${warning}"]`);
	const failure = table.locator(`tr[data-job-id="${failed}"]`);
	await scope.selectOption({ label: 'Completed jobs only' });
	await expect(completed).toBeVisible();
	await expect(failure).toHaveCount(0);
	await scope.selectOption({ label: 'All jobs' });
	await expect(completed).toBeVisible();
	await expect(failure).toBeVisible();

	await scope.selectOption({ label: 'Hide completed jobs' });
	const nextPage = page.waitForResponse((response) => {
		const url = new URL(response.url());
		return url.pathname.endsWith('/v2/dashboard/activities') && url.searchParams.has('cursor')
			&& url.searchParams.getAll('status').includes('failed') && !url.searchParams.getAll('status').includes('succeeded');
	});
	await expect(failure).toBeVisible();
	await expect(completed).toHaveCount(0);
	await page.getByRole('button', { name: 'Load next activity page', exact: true }).click();
	expect((await nextPage).ok()).toBeTruthy();
	await expect(table.locator(`tr[data-job-id="${queued[0]}"]`)).toBeVisible();
	await expect(completed).toHaveCount(0);
	await capture(page, 'process-queue-hide-completed-light-1440x900');

	await page.getByRole('navigation', { name: 'Workspace modes' }).getByRole('link', { name: 'Status', exact: true }).click();
	await theme(page, 'dark');
	await page.setViewportSize({ width: 390, height: 820 });
	await scope.selectOption({ label: 'Hide completed jobs' });
	await expect(failure).toBeVisible();
	await expect(completed).toHaveCount(0);
	await expectNoHorizontalOverflow(page);
	await capture(page, 'status-hide-completed-dark-390x820');
});

test('Job Queue activity and asset columns are optional and the inspector shows job timing', async ({ page }) => {
	const encoded = process.env.PELAGIA_REVIEW_DASHBOARD_JOBS;
	test.skip(!encoded, 'Requires the dashboard fixture.');
	const { queued, warning, working } = JSON.parse(encoded!) as { queued: string[]; warning: string; working: string };
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	await page.goto(`/projects/${project}/process/queue`);
	const table = page.getByRole('table', { name: 'Queue activity', exact: true });
	const inspector = page.getByRole('region', { name: 'Job inspector', exact: true });
	const row = (id: string) => table.locator(`tr[data-job-id="${id}"]`);
	const field = (label: string) => inspector.getByText(label, { exact: true }).locator('..').locator('dd');
	const workingRow = row(working);
	await expect(workingRow.getByRole('button', { name: 'Apply Dashboard preset', exact: true })).toBeVisible();
	await workingRow.click();
	const asset = await field('Asset').innerText();
	await expect(workingRow.getByRole('cell').first()).not.toContainText(asset);
	await expect(workingRow.getByRole('cell', { name: asset, exact: true })).toBeVisible();

	const columns = page.getByRole('button', { name: 'Configure table columns', exact: true });
	await columns.click();
	await page.getByRole('checkbox', { name: 'Activity', exact: true }).uncheck();
	await page.getByRole('checkbox', { name: 'Asset', exact: true }).uncheck();
	await page.keyboard.press('Escape');
	await expect(table.getByRole('columnheader', { name: /^Activity/ })).toHaveCount(0);
	await expect(table.getByRole('columnheader', { name: /^Asset/ })).toHaveCount(0);
	await page.reload();
	await expect(table.getByRole('columnheader', { name: /^Activity/ })).toHaveCount(0);
	await expect(table.getByRole('columnheader', { name: /^Asset/ })).toHaveCount(0);

	await row(queued.at(-1)!).getByRole('button', { name: /^Inspect job/ }).press('Enter');
	await expect(field('Created')).not.toHaveText('—');
	await expect(field('First claimed')).toHaveText('Not claimed');
	await expect(field('Time to finish')).toHaveText('—');
	await expect(field('Total age')).toHaveText(/\d+[dhms]/);

	await page.getByRole('checkbox', { name: 'Include finished jobs', exact: true }).check();
	await row(warning).getByRole('button', { name: /^Inspect job/ }).press('Enter');
	const [createdAt, claimedAt] = await page.evaluate(() => [
		new Date('2026-12-09T18:00:00Z').toLocaleString(), new Date('2026-12-09T18:10:00Z').toLocaleString(),
	]);
	await expect(field('Created')).toHaveText(createdAt);
	await expect(field('First claimed')).toHaveText(claimedAt);
	await expect(field('Time to finish')).toHaveText('10m 5s');
	await expect(field('Total age')).toHaveText('20m 5s');
	await capture(page, 'process-queue-timing-light-1440x900');
	await theme(page, 'dark');
	await page.setViewportSize({ width: 390, height: 820 });
	await page.getByRole('button', { name: 'Show inspector', exact: true }).click();
	await expect(field('Total age')).toHaveText('20m 5s');
	await expectNoHorizontalOverflow(page);
	await capture(page, 'process-queue-timing-dark-390x820');
});

test('Status is the project landing workspace with bounded activity and progress views', async ({ page }) => {
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	await expect(page.getByRole('heading', { name: 'Status', exact: true })).toBeVisible();
	await expect(page.getByRole('navigation', { name: 'Workspace modes' }).getByRole('link', { name: 'Status', exact: true })).toHaveAttribute('aria-current', 'page');
	await expect(page.getByRole('region', { name: 'Status workspace', exact: true })).toContainText('Status workspace');
	await expect(page.getByRole('region', { name: 'Status inspector', exact: true })).toContainText('Status inspector');
	const activityTable = page.getByRole('table', { name: 'Queue activity' });
	await expect(activityTable.locator('tbody tr[data-job-id]').first()).toBeVisible();
	const statusSort = page.waitForResponse((response) => {
		const url = new URL(response.url());
		return url.pathname.endsWith('/v2/dashboard/activities') && url.searchParams.get('sort') === 'status' && url.searchParams.get('direction') === 'asc';
	});
	const statusHeader = activityTable.getByRole('columnheader', { name: /^Status/ });
	await statusHeader.getByRole('button').click();
	await statusSort;
	await expect(statusHeader).toHaveAttribute('aria-sort', 'ascending');
	await capture(page, 'status-activity-light-1440x900');
	await page.getByRole('button', { name: 'Assets', exact: true }).click();
	const assetTable = page.getByRole('table', { name: 'Asset stage progress' });
	await expect(assetTable).toBeVisible();
	await expect(assetTable).toContainText('microscopy');
	await page.getByRole('button', { name: 'Configure table columns', exact: true }).click();
	await page.getByRole('checkbox', { name: 'Assets', exact: true }).check();
	await page.keyboard.press('Escape');
	const countSort = page.waitForResponse((response) => {
		const url = new URL(response.url());
		return url.pathname.endsWith('/v2/dashboard/progress') && url.searchParams.get('group_by') === 'asset' && url.searchParams.get('sort') === 'count' && url.searchParams.get('direction') === 'asc';
	});
	const assetCountHeader = assetTable.getByRole('columnheader', { name: /^Assets/ });
	await assetCountHeader.getByRole('button').click();
	await countSort;
	await expect(assetCountHeader).toHaveAttribute('aria-sort', 'ascending');
	await capture(page, 'status-assets-light-1440x900');
	await page.getByRole('button', { name: 'Collections', exact: true }).click();
	await expect(page.getByRole('table', { name: 'Collection stage progress' })).toBeVisible();
	await expect(page.getByRole('table', { name: 'Collection stage progress' })).toContainText('dashboard-science');
	await capture(page, 'status-collections-light-1440x900');
	await page.getByRole('button', { name: 'Queue', exact: true }).click();
	await expect(page.getByRole('table', { name: 'Queue activity' })).toBeVisible();
	await page.getByRole('button', { name: 'Health', exact: true }).click();
	await expect(page.getByRole('region', { name: 'End-user health' })).toContainText('Server workers');
	await expectNoHorizontalOverflow(page);
	await theme(page, 'dark');
	await page.setViewportSize({ width: 1280, height: 800 });
	await capture(page, 'status-health-dark-1280x800');
	await page.setViewportSize({ width: 390, height: 820 });
	await capture(page, 'status-health-dark-390x820');
	await expectNoHorizontalOverflow(page);
	await page.getByRole('button', { name: 'Open sidebar', exact: true }).click();
	await expect(page.getByRole('region', { name: 'Status workspace', exact: true })).toBeVisible();
});

test('Status controls real queued jobs and preserves archived history', async ({ page }) => {
	const encoded = process.env.PELAGIA_REVIEW_DASHBOARD_JOBS;
	test.skip(!encoded, 'Requires the opt-in simulated dashboard jobs.');
	const fixtures = JSON.parse(encoded!) as { queued: string[]; working: string; failed: string };
	const pageErrors: Error[] = [];
	page.on('pageerror', (error) => pageErrors.push(error));
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	const table = page.getByRole('table', { name: 'Queue activity', exact: true });
	const inspector = page.getByRole('region', { name: 'Status inspector', exact: true });
	const row = (id: string) => table.locator(`tr[data-job-id="${id}"]`);
	await expect(row(fixtures.working)).toContainText('1%');
	await expect(row(fixtures.working)).not.toContainText('100%');
	await row(fixtures.working).click();
	await inspector.getByRole('button', { name: 'Pause', exact: true }).click();
	await expect(inspector).toContainText('Pause requested');
	await capture(page, 'status-job-inspection-light-1440x900');
	await expect(inspector.getByRole('button', { name: 'Pause', exact: true })).toBeDisabled();
	const queued = fixtures.queued.at(-1)!;
	await row(queued).click();
	await inspector.getByRole('button', { name: 'Pause', exact: true }).click();
	await expect(row(queued)).toContainText('paused');
	await inspector.getByRole('button', { name: 'Resume', exact: true }).click();
	await expect(row(queued)).toContainText('Waiting');
	await inspector.getByRole('button', { name: 'Request stop', exact: true }).click();
	await page.getByRole('dialog', { name: 'Confirm action' }).getByRole('button', { name: 'Continue', exact: true }).click();
	await expect(row(queued)).toContainText('cancelled');
	await inspector.getByRole('button', { name: 'Archive', exact: true }).click();
	await expect(row(queued)).toHaveCount(0);
	await expect(inspector.getByRole('button', { name: 'Restore', exact: true })).toBeVisible();
	await expect(inspector.getByRole('button', { name: 'Retry', exact: true })).toBeDisabled();
	await page.getByRole('checkbox', { name: 'Include archived jobs', exact: true }).check();
	await expect(row(queued)).toContainText('archived');
	await expect(inspector).toContainText('job.archived');
	await inspector.getByRole('button', { name: 'Restore', exact: true }).click();
	await expect(row(queued)).not.toContainText('archived');
	await inspector.getByRole('button', { name: 'Retry', exact: true }).click();
	await expect(row(queued)).toContainText('Waiting');
	await expect(inspector).toContainText('job.unarchived');

	// Queue only shows active and waiting jobs. Sticky selection works across pages.
	await page.getByRole('button', { name: 'Queue', exact: true }).click();
	await expect(table.locator('tbody tr[data-job-id]')).toHaveCount(50);
	await expect(row(fixtures.failed)).toHaveCount(0);
	const first = row(fixtures.queued.at(-2)!);
	const second = row(fixtures.queued.at(-3)!);
	await first.click();
	await second.click({ modifiers: ['Shift'] });
	const selected = page.getByLabel('Selected job actions', { exact: true });
	await expect(selected).toContainText('2 selected');
	await selected.getByRole('button', { name: 'Pause selected', exact: true }).click();
	await expect(page.getByText('2 paused; 0 worker pauses requested.', { exact: true })).toBeVisible();
	await selected.getByRole('button', { name: 'Resume selected', exact: true }).click();
	await expect(page.getByText('2 jobs resumed.', { exact: true })).toBeVisible();
	await page.getByRole('button', { name: 'Load more jobs', exact: true }).click();
	await expect(table.locator('tbody tr[data-job-id]')).toHaveCount(process.env.PELAGIA_REVIEW_QUEUE_FAILURES === '1' ? 56 : 53);
	await expect(page.getByText(/Automatic refresh is held while additional pages/)).toBeVisible();
	await expect(selected).toContainText('2 selected');
	await page.getByRole('button', { name: 'Refresh', exact: true }).click();
	await expect(table.locator('tbody tr[data-job-id]')).toHaveCount(50);
	await page.getByRole('button', { name: 'Queue', exact: true }).click();
	await expect(table.locator('tbody tr[data-job-id]')).toHaveCount(50);
	await expectNoHorizontalOverflow(page);
	expect(pageErrors.map((error) => error.message)).toEqual([]);
});

test('Status marks completed source-count warnings without calling them failures', async ({ page }) => {
	const encoded = process.env.PELAGIA_REVIEW_DASHBOARD_JOBS;
	test.skip(!encoded, 'Requires the opt-in simulated dashboard jobs.');
	const fixtures = JSON.parse(encoded!) as { warning: string };
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	await page.getByRole('navigation', { name: 'Workspace modes' }).getByRole('link', { name: 'Process', exact: true }).click();
	await page.getByRole('navigation', { name: 'Process entities' }).getByRole('link', { name: 'Job Queue', exact: true }).click();
	await expect(page).toHaveURL(`/projects/${project}/process/queue`);
	await expect(page.getByRole('heading', { name: 'Job Queue', exact: true })).toBeVisible();
	await page.getByRole('checkbox', { name: 'Include finished jobs', exact: true }).check();
	const table = page.getByRole('table', { name: 'Queue activity', exact: true });
	const row = table.locator(`tr[data-job-id="${fixtures.warning}"]`);
	await expect(row).toContainText('Complete · warnings');
	await expect(row).not.toContainText('failed');
	await row.click();
	const inspector = page.getByRole('region', { name: 'Job inspector', exact: true });
	await expect(inspector.getByRole('status')).toContainText('Processing notices');
	await expect(inspector).toContainText('5 reported by container');
	await expect(inspector).toContainText('3 decoded frames');
	await capture(page, 'status-source-warning-light-1440x900');
	await theme(page, 'dark');
	await page.setViewportSize({ width: 390, height: 820 });
	await page.getByRole('button', { name: 'Show inspector', exact: true }).click();
	await expect(inspector.getByRole('status')).toContainText('Processing notices');
	await expect(inspector).toContainText('3 decoded frames');
	await expectNoHorizontalOverflow(page);
	await capture(page, 'status-source-warning-dark-390x820');
});

test('Status keeps failed and superseded refreshes from inventing empty or results from the wrong job view', async ({ page }) => {
	test.skip(!process.env.PELAGIA_REVIEW_DASHBOARD_JOBS, 'Requires the dashboard fixture.');
	await signIn(page);
	const rows = page.getByRole('table', { name: 'Queue activity' }).locator('tbody tr[data-job-id]');
	await expect(rows).toHaveCount(50);
	await page.route('**/api/v2/dashboard/overview', (route) => route.fulfill({ status: 503, contentType: 'application/json', body: JSON.stringify({ detail: 'Temporary fixture outage' }) }));
	await page.getByRole('button', { name: 'Refresh', exact: true }).click();
	await expect(page.getByRole('alert')).toContainText('stale');
	await expect(rows).toHaveCount(50);
	await page.unroute('**/api/v2/dashboard/overview');
	await page.getByRole('button', { name: 'Refresh', exact: true }).click();
	await expect(page.getByRole('alert')).toHaveCount(0);
	const fixtures = JSON.parse(process.env.PELAGIA_REVIEW_DASHBOARD_JOBS!) as { failed: string };
	await page.route('**/api/v2/dashboard/activities?**', async (route) => {
		if (new URL(route.request().url()).searchParams.has('status')) return route.continue();
		const response = await route.fetch();
		await new Promise((resolve) => setTimeout(resolve, 350));
		try { await route.fulfill({ response }); } catch { /* The superseded request may already be aborted. */ }
	});
	const oldRequest = page.waitForRequest((request) => request.url().includes('/v2/dashboard/activities?') && !new URL(request.url()).searchParams.has('status'));
	await page.getByRole('button', { name: 'Refresh', exact: true }).click();
	await oldRequest;
	const next = page.waitForResponse((response) => {
		const url = new URL(response.url());
		return url.pathname.endsWith('/v2/dashboard/activities') && url.searchParams.getAll('status').includes('working') && response.ok();
	});
	await page.getByRole('button', { name: 'Queue', exact: true }).click();
	await next;
	await page.waitForTimeout(450);
	await expect(rows).toHaveCount(50);
	await expect(rows.filter({ has: page.getByText('Dashboard failed fixture', { exact: true }) })).toHaveCount(0);
	await expect(page.locator(`tr[data-job-id="${fixtures.failed}"]`)).toHaveCount(0);
});

test('Status is readable by viewers while operational controls remain protected', async ({ page }) => {
	test.skip(!process.env.PELAGIA_REVIEW_DASHBOARD_JOBS, 'Requires the dashboard fixture.');
	await signIn(page, 'review-visual-viewer');
	const row = page.getByRole('table', { name: 'Queue activity' }).locator('tbody tr[data-job-id]').first();
	await expect(row).toBeVisible();
	await row.click();
	await expect(page.getByText('Job controls require project write permission.', { exact: true })).toBeVisible();
	await expect(page.getByRole('button', { name: 'Pause', exact: true })).toHaveCount(0);
	await expect(page.getByRole('button', { name: 'Archive', exact: true })).toHaveCount(0);
	await page.getByRole('button', { name: 'Needs attention', exact: true }).click();
	const stopped = page.getByRole('dialog', { name: 'Jobs needing attention' });
	await expect(stopped.getByRole('list', { name: 'Stopped jobs' })).toBeVisible();
	await expect(stopped.getByRole('button', { name: 'Retry stopped jobs' })).toHaveCount(0);
	await stopped.getByRole('button', { name: 'Close', exact: true }).click();
	await page.getByRole('button', { name: 'Assets', exact: true }).click();
	await page.getByRole('table', { name: 'Asset stage progress' }).locator('tbody tr[data-asset-id]').first().press('Space');
	await expect(page.getByRole('region', { name: 'Asset metadata editor' }).getByLabel('Collections')).toBeDisabled();
	await page.getByRole('button', { name: 'Health', exact: true }).click();
	await expect(page.getByRole('region', { name: 'End-user health', exact: true })).toContainText('server-wide');
});

test('Needs attention retries selected stopped jobs across activity pages', async ({ page }) => {
	const { failed, dead_lettered, retry } = JSON.parse(process.env.PELAGIA_REVIEW_DASHBOARD_JOBS ?? '{}') as Record<string, string>;
	test.skip(!dead_lettered, 'Requires the queue failure fixture.');
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	await page.goto(`/projects/${project}/process/queue`);
	const mainTable = page.getByRole('table', { name: 'Queue activity', exact: true });
	await expect(mainTable.locator(`[data-job-id="${failed}"]`)).toHaveCount(0);
	await page.route('**/api/v2/dashboard/activities?**', async (route) => {
		const url = new URL(route.request().url());
		if (!url.searchParams.getAll('status').includes('dead_lettered')) return route.continue();
		url.searchParams.set('limit', '1');
		await route.fulfill({ response: await route.fetch({ url: url.href }) });
	});
	const trigger = page.getByRole('button', { name: 'Needs attention', exact: true });
	await trigger.click();
	const dialog = page.getByRole('dialog', { name: 'Jobs needing attention' });
	const stopped = dialog.getByRole('list', { name: 'Stopped jobs' });
	await expect(stopped.getByRole('listitem')).toHaveCount(1);
	await expect(dialog.getByRole('button', { name: 'Retry stopped jobs' })).toBeDisabled();
	await dialog.getByRole('button', { name: 'Load more stopped jobs' }).click();
	await expect(stopped.getByRole('listitem')).toHaveCount(2);
	await expect(stopped.locator(`[data-job-id="${retry}"]`)).toHaveCount(0);
	await expect(stopped.locator(`[data-job-id="${dead_lettered}"]`)).toContainText('Retries exhausted');
	await expect(stopped.locator(`[data-job-id="${dead_lettered}"]`)).toContainText('Connection refused');
	await capture(page, 'needs-attention-dialog-light-1440x900');
	await page.keyboard.press('Escape');
	await expect(trigger).toBeFocused();

	await theme(page, 'dark');
	await page.setViewportSize({ width: 1280, height: 800 });
	await trigger.click();
	await dialog.getByRole('button', { name: 'Load more stopped jobs' }).click();
	await stopped.locator(`[data-job-id="${dead_lettered}"]`).getByRole('checkbox').check();
	await capture(page, 'needs-attention-dialog-dark-1280x800');
	await page.setViewportSize({ width: 390, height: 820 });
	await expectNoHorizontalOverflow(page);
	await capture(page, 'needs-attention-dialog-dark-390x820');
	const requests: string[] = [];
	page.on('request', (request) => {
		if (request.method() === 'POST' && request.url().endsWith('/retry')) requests.push(request.url());
	});
	await dialog.getByRole('button', { name: 'Retry stopped jobs (1)', exact: true }).click();
	await expect(dialog.getByText('1 of 1 jobs queued for retry.', { exact: true })).toBeVisible();
	await expect(stopped.locator(`[data-job-id="${dead_lettered}"]`)).toHaveCount(0);
	await expect(stopped.locator(`[data-job-id="${failed}"]`)).toContainText('Failed');
	expect(requests.map((url) => new URL(url).pathname)).toEqual([`/api/jobs/${dead_lettered}/retry`]);
});

test('Status asset metadata editing keeps bulk updates scoped and column choices persistent', async ({ page }) => {
	test.skip(process.env.PELAGIA_REVIEW_STATUS_METADATA !== '1', 'Requires the Status asset metadata fixture.');
	await signIn(page);
	await page.getByRole('button', { name: 'Assets', exact: true }).click();
	const table = page.getByRole('table', { name: 'Asset stage progress' });
	const rows = table.locator('tbody tr');
	await rows.nth(0).dblclick();
	await expect(rows.nth(0)).toHaveClass(/selected/);
	await rows.nth(2).click({ modifiers: ['Shift'] });
	await expect(table.locator('tr.selected')).toHaveCount(3);
	await expect(rows.nth(3)).not.toHaveClass(/selected/);
	const editor = page.getByRole('region', { name: 'Asset metadata editor' });
	const patch = page.waitForRequest((request) => request.url().endsWith('/v2/dashboard/assets/metadata') && request.method() === 'PATCH');
	await editor.getByLabel('Collections').fill('status-e2e,');
	await editor.getByLabel('Collections').press('Enter');
	const request = await patch;
	expect(JSON.parse(request.postData() ?? '{}').asset_ids).toHaveLength(3);
	await expect(editor.getByRole('button', { name: /Remove status-e2e/ })).toBeVisible();
	const removePatch = page.waitForRequest((candidate) => candidate.url().endsWith('/v2/dashboard/assets/metadata') && candidate.method() === 'PATCH');
	await editor.getByRole('button', { name: /Remove status-e2e/ }).click();
	expect(JSON.parse((await removePatch).postData() ?? '{}').collections).toMatchObject({ operation: 'remove', values: ['status-e2e'] });
	const metadataPatch = page.waitForRequest((candidate) => candidate.url().endsWith('/v2/dashboard/assets/metadata') && candidate.method() === 'PATCH');
	await editor.getByLabel('Field name').fill('review.note');
	await editor.getByLabel('Metadata value').fill('status-e2e');
	await editor.getByRole('button', { name: 'Set', exact: true }).click();
	expect(JSON.parse((await metadataPatch).postData() ?? '{}').metadata).toMatchObject({ set: { 'review.note': 'status-e2e' } });
	await expect(editor.getByRole('button', { name: 'Remove review.note' })).toBeVisible();
	const login = await page.request.post('/api/auth/login', {data:{username:'review-visual-admin',password:'fixture-password',project_key:project}});
	const auth = {Authorization:`Bearer ${(await login.json()).token}`};
	const persisted = await page.request.get('/api/v2/dashboard/progress?group_by=asset', {headers:auth});
	expect(persisted.ok()).toBeTruthy();
	const selectedIds = new Set(JSON.parse(request.postData() ?? '{}').asset_ids);
	for (const item of (await persisted.json()).items) { expect(item.user_metadata?.['review.note']).toBe(selectedIds.has(item.group_id) ? 'status-e2e' : undefined); expect(item.collections).not.toContain('status-e2e'); }
	await page.setViewportSize({width:1440,height:900}); await theme(page,'light'); await capture(page,'status-assets-edit-light-1440');
	await page.setViewportSize({width:1280,height:800}); await capture(page,'status-assets-edit-light-1280');
	await theme(page,'dark'); await capture(page,'status-assets-edit-dark-1280');
	await page.setViewportSize({width:1440,height:900}); await capture(page,'status-assets-edit-dark-1440');
	await page.setViewportSize({width:390,height:820}); await expectNoHorizontalOverflow(page); await capture(page,'status-assets-edit-dark-390');
	await page.setViewportSize({width:1440,height:900});
	const removeMetadata = page.waitForRequest((candidate) => candidate.url().endsWith('/v2/dashboard/assets/metadata') && candidate.method() === 'PATCH');
	await editor.getByRole('button', { name: 'Remove review.note' }).click();
	expect(JSON.parse((await removeMetadata).postData() ?? '{}').metadata).toMatchObject({ remove: ['review.note'] });
	await page.getByRole('button', { name: 'Configure table columns' }).click();
	const checksum = page.getByRole('checkbox', { name: /Checksum/ });
	await expect(checksum).toBeVisible();
	await checksum.check();
	await page.keyboard.press('Escape');
	await expect(table.getByRole('columnheader', { name: /Checksum/ })).toBeVisible();
	await page.reload();
	await page.getByRole('button', { name: 'Assets', exact: true }).click();
	await expect(page.getByRole('table', { name: 'Asset stage progress' }).getByRole('columnheader', { name: /Checksum/ })).toBeVisible();
	const fresh = page.getByRole('table', {name:'Asset stage progress'}).locator('tbody tr');
	await fresh.nth(1).getByRole('button').first().click({modifiers:['Shift']}); await expect(fresh.filter({has:page.locator('button[aria-pressed=true]')})).toHaveCount(1);
	await fresh.nth(3).getByRole('button').first().click({modifiers:['Shift']}); await expect(page.getByRole('table',{name:'Asset stage progress'}).locator('tr.selected')).toHaveCount(3);
	await page.getByRole('button',{name:'Clear selection',exact:true}).click();
	await fresh.nth(3).getByRole('button').first().click({modifiers:['Shift']}); await expect(page.getByRole('table',{name:'Asset stage progress'}).locator('tr.selected')).toHaveCount(1);

});

test('Status Health shows SkerryKV disk and cache metrics and handles partial outages', async ({ page }) => {
	let checks = 0;
	let unavailable = false;
	await page.route('**/api/v2/dashboard/storage-health', (route) => {
		checks++;
		return route.fulfill({ json: unavailable ? {
			metrics_visible: true, total_disk_used_bytes: null,
			instances: [
				{ roles: ['cold'], status: 'degraded', stats_stale: true, disk: { used_bytes: 0 }, cache: { hits: 0, misses: 0 } },
				{ roles: ['hot'], status: 'unavailable' },
			],
		} : {
			metrics_visible: true, total_disk_used_bytes: 3 * 1024 ** 3,
			instances: [{
				roles: ['cold', 'hot'], status: 'available',
				disk: { used_bytes: 3 * 1024 ** 3, segment_bytes: 2 * 1024 ** 3, index_bytes: 1024 ** 3, live_payload_bytes: 1024 ** 3 },
				cache: {
					entries: 240, hits: 75, misses: 25, evictions: 12,
					retained_bytes: 96 * 1024 ** 2, payload_budget_bytes: 128 * 1024 ** 2,
					metadata_bytes: 4 * 1024 ** 2, metadata_budget_bytes: 16 * 1024 ** 2,
				},
			}],
		} });
	});
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	await expect(page.getByRole('table', { name: 'Queue activity' })).toBeVisible();
	expect(checks).toBe(0);
	await page.getByRole('button', { name: 'Health', exact: true }).click();
	const storage = page.getByRole('region', { name: 'SkerryKV health' });
	await expect(storage.getByText('Total reported disk use')).toBeVisible();
	await expect(storage.getByRole('heading', { name: 'Cold and hot storage' })).toBeVisible();
	await expect(storage.getByRole('row', { name: 'Disk use 3 GiB' })).toBeVisible();
	await expect(storage.getByRole('row', { name: 'Cache hit rate 75%' })).toBeVisible();
	await expect(storage.getByRole('row', { name: 'Payload cache memory 96 MiB / 128 MiB' })).toBeVisible();
	await theme(page, 'light');
	await capture(page, 'status-skerry-light-1440x900');
	await theme(page, 'dark');
	await page.setViewportSize({ width: 1280, height: 800 });
	await capture(page, 'status-skerry-dark-1280x800');
	await page.setViewportSize({ width: 390, height: 820 });
	await capture(page, 'status-skerry-dark-390x820');
	await expectNoHorizontalOverflow(page);
	await expect(page.getByRole('row', { name: /Cache evictions/ })).toBeInViewport();

	unavailable = true;
	await page.getByRole('button', { name: 'Refresh', exact: true }).click();
	await expect(storage).toContainText('Incomplete');
	await expect(storage).toContainText('Disk statistics are stale.');
	await expect(storage).toContainText('No lookups yet');
	await expect(storage.getByText('Unavailable', { exact: true })).toBeVisible();
	await expect(page.getByRole('table', { name: 'API and queue health' })).toBeVisible();
});
