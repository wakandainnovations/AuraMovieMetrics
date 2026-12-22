/* Number formatting for the persona pages: a missing value is always an em dash, never 0. */

export const fmt = (v: number | null | undefined, d = 0) =>
  v == null
    ? '—'
    : v.toLocaleString(undefined, { minimumFractionDigits: d, maximumFractionDigits: d });

export const signed = (v: number | null | undefined, d = 2) =>
  v == null ? '—' : `${v > 0 ? '+' : v < 0 ? '−' : '±'}${Math.abs(v).toFixed(d)}`;

export const pct = (v: number | null | undefined) => (v == null ? '—' : `${Math.round(v * 100)}%`);

/** A hit-rate delta (a share) in percentage points. */
export const pts = (v: number | null | undefined) =>
  v == null ? '—' : `${v > 0 ? '+' : v < 0 ? '−' : '±'}${Math.abs(Math.round(v * 100))} pts`;

export const humanize = (s: string) => s.replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase());
