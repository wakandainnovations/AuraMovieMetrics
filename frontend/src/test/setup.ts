import '@testing-library/jest-dom/vitest';
import { cleanup } from '@testing-library/react';
import { afterAll, afterEach, beforeAll, beforeEach } from 'vitest';

import { useToastStore } from '@/components/ui/toast';
import { useUiStore } from '@/lib/store';
import { resetMockApi, server } from '@/mocks/node';

// --- jsdom gaps used by Radix / cmdk / TanStack Virtual -------------------------------------
class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver ??= ResizeObserverStub as unknown as typeof ResizeObserver;
window.matchMedia ??= ((query: string) => ({
  matches: false,
  media: query,
  onchange: null,
  addEventListener: () => undefined,
  removeEventListener: () => undefined,
  addListener: () => undefined,
  removeListener: () => undefined,
  dispatchEvent: () => false,
})) as typeof window.matchMedia;
Element.prototype.scrollIntoView ??= () => undefined;
window.scrollTo = () => undefined; // jsdom: router scroll restoration
Element.prototype.hasPointerCapture ??= () => false;
Element.prototype.releasePointerCapture ??= () => undefined;

const initialUi = useUiStore.getState();

beforeAll(() => {
  server.listen({ onUnhandledFrame: 'error' });
  // Node's fetch needs absolute URLs; the app uses same-origin paths like /api/movies.
  const mswFetch = globalThis.fetch;
  globalThis.fetch = (input: RequestInfo | URL, init?: RequestInit) =>
    mswFetch(
      typeof input === 'string' && input.startsWith('/')
        ? new URL(input, window.location.origin)
        : input,
      init,
    );
});
beforeEach(() => {
  resetMockApi();
  localStorage.clear();
  useUiStore.setState(initialUi, true);
  useToastStore.setState({ toasts: [] });
});
afterEach(() => cleanup());
afterAll(() => server.close());
