import { expect, test } from '@playwright/test';
import { validScientificViewport, type ScientificImageViewport } from '../src/lib/imaging/viewport';

test('accepted pixels keep matching coordinates and source overlays across refreshes', async ({ page }) => {
	await page.goto('/');
	await page.evaluate(async () => {
		const loadHarness = new Function("return import('/src/lib/imaging/__tests__/viewer-harness-entry.ts')") as () => Promise<unknown>;
		await loadHarness();
	});

	const viewer = page.locator('.scientific-viewer.embedded');
	await expect(viewer).toHaveAccessibleName('Scientific image viewer for Accepted A');
	const image = viewer.locator('img').first();
	await expect(image).toHaveAccessibleName('Accepted A');
	await expect(image).toBeVisible();
	await viewer.getByRole('button', { name: '1:1' }).click();
	const initialSource = await image.getAttribute('src');
	const initialBounds = await image.boundingBox();
	if (!initialBounds) throw new Error('Harness image did not have bounds.');
	await page.mouse.move(initialBounds.x + 10.2, initialBounds.y + 12.2);
	await expect(viewer.getByText('x 20, y 32')).toBeVisible();
	await expect(viewer.locator('svg rect')).toHaveAttribute('x', '20');
	await expect(viewer.locator('svg rect')).toHaveAttribute('y', '15');

	await viewer.getByRole('button', { name: 'Measure' }).click();
	await page.mouse.move(initialBounds.x + 8, initialBounds.y + 8);
	await page.mouse.down();
	await page.mouse.move(initialBounds.x + 28, initialBounds.y + 24);
	await page.mouse.up();
	await expect(viewer.getByText(/^Line \d+\.\d px/)).toBeVisible();

	await page.getByRole('button', { name: 'Reject refresh' }).click();
	await expect(viewer.getByText('Synthetic refresh failed. Previous pixels retained.')).toBeVisible();
	await expect(image).toHaveAttribute('src', initialSource ?? '');
	await expect(viewer).toHaveAccessibleName('Scientific image viewer for Accepted A');
	await page.mouse.move(initialBounds.x + 10.2, initialBounds.y + 12.2);
	await expect(viewer.getByText('x 20, y 32')).toBeVisible();
	await expect(viewer.locator('svg rect')).toHaveAttribute('x', '20');

	await page.getByRole('button', { name: 'Accept refresh' }).click();
	await expect(viewer).toHaveAccessibleName('Scientific image viewer for Accepted C');
	await expect(image).not.toHaveAttribute('src', initialSource ?? '');
	await expect(viewer.getByText(/^Line \d+\.\d px/)).toHaveCount(0);
	await expect(viewer.locator('svg rect')).toHaveAttribute('x', '20');
	await expect(viewer.locator('svg rect')).toHaveAttribute('y', '15');
	const acceptedBounds = await image.boundingBox();
	if (!acceptedBounds) throw new Error('Updated harness image did not have bounds.');
	await page.mouse.move(acceptedBounds.x + 10.2, acceptedBounds.y + 12.2);
	await expect(viewer.getByText('x 310, y 412')).toBeVisible();
});

test('observation changes accept one rendered pixel and coordinate snapshot', async ({ page }) => {
	await page.goto('/');
	await page.evaluate(async () => {
		const loadHarness = new Function("return import('/src/lib/imaging/__tests__/viewer-harness-entry.ts')") as () => Promise<unknown>;
		await loadHarness();
	});

	const viewer = page.locator('.scientific-viewer.embedded');
	const original = viewer.getByRole('img', { name: 'Accepted A' });
	await expect.poll(() => original.evaluate((node: HTMLImageElement) => ({
		complete: node.complete,
		width: node.naturalWidth,
		height: node.naturalHeight,
	}))).toEqual({ complete: true, width: 100, height: 80 });
	const initialSource = await original.getAttribute('src');

	await page.getByRole('button', { name: 'Change observation', exact: true }).click();
	// Change identity while the first replacement request is still pending. Its
	// pixels and coordinates must never be accepted into the newer observation.
	await page.waitForTimeout(5);
	await page.getByRole('button', { name: 'Change observation again' }).click();
	await expect(viewer.getByRole('img', { name: 'Accepted A' })).toHaveCount(0);
	await expect(viewer.getByRole('img', { name: 'Accepted D' })).toHaveCount(0);
	const replacement = viewer.getByRole('img', { name: 'Accepted E' });
	await expect.poll(() => replacement.evaluate((node: HTMLImageElement) => ({
		complete: node.complete,
		width: node.naturalWidth,
		height: node.naturalHeight,
	}))).toEqual({ complete: true, width: 100, height: 80 });
	await expect(replacement).not.toHaveAttribute('src', initialSource ?? '');
	await viewer.getByRole('button', { name: '1:1' }).click();
	const bounds = await replacement.boundingBox();
	if (!bounds) throw new Error('Replacement image did not have bounds.');
	await page.mouse.move(bounds.x + 10.2, bounds.y + 12.2);
	await expect(viewer.getByText('x 710, y 812')).toBeVisible();
});

