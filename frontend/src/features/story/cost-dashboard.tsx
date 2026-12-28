import { Link } from '@tanstack/react-router';
import { useState } from 'react';

import {
  Badge,
  Card,
  CardBody,
  CardTitle,
  DataTable,
  EmptyState,
  Meter,
  Skeleton,
  Sparkline,
  type Column,
} from '@/components/ui';
import { useLlmCosts, type CostDashboard as Dash } from '@/lib/api';
import { formatRelative } from '@/lib/format';

import { usd } from './story-vocab';

/* The LLM cost dashboard (P13, Settings): spend, calls, cache hit rate and latency over a window,
 * by movie (against each movie's budget), by purpose (prompt version) and model, and the recent
 * calls. Numbers come from the `llm_calls` table, which logs every call, cached ones included. */

const nf = new Intl.NumberFormat('en');
const kTok = (n: number) => (n >= 10_000 ? `${nf.format(Math.round(n / 1000))}k` : nf.format(n));
const WINDOWS = [7, 30, 90] as const;

function Stat({ label, value, hint }: { label: string; value: string; hint?: string | undefined }) {
  return (
    <div className="rounded-xl bg-surface-2 p-3">
      <dt className="text-2xs uppercase tracking-wider text-ink-subtle">{label}</dt>
      <dd className="tabular mt-0.5 font-mono text-lg font-semibold text-ink">{value}</dd>
      {hint && <dd className="text-2xs text-ink-subtle">{hint}</dd>}
    </div>
  );
}

type Movie = Dash['by_movie'][number];
type Purpose = Dash['by_purpose'][number];
type Recent = Dash['recent'][number];

const movieCols: Column<Movie>[] = [
  {
    id: 'title',
    header: 'Movie',
    width: 'minmax(160px, 2fr)',
    sortValue: (r) => r.title ?? '',
    cell: (r) =>
      r.movie_id != null ? (
        <Link to="/movies/$movieId/analysis" params={{ movieId: String(r.movie_id) }}
          className="truncate text-ink hover:underline">
          {r.title ?? `#${r.movie_id}`}
        </Link>
      ) : (
        <span className="text-ink-subtle">No movie</span>
      ), // prettier-ignore
  },
  { id: 'calls', header: 'Calls', align: 'right', width: '72px', sortValue: (r) => r.calls,
    cell: (r) => <span className="tabular font-mono">{nf.format(r.calls)}</span> },
  { id: 'cost', header: 'Spent', align: 'right', width: '80px', sortValue: (r) => r.cost_usd,
    cell: (r) => <span className="tabular font-mono text-ink">{usd(r.cost_usd)}</span> },
  {
    id: 'budget',
    header: 'Of budget',
    width: 'minmax(140px, 1fr)',
    sortValue: (r) => r.cost_usd / (r.budget_usd || 1),
    cell: (r) => (
      <Meter size="sm" value={Math.min(r.cost_usd, r.budget_usd)} max={r.budget_usd || 1}
        label={`${r.title ?? 'Movie'}: ${usd(r.cost_usd)} of ${usd(r.budget_usd)}`}
        format={() => `${usd(r.cost_usd)} / ${usd(r.budget_usd)}`} showLabel={false} />
    ),
  },
]; // prettier-ignore

const purposeCols: Column<Purpose>[] = [
  { id: 'purpose', header: 'Purpose (prompt)', width: 'minmax(180px, 2fr)', sortValue: (r) => r.purpose,
    cell: (r) => <span className="truncate font-mono text-2xs text-ink">{r.purpose}</span> },
  { id: 'calls', header: 'Calls', align: 'right', width: '64px', sortValue: (r) => r.calls,
    cell: (r) => <span className="tabular font-mono">{nf.format(r.calls)}</span> },
  { id: 'tokens', header: 'In / out', align: 'right', width: '104px', sortValue: (r) => r.input_tokens,
    cell: (r) => <span className="tabular font-mono">{kTok(r.input_tokens)} / {kTok(r.output_tokens)}</span> },
  { id: 'cache', header: 'Cache read', align: 'right', width: '84px', sortValue: (r) => r.cache_read_tokens,
    cell: (r) => <span className="tabular font-mono">{kTok(r.cache_read_tokens)}</span> },
  { id: 'cost', header: 'Cost', align: 'right', width: '72px', sortValue: (r) => r.cost_usd,
    cell: (r) => <span className="tabular font-mono text-ink">{usd(r.cost_usd)}</span> },
]; // prettier-ignore

