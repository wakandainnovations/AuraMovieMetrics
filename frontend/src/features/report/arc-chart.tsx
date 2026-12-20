import { Link, useNavigate } from '@tanstack/react-router';
import { useMemo, useState, type PointerEvent } from 'react';

import type { Act, Arc } from '@/lib/api';
import { formatTimecode } from '@/lib/format';

import { reactionMeta } from '@/features/audience/reactions';

import { sceneNo, useElementWidth } from './report-utils';

/* The emotional arc (dataviz: one system with the timeline). Engagement is the single series, in
 * the accent like the Screening Room's Engagement track: the raw curve as a 10% wash, the smoothed
 * curve as a 2 px line. Acts are recessive bands, the film median and the interval are dashed
 * reference lines, peaks are numbered markers with a 2 px surface ring and are links to the film.
 * Fortune (the audience's induced valence) is a second measure on its own scale, so it is a small
 * multiple below with the fitted arc-shape template, never a second y-axis. */

const PAD = { l: 36, r: 64, t: 28, b: 24 };
const H = 260;
const FH = 120;

function path(xs: number[], ys: (number | null)[]): string {
  let d = '';
  let pen = false;
  for (let i = 0; i < xs.length; i++) {
    const y = ys[i];
    if (y == null || !Number.isFinite(y)) {
      pen = false;
      continue;
    }
    d += `${pen ? 'L' : 'M'}${xs[i]?.toFixed(1)},${y.toFixed(1)}`;
    pen = true;
  }
  return d;
}

