import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { Health } from '@/lib/api';

import { HealthPage } from './HealthPage';

const healthy: Health = {
  status: 'ok',
  checks: { db: true, migrations: true, ffmpeg: true, disk: true },
  versions: { amm: '0.1.0' },
  db: {
    ok: true,
    server_version: '14.20',
    schema: 'movie_metrics',
    migration_revision: '0001',
    pgvector: { available: false, installed: false, embedding_column: '_float4' },
  },
  ffmpeg: { ok: true, install_hint: null, ffmpeg: { path: '/x', version: '7.1' } },
  device: { device: 'cpu', torch: null, mps_capable: true },
  disk: { path: '/data', free_gb: 70, ok: true, exists: true },
  llm_provider: 'claude',
  secrets_present: {},
};

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <HealthPage />
    </QueryClientProvider>,
  );
}

function mockFetch(body: unknown, status = 200) {
  vi.stubGlobal(
    'fetch',
    vi.fn(() => Promise.resolve(new Response(JSON.stringify(body), { status, statusText: 'x' }))),
  );
}

afterEach(() => vi.unstubAllGlobals());

describe('HealthPage', () => {
  it('shows green status from /api/health', async () => {
    mockFetch(healthy);
    renderPage();
    expect(await screen.findByText('All systems go')).toBeInTheDocument();
    expect(screen.getByText('movie_metrics at 0001')).toBeInTheDocument();
    expect(fetch).toHaveBeenCalledWith('/api/health', expect.anything());
  });

  it('shows the ffmpeg install hint when degraded', async () => {
    mockFetch({
      ...healthy,
      status: 'degraded',
      checks: { ...healthy.checks, ffmpeg: false },
      ffmpeg: {
        ok: false,
        install_hint: 'brew install ffmpeg',
        ffmpeg: { path: null, version: null },
      },
    });
    renderPage();
    expect(await screen.findByText('Degraded')).toBeInTheDocument();
    expect(screen.getByText('missing: brew install ffmpeg')).toBeInTheDocument();
  });

  it('toggles raw JSON with the keyboard', async () => {
    mockFetch(healthy);
    renderPage();
    const btn = await screen.findByRole('button', { name: /show raw json/i });
    btn.focus();
    await userEvent.keyboard('{Enter}');
    expect(screen.getByRole('button', { name: /hide raw json/i })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
  });

  it('reports an unreachable backend', async () => {
    mockFetch({}, 502);
    renderPage();
    expect(await screen.findByRole('alert')).toHaveTextContent('Backend unreachable');
  });
});
