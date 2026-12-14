/**
 * Pure timeline math: viewport (zoom/pan/clamp), time ↔ pixels, ruler ticks, interval search,
 * frame snapping, J/K/L shuttle, the series ladder/tiles (mirrors backend `amm.services.series`),
 * waveform mipmaps and stream-graph stacking. No DOM, so Vitest covers it directly.
 */

export interface Viewport {
  start: number;
  end: number;
}

/** Narrowest window (seconds). The prompt asks for zoom down to 2 s windows. */
export const MIN_SPAN_S = 2;

export const span = (v: Viewport) => v.end - v.start;

/** Keep the window inside [0, duration] with a span in [min(minSpan, duration), duration]. */
export function clampViewport(v: Viewport, duration: number, minSpan = MIN_SPAN_S): Viewport {
  if (!(duration > 0)) return { start: 0, end: Math.max(minSpan, 0) };
  const lo = Math.min(minSpan, duration);
  let w = Math.min(Math.max(span(v), lo), duration);
  if (!Number.isFinite(w)) w = duration;
  let start = Number.isFinite(v.start) ? v.start : 0;
  start = Math.min(Math.max(start, 0), duration - w);
  return { start, end: start + w };
}

/** Zoom by `factor` (< 1 zooms in) keeping `anchor` (seconds) at the same screen position. */
export function zoomAround(
  v: Viewport,
  factor: number,
  anchor: number,
  duration: number,
  minSpan = MIN_SPAN_S,
): Viewport {
  const w = span(v);
  const lo = Math.min(minSpan, duration);
  const nw = Math.min(Math.max(w * factor, lo), duration);
  const ratio = w > 0 ? (anchor - v.start) / w : 0.5;
  const start = anchor - ratio * nw;
  return clampViewport({ start, end: start + nw }, duration, minSpan);
}

export function panBy(v: Viewport, dt: number, duration: number, minSpan = MIN_SPAN_S): Viewport {
  return clampViewport({ start: v.start + dt, end: v.end + dt }, duration, minSpan);
}

/** A window of `width` seconds centered on `t` (clamped). */
export function centerOn(t: number, width: number, duration: number, minSpan = MIN_SPAN_S) {
  return clampViewport({ start: t - width / 2, end: t + width / 2 }, duration, minSpan);
}

export const timeToX = (t: number, v: Viewport, width: number) =>
  ((t - v.start) / (span(v) || 1)) * width;
export const xToTime = (x: number, v: Viewport, width: number) =>
  v.start + (x / (width || 1)) * span(v);

export type FollowMode = 'page' | 'smooth' | 'off';

/**
 * Keep the playhead in view while playing. `page` flips a page when it leaves the window (only the
 * playhead moves between flips, so tracks are not redrawn per frame); `smooth` keeps it at 30%.
 */
export function followViewport(v: Viewport, t: number, mode: FollowMode, duration: number) {
  const w = span(v);
  if (mode === 'off') return v;
  if (mode === 'smooth') {
    const next = clampViewport({ start: t - w * 0.3, end: t + w * 0.7 }, duration);
    return Math.abs(next.start - v.start) < 1e-9 ? v : next;
  }
  if (t >= v.start && t <= v.end) return v;
  return clampViewport({ start: t - w * 0.05, end: t + w * 0.95 }, duration);
}

// ---------------------------------------------------------------------------------------------
// Ruler ticks
// ---------------------------------------------------------------------------------------------
const TICK_STEPS = [
  0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200,
] as const;

/** Smallest "nice" step whose spacing is at least `minPx` pixels. */
export function tickStep(spanS: number, widthPx: number, minPx = 90): number {
  if (!(spanS > 0) || !(widthPx > 0)) return 1;
  const raw = (spanS / widthPx) * minPx;
  return TICK_STEPS.find((s) => s >= raw) ?? TICK_STEPS[TICK_STEPS.length - 1]!;
}

