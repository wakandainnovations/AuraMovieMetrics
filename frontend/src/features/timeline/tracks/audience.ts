import { Activity } from 'lucide-react';
import { useMemo } from 'react';

import { reactionMeta } from '@/features/audience/reactions';
import { useSegments, type Segment } from '@/lib/api';
import { formatTimecode } from '@/lib/format';

import { timeToX, visibleRange } from '../math';
import { registerTrack, registerTrackType, type TrackData, type TrackDef } from '../registry';
import type { SeriesHandle } from '../series-cache';
import { useSeriesTrack } from './audio';
import { drawSeriesLine, segmentsData, seriesHit, type SegmentsData } from './types';

/* Virtual Audience track (P14): the predicted engagement curve (0–100, min/max band + mean),
 * attention-drop windows shaded behind it ("phone-check moments"), and the reaction markers as
 * icons along the top (whistle, applause, laugh, gasp, tears, cringe, boredom). Hover names
 * each marker with its probability and the inputs that drove it. */

export const ENGAGEMENT_SERIES = 'audience.engagement';

export interface EngagementData {
  series: SeriesHandle | null;
  reactions: SegmentsData;
}

const ICON_PX = 13;
/** Seconds per pixel at the last draw, so hover can find an icon within a few pixels. */
const secPerPx = new WeakMap<EngagementData, number>();

registerTrackType<EngagementData, unknown>({
  type: 'engagement',
  draw: (rc, d) => {
    const { ctx, view, width, height, colors } = rc;
    secPerPx.set(d, (view.end - view.start) / Math.max(1, width));
    const pts = d.reactions.items;
    const [i0, i1] = visibleRange(d.reactions.index, view.start, view.end);
    // attention-drop windows behind the curve
    ctx.fillStyle = colors.muted;
    ctx.globalAlpha = 0.3;
    for (let i = i0; i < i1; i++) {
      const s = pts[i]!;
      if (s.group !== 'drop') continue;
      const x0 = timeToX(s.start_s, view, width);
      const x1 = timeToX(s.end_s, view, width);
      ctx.fillRect(x0, 0, Math.max(2, x1 - x0), height);
    }
    ctx.globalAlpha = 1;
    if (d.series)
      drawSeriesLine(rc, d.series, { column: 'engagement', color: (p) => p.accent }, true);
    // reaction icons: strongest first, never overlapping
    const marks = [];
    for (let i = i0; i < i1; i++) {
      const s = pts[i]!;
      if (s.group === 'drop') continue;
      marks.push(s);
    }
    marks.sort((a, b) => Number(b.data.p ?? 0) - Number(a.data.p ?? 0));
    const taken: number[] = [];
    ctx.font = `${ICON_PX}px "Apple Color Emoji","Segoe UI Emoji","Noto Color Emoji",sans-serif`;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'top';
    for (const s of marks) {
      const x = timeToX(s.start_s, view, width);
      if (x < -ICON_PX || x > width + ICON_PX) continue;
      if (taken.some((t) => Math.abs(t - x) < ICON_PX + 2)) continue;
      taken.push(x);
      ctx.fillStyle = colors.border;
      ctx.fillRect(Math.round(x), ICON_PX + 3, 1, height - ICON_PX - 3);
      ctx.fillStyle = colors.ink;
      ctx.fillText(reactionMeta(s.group).glyph, x, 1);
    }
    ctx.textAlign = 'start';
  },
  hit: (d, _o, t, _y, _h) => {
    const tol = Math.max(3, (ICON_PX / 2 + 2) * (secPerPx.get(d) ?? 0));
    const near = d.reactions.items.filter(
      (s) =>
        (s.group === 'drop' && s.start_s <= t && s.end_s > t) ||
        (s.group !== 'drop' && Math.abs(s.start_s - t) < tol),
    );
    const v = d.series ? seriesHit(d.series, { column: 'engagement' }, t) : null;
    const parts = v ? [`Engagement ${Math.round(Number(v))}`] : [];
    for (const s of near) {
      const m = reactionMeta(s.group);
      const p = typeof s.data.p === 'number' ? ` ${Math.round(s.data.p * 100)}%` : '';
      const why = typeof s.data.why === 'string' && s.data.why ? ` (${s.data.why})` : '';
      parts.push(`${m.glyph} ${m.label}${p} @ ${formatTimecode(s.start_s)}${why}`);
    }
    return parts.length ? parts.join(' · ') : null;
  },
});

export const engagementTrack: TrackDef<EngagementData, unknown> = {
  id: 'audience-engagement',
  label: 'Engagement',
  icon: Activity,
  type: 'engagement',
  height: 56,
  order: 11.5,
  description:
    'Virtual audience (P14): predicted engagement 0–100 with reaction markers (📣 whistle, 👏 applause, 😂 laugh, 😮 gasp, 😢 tears, 😬 cringe, 🥱 boredom) and shaded attention-drop windows',
  claims: [`series:${ENGAGEMENT_SERIES}`],
  useData: (ctx): TrackData<EngagementData> => {
    const s = useSeriesTrack(ctx, ENGAGEMENT_SERIES, [0, 100], () => '0–100', 'engagement');
    const q = useSegments(ctx.movieId >= 0 ? ctx.movieId : undefined, 'reaction');
    const items = q.data?.items;
    const reactions = useMemo(() => segmentsData((items ?? []) as Segment[]), [items]);
    const data = useMemo(() => ({ series: s.data, reactions }), [s.data, reactions]);
    if (s.status === 'error') return { status: 'error', data: null };
    if (s.status === 'loading') return { status: 'loading', data: null };
    if (!s.data) return { status: 'empty', data: null, note: 'Run the virtual audience (P14)' };
    const n = reactions.items.filter((x) => x.group !== 'drop').length;
    const drops = reactions.items.length - n;
    return {
      status: 'ready',
      data,
      note: `${n} reactions · ${drops} drop${drops === 1 ? '' : 's'}`,
    };
  },
};

registerTrack(engagementTrack);
