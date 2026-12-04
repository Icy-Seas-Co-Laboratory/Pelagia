import { defineConfig } from '@playwright/test';

export default defineConfig({
	testDir: './e2e',
	testMatch: 'explorer-session.spec.ts',
	reporter: 'line',
});
