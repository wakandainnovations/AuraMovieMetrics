import { setupServer } from 'msw/node';

import { createDb, createHandlers, type MockDb } from './handlers';

export const mockDb: { current: MockDb } = { current: createDb({ latencyMs: 0 }) };
export const server = setupServer();

/** Fresh mock library per test. */
export function resetMockApi(): void {
  mockDb.current = createDb({ latencyMs: 0 });
  server.resetHandlers(...createHandlers(mockDb.current));
}