test('linked viewers preserve one exact source extent across crop origins and panel sizes', async ({ page }) => {
	expect(validScientificViewport({ contextKey: 'registered-asset:frame-7', mode: 'fit', bounds: null, revision: 0 } as unknown as ScientificImageViewport, 'registered-asset:frame-7')).toBe(false);
	await page.goto('/');
	await page.evaluate(async () => {
		const loadHarness = new Function("return import('/src/lib/imaging/__tests__/linked-viewer-harness-entry.ts')") as () => Promise<unknown>;
		await loadHarness();
	});

	const viewers = page.locator('.scientific-viewer.embedded');
	await expect(viewers).toHaveCount(2);
	await expect(viewers.nth(0)).toHaveAccessibleName('Scientific image viewer for Full source frame');
	await expect(viewers.nth(1)).toHaveAccessibleName('Scientific image viewer for Source crop');
	const output = page.getByLabel('Shared source viewport');
	await expect.poll(async () => (await output.textContent())?.length ?? 0).toBeGreaterThan(0);
	const readViewport = async () => JSON.parse((await output.textContent()) ?? '{}') as { mode: string; bounds: { x: number; y: number; width: number; height: number }; revision: number };
	await expect.poll(async () => (await readViewport()).bounds).toEqual({ x: 0, y: 0, width: 160, height: 100 });

	await viewers.nth(0).getByRole('button', { name: '1:1' }).click();
	const actual = await readViewport();
	expect(actual.mode).toBe('actual');
	expect(actual.bounds.width).toBeGreaterThan(400);
	expect(actual.bounds.height).toBeGreaterThan(400);
	await expect(viewers.nth(0).getByRole('button', { name: '1:1' })).toHaveAttribute('aria-pressed', 'true');
	await expect(viewers.nth(1).getByRole('button', { name: '1:1' })).toHaveAttribute('aria-pressed', 'false');

	const secondWindow = viewers.nth(1).locator('.viewport-window');
	const secondBounds = await secondWindow.boundingBox();
	if (!secondBounds) throw new Error('Second linked viewport did not render.');
	await page.mouse.move(secondBounds.x + secondBounds.width / 2, secondBounds.y + secondBounds.height / 2);
	await page.mouse.wheel(0, -120);
	const zoomed = await readViewport();
	expect(zoomed.mode).toBe('manual');
	expect(zoomed.bounds.width).toBeLessThan(actual.bounds.width);
	expect(zoomed.bounds.height).toBeLessThan(actual.bounds.height);

	const firstWindow = viewers.nth(0).locator('.viewport-window');
	const firstBounds = await firstWindow.boundingBox();
	if (!firstBounds) throw new Error('First linked viewport did not render.');
	await page.mouse.move(firstBounds.x + firstBounds.width / 2, firstBounds.y + firstBounds.height / 2);
	const firstReadout = await viewers.nth(0).locator('.inline-readout').textContent();
	await page.mouse.move(secondBounds.x + secondBounds.width / 2, secondBounds.y + secondBounds.height / 2);
	await expect(viewers.nth(1).locator('.inline-readout')).toHaveText(firstReadout ?? '');

	const beforePan = await readViewport();
	await page.mouse.move(firstBounds.x + firstBounds.width / 2, firstBounds.y + firstBounds.height / 2);
	await page.mouse.down();
	await page.mouse.move(firstBounds.x + firstBounds.width / 2 + 24, firstBounds.y + firstBounds.height / 2 + 16);
	await page.mouse.up();
	const afterPan = await readViewport();
	expect(afterPan.bounds.x).toBeLessThan(beforePan.bounds.x);
	expect(afterPan.bounds.y).toBeLessThan(beforePan.bounds.y);
	expect(afterPan.bounds.width).toBeCloseTo(beforePan.bounds.width, 6);
	expect(afterPan.bounds.height).toBeCloseTo(beforePan.bounds.height, 6);

	const beforeResize = await readViewport();
	await page.getByRole('button', { name: 'Resize second panel' }).click();
	await expect.poll(async () => (await secondWindow.boundingBox())?.width ?? 0).toBeLessThan(secondBounds.width);
	const afterResize = await readViewport();
	expect(afterResize).toEqual(beforeResize);
	const fullRatio = await viewers.nth(0).locator('.image-plane img').evaluate((image: HTMLImageElement) => image.getBoundingClientRect().width / image.getBoundingClientRect().height);
	const cropRatio = await viewers.nth(1).locator('.image-plane img').evaluate((image: HTMLImageElement) => image.getBoundingClientRect().width / image.getBoundingClientRect().height);
	expect(fullRatio).toBeCloseTo(1.6, 4);
	expect(cropRatio).toBeCloseTo(90 / 70, 4);
});

