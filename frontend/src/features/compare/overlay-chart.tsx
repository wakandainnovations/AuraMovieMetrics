import { useId, useMemo, useState, type KeyboardEvent, type PointerEvent } from 'react';

import { seriesDash, seriesVar } from '@/design/series';

import { useElementWidth } from '@/features/report/report-utils';

/* Overlaid arcs for 2–4 films on a common 0–100 % story axis (dataviz: one measure per chart,
 * never two y-axes; engagement and fortune are separate charts, chosen by a toggle above).
 * Each film keeps its categorical slot (color + dash) and is named at its line end and in the
 * legend. A crosshair follows the pointer or ←/→ and lists every film's value; the same numbers are
 * in a table view. */

export interface OverlaySeries {
  id: number;
  /** Slot index in the comparison (fixed per film). */
  slot: number;
  label: string;
  values: (number | null)[] | null;
}

const PAD = { l: 40, r: 132, t: 16, b: 28 };
const H = 280;

function path(xs: number[], ys: (number | null)[]): string {
  let d = '';
  let pen = false;
  ys.forEach((y, i) => {
    if (y == null || !Number.isFinite(y)) {
      pen = false;
      return;
    }
    d += `${pen ? 'L' : 'M'}${xs[i]?.toFixed(1)},${y.toFixed(1)}`;
    pen = true;
  });
  return d;
}

const lastIdx = (v: (number | null)[]) => {
  for (let i = v.length - 1; i >= 0; i--) if (v[i] != null) return i;
  return -1;
};

