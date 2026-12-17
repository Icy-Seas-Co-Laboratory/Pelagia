import { expect, test, type Page } from '@playwright/test';
import { mkdir } from 'node:fs/promises';
import { join } from 'node:path';

const project = process.env.PELAGIA_REVIEW_PROJECT_KEY;
test.skip(!project, 'Requires the isolated Review fixture.');

async function capture(page: Page, name: string) {
	const directory = process.env.PELAGIA_REVIEW_SCREENSHOTS;
	if (!directory) return;
	await mkdir(directory, { recursive: true });
	await page.screenshot({ path: join(directory, `${name}.png`) });
}

test('Review geometry ranges filter the full population and Annotate keeps its tools visible', async ({ page }) => {
	await page.setViewportSize({ width: 1440, height: 900 });
	await page.goto('/');
	await page.getByLabel('Username').fill('review-visual-admin');
	await page.getByLabel('Password').fill('fixture-password');
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
	await page.getByRole('group', { name: 'Available projects' }).getByText(project!, { exact: true }).click();
	await page.goto(`/projects/${project}/review`);
	const sidebar = page.getByRole('complementary', { name: 'Filters', exact: true });
	const report = page.locator('.gallery-toolbar [role="status"]').first();
	await expect(report).toHaveText('· 240 matching ROIs');
	const domainRequest = page.waitForResponse((response) => response.url().endsWith('/v2/observations/geometry-bounds') && response.ok());
	await sidebar.getByRole('tab', { name: 'Filters', exact: true }).click();
	const domains = await (await domainRequest).json();
	const geometry = sidebar.getByRole('region', { name: 'ROI geometry' });
	const bboxSlider = geometry.getByRole('slider', { name: 'Bounding box area minimum slider' });
	await expect(bboxSlider).toBeVisible();
	expect(Number(await bboxSlider.getAttribute('max'))).toBeCloseTo(Math.sqrt(domains.bbox_area.maximum), 6);
	expect(Number(await geometry.getByRole('slider', { name: 'Contour area maximum slider' }).getAttribute('max'))).toBeCloseTo(Math.sqrt(domains.contour_area.maximum), 6);
	expect(Number(await geometry.getByRole('slider', { name: 'Aspect ratio maximum slider' }).getAttribute('max'))).toBeCloseTo(domains.aspect_ratio.maximum, 6);
	const sliderQuery = page.waitForRequest((request) => request.url().endsWith('/v2/query/observations')
		&& request.postDataJSON()?.plot_filters?.some((range: { axis: string; minimum?: number }) => range.axis === 'bbox_area_px2' && range.minimum !== undefined));
	await bboxSlider.press('End');
	const sliderFilter = (await sliderQuery).postDataJSON().plot_filters.find((range: { axis: string }) => range.axis === 'bbox_area_px2');
	expect(sliderFilter.transform).toBe('linear');
	expect(sliderFilter.minimum).toBeCloseTo(domains.bbox_area.maximum, 2);
	const contour = geometry.getByRole('spinbutton', { name: 'Contour area minimum value' });
	await contour.fill(String(domains.contour_area.maximum + 1));
	await contour.press('Tab');
	await expect(report).toHaveText('· 0 matching ROIs');
	await geometry.getByRole('button', { name: 'Clear contour area filter' }).click();
	await geometry.getByRole('button', { name: 'Clear bounding box area filter' }).click();
	const ratioQuery = page.waitForRequest((request) => request.url().endsWith('/v2/query/observations')
		&& request.postDataJSON()?.plot_filters?.some((range: { axis: string; maximum?: number }) => range.axis === 'aspect_ratio' && range.maximum !== undefined));
	await geometry.getByRole('slider', { name: 'Aspect ratio maximum slider' }).press('Home');
	const ratio = (await ratioQuery).postDataJSON().plot_filters.find((range: { axis: string }) => range.axis === 'aspect_ratio');
	expect(ratio.maximum).toBeCloseTo(domains.aspect_ratio.minimum, 6);
	await geometry.getByRole('button', { name: 'Clear aspect ratio filter' }).click();
	await expect(report).toHaveText('· 240 matching ROIs');
	await capture(page, 'review-geometry-light-1440x900');

	await page.getByRole('button', { name: 'Annotate', exact: true }).click();
	const tray = page.getByRole('complementary', { name: 'Annotation tools', exact: true });
	const batch = tray.getByRole('region', { name: 'Batch annotation tools' });
	await expect(batch.getByLabel('Batch target')).toHaveCount(0);
	await expect(batch.getByRole('button', { name: /^Apply/ })).toBeDisabled();
	await expect(tray.getByRole('button', { name: /^Configure shortcut [0-9]$/ })).toHaveCount(10);
	await tray.getByRole('button', { name: 'Configure shortcut 0', exact: true }).click();
	const editor = page.getByRole('dialog', { name: 'Classification shortcuts' });
	await expect(editor.getByLabel('Assign shortcut 0')).toBeFocused();
	const label = await editor.getByLabel('Assign shortcut 0').locator('option').nth(1).getAttribute('value');
	expect(label).toBeTruthy();
	await editor.getByLabel('Assign shortcut 0').selectOption(label!);
	await editor.getByRole('button', { name: 'Close classification shortcuts' }).click();
	await tray.getByRole('button', { name: 'Configure shortcut 0', exact: true }).click();
	await expect(editor.getByLabel('Assign shortcut 0')).toHaveValue(label!);
	await editor.getByRole('button', { name: 'Close classification shortcuts' }).click();
	await capture(page, 'review-annotate-tools-light-1440x900');

	await page.getByRole('button', { name: 'User menu', exact: true }).click();
	await page.getByRole('button', { name: 'Preferences', exact: true }).click();
	await page.getByLabel('Color theme').selectOption('dark');
	await page.getByRole('button', { name: 'Close preferences', exact: true }).click();
	await page.setViewportSize({ width: 1280, height: 800 });
	await capture(page, 'review-annotate-tools-dark-1280x800');
	await page.setViewportSize({ width: 390, height: 820 });
	await expect(tray.getByRole('button', { name: 'Configure shortcut 1', exact: true })).toBeInViewport();
	await expect(tray.getByRole('button', { name: 'Configure shortcut 0', exact: true })).toBeInViewport();
	expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
	await capture(page, 'review-annotate-tools-dark-390x820');
	await page.getByRole('button', { name: 'Open filters', exact: true }).click();
	await sidebar.getByRole('tab', { name: 'Filters', exact: true }).click();
	await expect(geometry.getByRole('slider', { name: 'Bounding box area maximum slider' })).toBeVisible();
	await capture(page, 'review-geometry-dark-390x820');
});