/** Minor subdivisions per major step (so minor ticks land on round values: 0.2 s, 5 s, 15 min…). */
const MINOR_PARTS: Record<number, number> = {
  0.1: 2, 0.2: 4, 0.5: 5, 1: 5, 2: 4, 5: 5, 10: 5, 15: 3, 30: 6, 60: 4, 120: 4, 300: 5, 600: 5,
  900: 3, 1800: 6, 3600: 4, 7200: 4,
}; // prettier-ignore
const minorParts = (step: number) => MINOR_PARTS[step] ?? 5;

export interface Ticks {
  step: number;
  major: number[];
  minor: number[];
}

export function ticks(v: Viewport, widthPx: number, minPx = 90): Ticks {
  const step = tickStep(span(v), widthPx, minPx);
  const parts = minorParts(step);
  const minorStep = step / parts;
  const major: number[] = [];
  const minor: number[] = [];
  const first = Math.floor(v.start / minorStep) * minorStep;
  // integer stepping avoids float drift over long films
  const n0 = Math.round(first / minorStep);
  for (let n = n0; n * minorStep <= v.end + 1e-9; n++) {
    const t = Number((n * minorStep).toFixed(6));
    if (t < v.start - 1e-9) continue;
    if (n % parts === 0) major.push(t);
    else minor.push(t);
  }
  return { step, major, minor };
}

/** Ruler label for a tick: sub-second steps show tenths. */
export function formatTick(t: number, step: number): string {
  const tenths = Math.round(t * 10); // round once, then split, so 59.99999 → 1:00.0
  const whole = step < 1 ? Math.floor(tenths / 10) : Math.floor(t + 1e-6);
  const h = Math.floor(whole / 3600);
  const m = Math.floor((whole % 3600) / 60);
  const s = whole % 60;
  const pad = (n: number) => String(n).padStart(2, '0');
  const base = h > 0 ? `${h}:${pad(m)}:${pad(s)}` : `${m}:${pad(s)}`;
  return step < 1 ? `${base}.${tenths % 10}` : base;
}

// ---------------------------------------------------------------------------------------------
// Interval search (segments may overlap: utterances, events, face tracks)
// ---------------------------------------------------------------------------------------------
export interface IntervalIndex {
  starts: Float64Array;
  ends: Float64Array;
  /** prefixMaxEnd[i] = max(ends[0..i]); monotone, so binary-searchable for overlap queries. */
  prefixMaxEnd: Float64Array;
}

/** Items must be sorted by start. */
export function buildIntervalIndex(items: readonly { start_s: number; end_s: number }[]) {
  const n = items.length;
  const starts = new Float64Array(n);
  const ends = new Float64Array(n);
  const pm = new Float64Array(n);
  let max = -Infinity;
  for (let i = 0; i < n; i++) {
    const it = items[i]!;
    starts[i] = it.start_s;
    ends[i] = it.end_s;
    max = Math.max(max, it.end_s);
    pm[i] = max;
  }
  return { starts, ends, prefixMaxEnd: pm } satisfies IntervalIndex;
}

/** First index i with arr[i] > x (arr ascending). */
export function upperBound(arr: ArrayLike<number>, x: number): number {
  let lo = 0;
  let hi = arr.length;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (arr[mid]! > x) hi = mid;
    else lo = mid + 1;
  }
  return lo;
}

