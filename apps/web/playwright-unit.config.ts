import { defineConfig } from '@playwright/test';

export default defineConfig({
	testDir: './e2e',
	testMatch: 'api-client-errors.spec.ts',
	reporter: 'line'
});