test('standalone viewer keeps its local pan and zoom contract across resize', async ({ page }) => {
	await page.goto('/');
	await page.evaluate(async () => {
		const loadHarness = new Function("return import('/src/lib/imaging/__tests__/viewer-harness-entry.ts')") as () => Promise<unknown>;
		await loadHarness();
	});

	const viewer = page.locator('.scientific-viewer.embedded');
	const stage = viewer.getByLabel(/^Scientific image stage/);
	const window = viewer.locator('.viewport-window');
	const plane = viewer.locator('.image-plane');
	await expect(viewer.getByRole('img', { name: 'Accepted A' })).toBeVisible();
	await expect(window).not.toHaveAttribute('data-source-width', /.+/);
	await viewer.getByRole('button', { name: '1:1' }).click();
	await viewer.getByRole('button', { name: 'Zoom in' }).click();
	await expect(viewer.getByText(/120%/)).toBeVisible();
	const beforePan = await plane.getAttribute('style');
	const stageBounds = await stage.boundingBox();
	if (!stageBounds) throw new Error('Standalone stage did not render.');
	await page.mouse.move(stageBounds.x + stageBounds.width / 2, stageBounds.y + stageBounds.height / 2);
	await page.mouse.down();
	await page.mouse.move(stageBounds.x + stageBounds.width / 2 + 30, stageBounds.y + stageBounds.height / 2 + 18);
	await page.mouse.up();
	await expect.poll(() => plane.getAttribute('style')).not.toBe(beforePan);

	await page.getByRole('button', { name: 'Resize viewer' }).click();
	await expect.poll(async () => (await stage.boundingBox())?.width ?? 0).toBeLessThan(stageBounds.width);
	await expect.poll(async () => ({ stage: (await stage.boundingBox())?.width ?? 0, window: (await window.boundingBox())?.width ?? 0 })).toEqual({ stage: 620, window: 620 });
	const resizedStage = await stage.boundingBox();
	const resizedWindow = await window.boundingBox();
	if (!resizedStage || !resizedWindow) throw new Error('Standalone viewport disappeared after resize.');
	expect(Math.abs(resizedWindow.x - resizedStage.x)).toBeLessThan(1);
	expect(Math.abs(resizedWindow.y - resizedStage.y)).toBeLessThan(1);
	expect(Math.abs(resizedWindow.width - resizedStage.width)).toBeLessThan(1);
	expect(Math.abs(resizedWindow.height - resizedStage.height)).toBeLessThan(1);
	await viewer.getByRole('button', { name: 'Fit' }).click();
	await expect(viewer.getByRole('button', { name: 'Fit' })).toHaveAttribute('aria-pressed', 'true');
});
