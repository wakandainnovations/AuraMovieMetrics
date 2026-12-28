import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';

import { Page, PageHeader } from '@/components/layout/page-header';
import { Button } from '@/components/ui';
import { fetchHealth, type Health } from '@/lib/api';

type Level = 'ok' | 'warn' | 'bad';

const LEVEL: Record<Level, { icon: string; label: string; cls: string }> = {
  ok: { icon: '✓', label: 'OK', cls: 'text-ok' },
  warn: { icon: '!', label: 'Warning', cls: 'text-warn' },
  bad: { icon: '✗', label: 'Failing', cls: 'text-bad' },
};

function rows(h: Health): { name: string; level: Level; detail: string }[] {
  const vec = h.db.pgvector;
  return [
    {
      name: 'Database',
      level: h.checks.db ? 'ok' : 'bad',
      detail: h.db.ok ? `Postgres ${h.db.server_version ?? ''}` : (h.db.error ?? 'unreachable'),
    },
    {
      name: 'Migrations',
      level: h.checks.migrations ? 'ok' : 'bad',
      detail: h.checks.migrations
        ? `${h.db.schema ?? ''} at ${h.db.migration_revision ?? ''}`
        : 'run make migrate',
    },
    {
      name: 'pgvector',
      level: vec?.installed ? 'ok' : 'warn',
      detail: vec?.installed ? 'enabled' : 'not installed (real[] fallback)',
    },
    {
      name: 'ffmpeg',
      level: h.checks.ffmpeg ? 'ok' : 'bad',
      detail: h.ffmpeg.ok
        ? (h.ffmpeg.ffmpeg.version ?? 'found')
        : `missing: ${h.ffmpeg.install_hint ?? ''}`,
    },
    {
      name: 'Device',
      level: 'ok',
      detail:
        h.device.device === 'mps'
          ? 'Apple MPS'
          : h.device.mps_capable
            ? 'Apple Silicon (MPS once torch is installed)'
            : 'CPU',
    },
    {
      name: 'Disk',
      level: h.checks.disk ? 'ok' : 'warn',
      detail: `${h.disk.free_gb} GB free`,
    },
  ];
}

export function HealthPage() {
  const { data, error, isPending, refetch, isFetching } = useQuery({
    queryKey: ['health'],
    queryFn: fetchHealth,
  });
  const [showDetails, setShowDetails] = useState(false);
  const toggleDetails = () => setShowDetails((v) => !v);

  return (
    <Page className="max-w-2xl">
      <PageHeader
        eyebrow="Settings"
        title="System health"
        description="Backend, database, media tools and storage."
      />

      <section aria-live="polite" className="mt-8 rounded-2xl bg-surface-1 p-6 ring-1 ring-border">
        {isPending && <p className="text-ink-muted">Checking the backend…</p>}
        {error && (
          <p role="alert" className="text-bad">
            ✗ Backend unreachable ({error.message}). Is <code className="font-mono">amm serve</code>{' '}
            running on :8090?
          </p>
        )}
        {data && (
          <>
            <p className="text-lg">
              <span className={data.status === 'ok' ? 'text-ok' : 'text-warn'} aria-hidden>
                {data.status === 'ok' ? '●' : '◐'}
              </span>{' '}
              Status: <strong>{data.status === 'ok' ? 'All systems go' : 'Degraded'}</strong>
            </p>
            <ul className="mt-4 divide-y divide-border">
              {rows(data).map((r) => {
                const l = LEVEL[r.level];
                return (
                  <li key={r.name} className="flex items-baseline gap-3 py-2">
                    <span className={`w-4 font-mono ${l.cls}`} aria-label={l.label}>
                      {l.icon}
                    </span>
                    <span className="w-24 shrink-0 font-medium">{r.name}</span>
                    <span className="min-w-0 break-words font-mono text-sm text-ink-muted">
                      {r.detail}
                    </span>
                  </li>
                );
              })}
            </ul>
            {showDetails && (
              <pre className="mt-4 max-h-80 overflow-auto rounded-xl bg-surface-2 p-4 font-mono text-xs text-ink-muted">
                {JSON.stringify(data, null, 2)}
              </pre>
            )}
          </>
        )}
        <div className="mt-6 flex gap-3">
          <Button variant="primary" onClick={() => void refetch()} disabled={isFetching}>
            {isFetching ? 'Checking…' : 'Re-check'}
          </Button>
          {data && (
            <Button onClick={toggleDetails} aria-expanded={showDetails}>
              {showDetails ? 'Hide' : 'Show'} raw JSON
            </Button>
          )}
        </div>
      </section>
    </Page>
  );
}
