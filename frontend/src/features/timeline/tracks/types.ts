import { EMOTION_BY_ID, EMOTION_STACK_ORDER, type EmotionFamilyId } from '@/design/emotions';
import type { Segment } from '@/lib/api';
import { contrast } from '@/lib/color';
import { formatTimecode } from '@/lib/format';

import {
  buildIntervalIndex,
  itemAt,
  levelForView,
  peaksPerPixel,
  span,
  stackSilhouette,
  timeToX,
  visibleRange,
  type IntervalIndex,
  type PeakLevel,
} from '../math';
import { registerTrackType, type Palette, type RenderCtx } from '../registry';
import type { SeriesHandle } from '../series-cache';
import { sheetImage, thumbAt, type ThumbIndex } from '../thumbnails';

/* Built-in track types. Each `draw` costs O(visible items) or O(width): binary search for
 * intervals, mipmaps for peaks, fixed tiles for series. */

export interface SegmentsData {
  items: Segment[];
  index: IntervalIndex;
  /** Lane order for "lanes" (distinct groups, first appearance order unless given). */
  groups: string[];
}

export function segmentsData(items: Segment[], groups?: string[]): SegmentsData {
  const sorted = [...items].sort((a, b) => a.start_s - b.start_s);
  const g = groups ?? [...new Set(sorted.map((s) => s.group ?? ''))];
  return { items: sorted, index: buildIntervalIndex(sorted), groups: g };
}

export interface SegmentsOptions {
  colorOf?: (s: Segment, p: Palette) => string | null;
  labelOf?: (s: Segment) => string | null;
  groupLabel?: (g: string) => string;
}

export const FONT = '500 11px "Inter Variable", Inter, system-ui, sans-serif';
export const MONO = '500 10px "JetBrains Mono Variable", ui-monospace, monospace';

const onFill = new Map<string, string>();
/** Label color on a colored block: whichever of base / ink contrasts more (hex fills). */
export function textOn(fill: string, p: Palette): string {
  const key = `${p.theme}${fill}`;
  let c = onFill.get(key);
  if (!c) {
    c =
      /^#[0-9a-f]{6}$/i.test(fill) && contrast(fill, p.ink) > contrast(fill, p.base)
        ? p.ink
        : p.base;
    onFill.set(key, c);
  }
  return c;
}

/** Truncate to roughly fit `maxW` px (approximate glyph width, no measureText per item). */
export function fitText(text: string, maxW: number): string | null {
  if (maxW < 14) return null;
  const approx = Math.floor(maxW / 6.1);
  if (text.length <= approx) return text;
  return approx > 2 ? `${text.slice(0, approx - 1)}…` : null;
}

export function rangeText(s: Segment) {
  return `${formatTimecode(s.start_s)}–${formatTimecode(s.end_s)}`;
}

/** Blocks with labels. Neutral alternating tones unless `colorOf` says otherwise. */
export function drawBlocks(
  rc: RenderCtx,
  d: SegmentsData,
  o: SegmentsOptions,
  y: number,
  h: number,
  items = d.items,
  index = d.index,
) {
  const { ctx, view, width, colors } = rc;
  const [i0, i1] = visibleRange(index, view.start, view.end);
  ctx.font = FONT;
  ctx.textBaseline = 'middle';
  let lastX1 = -Infinity;
  for (let i = i0; i < i1; i++) {
    const s = items[i]!;
    if (s.end_s <= view.start || s.start_s >= view.end) continue;
    const x0 = Math.max(-1, timeToX(s.start_s, view, width));
    const x1 = Math.min(width + 1, timeToX(s.end_s, view, width));
    // sub-pixel items collapse onto the previous pixel: draw once
    if (x1 - x0 < 1 && Math.floor(x0) === Math.floor(lastX1)) continue;
    const w = Math.max(1, x1 - x0 - (x1 - x0 > 4 ? 1 : 0));
    const color = o.colorOf?.(s, colors);
    ctx.fillStyle = color ?? (i % 2 ? colors.s3 : colors.border);
    ctx.globalAlpha = color ? 0.85 : 1;
    ctx.beginPath();
    ctx.roundRect(x0, y, w, h, Math.min(4, w / 2, h / 2));
    ctx.fill();
    ctx.globalAlpha = 1;
    lastX1 = x1;
    if (w > 28 && h >= 14) {
      const label = o.labelOf ? o.labelOf(s) : s.label;
      const text = label && fitText(label, w - 8);
      if (text) {
        ctx.fillStyle = color ? textOn(color, colors) : colors.ink;
        ctx.fillText(text, Math.max(x0, 0) + 4, y + h / 2 + 0.5);
      }
    }
  }
}

