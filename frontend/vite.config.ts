/// <reference types="vitest/config" />
import { fileURLToPath } from 'node:url';

import react from '@vitejs/plugin-react';
import { msw } from 'msw/vite';
import { defineConfig } from 'vite';

const backend = process.env.AMM_BACKEND_URL ?? 'http://127.0.0.1:8090';

export default defineConfig({
  plugins: [
    react(),
    // Serves /mockServiceWorker.js in dev only (mocks start in src/main.tsx; see docs/API.md).
    { ...msw({ mode: 'worker-only' }), apply: 'serve' },
  ],
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  server: {
    host: '127.0.0.1',
    port: 5180,
    strictPort: true,
    proxy: { '/api': { target: backend, changeOrigin: true } },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['./src/test/setup.ts'],
    css: false,
    include: ['src/**/*.test.{ts,tsx}'],
  },
});