/** First index i with arr[i] >= x (arr ascending). */
export function lowerBound(arr: ArrayLike<number>, x: number): number {
  let lo = 0;
  let hi = arr.length;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (arr[mid]! < x) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

/** [i0, i1) candidates overlapping [t0, t1): every overlapping item is inside the range. */
export function visibleRange(idx: IntervalIndex, t0: number, t1: number): [number, number] {
  const i0 = upperBound(idx.prefixMaxEnd, t0); // first item that could end after t0
  const i1 = lowerBound(idx.starts, t1); // items starting at/after t1 are out
  return [i0, Math.max(i0, i1)];
}

/** Index of the item containing t (last one starting at or before t), or -1. */
export function itemAt(idx: IntervalIndex, t: number): number {
  const i = upperBound(idx.starts, t) - 1;
  if (i < 0) return -1;
  // overlapping items: walk back while an earlier item still covers t
  for (let j = i; j >= 0 && idx.prefixMaxEnd[j]! > t; j--) if (idx.ends[j]! > t) return j;
  return -1;
}

/** Previous/next boundary (segment start) relative to t, for ←/→ by shot or scene. */
export function prevBoundary(starts: ArrayLike<number>, t: number, slack = 0.25): number | null {
  // Pressing ← just after a cut goes to the previous cut, not the one you are sitting on.
  const i = lowerBound(starts, t - slack) - 1;
  return i >= 0 ? starts[i]! : null;
}
export function nextBoundary(starts: ArrayLike<number>, t: number): number | null {
  const i = upperBound(starts, t + 1e-3);
  return i < starts.length ? starts[i]! : null;
}

// ---------------------------------------------------------------------------------------------
// Frames
// ---------------------------------------------------------------------------------------------
export const frameIndex = (t: number, fps: number) => Math.floor(t * fps + 1e-6);
/** Seek target for frame n: the middle of its display interval, so decoders land on n exactly. */
export const frameTime = (n: number, fps: number) => (Math.max(0, n) + 0.5) / fps;
export const snapToFrame = (t: number, fps: number) => frameTime(frameIndex(t, fps), fps);

// ---------------------------------------------------------------------------------------------
// J/K/L shuttle. rate > 0 forward, < 0 reverse, 0 paused. Repeated L/J speeds up (1 → 2 → 4 → 8);
// the opposite key first slows down and then reverses direction; K stops.
// ---------------------------------------------------------------------------------------------
export const SHUTTLE_RATES = [1, 2, 4, 8] as const;

export function shuttle(rate: number, key: 'j' | 'k' | 'l'): number {
  if (key === 'k') return 0;
  const dir = key === 'l' ? 1 : -1;
  if (rate === 0) return dir;
  const mag = Math.abs(rate);
  if (Math.sign(rate) === dir) {
    const next = SHUTTLE_RATES.find((r) => r > mag);
    return dir * (next ?? mag);
  }
  // opposite direction: slow down, then flip
  const prev = [...SHUTTLE_RATES].reverse().find((r) => r < mag);
  return prev ? -dir * prev : dir;
}

// ---------------------------------------------------------------------------------------------
// Series ladder + tiles (same rules as the backend: bucket = native_dt · 2^level, aligned)
// ---------------------------------------------------------------------------------------------
export function ladderLevel(spanS: number, maxBuckets: number, nativeDt: number): number {
  if (!(nativeDt > 0) || !(spanS > 0) || !(maxBuckets > 0)) return 0;
  const ratio = spanS / (maxBuckets * nativeDt);
  if (ratio <= 1) return 0;
  return Math.max(0, Math.ceil(Math.log2(ratio) - 1e-9));
}

export const TILE_BUCKETS = 512;

/** Tiles (fixed windows of TILE_BUCKETS buckets at `level`) covering [t0, t1). */
export function tilesFor(t0: number, t1: number, level: number, nativeDt: number) {
  const tileS = nativeDt * 2 ** level * TILE_BUCKETS;
  const first = Math.max(0, Math.floor(t0 / tileS));
  const last = Math.max(first, Math.ceil(t1 / tileS) - 1);
  const out: { index: number; from: number; to: number }[] = [];
  for (let i = first; i <= last; i++) out.push({ index: i, from: i * tileS, to: (i + 1) * tileS });
  return out;
}

/** Ladder level for a track: about one bucket per `pxPerBucket` pixels. */
export function levelForView(v: Viewport, widthPx: number, nativeDt: number, pxPerBucket = 2) {
  return ladderLevel(span(v), Math.max(1, Math.floor(widthPx / pxPerBucket)), nativeDt);
}

// ---------------------------------------------------------------------------------------------
// Waveform: audiowaveform v2 8-bit [min0, max0, min1, max1, …] → mipmap of min/max pairs
// ---------------------------------------------------------------------------------------------
export interface PeakLevel {
  min: Int8Array;
  max: Int8Array;
  /** peaks per second at this level */
  rate: number;
}

export function buildPeakMipmap(data: ArrayLike<number>, peaksPerS: number): PeakLevel[] {
  const n = Math.floor(data.length / 2);
  const min = new Int8Array(n);
  const max = new Int8Array(n);
  for (let i = 0; i < n; i++) {
    min[i] = data[2 * i]!;
    max[i] = data[2 * i + 1]!;
  }
  const levels: PeakLevel[] = [{ min, max, rate: peaksPerS }];
  while (levels[levels.length - 1]!.min.length > 1024) {
    const prev = levels[levels.length - 1]!;
    const m = Math.ceil(prev.min.length / 2);
    const lmin = new Int8Array(m);
    const lmax = new Int8Array(m);
    for (let i = 0; i < m; i++) {
      const a = 2 * i;
      const b = Math.min(a + 1, prev.min.length - 1);
      lmin[i] = Math.min(prev.min[a]!, prev.min[b]!);
      lmax[i] = Math.max(prev.max[a]!, prev.max[b]!);
    }
    levels.push({ min: lmin, max: lmax, rate: prev.rate / 2 });
  }
  return levels;
}

/**
 * Min/max (-1…1) per pixel column for the window. Picks the coarsest mipmap level that still has
 * at least one peak per pixel, so the cost is O(width) at any zoom.
 */
export function peaksPerPixel(levels: PeakLevel[], v: Viewport, widthPx: number) {
  const w = Math.max(1, Math.floor(widthPx));
  const out = { min: new Float32Array(w), max: new Float32Array(w), has: new Uint8Array(w) };
  if (!levels.length) return out;
  const secPerPx = span(v) / w;
  let lvl = levels[0]!;
  for (const l of levels) {
    if (l.rate * secPerPx >= 1) lvl = l;
    else break;
  }
  const n = lvl.min.length;
  for (let x = 0; x < w; x++) {
    const a = Math.floor((v.start + x * secPerPx) * lvl.rate);
    const b = Math.max(a + 1, Math.floor((v.start + (x + 1) * secPerPx) * lvl.rate));
    if (b <= 0 || a >= n) continue;
    let lo = 127;
    let hi = -128;
    for (let i = Math.max(0, a); i < Math.min(n, b); i++) {
      if (lvl.min[i]! < lo) lo = lvl.min[i]!;
      if (lvl.max[i]! > hi) hi = lvl.max[i]!;
    }
    out.min[x] = lo / 128;
    out.max[x] = hi / 128;
    out.has[x] = 1;
  }
  return out;
}

// ---------------------------------------------------------------------------------------------
// Stream graph stacking (silhouette baseline: centered on the midline)
// ---------------------------------------------------------------------------------------------
/**
 * `layers[k][i]` = value of layer k at point i (≥ 0, missing → 0). Returns y0/y1 per layer and the
 * max total (for scaling). Layer order is the caller's (use EMOTION_STACK_ORDER for emotions).
 */
export function stackSilhouette(layers: ArrayLike<number | null>[]) {
  const n = layers[0]?.length ?? 0;
  const totals = new Float64Array(n);
  for (const l of layers)
    for (let i = 0; i < n; i++) totals[i]! += Math.max(0, Number(l[i] ?? 0) || 0);
  let maxTotal = 0;
  for (let i = 0; i < n; i++) maxTotal = Math.max(maxTotal, totals[i]!);
  const y0: Float64Array[] = [];
  const y1: Float64Array[] = [];
  const base = new Float64Array(n);
  for (let i = 0; i < n; i++) base[i] = -totals[i]! / 2;
  for (const l of layers) {
    const a = new Float64Array(n);
    const b = new Float64Array(n);
    for (let i = 0; i < n; i++) {
      a[i] = base[i]!;
      b[i] = base[i]! + Math.max(0, Number(l[i] ?? 0) || 0);
      base[i] = b[i]!;
    }
    y0.push(a);
    y1.push(b);
  }
  return { y0, y1, maxTotal };
}
