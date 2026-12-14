import { useQuery } from '@tanstack/react-query';

import { fetchHealth, type Health } from '@/lib/api';
import { useUiStore } from '@/lib/store';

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
  const showDetails = useUiStore((s) => s.showDetails);
  const toggleDetails = useUiStore((s) => s.toggleDetails);

  return (
    <main className="mx-auto max-w-2xl px-6 py-16">
      <p className="text-sm uppercase tracking-[0.2em] text-accent">AuraMovieMetrics</p>
      <h1 className="mt-2 text-3xl font-semibold">System health</h1>

      <section aria-live="polite" className="mt-8 rounded-2xl bg-surface-1 p-6">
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
            <ul className="mt-4 divide-y divide-surface-2">
              {rows(data).map((r) => {
                const l = LEVEL[r.level];
                return (
                  <li key={r.name} className="flex items-baseline gap-3 py-2">
                    <span className={`w-4 font-mono ${l.cls}`} aria-label={l.label}>
                      {l.icon}
                    </span>
                    <span className="w-28 font-medium">{r.name}</span>
                    <span className="font-mono text-sm text-ink-muted">{r.detail}</span>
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
          <button
            type="button"
            onClick={() => void refetch()}
            disabled={isFetching}
            className="rounded-xl bg-accent px-4 py-2 font-medium text-base disabled:opacity-60"
          >
            {isFetching ? 'Checking…' : 'Re-check'}
          </button>
          {data && (
            <button
              type="button"
              onClick={toggleDetails}
              aria-expanded={showDetails}
              className="rounded-xl bg-surface-2 px-4 py-2"
            >
              {showDetails ? 'Hide' : 'Show'} raw JSON
            </button>
          )}
        </div>
      </section>
    </main>
  );
}
