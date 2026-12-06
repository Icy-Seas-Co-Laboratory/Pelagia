import { expect, test } from '@playwright/test';

const project = process.env.PELAGIA_REVIEW_PROJECT_KEY;
test.skip(!project, 'Requires the isolated Review project.');

test('ROI pixel scale bars follow nonsquare inspector stages after resize', async ({ page }) => {
	await page.setViewportSize({ width: 1440, height: 900 });
	await page.goto('/');
	await page.getByLabel('Username').fill('review-visual-admin');
	await page.getByLabel('Password').fill('fixture-password');
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
	await page.getByRole('group', { name: 'Available projects' }).getByText(project!, { exact: true }).click();
	await expect(page).toHaveURL(`/projects/${project}`);
	const queried = page.waitForResponse((response) => new URL(response.url()).pathname.endsWith('/v2/query/observations') && response.request().method() === 'POST');
	await page.getByRole('navigation', { name: 'Workspace modes' }).getByRole('link', { name: 'Review', exact: true }).click();
	const result = await (await queried).json() as { observations: { id: string; image_width: number; image_height: number }[] };
	const observation = result.observations[0];
	expect(observation.image_width).toBeGreaterThan(0);
	await page.getByRole('button', { name: 'Gallery', exact: true }).click();
	await page.locator(`#observation-tile-${observation.id}`).click();
	const preview = page.locator('.roi-preview');
	await expect(preview.getByRole('img')).toBeVisible();
	// A height-constrained, resized inspector need not remain square.
	await preview.evaluate((element) => { element.style.height = '120px'; element.style.maxHeight = 'none'; element.style.aspectRatio = 'auto'; });
	const bar = preview.locator('.scale-bar');
	await expect(bar).toBeVisible();
	async function widthError(): Promise<number> {
		const layer = await preview.locator('.scale-layer').boundingBox();
		const rendered = await bar.boundingBox();
		const pixels = Number((await bar.getAttribute('aria-label'))?.split(' ')[0]);
		if (!layer || !rendered) return Infinity;
		return Math.abs(rendered.width - pixels * Math.min(layer.width / observation.image_width, layer.height / observation.image_height));
	}
	await expect.poll(widthError).toBeLessThan(.15);
	await page.setViewportSize({ width: 1280, height: 800 });
	await expect.poll(widthError).toBeLessThan(.15);
});
