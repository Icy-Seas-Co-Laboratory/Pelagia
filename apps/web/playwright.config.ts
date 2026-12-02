import { defineConfig } from '@playwright/test';

const webUrl = process.env.PELAGIA_BETA_WEB_URL ?? 'http://127.0.0.1:5173';

export default defineConfig({
	testDir: './e2e',
	outputDir: process.env.PELAGIA_BETA_RESULTS,
	reporter: 'line',
	use: {
		baseURL: webUrl,
		launchOptions: { executablePath: process.env.PELAGIA_BETA_CHROMIUM },
		trace: 'retain-on-failure'
	},
	webServer: {
		command: `npm run dev -- --host 127.0.0.1 --port ${new URL(webUrl).port} --strictPort`,
		url: `${webUrl}/api/v2/capabilities`,
		env: {
			PELAGIA_DEV_API: process.env.PELAGIA_BETA_API_URL ?? 'http://127.0.0.1:8000'
		},
		timeout: 30_000,
		stdout: 'pipe',
		stderr: 'pipe'
	}
});
