import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import { HttpHandler } from 'msw';
import { describe, expect, it } from 'vitest';

import { createDb, createHandlers } from './handlers';

/** The mock API and the backend share one contract: docs/openapi.json (`make openapi`). */
const spec = JSON.parse(readFileSync(resolve(process.cwd(), '../docs/openapi.json'), 'utf8')) as {
  paths: Record<string, Record<string, unknown>>;
};

// `/api/movies/:id/media/*` and `/api/movies/{movie_id}/media/{rel_path}` → the same shape
const norm = (p: string) =>
  p
    .replace(/^https?:\/\/[^/]+/, '')
    .replace(/\{[^}]+\}|:\w+|\*/g, '~')
    .replace(/\/$/, '');

const real = new Map(
  Object.entries(spec.paths).map(([p, ops]) => [
    norm(p),
    new Set(Object.keys(ops).map((m) => m.toUpperCase())),
  ]),
);

describe('mock API contract', () => {
  const mocked = createHandlers(createDb({ latencyMs: 0 }))
    .filter((h) => h instanceof HttpHandler)
    .map((h) => [String(h.info.method), String(h.info.path)] as const)
    .filter(([, p]) => p.startsWith('/api/'));

  it('mocks a good part of the API', () => expect(mocked.length).toBeGreaterThan(50));

  it.each(mocked)('%s %s exists in the backend', (method, path) => {
    const methods = real.get(norm(path));
    expect(methods, `no such path in docs/openapi.json`).toBeDefined();
    expect([...(methods ?? [])]).toContain(method);
  });
});
