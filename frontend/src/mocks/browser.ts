import { setupWorker } from 'msw/browser';

import { createDb, createHandlers } from './handlers';

/** Dev-only mock API. Unhandled requests (e.g. /api/health) pass through to the real backend. */
export async function startMockApi(): Promise<void> {
  const worker = setupWorker(...createHandlers(createDb()));
  await worker.start({ onUnhandledFrame: 'bypass', quiet: true });
}
