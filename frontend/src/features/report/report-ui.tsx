import { Link } from '@tanstack/react-router';
import { Play } from 'lucide-react';
import { type ReactNode } from 'react';

import { Badge } from '@/components/ui';
import type { Metric, ReportMoment } from '@/lib/api';
import { cn } from '@/lib/cn';
import { formatTimecode } from '@/lib/format';

import { sceneNo } from './report-utils';

/* Shared pieces of the Movie Report: every number links to the moment in the film it rests on
 * (a Screening Room deep link, `?t=` in seconds), and explains itself (rationale + inputs). */

/** A moment as a link that plays the film there. The accessible name is the visible text. */
export function MomentLink({
  movieId,
  m,
  className,
  compact,
}: {
  movieId: number;
  m: ReportMoment;
  className?: string;
  compact?: boolean;
}) {
  const scene = sceneNo(m.scene);
  return (
    <Link
      to="/movies/$movieId/screening"
      params={{ movieId: String(movieId) }}
      search={{ t: Math.round(m.t * 10) / 10 }}
      className={cn(
        'group inline-flex max-w-full items-center gap-1.5 rounded-full border border-border bg-surface-2 px-2 py-0.5 text-2xs text-ink-muted transition-colors duration-fast hover:border-border-strong hover:text-ink print:border-ink-subtle',
        className,
      )}
    >
      <Play className="size-3 shrink-0 text-accent-fg print:hidden" aria-hidden />
      <span className="sr-only">Play at </span>
      <span className="tabular shrink-0 font-mono text-ink">{formatTimecode(m.t)}</span>
      {!compact && (
        <>
          <span className="sr-only">: </span>
          <span className="min-w-0 truncate">{m.label}</span>
        </>
      )}
      {scene && !compact && (
        <span className="shrink-0 whitespace-nowrap text-ink-subtle">
          <span className="sr-only">, scene </span>
          <span aria-hidden>·</span> {scene}
        </span>
      )}
    </Link>
  );
}

export function Moments({
  movieId,
  moments,
  max = 4,
  className,
}: {
  movieId: number;
  moments: ReportMoment[] | undefined;
  max?: number;
  className?: string;
}) {
  if (!moments?.length) return null;
  const shown = moments.slice(0, max);
  return (
    <ul className={cn('flex flex-wrap gap-1.5', className)} aria-label="Moments in the film">
      {shown.map((m, i) => (
        <li key={`${m.t}-${i}`} className="min-w-0 max-w-full">
          <MomentLink movieId={movieId} m={m} />
        </li>
      ))}
      {moments.length > max && (
        <li className="self-center text-2xs text-ink-subtle">+{moments.length - max} more</li>
      )}
    </ul>
  );
}

/** Flattened inputs ("how it's computed"), numbers rounded. */
export function Inputs({ inputs }: { inputs: Record<string, unknown> | undefined }) {
  const rows = Object.entries(inputs ?? {}).filter(([, v]) => v != null && v !== '');
  if (!rows.length) return null;
  const fmt = (v: unknown): string => {
    if (typeof v === 'number') return Number.isInteger(v) ? String(v) : v.toFixed(2);
    if (Array.isArray(v)) return v.map(fmt).join(', ');
    if (v && typeof v === 'object')
      return Object.entries(v as Record<string, unknown>)
        .map(([k, x]) => `${k.replace(/_/g, ' ')} ${fmt(x)}`)
        .join(' · ');
    return String(v);
  };
  return (
    <details className="group text-2xs text-ink-subtle print:hidden">
      <summary className="cursor-pointer select-none rounded hover:text-ink">
        How it’s computed
      </summary>
      <dl className="mt-1.5 grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5">
        {rows.map(([k, v]) => (
          <div key={k} className="contents">
            <dt>{k.replace(/_/g, ' ')}</dt>
            <dd className="tabular break-words font-mono text-ink-muted">{fmt(v)}</dd>
          </div>
        ))}
      </dl>
    </details>
  );
}

const BAND_TONE: Record<string, 'ok' | 'warn' | 'bad' | 'neutral' | 'info'> = {
  grip: 'ok',
  steady: 'neutral',
  'slow start': 'warn',
  sagging: 'bad',
  holds: 'ok',
  drops: 'bad',
  balanced: 'ok',
  'weak villain': 'warn',
  'villain-heavy': 'warn',
  thin: 'warn',
  present: 'neutral',
  'n/a': 'neutral',
};

/** One number with its band, the rationale in words, the moments and the inputs. */
export function MetricTile({
  movieId,
  title,
  metric,
  value,
  unit,
  className,
  children,
}: {
  movieId: number;
  title: string;
  metric: Metric | undefined;
  /** Override the shown value (e.g. "1.14×"); defaults to the metric value. */
  value?: ReactNode;
  unit?: string;
  className?: string;
  children?: ReactNode;
}) {
  if (!metric) return null;
  const v = metric.value;
  const shown =
    value ??
    (v == null ? '—' : typeof v === 'number' ? (Number.isInteger(v) ? v : v.toFixed(1)) : v);
  const band = metric.band;
  return (
    <section
      className={cn(
        'flex flex-col gap-2 rounded-2xl border border-border bg-surface-1 p-4 break-inside-avoid',
        className,
      )}
      aria-label={title}
    >
      <div className="flex items-start justify-between gap-2">
        <h3 className="text-sm font-medium text-ink-muted">{title}</h3>
        {band && (
          <Badge size="sm" tone={BAND_TONE[band] ?? 'neutral'}>
            {band}
          </Badge>
        )}
      </div>
      <p className="font-sans text-3xl font-semibold leading-none text-ink">
        {shown}
        {(unit ?? metric.unit) && v != null && (
          <span className="ml-1 text-sm font-normal text-ink-subtle">{unit ?? metric.unit}</span>
        )}
      </p>
      <p className="text-xs leading-relaxed text-ink-muted">{metric.rationale}</p>
      {children}
      <Moments movieId={movieId} moments={metric.moments} max={3} className="mt-auto pt-1" />
      <Inputs inputs={metric.inputs} />
    </section>
  );
}

/** A section of the report with an editorial heading. */
export function ReportSection({
  id,
  eyebrow,
  title,
  lede,
  children,
  className,
  actions,
}: {
  id: string;
  eyebrow?: string;
  title: string;
  lede?: ReactNode;
  children: ReactNode;
  className?: string;
  actions?: ReactNode;
}) {
  return (
    <section
      aria-labelledby={`${id}-h`}
      className={cn('scroll-mt-24 print:break-inside-avoid-page', className)}
      id={id}
    >
      <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
        <div className="space-y-1">
          {eyebrow && (
            <p className="text-xs font-medium uppercase tracking-[0.18em] text-accent-fg">
              {eyebrow}
            </p>
          )}
          <h2 id={`${id}-h`} className="font-display text-2xl font-semibold tracking-tight">
            {title}
          </h2>
          {lede && <p className="max-w-3xl text-sm text-ink-muted">{lede}</p>}
        </div>
        {actions}
      </div>
      {children}
    </section>
  );
}
