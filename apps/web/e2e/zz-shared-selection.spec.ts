import { expect, test, type Page } from '@playwright/test';

const project = process.env.PELAGIA_REVIEW_PROJECT_KEY;
test.skip(!project, 'Requires the isolated Review fixture.');
async function signIn(page: Page) {
 await page.goto('/');
 await page.getByLabel('Username').fill('review-visual-admin');
 await page.getByLabel('Password').fill('fixture-password');
 await page.getByRole('button', { name: 'Sign in', exact: true }).click();
 await page.getByRole('button', { name: `Open ${project}`, exact: true }).click();
}

test('Shared selection keeps collection ranges across list gallery and filmstrip', async ({ page }) => {
 await signIn(page);
 const login = await page.request.post('/api/auth/login', { data: { username: 'review-visual-admin', password: 'fixture-password', project_key: project } });
 const headers = { Authorization: `Bearer ${(await login.json()).token}` };
 const names = ['zz-range-a', 'zz-range-b', 'zz-range-c'];
 for (const name of names) {
  const created = await page.request.post('/api/v2/collections', { headers, data: { name } });
  expect(created.ok(), await created.text()).toBeTruthy();
 }
 await page.goto(`/projects/${project}/import/collections`);
 const views = page.getByLabel('Collection view', { exact: true });
 for (const mode of ['list', 'thumbnail', 'filmstrip']) {
  await views.selectOption(mode);
  const clear = page.getByRole('button', { name: 'Clear selection', exact: true });
  if (await clear.isVisible()) await clear.click();
  const first = mode === 'list' ? page.getByRole('button', { name: names[0], exact: true }) : page.getByRole('button', { name: `Focus ${names[0]}`, exact: true });
  const last = mode === 'list' ? page.getByRole('button', { name: names[2], exact: true }) : page.getByRole('button', { name: `Focus ${names[2]}`, exact: true });
  await first.click(); await last.click({ modifiers: ['Shift'] });
  await expect(page.locator('.collection-tools [role=status]')).toHaveText('3 selected');
  await first.click({ modifiers: ['Shift'] });
  await expect(page.locator('.collection-tools [role=status]')).toHaveText('3 selected');
  await last.press('Space');
  await expect(page.locator('.collection-tools [role=status]')).toHaveText('2 selected');
 }
 await views.selectOption('list');
 await page.getByRole('button', { name: 'Configure table columns', exact: true }).click();
 await page.getByLabel('Collection ID', { exact: true }).check();
 await page.keyboard.press('Escape');
 await expect(page.getByRole('columnheader', { name: 'Collection ID', exact: true })).toBeVisible();
 await page.reload();
 await page.getByLabel('Collection view', { exact: true }).selectOption('list');
 await expect(page.getByRole('columnheader', { name: 'Collection ID', exact: true })).toBeVisible();
});

test('Shared selection supports import keyboard ranges and processing steps columns', async ({ page }) => {
 await signIn(page);
 await page.goto(`/projects/${project}/import`);
 const table = page.getByRole('table', { name: 'Registered assets', exact: true });
 const assets = table.locator('tbody button.asset-name');
 await expect(assets.nth(1)).toBeVisible();
 await assets.first().click(); await assets.nth(1).click({ modifiers: ['Shift'] });
 await expect(table.locator('tbody tr.selected')).toHaveCount(2);
 await assets.first().press('Space');
 await expect(table.locator('tbody tr.selected')).toHaveCount(1);
 await page.getByRole('button', { name: 'Configure table columns', exact: true }).click();
 await page.getByLabel('Source identity', { exact: true }).check();
 await page.keyboard.press('Escape');
 await expect(table.getByRole('columnheader', { name: 'Source identity', exact: true })).toBeVisible();
 await page.goto(`/projects/${project}/process?browse=progress`);
 const progress = page.getByRole('table', { name: 'Asset processing steps', exact: true });
 const rows = progress.locator('tbody tr');
 await expect(rows.nth(1)).toBeVisible();
 await rows.first().locator('button.asset').first().click();
 await rows.nth(1).locator('button.asset').first().click({ modifiers: ['Shift'] });
 await expect(rows.filter({ has: page.locator('button[aria-pressed="true"]') })).toHaveCount(2);
 await page.getByRole('region', { name: 'Processing steps', exact: true }).getByRole('button', { name: 'Configure table columns', exact: true }).click();
 await page.getByLabel('ML evidence', { exact: true }).uncheck();
 await page.keyboard.press('Escape');
 await expect(progress.getByRole('columnheader', { name: 'ML evidence', exact: true })).toHaveCount(0);
});