export function OverlayChart({
  title,
  x,
  series,
  domain,
  format,
  reference,
  labels,
  labelName = 'Month',
}: {
  title: string;
  x: number[];
  series: OverlaySeries[];
  domain: [number, number];
  format: (v: number) => string;
  /** A dashed reference line (e.g. fortune 0). */
  reference?: number;
  /** What each x is called, when x is not a share of the story (P26: months). */
  labels?: string[];
  /** What `labels` are, for the table view. */
  labelName?: string;
}) {
  const name = (i: number) => labels?.[i] ?? `${Math.round((x[i] ?? 0) * 100)}%`;
  const [ref, width] = useElementWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const [table, setTable] = useState(false);
  const capId = useId();
  const iw = Math.max(160, width - PAD.l - PAD.r);
  const ih = H - PAD.t - PAD.b;
  const [lo, hi] = domain;
  const sx = (p: number) => PAD.l + p * iw;
  const sy = (v: number) => PAD.t + (1 - (v - lo) / Math.max(1e-9, hi - lo)) * ih;
  const xs = useMemo(() => x.map((p) => PAD.l + p * iw), [x, iw]);
  const drawn = series.filter((s) => s.values?.some((v) => v != null));
  const missing = series.filter((s) => !drawn.includes(s));

  // direct labels at line ends, nudged apart so they never overlap (≥ 14 px)
  const ends = drawn
    .map((s) => {
      const i = lastIdx(s.values ?? []);
      const v = s.values?.[i] ?? null;
      return { s, y: v == null ? 0 : sy(v), i };
    })
    .sort((a, b) => a.y - b.y);
  for (let k = 1; k < ends.length; k++) {
    const prev = ends[k - 1];
    const cur = ends[k];
    if (prev && cur && cur.y - prev.y < 14) cur.y = prev.y + 14;
  }

  const ticks = Array.from({ length: 5 }, (_, i) => lo + ((hi - lo) * i) / 4);
  const onMove = (e: PointerEvent<SVGSVGElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const p = (e.clientX - r.left - PAD.l) / iw;
    if (p < 0 || p > 1) return setHover(null);
    setHover(Math.round(p * (x.length - 1)));
  };
  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    const step = e.shiftKey ? 10 : 1;
    if (e.key === 'ArrowRight') setHover((h) => Math.min(x.length - 1, (h ?? -1) + step));
    else if (e.key === 'ArrowLeft') setHover((h) => Math.max(0, (h ?? x.length) - step));
    else if (e.key === 'Escape') setHover(null);
    else return;
    e.preventDefault();
  };
  const hx = hover != null ? xs[hover] : null;
  const steps = x
    .map((p, i) => ({ p, i }))
    .filter(
      ({ i }) =>
        (labels && x.length <= 40) || i % Math.max(1, Math.round((x.length - 1) / 10)) === 0,
    );
  // at most six month labels, always with the last one
  const every = Math.max(1, Math.ceil((x.length - 1) / 5));
  const marks = labels
    ? x.flatMap((p, i) => ((x.length - 1 - i) % every === 0 ? [{ p, text: name(i) }] : []))
    : [0, 0.25, 0.5, 0.75, 1].map((p) => ({ p, text: `${p * 100}%` }));

  return (
    <figure aria-labelledby={capId} className="mt-4">
      <figcaption id={capId} className="sr-only">
        {title}: {drawn.map((s) => s.label).join(', ')}{' '}
        {labels ? `from ${labels[0]} to ${labels.at(-1)}` : 'over 0–100% of the story'}.
        {missing.length > 0 && ` No arc yet for ${missing.map((s) => s.label).join(', ')}.`}
      </figcaption>
      <ul aria-label="Legend" className="flex flex-wrap gap-4 text-sm text-ink">
        {series.map((s) => (
          <li key={s.id} className="flex items-center gap-2">
            <svg width="28" height="10" aria-hidden>
              <line
                x1="0"
                x2="28"
                y1="5"
                y2="5"
                stroke={seriesVar(s.slot)}
                strokeWidth="2"
                strokeDasharray={seriesDash(s.slot)}
              />
            </svg>
            {s.label}
            {!drawn.includes(s) && <span className="text-ink-subtle">(no arc yet)</span>}
          </li>
        ))}
      </ul>
      <div
        ref={ref}
        tabIndex={0}
        role="group"
        aria-label={`${title}. Use left and right arrows to read values.`}
        onKeyDown={onKey}
        onBlur={() => setHover(null)}
        className="relative mt-2 rounded-lg focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent-fg"
      >
        <svg
          width={Math.max(width, 1)}
          height={H}
          onPointerMove={onMove}
          onPointerLeave={() => setHover(null)}
          aria-hidden
        >
          {ticks.map((t) => (
            <g key={t}>
              <line
                x1={PAD.l}
                x2={PAD.l + iw}
                y1={sy(t)}
                y2={sy(t)}
                className="stroke-border"
                strokeWidth="1"
              />
              <text
                x={PAD.l - 6}
                y={sy(t)}
                dy="0.32em"
                textAnchor="end"
                className="fill-ink-subtle text-2xs"
              >
                {format(t)}
              </text>
            </g>
          ))}
          {marks.map(({ p, text }) => (
            <text
              key={p}
              x={sx(p)}
              y={H - 8}
              textAnchor="middle"
              className="fill-ink-subtle text-2xs"
            >
              {text}
            </text>
          ))}
          {reference != null && reference > lo && reference < hi && (
            <line
              x1={PAD.l}
              x2={PAD.l + iw}
              y1={sy(reference)}
              y2={sy(reference)}
              className="stroke-border-strong"
              strokeDasharray="3 3"
            />
          )}
          {drawn.map((s) => (
            <path
              key={s.id}
              d={path(
                xs,
                (s.values ?? []).map((v) => (v == null ? null : sy(v))),
              )}
              fill="none"
              stroke={seriesVar(s.slot)}
              strokeWidth="2"
              strokeDasharray={seriesDash(s.slot)}
              strokeLinejoin="round"
            />
          ))}
          {ends.map(({ s, y, i }) => (
            <g key={s.id}>
              <circle
                cx={xs[i]}
                cy={sy(s.values?.[i] ?? 0)}
                r="3.5"
                fill={seriesVar(s.slot)}
                className="stroke-surface-1"
                strokeWidth="2"
              />
              <text x={PAD.l + iw + 8} y={y} dy="0.32em" className="fill-ink text-xs">
                {s.label.length > 18 ? `${s.label.slice(0, 17)}…` : s.label}
              </text>
            </g>
          ))}
          {hx != null && hover != null && (
            <g>
              <line
                x1={hx}
                x2={hx}
                y1={PAD.t}
                y2={PAD.t + ih}
                className="stroke-ink-subtle"
                strokeWidth="1"
              />
              {drawn.map((s) => {
                const v = s.values?.[hover];
                return v == null ? null : (
                  <circle
                    key={s.id}
                    cx={hx}
                    cy={sy(v)}
                    r="4"
                    fill={seriesVar(s.slot)}
                    className="stroke-surface-1"
                    strokeWidth="2"
                  />
                );
              })}
            </g>
          )}
        </svg>
        {hover != null && hx != null && (
          <div
            role="status"
            className="pointer-events-none absolute top-2 z-10 min-w-40 rounded-lg bg-surface-3 px-3 py-2 text-xs text-ink shadow-2"
            style={{ left: Math.min(hx + 12, Math.max(0, width - 180)) }}
          >
            <p className="font-medium">
              {name(hover)}
              {!labels && ' of the story'}
            </p>
            <ul>
              {drawn.map((s) => {
                const v = s.values?.[hover];
                return (
                  <li key={s.id} className="mt-0.5 flex items-center justify-between gap-3">
                    <span className="flex items-center gap-1.5">
                      <span
                        className="inline-block h-0.5 w-3"
                        style={{ background: seriesVar(s.slot) }}
                        aria-hidden
                      />
                      {s.label}
                    </span>
                    <span className="tabular-nums">{v == null ? '—' : format(v)}</span>
                  </li>
                );
              })}
            </ul>
          </div>
        )}
      </div>
      <button
        type="button"
        className="mt-2 text-xs text-accent-fg underline-offset-4 hover:underline"
        onClick={() => setTable((t) => !t)}
        aria-expanded={table}
      >
        {table ? 'Hide table' : 'Show as table'}
      </button>
      {table && (
        <div className="mt-2 overflow-x-auto">
          <table className="text-xs">
            <caption className="sr-only">
              {title} {labels ? `by ${labelName.toLowerCase()}` : 'every 10% of the story'}
            </caption>
            <thead>
              <tr>
                <th scope="col" className="px-2 py-1 text-left font-medium text-ink-subtle">
                  {labels ? labelName : 'Story'}
                </th>
                {drawn.map((s) => (
                  <th
                    key={s.id}
                    scope="col"
                    className="px-2 py-1 text-right font-medium text-ink-subtle"
                  >
                    {s.label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {steps.map(({ i }) => (
                <tr key={i} className="border-t border-border">
                  <th scope="row" className="px-2 py-1 text-left font-normal text-ink-muted">
                    {name(i)}
                  </th>
                  {drawn.map((s) => {
                    const v = s.values?.[i];
                    return (
                      <td key={s.id} className="px-2 py-1 text-right tabular-nums">
                        {v == null ? '—' : format(v)}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </figure>
  );
}