export function ArcChart({
  movieId,
  arc,
  acts,
  intervalS,
}: {
  movieId: number;
  arc: Arc;
  acts: Act[];
  intervalS: number | null;
}) {
  const [ref, width] = useElementWidth<HTMLDivElement>();
  const navigate = useNavigate();
  const [hover, setHover] = useState<number | null>(null);
  const [a, b] = arc.story_span;
  const iw = Math.max(120, width - PAD.l - PAD.r);
  const x = (t: number) => PAD.l + ((t - a) / Math.max(1, b - a)) * iw;
  const y = (v: number) => PAD.t + (1 - v / 100) * (H - PAD.t - PAD.b);
  const xs = useMemo(() => arc.t.map(x), [arc.t, width]); // eslint-disable-line react-hooks/exhaustive-deps
  const raw = arc.engagement.map((v) => (v == null ? null : y(v)));
  const sm = arc.engagement_smooth.map((v) => (v == null ? null : y(v)));
  const area = (() => {
    const p = path(xs, raw);
    if (!p) return '';
    const first = xs[arc.engagement.findIndex((v) => v != null)] ?? PAD.l;
    const last = xs[arc.engagement.length - 1 - [...arc.engagement].reverse().findIndex((v) => v != null)] ?? PAD.l + iw;
    return `${p}L${last.toFixed(1)},${y(0)}L${first.toFixed(1)},${y(0)}Z`;
  })(); // prettier-ignore

  const onMove = (e: PointerEvent<SVGSVGElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const px = e.clientX - r.left;
    if (px < PAD.l || px > PAD.l + iw) return setHover(null);
    let best = 0;
    for (let i = 1; i < xs.length; i++)
      if (Math.abs((xs[i] ?? 0) - px) < Math.abs((xs[best] ?? 0) - px)) best = i;
    setHover(best);
  };
  const ht = hover != null ? arc.t[hover] : null;
  const hv = hover != null ? arc.engagement_smooth[hover] : null;
  const hAct = ht != null ? acts.find((ac) => ht >= ac.start_s && ht < ac.end_s) : undefined;

  const summary = `Engagement over the story, 0 to 100: mean ${arc.mean?.toFixed(0) ?? '—'}, median ${arc.median.toFixed(0)}. ${arc.peaks.length} peaks: ${arc.peaks
    .map((p, i) => `${i + 1}, ${p.label} at ${formatTimecode(p.t)} (${p.value.toFixed(0)})`)
    .join('; ')}.`;

  // fortune small multiple
  const fz = arc.fortune_z;
  const tpl = arc.shape.template ?? [];
  const fVals = [...fz.filter((v): v is number => v != null), ...tpl];
  const fMax = Math.max(1.5, ...fVals.map(Math.abs));
  const fy = (v: number) => 12 + (1 - (v + fMax) / (2 * fMax)) * (FH - 12 - 20);
  const tplXs = tpl.map((_, i) => PAD.l + (i / Math.max(1, tpl.length - 1)) * iw);

  return (
    <figure aria-label="Engagement arc" className="break-inside-avoid">
      <div ref={ref} className="relative w-full">
        <svg
          role="img"
          aria-label={summary}
          width={width}
          height={H}
          className="block cursor-crosshair select-none"
          onPointerMove={onMove}
          onPointerLeave={() => setHover(null)}
          onClick={() => {
            if (ht != null)
              void navigate({
                to: '/movies/$movieId/screening',
                params: { movieId: String(movieId) },
                search: { t: Math.round(ht) },
              });
          }}
        >
          {acts.map((ac, i) => (
            <g key={ac.id + i}>
              <rect
                x={x(ac.start_s)}
                y={PAD.t - 18}
                width={Math.max(0, x(ac.end_s) - x(ac.start_s))}
                height={H - PAD.b - PAD.t + 18}
                className={i % 2 ? 'fill-transparent' : 'fill-surface-2/70'}
              />
              <text x={x(ac.start_s) + 6} y={PAD.t - 6} className="fill-ink-muted text-[11px] font-medium">
                {ac.label}
                {ac.engagement_mean != null && (
                  <tspan className="tabular fill-ink-subtle font-mono"> · {ac.engagement_mean.toFixed(0)}</tspan>
                )}
              </text>
            </g>
          ))}
          {[0, 25, 50, 75, 100].map((v) => (
            <g key={v}>
              <line x1={PAD.l} x2={PAD.l + iw} y1={y(v)} y2={y(v)} className="stroke-border" strokeWidth={1} />
              <text x={PAD.l - 6} y={y(v) + 3.5} textAnchor="end" className="tabular fill-ink-subtle font-mono text-[10px]">
                {v}
              </text>
            </g>
          ))}
          <path d={area} className="fill-accent/10" />
          <path d={path(xs, sm)} fill="none" className="stroke-accent" strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
          {/* reference lines: median (full width, labelled at the end) and the interval */}
          <line x1={PAD.l} x2={PAD.l + iw} y1={y(arc.median)} y2={y(arc.median)} className="stroke-ink-muted" strokeWidth={1.5} strokeDasharray="6 4" />
          <text x={PAD.l + iw + 6} y={y(arc.median) + 3.5} className="fill-ink-muted text-[11px]">
            median {arc.median.toFixed(0)}
          </text>
          {intervalS != null && intervalS > a && intervalS < b && (
            <g>
              <line x1={x(intervalS)} x2={x(intervalS)} y1={PAD.t} y2={H - PAD.b} className="stroke-ink-muted" strokeWidth={1.5} strokeDasharray="6 4" />
              <text x={x(intervalS) + 4} y={H - PAD.b - 6} className="fill-ink-muted text-[11px]">
                Interval
              </text>
            </g>
          )}
          {arc.peaks.map((p, i) => (
            <g key={p.t} aria-hidden>
              <circle cx={x(p.t)} cy={y(p.value)} r={5} className="fill-accent stroke-surface-1" strokeWidth={2} />
              <text x={x(p.t)} y={y(p.value) - 10} textAnchor="middle" className="tabular fill-ink font-mono text-[11px] font-semibold">
                {i + 1}
              </text>
            </g>
          ))}
          {/* time axis */}
          {Array.from({ length: 7 }, (_, k) => a + ((b - a) * k) / 6).map((t) => (
            <text key={t} x={x(t)} y={H - 6} textAnchor="middle" className="tabular fill-ink-subtle font-mono text-[10px]">
              {formatTimecode(t)}
            </text>
          ))}
          {hover != null && ht != null && (
            <g pointerEvents="none">
              <line x1={x(ht)} x2={x(ht)} y1={PAD.t} y2={H - PAD.b} className="stroke-ink-subtle" strokeWidth={1} />
              {hv != null && <circle cx={x(ht)} cy={y(hv)} r={4} className="fill-accent stroke-surface-1" strokeWidth={2} />}
            </g>
          )}
        </svg>
        {/* peaks as real links over the markers (keyboard + screen readers) */}
        {arc.peaks.map((p, i) => (
          <Link
            key={p.t}
            to="/movies/$movieId/screening"
            params={{ movieId: String(movieId) }}
            search={{ t: Math.round(p.t) }}
            className="absolute size-6 -translate-x-1/2 -translate-y-1/2 rounded-full focus-visible:outline-2 print:hidden"
            style={{ left: x(p.t), top: y(p.value) }}
            title={`${p.label} at ${formatTimecode(p.t)}: ${p.why}`}
          >
            <span className="sr-only">
              Peak {i + 1}: {p.label} at {formatTimecode(p.t)}, engagement {p.value.toFixed(0)}
            </span>
          </Link>
        ))}
        {hover != null && ht != null && (
          <div
            role="presentation"
            className="pointer-events-none absolute z-tooltip rounded-lg border border-border bg-surface-3 px-2.5 py-1.5 text-xs shadow-2"
            style={{ left: Math.min(x(ht) + 10, width - 170), top: 8 }}
          >
            <p className="tabular font-mono text-ink">{formatTimecode(ht)}</p>
            <p className="text-ink-muted">
              Engagement <span className="tabular font-mono text-ink">{hv?.toFixed(0) ?? '—'}</span>
              {hAct && <> · {hAct.label}</>}
            </p>
            <p className="text-2xs text-ink-subtle">Click to play here</p>
          </div>
        )}
      </div>

      {fz.length > 0 && (
        <div className="mt-2">
          <svg role="img" aria-label={`Audience fortune: ${arc.shape.rationale}`} width={width} height={FH} className="block">
            <line x1={PAD.l} x2={PAD.l + iw} y1={fy(0)} y2={fy(0)} className="stroke-border" strokeWidth={1} />
            <text x={PAD.l - 6} y={fy(fMax * 0.8) + 3} textAnchor="end" className="fill-ink-subtle text-[10px]">up</text>
            <text x={PAD.l - 6} y={fy(-fMax * 0.8) + 3} textAnchor="end" className="fill-ink-subtle text-[10px]">down</text>
            {tpl.length > 1 && arc.shape.id && (
              <path d={path(tplXs, tpl.map(fy))} fill="none" className="stroke-ink-subtle" strokeWidth={1.5} strokeDasharray="6 4" />
            )}
            <path d={path(xs, fz.map((v) => (v == null ? null : fy(v))))} fill="none" className="stroke-ink" strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
          </svg>
          <div className="flex flex-wrap items-center gap-x-5 gap-y-1 pl-9 text-2xs text-ink-muted">
            <span className="inline-flex items-center gap-1.5">
              <svg width="18" height="6" aria-hidden><line x1="0" x2="18" y1="3" y2="3" className="stroke-ink" strokeWidth={2} /></svg>
              Audience fortune (induced valence, standardised)
            </span>
            {arc.shape.id && (
              <span className="inline-flex items-center gap-1.5">
                <svg width="18" height="6" aria-hidden><line x1="0" x2="18" y1="3" y2="3" className="stroke-ink-subtle" strokeWidth={1.5} strokeDasharray="6 4" /></svg>
                {arc.shape.label} template, r = {arc.shape.fit?.toFixed(2)}
              </span>
            )}
          </div>
        </div>
      )}

      <figcaption className="mt-3">
        <ol className="grid gap-x-6 gap-y-2 text-sm sm:grid-cols-2 xl:grid-cols-3" aria-label="Peaks">
          {arc.peaks.map((p, i) => (
            <li key={p.t} className="flex min-w-0 gap-2">
              <span className="tabular mt-0.5 grid size-5 shrink-0 place-items-center rounded-full bg-accent font-mono text-2xs font-semibold text-accent-ink" aria-hidden>
                {i + 1}
              </span>
              <div className="min-w-0">
                <Link
                  to="/movies/$movieId/screening"
                  params={{ movieId: String(movieId) }}
                  search={{ t: Math.round(p.t) }}
                  className="font-medium text-ink underline-offset-2 hover:underline"
                >
                  <span className="sr-only">Peak {i + 1}: </span>
                  {p.label} <span className="tabular font-mono text-ink-muted">{formatTimecode(p.t)}</span>
                </Link>
                <p className="text-xs text-ink-muted">
                  {p.value.toFixed(0)} engagement{sceneNo(p.scene) && ` · ${sceneNo(p.scene)}`}
                  {p.reaction && ` · ${reactionMeta(p.reaction).glyph} ${reactionMeta(p.reaction).label}`}
                </p>
                {p.summary && <p className="line-clamp-2 text-xs text-ink-subtle">{p.summary}</p>}
              </div>
            </li>
          ))}
        </ol>
        <details className="mt-3 text-xs text-ink-muted print:hidden">
          <summary className="cursor-pointer select-none hover:text-ink">Show the data as a table</summary>
          <table className="mt-2 w-full max-w-xl text-left">
            <caption className="sr-only">Engagement by act</caption>
            <thead className="text-ink-subtle">
              <tr><th className="py-1 font-medium">Act</th><th className="font-medium">Span</th><th className="text-right font-medium">Mean</th><th className="text-right font-medium">Peak</th></tr>
            </thead>
            <tbody className="tabular font-mono">
              {acts.map((ac) => (
                <tr key={ac.id} className="border-t border-border">
                  <td className="py-1 font-sans">{ac.label}</td>
                  <td>{formatTimecode(ac.start_s)}–{formatTimecode(ac.end_s)}</td>
                  <td className="text-right">{ac.engagement_mean?.toFixed(1) ?? '—'}</td>
                  <td className="text-right">{ac.peak ? `${ac.peak.value.toFixed(0)} at ${formatTimecode(ac.peak.t)}` : '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </details>
      </figcaption>
    </figure>
  );
}; // prettier-ignore
