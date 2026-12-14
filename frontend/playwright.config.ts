import { defineConfig, devices } from '@playwright/test';

// Smoke tests run against the Vite dev server with the MSW mock API (VITE_API_MOCKS=on; no backend).
// Uses the installed Google Chrome; set PW_BUNDLED=1 to use Playwright's Chromium instead
// (`npx playwright install chromium`).
const port = Number(process.env.E2E_PORT ?? 5181);

export default defineConfig({
  testDir: './e2e',
  globalSetup: './e2e/global-setup.ts',
  timeout: 60_000,
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  reporter: [['list']],
  use: {
    baseURL: `http://127.0.0.1:${port}`,
    trace: 'retain-on-failure',
    ...devices['Desktop Chrome'],
    ...(process.env.PW_BUNDLED ? {} : { channel: 'chrome' }),
    viewport: { width: 1440, height: 900 },
  },
  webServer: {
    command: `VITE_API_MOCKS=on npm run dev -- --port ${port} --strictPort`,
    url: `http://127.0.0.1:${port}/library`,
    reuseExistingServer: false,
    timeout: 60_000,
  },
});
