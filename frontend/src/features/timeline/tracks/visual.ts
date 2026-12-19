import { Activity, Palette as PaletteIcon, PersonStanding, Scissors, Sparkles } from 'lucide-react';

import { levelForView, timeToX } from '../math';
import { registerTrack, registerTrackType, type TrackDef } from '../registry';
import type { SeriesHandle } from '../series-cache';
import { useSeriesTrack } from './audio';
import type { LineOptions } from './types';

/* Visual & cinematography tracks (P12): the movie barcode (mean colour of the picture over
 * time, letterbox bars excluded), cut rate, motion energy, aesthetics and pose energy in songs
 * and fights. */

export const COLOR_SERIES = 'visual.color';
export const CUTS_SERIES = 'visual.cut_rate';
export const MOTION_SERIES = 'visual.motion';
export const AESTHETIC_SERIES = 'visual.aesthetic';
export const POSE_SERIES = 'visual.pose';

const hex2 = (v: number) =>
  Math.round(Math.max(0, Math.min(1, v)) * 255)
    .toString(16)
    .padStart(2, '0');

/** sRGB 0–1 → #rrggbb. */
export function rgbHex(r: number, g: number, b: number): string {
  return `#${hex2(r)}${hex2(g)}${hex2(b)}`;
}

function warmthWord(w: number | null | undefined): string {
  if (w == null) return '';
  if (w > 0.25) return ' · warm';
  if (w < -0.15) return ' · cool';
  return ' · neutral';
}

/**
 * Movie barcode: one column per bucket in its mean colour (r, g, b columns of the series). The
 * finest level is one bucket per pixel, so a zoomed-out film reads as the classic
 * barcode and a zoomed-in one as single shots.
 */
registerTrackType<SeriesHandle, unknown>({
  type: 'barcode',
  draw: (rc, h) => {
    const { ctx, view, width, height, colors } = rc;
    const level = levelForView(view, width, h.nativeDt, 1);
    const win = h.cache.window(h, level, view.start, view.end);
    const r = win.values.r?.mean;
    const g = win.values.g?.mean;
    const b = win.values.b?.mean;
    ctx.fillStyle = colors.s2;
    ctx.fillRect(0, 1, width, height - 2);
    if (!r || !g || !b || !win.t.length) return;
    for (let i = 0; i < win.t.length; i++) {
      const rv = r[i];
      const gv = g[i];
      const bv = b[i];
      if (rv == null || gv == null || bv == null) continue;
      const x0 = timeToX(win.t[i]!, view, width);
      const x1 = timeToX(win.t[i]! + win.bucket, view, width);
      if (x1 < 0 || x0 > width) continue;
      ctx.fillStyle = rgbHex(rv, gv, bv);
      // overdraw half a pixel so neighbouring columns never leave hairline gaps
      ctx.fillRect(Math.floor(x0), 1, Math.max(1, Math.ceil(x1) - Math.floor(x0)), height - 2);
    }
  },
  hit: (h, _o, t) => {
    const win = h.cache.window(h, 0, t, t + h.nativeDt);
    const r = win.values.r?.mean[0];
    const g = win.values.g?.mean[0];
    const b = win.values.b?.mean[0];
    if (r == null || g == null || b == null) return null;
    return `${rgbHex(r, g, b)}${warmthWord(win.values.warmth?.mean[0])}`;
  },
});

export const barcodeTrack: TrackDef<SeriesHandle> = {
  id: 'visual-barcode',
  label: 'Barcode',
  icon: PaletteIcon,
  type: 'barcode',
  height: 28,
  order: 11,
  description:
    'Movie barcode: the mean colour of the picture over time, letterbox bars excluded (P12)',
  claims: [`series:${COLOR_SERIES}`],
  useData: (ctx) => useSeriesTrack(ctx, COLOR_SERIES, [0, 1], () => 'mean colour', 'r'),
};

export const cutRateTrack: TrackDef<SeriesHandle, LineOptions> = {
  id: 'visual-cut-rate',
  label: 'Cut rate',
  icon: Scissors,
  type: 'area',
  height: 36,
  order: 22,
  description: 'Cuts per minute, smoothed over ~30 s (P12)',
  claims: [`series:${CUTS_SERIES}`],
  options: { unit: ' cuts/min', color: (p) => p.muted },
  useData: (ctx) =>
    useSeriesTrack(ctx, CUTS_SERIES, null, (s) => {
      const st = (s.stats as Record<string, { mean: number | null; max: number | null }>)
        ?.cuts_per_min;
      return st?.mean != null ? `mean ${st.mean.toFixed(0)}/min` : 'cuts/min';
    }),
};

export const motionTrack: TrackDef<SeriesHandle, LineOptions> = {
  id: 'visual-motion',
  label: 'Motion',
  icon: Activity,
  type: 'area',
  height: 36,
  order: 23,
  description: 'Motion energy from optical flow, 0–1: camera + subjects (P12). Hover for the value',
  claims: [`series:${MOTION_SERIES}`],
  options: { column: 'energy', color: (p) => p.accent },
  useData: (ctx) => useSeriesTrack(ctx, MOTION_SERIES, [0, 1], () => 'flow energy', 'energy'),
};

export const aestheticTrack: TrackDef<SeriesHandle, LineOptions> = {
  id: 'visual-aesthetic',
  label: 'Aesthetics',
  icon: Sparkles,
  type: 'line',
  height: 36,
  order: 24,
  description: 'Aesthetic score per shot (LAION predictor, 1–10; most film frames 4–6) (P12)',
  claims: [`series:${AESTHETIC_SERIES}`],
  options: { column: 'aesthetic', color: (p) => p.ink },
  useData: (ctx) =>
    useSeriesTrack(
      ctx,
      AESTHETIC_SERIES,
      null,
      (s) =>
        typeof s.model === 'string' && s.model.startsWith('heuristic') ? 'heuristic' : '1–10',
      'aesthetic',
    ),
};

export const poseTrack: TrackDef<SeriesHandle, LineOptions> = {
  id: 'visual-pose',
  label: 'Pose energy',
  icon: PersonStanding,
  type: 'area',
  height: 32,
  order: 25,
  description: 'Body-movement energy in songs and fights (RTMO pose, 0–1) (P12)',
  claims: [`series:${POSE_SERIES}`],
  options: { column: 'energy', color: (p) => p.accent },
  useData: (ctx) => useSeriesTrack(ctx, POSE_SERIES, [0, 1], () => 'songs + fights', 'energy'),
};

registerTrack(barcodeTrack);
registerTrack(cutRateTrack);
registerTrack(motionTrack);
registerTrack(aestheticTrack);
registerTrack(poseTrack);