registerTrackType<SegmentsData, SegmentsOptions>({
  type: 'segments',
  draw: (rc, d, o) => drawBlocks(rc, d, o ?? {}, 3, rc.height - 6),
  hit: (d, o, t) => {
    const i = itemAt(d.index, t);
    const s = d.items[i];
    if (!s) return null;
    const label = (o?.labelOf ? o.labelOf(s) : s.label) ?? s.kind;
    return `${label} · ${rangeText(s)}`;
  },
});

/** Per-lane items + interval index, built once per data object (not on every frame). */
const laneCache = new WeakMap<SegmentsData, { items: Segment[]; index: IntervalIndex }[]>();
function lanesOf(d: SegmentsData) {
  let lanes = laneCache.get(d);
  if (!lanes) {
    lanes = d.groups.map((g) => {
      const items = d.items.filter((s) => (s.group ?? '') === g);
      return { items, index: buildIntervalIndex(items) };
    });
    laneCache.set(d, lanes);
  }
  return lanes;
}

registerTrackType<SegmentsData, SegmentsOptions>({
  type: 'lanes',
  draw: (rc, d, o) => {
    const n = Math.max(1, d.groups.length);
    const laneH = (rc.height - 4) / n;
    const { ctx, colors } = rc;
    lanesOf(d).forEach((lane, k) => {
      const y = 2 + k * laneH;
      if (k % 2 === 0) {
        ctx.fillStyle = colors.s2;
        ctx.fillRect(0, y, rc.width, laneH);
      }
      drawBlocks(rc, d, o ?? {}, y + 1, Math.max(2, laneH - 2), lane.items, lane.index);
    });
  },
  hit: (d, o, t, y, height) => {
    const n = Math.max(1, d.groups.length);
    const g = d.groups[Math.min(n - 1, Math.max(0, Math.floor(((y - 2) / (height - 4)) * n)))];
    const s = d.items.find((x) => (x.group ?? '') === g && x.start_s <= t && x.end_s > t);
    const name = g ? (o?.groupLabel?.(g) ?? g) : 'Unassigned';
    return s ? `${name} · ${s.label ?? ''} ${rangeText(s)}`.trim() : name;
  },
});

registerTrackType<SegmentsData, SegmentsOptions>({
  type: 'markers',
  draw: (rc, d, o) => {
    const { ctx, view, width, height, colors } = rc;
    const [i0, i1] = visibleRange(d.index, view.start, view.end);
    ctx.font = MONO;
    ctx.textBaseline = 'middle';
    let lastLabelEnd = -Infinity;
    const mid = height / 2;
    for (let i = i0; i < i1; i++) {
      const s = d.items[i]!;
      const x0 = timeToX(s.start_s, view, width);
      const x1 = timeToX(s.end_s, view, width);
      const color = o?.colorOf?.(s, colors) ?? colors.accent;
      ctx.fillStyle = color;
      if (x1 - x0 > 3) {
        ctx.globalAlpha = 0.35;
        ctx.fillRect(x0, mid - 3, x1 - x0, 6);
        ctx.globalAlpha = 1;
      }
      ctx.beginPath();
      ctx.moveTo(x0, mid - 5);
      ctx.lineTo(x0 + 4, mid);
      ctx.lineTo(x0, mid + 5);
      ctx.lineTo(x0 - 4, mid);
      ctx.closePath();
      ctx.fill();
      const label = s.label;
      if (label && x0 + 8 > lastLabelEnd && height >= 18) {
        const text = fitText(label, 90);
        if (text) {
          ctx.fillStyle = colors.muted;
          ctx.fillText(text, x0 + 7, mid);
          lastLabelEnd = x0 + 10 + text.length * 6.1;
        }
      }
    }
  },
  hit: (d, _o, t) => {
    const near = d.items.filter(
      (s) => Math.abs(s.start_s - t) < 1 || (s.start_s <= t && s.end_s > t),
    );
    return near.length
      ? near.map((s) => `${s.label ?? s.kind} @ ${formatTimecode(s.start_s)}`).join(' · ')
      : null;
  },
});

/** A transition's kind, from `data.transition_in` (shots, P05). */
const transitionOf = (s: Segment) => {
  const k = s.data.transition_in;
  return typeof k === 'string' ? k : null;
};

/**
 * Shot ticks: one hairline per shot start. Gradual transitions (dissolve, fade) are drawn taller
 * in the accent color. When the zoom puts several cuts in one pixel column they share a tick, so
 * the cost is O(visible shots) and the strip never turns into a solid bar.
 */
