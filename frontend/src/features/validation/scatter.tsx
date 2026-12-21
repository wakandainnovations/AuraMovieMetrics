import { useNavigate } from '@tanstack/react-router';
import { useState } from 'react';

import type { ValidationLevel, ValidationPoint } from '@/lib/api';
import { formatTimecode } from '@/lib/format';

import { useElementWidth } from '@/features/report/report-utils';

/* Predicted vs observed (dataviz: one series, so one hue: the accent, like the Report's arc).
 * Dots are 10 px with a 2 px surface ring and a 24 px hit target; the big misses (rank gap ≥ 25
 * points) carry an outline ring and a direct label, so they are found without colour. Hover or
 * keyboard focus shows the target's numbers; click / Enter opens it in the Screening Room. The
 * dashed diagonal is "observed = predicted" (both axes are 0–100). A data table follows. */

const PAD = { l: 44, r: 20, t: 16, b: 40 };
const H = 340;

const OBSERVED_LABEL: Record<string, string> = {
  approval: 'Observed approval (0–100)',
  buzz: 'Observed buzz (% of posts)',
  readme_score: 'Observed README score',
};

export function ValidationScatter({
  movieId,
  level,
  predictedLabel,
}: {
  movieId: number;
  level: ValidationLevel;
  predictedLabel: string;
}) {
  const [ref, width] = useElementWidth<HTMLDivElement>();
  const navigate = useNavigate();
  const [hover, setHover] = useState<number | null>(null);
  const pts = level.points;
  const iw = Math.max(160, width - PAD.l - PAD.r);
  const ih = H - PAD.t - PAD.b;
  const yMax =
    level.observed === 'buzz'
      ? Math.max(10, Math.ceil(Math.max(...pts.map((p) => p.observed), 0) / 10) * 10)
      : 100;
  const x = (v: number) => PAD.l + (Math.max(0, Math.min(100, v)) / 100) * iw;
  const y = (v: number) => PAD.t + (1 - Math.max(0, Math.min(yMax, v)) / yMax) * ih;
  const missKeys = new Set(level.misses.map((m) => m.key));
  const ticksY = [0, 0.25, 0.5, 0.75, 1].map((f) => Math.round(f * yMax));

  const open = (p: ValidationPoint) => {
    if (p.start_s == null) return;
    void navigate({
      to: '/movies/$movieId/screening',
      params: { movieId: String(movieId) },
      search: { t: Math.round(p.start_s) },
    });
  };
  const hp = hover != null ? pts[hover] : undefined;
  const rho = level.stats.spearman;
  const summary = `${predictedLabel} against ${OBSERVED_LABEL[level.observed] ?? level.observed} for ${pts.length} ${level.level}s${rho != null ? `, Spearman rho ${rho.toFixed(2)}` : ''}. ${level.misses.length} big misses: ${level.misses.map((m) => m.label).join(', ') || 'none'}.`;

  return (
    <figure aria-label={`${level.level} ${level.metric}: predicted vs observed`}>
      <div ref={ref} className="relative w-full">
        <svg role="img" aria-label={summary} width={width} height={H} className="block select-none">
          {ticksY.map((v) => (
            <g key={`y${v}`}>
              <line
                x1={PAD.l}
                x2={PAD.l + iw}
                y1={y(v)}
                y2={y(v)}
                className="stroke-border"
                strokeWidth={1}
              />
              <text
                x={PAD.l - 6}
                y={y(v) + 3.5}
                textAnchor="end"
                className="tabular fill-ink-subtle font-mono text-[10px]"
              >
                {v}
              </text>
            </g>
          ))}
          {[0, 25, 50, 75, 100].map((v) => (
            <text
              key={`x${v}`}
              x={x(v)}
              y={H - PAD.b + 16}
              textAnchor="middle"
              className="tabular fill-ink-subtle font-mono text-[10px]"
            >
              {v}
            </text>
          ))}
          <text
            x={PAD.l + iw / 2}
            y={H - 6}
            textAnchor="middle"
            className="fill-ink-muted text-[11px]"
          >
            {predictedLabel} (predicted, 0–100)
          </text>
          <text
            transform={`translate(12 ${PAD.t + ih / 2}) rotate(-90)`}
            textAnchor="middle"
            className="fill-ink-muted text-[11px]"
          >
            {OBSERVED_LABEL[level.observed] ?? level.observed}
          </text>
          {level.observed !== 'buzz' && (
            <line
              x1={x(0)}
              y1={y(0)}
              x2={x(100)}
              y2={y(100)}
              className="stroke-ink-subtle"
              strokeWidth={1.5}
              strokeDasharray="6 4"
            />
          )}
          {pts.map((p, i) => {
            const miss = missKeys.has(p.key);
            return (
              <g key={p.key} aria-hidden>
                {miss && (
                  <circle
                    cx={x(p.predicted)}
                    cy={y(p.observed)}
                    r={9}
                    fill="none"
                    className="stroke-ink"
                    strokeWidth={1.5}
                  />
                )}
                <circle
                  cx={x(p.predicted)}
                  cy={y(p.observed)}
                  r={hover === i ? 6.5 : 5}
                  className="fill-accent stroke-surface-1"
                  strokeWidth={2}
                />
                {miss && (
                  <text
                    x={x(p.predicted) + 12}
                    y={y(p.observed) + 4}
                    className="fill-ink text-[11px] font-medium"
                  >
                    {p.label.length > 22 ? `${p.label.slice(0, 21)}…` : p.label}
                  </text>
                )}
              </g>
            );
          })}
        </svg>
        {/* each dot is a real button: 24 px hit target, keyboard focus, Enter opens the film */}
        {pts.map((p, i) => (
          <button
            key={p.key}
            type="button"
            className="absolute size-6 -translate-x-1/2 -translate-y-1/2 rounded-full focus-visible:outline-2 disabled:cursor-default"
            style={{ left: x(p.predicted), top: y(p.observed) }}
            onPointerEnter={() => setHover(i)}
            onPointerLeave={() => setHover(null)}
            onFocus={() => setHover(i)}
            onBlur={() => setHover(null)}
            onClick={() => open(p)}
            disabled={p.start_s == null}
            aria-label={`${p.label}: predicted ${p.predicted.toFixed(0)}, observed ${p.observed.toFixed(1)}, ${p.n_posts} posts${p.start_s != null ? `. Opens the Screening Room at ${formatTimecode(p.start_s)}` : ''}`}
          />
        ))}
        {hp && (
          <div
            role="presentation"
            className="pointer-events-none absolute z-tooltip w-56 rounded-lg border border-border bg-surface-3 px-2.5 py-1.5 text-xs shadow-2"
            style={{
              left: Math.min(x(hp.predicted) + 14, width - 230),
              top: Math.max(4, y(hp.observed) - 60),
            }}
          >
            <p className="font-medium text-ink">{hp.label}</p>
            <p className="text-ink-muted">
              Predicted{' '}
              <span className="tabular font-mono text-ink">{hp.predicted.toFixed(0)}</span> ·
              observed <span className="tabular font-mono text-ink">{hp.observed.toFixed(1)}</span>
            </p>
            <p className="text-ink-muted">
              {hp.n_posts} linked posts
              {hp.miss != null && (
                <>
                  {' '}
                  · rank gap{' '}
                  <span className="tabular font-mono text-ink">
                    {hp.miss > 0 ? '+' : ''}
                    {hp.miss.toFixed(0)}
                  </span>
                </>
              )}
            </p>
            {hp.start_s != null && (
              <p className="text-2xs text-ink-subtle">
                {formatTimecode(hp.start_s)} · click to watch
              </p>
            )}
          </div>
        )}
      </div>
      <figcaption className="mt-2 flex flex-wrap items-center gap-x-5 gap-y-1 text-2xs text-ink-muted">
        <span className="inline-flex items-center gap-1.5">
          <svg width="12" height="12" aria-hidden>
            <circle cx="6" cy="6" r="4" className="fill-accent" />
          </svg>
          {level.level[0]?.toUpperCase()}
          {level.level.slice(1)}s with enough posts
        </span>
        <span className="inline-flex items-center gap-1.5">
          <svg width="16" height="16" aria-hidden>
            <circle cx="8" cy="8" r="6.5" fill="none" className="stroke-ink" strokeWidth={1.5} />
          </svg>
          Big miss (rank gap ≥ 25)
        </span>
        {level.observed !== 'buzz' && (
          <span className="inline-flex items-center gap-1.5">
            <svg width="18" height="6" aria-hidden>
              <line
                x1="0"
                x2="18"
                y1="3"
                y2="3"
                className="stroke-ink-subtle"
                strokeWidth={1.5}
                strokeDasharray="6 4"
              />
            </svg>
            Observed = predicted
          </span>
        )}
      </figcaption>
      <details className="mt-2 text-xs text-ink-muted">
        <summary className="cursor-pointer select-none hover:text-ink">
          Show the data as a table
        </summary>
        <table className="mt-2 w-full max-w-2xl text-left">
          <caption className="sr-only">{level.level} predicted vs observed</caption>
          <thead className="text-ink-subtle">
            <tr>
              <th className="py-1 pr-3 font-medium">Target</th>
              <th className="py-1 pr-3 text-right font-medium">Predicted</th>
              <th className="py-1 pr-3 text-right font-medium">Observed</th>
              <th className="py-1 pr-3 text-right font-medium">Posts</th>
              <th className="py-1 text-right font-medium">Rank gap</th>
            </tr>
          </thead>
          <tbody>
            {[...pts]
              .sort((a, b) => b.predicted - a.predicted)
              .map((p) => (
                <tr key={p.key} className="border-t border-border">
                  <td className="py-1 pr-3 text-ink">{p.label}</td>
                  <td className="tabular py-1 pr-3 text-right font-mono">
                    {p.predicted.toFixed(0)}
                  </td>
                  <td className="tabular py-1 pr-3 text-right font-mono">
                    {p.observed.toFixed(1)}
                  </td>
                  <td className="tabular py-1 pr-3 text-right font-mono">{p.n_posts}</td>
                  <td className="tabular py-1 text-right font-mono">
                    {p.miss != null ? p.miss.toFixed(0) : '—'}
                  </td>
                </tr>
              ))}
          </tbody>
        </table>
      </details>
    </figure>
  );
}
