import { expect, test, type Page } from '@playwright/test';
import { mkdir } from 'node:fs/promises';
import { join } from 'node:path';

const project = process.env.PELAGIA_REVIEW_PROJECT_KEY;
const captures = process.env.PELAGIA_REVIEW_SCREENSHOTS;

test.skip(!project, 'Run from tests/test_review_ui.py with the isolated project fixture.');

async function signIn(page: Page): Promise<void> {
	await page.goto('/');
	await page.getByLabel('Username').fill('review-visual-admin');
	await page.getByLabel('Password').fill('fixture-password');
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
	await page.getByRole('group', { name: 'Available projects' }).getByText(project!, { exact: true }).click();
	await expect(page).toHaveURL(`/projects/${project}`);
}

async function setTheme(page: Page, theme: 'light' | 'dark'): Promise<void> {
	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('button', { name: 'Preferences', exact: true }).click();
	await page.getByLabel('Color theme').selectOption(theme);
	await page.getByRole('button', { name: 'Close preferences', exact: true }).click();
}

async function capture(page: Page, name: string): Promise<void> {
	if (!captures) return;
	await mkdir(captures, { recursive: true });
	await page.screenshot({ path: join(captures, `${name}.png`) });
}

async function expectNoHorizontalOverflow(page: Page): Promise<void> {
	expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
}

test('help center opens contextual guides, preserves focus, and serves searchable Markdown', async ({ page }) => {
	test.setTimeout(90_000);
	await page.setViewportSize({ width: 1440, height: 900 });
	await signIn(page);
	await page.goto(`/projects/${project}/review`);
	await expect(page.getByRole('region', { name: 'ROI gallery', exact: true })).toBeVisible();

	const annotationHelp = page.getByRole('button', { name: 'Annotation help', exact: true });
	await annotationHelp.click();
	const help = page.getByRole('dialog', { name: 'Review and annotate ROIs', exact: true });
	await expect(help).toBeVisible();
	await expect(help.getByText('Review uses three related', { exact: false })).toBeVisible();
	await expect(help.getByRole('link', { name: 'Open full guide ↗', exact: true })).toHaveAttribute('href', '/help/annotation');
	await capture(page, 'help-context-light-1440x900');
	await help.getByRole('button', { name: 'Close help', exact: true }).click();
	await expect(annotationHelp).toBeFocused();

	await page.getByRole('button', { name: 'Project configuration', exact: true }).click();
	const settings = page.getByRole('dialog', { name: /settings$/ });
	await expect(settings).toBeVisible();
	const settingsHelp = settings.getByRole('button', { name: 'Help: Configure a project', exact: true });
	await settingsHelp.click();
	const nestedHelp = page.getByRole('dialog', { name: 'Configure a project', exact: true });
	await expect(nestedHelp).toBeVisible();
	await nestedHelp.getByRole('button', { name: 'Close help', exact: true }).click();
	await expect(settingsHelp).toBeFocused();
	await settings.getByRole('button', { name: 'Close project configuration', exact: true }).click();

	await setTheme(page, 'dark');
	await page.goto('/help');
	await expect(page.getByRole('heading', { name: 'Pelagia Help', exact: true })).toBeVisible();
	await page.getByLabel('Find a guide', { exact: true }).fill('storage');
	await expect(page.getByRole('link', { name: 'Choose storage codecs', exact: true })).toBeVisible();
	await expect(page.getByRole('link', { name: 'Review and annotate ROIs', exact: true })).toHaveCount(0);
	await page.getByRole('link', { name: 'Choose storage codecs', exact: true }).click();
	await expect(page).toHaveURL('/help/storage-codecs');
	await expect(page.getByRole('heading', { name: 'Choose storage codecs', exact: true })).toBeVisible();
	await expect(page.getByRole('link', { name: 'View Markdown source', exact: true })).toHaveAttribute('href', '/help/storage-codecs/source');
	const source = await page.request.get('/help/storage-codecs/source');
	expect(source.status()).toBe(200);
	expect(source.headers()['content-type']).toContain('text/markdown');
	expect(await source.text()).toContain('# Storage codec tradeoffs');

	await page.setViewportSize({ width: 390, height: 820 });
	await expectNoHorizontalOverflow(page);
	const reference = page.getByRole('region', { name: 'Scrollable reference table', exact: true });
	await expect(reference).toHaveAttribute('tabindex', '0');
	expect(await reference.evaluate((element) => element.scrollWidth > element.clientWidth)).toBe(true);
	await capture(page, 'help-guide-dark-390x820');
	await page.goto(`/projects/${project}/review`);
	// The shared header is the Help entry when the narrow filter rail is closed.
	await page.getByRole('button', { name: 'Help', exact: true }).click();
	await expect(page.getByRole('dialog', { name: 'Review and annotate ROIs', exact: true })).toBeVisible();
	await expectNoHorizontalOverflow(page);
	await capture(page, 'help-context-dark-390x820');
});

test('help guides remain public when the API cannot restore a session', async ({ page }) => {
	await page.route('**/api/**', (route) => route.abort());
	await page.goto('/help/thresholding');
	await expect(page.getByRole('heading', { name: 'Choose a threshold method', exact: true })).toBeVisible();
	await expect(page.getByRole('heading', { name: 'Methods', exact: true })).toBeVisible();
	const topics = await page.locator('nav[aria-label="Help guides"] a').evaluateAll((links) => links.map((link) => link.getAttribute('href')));
	expect(topics.length).toBe(14);
	for (const topic of topics) {
		const response = await page.request.get(`${topic}/source`);
		expect(response.status(), String(topic)).toBe(200);
		expect((await response.text()).trim(), String(topic)).toMatch(/^# /);
	}
});
