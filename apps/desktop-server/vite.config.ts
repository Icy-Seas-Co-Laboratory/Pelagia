import { defineConfig } from 'vite';

export default defineConfig({
  clearScreen: false,
  server: { strictPort: true, port: 1421, host: '127.0.0.1' },
  envPrefix: ['VITE_', 'TAURI_'],
  build: { target: 'es2021', sourcemap: process.env.TAURI_DEBUG === 'true' },
});
