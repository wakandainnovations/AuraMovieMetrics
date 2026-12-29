/// <reference types="vitest/config" />
import { fileURLToPath } from 'node:url';

import react from '@vitejs/plugin-react';
import { msw } from 'msw/vite';
import { defineConfig, loadEnv } from 'vite';

// Ports come from the repo's .env, like the backend's (only these two are read; nothing reaches the
// browser bundle).
const env = loadEnv('', fileURLToPath(new URL('..', import.meta.url)), [
  'AMM_PORT',
  'AMM_WEB_PORT',
]);
const backend = process.env.AMM_BACKEND_URL ?? `http://127.0.0.1:${env.AMM_PORT || 8090}`;

export default defineConfig({
  plugins: [
    react(),
    // Serves /mockServiceWorker.js in dev only (mocks start in src/main.tsx; see docs/API.md).
    { ...msw({ mode: 'worker-only' }), apply: 'serve' },
  ],
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  server: {
    host: '127.0.0.1',
    port: Number(env.AMM_WEB_PORT || 5180),
    strictPort: true,
    proxy: { '/api': { target: backend, changeOrigin: true } },
    // The contract test reads the API export, which is outside this folder. Without this it is
    // refused whenever the export changed but the test file still comes from Vitest's cache.
    fs: { allow: ['.', '../docs/openapi.json'] },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['./src/test/setup.ts'],
    css: false,
    include: ['src/**/*.test.{ts,tsx}'],
  },
});