const recentCols: Column<Recent>[] = [
  { id: 'at', header: 'When', width: '96px', sortValue: (r) => r.at ?? '',
    cell: (r) => <span className="text-ink-subtle">{r.at ? formatRelative(r.at) : '—'}</span> },
  { id: 'what', header: 'Call', width: 'minmax(200px, 2fr)', sortValue: (r) => r.purpose,
    cell: (r) => (
      <span className="min-w-0 truncate">
        <span className="font-mono text-2xs text-ink">{r.purpose}</span>
        <span className="text-ink-subtle"> · {r.title ?? (r.movie_id != null ? `#${r.movie_id}` : '—')}</span>
      </span>
    ) },
  { id: 'model', header: 'Model', width: '140px', sortValue: (r) => r.model,
    cell: (r) => <span className="truncate text-2xs">{r.model}</span> },
  { id: 'status', header: 'Status', width: '84px', sortValue: (r) => (r.error ? 2 : r.cached ? 1 : 0),
    cell: (r) =>
      r.error ? <Badge tone="bad" size="sm" title={r.error}>Error</Badge>
      : r.cached ? <Badge tone="info" size="sm">Cached</Badge>
      : <Badge tone="ok" size="sm">Live</Badge> },
  { id: 'latency', header: 'Latency', align: 'right', width: '72px', sortValue: (r) => r.latency_ms ?? -1,
    cell: (r) => <span className="tabular font-mono">{r.latency_ms != null ? `${(r.latency_ms / 1000).toFixed(1)}s` : '—'}</span> },
  { id: 'cost', header: 'Cost', align: 'right', width: '80px', sortValue: (r) => r.cost_usd ?? 0,
    cell: (r) => <span className="tabular font-mono text-ink">{usd(r.cost_usd ?? 0, 4)}</span> },
]; // prettier-ignore

export function CostDashboard() {
  const [days, setDays] = useState<(typeof WINDOWS)[number]>(30);
  const q = useLlmCosts(days);
  const d = q.data;
  return (
    <section aria-labelledby="llm-costs-title" className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 id="llm-costs-title" className="font-display text-xl font-semibold text-ink">LLM costs</h2>
          <p className="text-sm text-ink-muted">
            Every Claude / Ollama call, its tokens, cost and latency. Cached answers cost nothing.
          </p>
        </div>
        <div role="radiogroup" aria-label="Window" className="flex gap-1 rounded-lg bg-surface-2 p-1">
          {WINDOWS.map((w) => (
            <button key={w} type="button" role="radio" aria-checked={days === w} onClick={() => setDays(w)}
              className="rounded-md px-2.5 py-1 text-xs text-ink-muted aria-checked:bg-surface-3 aria-checked:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60">
              {w} days
            </button>
          ))}
        </div>
      </div>
      {q.isError ? (
        <p role="alert" className="text-sm text-bad">Could not load costs: {(q.error as Error).message}</p>
      ) : !d ? (
        <Skeleton className="h-64" />
      ) : d.totals.calls === 0 ? (
        <EmptyState title="No LLM calls yet" description={`Nothing in the last ${days} days.`} />
      ) : (
        <>
          <dl className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            <Stat label="Spent" value={usd(d.totals.cost_usd)} hint={`last ${days} days`} />
            <Stat label="Calls" value={nf.format(d.totals.calls)}
              hint={`${nf.format(d.totals.cached_calls)} cached${d.totals.errors ? ` · ${d.totals.errors} errors` : ''}`} />
            <Stat label="Cache hit rate"
              value={d.totals.cache_hit_rate != null ? `${Math.round(d.totals.cache_hit_rate * 100)}%` : '—'}
              hint={`${kTok(d.totals.cache_read_tokens)} prompt tokens read from cache`} />
            <Stat label="Latency p50 / p90"
              value={d.totals.latency_p50_ms != null ? `${(d.totals.latency_p50_ms / 1000).toFixed(1)}s` : '—'}
              hint={d.totals.latency_p90_ms != null ? `p90 ${(d.totals.latency_p90_ms / 1000).toFixed(1)}s` : undefined} />
          </dl>
          {d.by_day.length > 1 && (
            <Card>
              <CardBody className="flex items-center gap-4">
                <div className="min-w-0">
                  <CardTitle className="text-sm">Daily spend</CardTitle>
                  <p className="text-2xs text-ink-subtle">
                    {d.by_day[0]?.day} – {d.by_day[d.by_day.length - 1]?.day}
                  </p>
                </div>
                <Sparkline data={d.by_day.map((x) => x.cost_usd)} width={320} height={40}
                  label={`Daily LLM spend, ${d.by_day.map((x) => `${x.day} ${usd(x.cost_usd)}`).join(', ')}`} />
              </CardBody>
            </Card>
          )}
          <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
            <div className="space-y-1.5">
              <h3 className="text-sm font-medium text-ink">By movie</h3>
              <DataTable rows={d.by_movie} columns={movieCols} rowKey={(r) => r.movie_id ?? -1}
                label="LLM spend by movie" height={Math.min(320, 44 + 40 * d.by_movie.length)}
                initialSort={{ id: 'cost', dir: 'desc' }} />
            </div>
            <div className="space-y-1.5">
              <h3 className="text-sm font-medium text-ink">By purpose</h3>
              <DataTable rows={d.by_purpose} columns={purposeCols} rowKey={(r) => r.purpose}
                label="LLM spend by purpose" height={Math.min(320, 44 + 40 * d.by_purpose.length)}
                initialSort={{ id: 'cost', dir: 'desc' }} />
            </div>
          </div>
          <p className="text-2xs text-ink-subtle">
            Models:{' '}
            {d.by_model.map((m) => `${m.model} (${m.provider}) ${usd(m.cost_usd)}`).join(' · ')}.
            Default budget per movie {usd(d.budget_default_usd)}; change a movie's budget from its
            LLM understanding dialog.
          </p>
          <div className="space-y-1.5">
            <h3 className="text-sm font-medium text-ink">Recent calls</h3>
            <DataTable rows={d.recent} columns={recentCols} rowKey={(r) => r.id}
              label="Recent LLM calls" height={360} />
          </div>
        </>
      )}
    </section>
  ); // prettier-ignore
}
