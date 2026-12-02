import { join } from 'node:path';
import adapter from '@sveltejs/adapter-node';
import { sveltekit } from '@sveltejs/kit/vite';
import { vitePreprocess } from '@sveltejs/vite-plugin-svelte';
import { defineConfig } from 'vite';

const testState = process.env.PELAGIA_BETA_WEB_STATE;

export default defineConfig({
  cacheDir: testState ? join(testState, 'vite') : undefined,
  plugins: [sveltekit({
    adapter: adapter(), preprocess: vitePreprocess(),
    outDir: testState ? join(testState, 'svelte-kit') : undefined,
  })],
  server: {
    proxy: {
      '/api': {
        target: process.env.PELAGIA_DEV_API ?? 'http://127.0.0.1:8000',
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api(?=\/|$)/, ''),
      },
    },
  },
});