registerTrackType<SegmentsData, SegmentsOptions>({
  type: 'ticks',
  draw: (rc, d) => {
    const { ctx, view, width, height, colors } = rc;
    const [i0, i1] = visibleRange(d.index, view.start, view.end);
    ctx.fillStyle = colors.s2;
    ctx.fillRect(0, height / 2 - 0.5, width, 1);
    let lastPx = -1;
    for (let i = i0; i < i1; i++) {
      const s = d.items[i]!;
      if (s.start_s < view.start || s.start_s > view.end || s.start_s <= 0) continue;
      const x = Math.round(timeToX(s.start_s, view, width));
      const kind = transitionOf(s);
      const gradual = kind === 'dissolve' || kind === 'fade';
      if (x === lastPx && !gradual) continue;
      lastPx = x;
      ctx.fillStyle = gradual ? colors.accent : colors.muted;
      const h = gradual ? height - 4 : height * 0.55;
      ctx.fillRect(x, (height - h) / 2, 1, h);
    }
  },
  hit: (d, o, t) => {
    const i = itemAt(d.index, t);
    const s = d.items[i];
    if (!s) return null;
    const label = (o?.labelOf ? o.labelOf(s) : s.label) ?? s.kind;
    const k = transitionOf(s);
    return `${label}${k && k !== 'start' ? ` · in by ${k}` : ''} · ${rangeText(s)}`;
  },
});

// ---------------------------------------------------------------- series (line / area / stream)
export interface LineOptions {
  column?: string;
  color?: (p: Palette) => string;
  area?: boolean;
  unit?: string;
  /** Draw a hairline at value 0 (signed series such as valence). */
  zeroLine?: boolean;
}

function domainOf(h: SeriesHandle): [number, number] {
  if (h.domain) return h.domain;
  return [0, 1];
}

export function drawSeriesLine(rc: RenderCtx, h: SeriesHandle, o: LineOptions, area: boolean) {
  const { ctx, view, width, height, colors } = rc;
  const level = levelForView(view, width, h.nativeDt);
  const win = h.cache.window(h, level, view.start, view.end);
  const vals = win.values[o.column ?? h.columns[0]!];
  if (!vals || !win.t.length) return;
  const [lo, hi] = domainOf(h);
  const pad = 3;
  const y = (v: number) => height - pad - ((v - lo) / (hi - lo || 1)) * (height - 2 * pad);
  const color = o.color?.(colors) ?? colors.accent;
  const half = win.bucket / 2;
  if (o.zeroLine && lo < 0 && hi > 0) {
    ctx.fillStyle = colors.border;
    ctx.fillRect(0, Math.round(y(0)), width, 1);
  }

  // contiguous runs (gaps where a bucket has no finite samples)
  type Pt = { x: number; lo: number; hi: number; mean: number };
  const runs: Pt[][] = [];
  let run: Pt[] = [];
  for (let i = 0; i < win.t.length; i++) {
    const mn = vals.min[i];
    const mx = vals.max[i];
    const m = vals.mean[i];
    if (mn == null || mx == null || m == null) {
      if (run.length) runs.push(run);
      run = [];
      continue;
    }
    run.push({ x: timeToX(win.t[i]! + half, view, width), lo: y(mn), hi: y(mx), mean: y(m) });
  }
  if (run.length) runs.push(run);

  // min/max band (area: filled down to the baseline)
  ctx.fillStyle = color;
  ctx.globalAlpha = area ? 0.2 : 0.22;
  for (const r of runs) {
    ctx.beginPath();
    r.forEach((p, i) => (i ? ctx.lineTo(p.x, p.hi) : ctx.moveTo(p.x, p.hi)));
    for (let i = r.length - 1; i >= 0; i--) ctx.lineTo(r[i]!.x, area ? height - pad : r[i]!.lo);
    ctx.closePath();
    ctx.fill();
  }
  // mean line
  ctx.globalAlpha = 1;
  ctx.strokeStyle = color;
  ctx.lineWidth = 1.5;
  ctx.lineJoin = 'round';
  for (const r of runs) {
    ctx.beginPath();
    r.forEach((p, i) => (i ? ctx.lineTo(p.x, p.mean) : ctx.moveTo(p.x, p.mean)));
    ctx.stroke();
  }
}

export function seriesHit(h: SeriesHandle, o: LineOptions | undefined, t: number): string | null {
  const col = o?.column ?? h.columns[0]!;
  const win = h.cache.window(h, 0, t, t + h.nativeDt);
  const v = win.values[col]?.mean[0];
  return v == null ? null : `${v.toFixed(3)}${o?.unit ?? ''}`;
}

registerTrackType<SeriesHandle, LineOptions>({
  type: 'line',
  draw: (rc, h, o) => drawSeriesLine(rc, h, o ?? {}, false),
  hit: (h, o, t) => seriesHit(h, o, t),
});
registerTrackType<SeriesHandle, LineOptions>({
  type: 'area',
  draw: (rc, h, o) => drawSeriesLine(rc, h, o ?? {}, true),
  hit: (h, o, t) => seriesHit(h, o, t),
});

