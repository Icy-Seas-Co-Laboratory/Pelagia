import { join } from 'node:path';
import adapter from '@sveltejs/adapter-node';
import { sveltekit } from '@sveltejs/kit/vite';
import { vitePreprocess } from '@sveltejs/vite-plugin-svelte';
import { defineConfig } from 'vite';

const stateDir = process.env.PELAGIA_WEB_STATE_DIR;
const webBasePath = process.env.PELAGIA_WEB_BASE_PATH ?? '';
if (webBasePath && !/^\/[A-Za-z0-9_-]+(?:\/[A-Za-z0-9_-]+)*$/.test(webBasePath)) {
  throw new Error('PELAGIA_WEB_BASE_PATH must be empty or a slash-prefixed path without a trailing slash.');
}

export default defineConfig({
  cacheDir: stateDir ? join(stateDir, 'vite') : undefined,
  ssr: { noExternal: ['@tauri-apps/api', '@pelagia/desktop-ui'] },
  plugins: [sveltekit({
    adapter: adapter(), preprocess: vitePreprocess(),
    paths: { base: webBasePath as '' | `/${string}`, relative: false },
    csp: process.env.PELAGIA_DESKTOP_BUILD ? {
      mode: 'auto',
      directives: {
        'default-src': ['self'], 'script-src': ['self'], 'style-src': ['self', 'unsafe-inline'],
        'img-src': ['self', 'data:', 'blob:'], 'font-src': ['self', 'data:'],
        'connect-src': ['self', 'ipc:', 'http://ipc.localhost'], 'media-src': ['self', 'blob:'],
        'object-src': ['none'], 'frame-src': ['none'], 'frame-ancestors': ['none'],
        'base-uri': ['self'], 'form-action': ['self']
      }
    } : undefined,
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
