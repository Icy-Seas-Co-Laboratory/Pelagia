import { join } from 'node:path';
import adapter from '@sveltejs/adapter-node';
import { sveltekit } from '@sveltejs/kit/vite';
import { vitePreprocess } from '@sveltejs/vite-plugin-svelte';
import { defineConfig } from 'vite';

const stateDir = process.env.PELAGIA_WEB_STATE_DIR;

export default defineConfig({
  cacheDir: stateDir ? join(stateDir, 'vite') : undefined,
  plugins: [sveltekit({
    adapter: adapter(), preprocess: vitePreprocess(),
    outDir: stateDir ? join(stateDir, 'svelte-kit') : undefined,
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