/** Stacked emotion stream graph: layers in EMOTION_STACK_ORDER, a surface hairline between them. */
registerTrackType<SeriesHandle, { maxTotal?: number }>({
  type: 'stream',
  draw: (rc, h, o) => {
    const { ctx, view, width, height, colors } = rc;
    const level = levelForView(view, width, h.nativeDt, 3);
    const win = h.cache.window(h, level, view.start, view.end);
    if (!win.t.length) return;
    const fams = EMOTION_STACK_ORDER.filter((f) => h.columns.includes(f));
    const layers = fams.map((f) => win.values[f]!.mean);
    const { y0, y1, maxTotal } = stackSilhouette(layers);
    const scale = (height - 4) / Math.max(o?.maxTotal ?? h.domain?.[1] ?? maxTotal, 1e-9);
    const mid = height / 2;
    const half = win.bucket / 2;
    const xs = win.t.map((t) => timeToX(t + half, view, width));
    fams.forEach((f, k) => {
      ctx.beginPath();
      for (let i = 0; i < xs.length; i++) ctx.lineTo(xs[i]!, mid + y0[k]![i]! * scale);
      for (let i = xs.length - 1; i >= 0; i--) ctx.lineTo(xs[i]!, mid + y1[k]![i]! * scale);
      ctx.closePath();
      ctx.fillStyle = colors.emotion(f);
      ctx.fill();
      ctx.strokeStyle = colors.s1; // the 2 px surface gap (1 px each side) from DESIGN §3
      ctx.lineWidth = 1;
      ctx.stroke();
    });
  },
  hit: (h, _o, t) => {
    const win = h.cache.window(h, 0, t, t + h.nativeDt);
    const top = EMOTION_STACK_ORDER.filter((f) => h.columns.includes(f))
      .map((f) => [f, win.values[f]?.mean[0] ?? 0] as [EmotionFamilyId, number])
      .sort((a, b) => b[1] - a[1])
      .slice(0, 3)
      .filter(([, v]) => v > 0);
    return top.length
      ? top.map(([f, v]) => `${EMOTION_BY_ID[f].label} ${Math.round(v * 100)}%`).join(' · ')
      : null;
  },
});

// ---------------------------------------------------------------- waveform
export interface WaveformData {
  levels: PeakLevel[];
}

registerTrackType<WaveformData, { color?: (p: Palette) => string }>({
  type: 'waveform',
  draw: (rc, d, o) => {
    const { ctx, view, width, height, colors } = rc;
    const px = peaksPerPixel(d.levels, view, width);
    const mid = height / 2;
    const amp = height / 2 - 2;
    ctx.fillStyle = colors.border;
    ctx.fillRect(0, Math.floor(mid), width, 1);
    ctx.fillStyle = o?.color?.(colors) ?? colors.accent;
    ctx.globalAlpha = 0.8;
    for (let x = 0; x < px.max.length; x++) {
      if (!px.has[x]) continue;
      const top = mid - px.max[x]! * amp;
      const bot = mid - px.min[x]! * amp;
      ctx.fillRect(x, top, 1, Math.max(1, bot - top));
    }
    ctx.globalAlpha = 1;
  },
});

// ---------------------------------------------------------------- filmstrip
registerTrackType<ThumbIndex, unknown>({
  type: 'filmstrip',
  draw: (rc, idx) => {
    const { ctx, view, width, height, colors } = rc;
    if (!idx.thumbs.length) return;
    const interval = Math.max(1e-3, idx.thumbs[1] ? idx.thumbs[1].start - idx.thumbs[0]!.start : 2);
    const slotW = (idx.tileW * height) / idx.tileH;
    const secPerPx = span(view) / width;
    // slots are aligned to time (multiples of the thumbnail interval) so panning never shimmers
    const step = Math.max(interval, Math.ceil((slotW * secPerPx) / interval) * interval);
    const first = Math.floor(view.start / step) * step;
    for (let t = first; t < view.end; t += step) {
      const th = thumbAt(idx, t + 1e-6);
      const x0 = timeToX(t, view, width);
      const x1 = timeToX(t + step, view, width);
      const w = x1 - x0;
      if (!th) continue;
      const img = sheetImage(th.url, rc.invalidate);
      ctx.fillStyle = colors.s3;
      ctx.fillRect(x0, 0, w - 1, height);
      if (!img) continue;
      // cover: crop the tile to the slot's aspect
      const slotAspect = (w - 1) / height;
      const tileAspect = th.w / th.h;
      let sx = th.x;
      let sw = th.w;
      let sy = th.y;
      let sh = th.h;
      if (slotAspect > tileAspect) {
        sh = th.w / slotAspect;
        sy += (th.h - sh) / 2;
      } else {
        sw = th.h * slotAspect;
        sx += (th.w - sw) / 2;
      }
      ctx.drawImage(img, sx, sy, sw, sh, x0, 0, w - 1, height);
    }
  },
});
