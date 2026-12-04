import { defineConfig } from '@playwright/test';

const webUrl = process.env.PELAGIA_BETA_WEB_URL ?? 'http://127.0.0.1:5173';

export default defineConfig({
	testDir: '.',
	testMatch: 'scientific-image-viewer.spec.ts',
	reporter: 'line',
	use: {
		baseURL: webUrl,
		launchOptions: { executablePath: process.env.PELAGIA_BETA_CHROMIUM },
	},
	webServer: {
		command: `npm run dev -- --host 127.0.0.1 --port ${new URL(webUrl).port} --strictPort`,
		url: webUrl,
		reuseExistingServer: true,
		timeout: 30_000,
	},
});
