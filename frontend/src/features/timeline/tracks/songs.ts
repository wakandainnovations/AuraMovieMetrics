import { Music } from 'lucide-react';
import { useMemo } from 'react';

import { scoreTone } from '@/components/ui/score-ring';
import { COLOR_TOKENS } from '@/design/tokens';
import { useSegments, type Segment } from '@/lib/api';

import { registerTrack, type Palette, type TrackData, type TrackDef } from '../registry';
import { segmentsData, type SegmentsData, type SegmentsOptions } from './types';

/* The songs lane (P15): one block per detected song, labelled with its title and overall score
 * and coloured by the score band (the number is always in the label: color is secondary).
 * Unscored songs are amber. Hover for the type, singers and span. */

const BAND_TOKEN = { Excellent: 'ok', Good: 'accent-fg', Mixed: 'warn', Weak: 'bad' } as const;

/** Block color for a song: its overall score band, or the accent when not scored yet. */
export function songColor(s: Segment, p: Palette): string {
  const v = s.data.overall as number | null | undefined;
  if (v == null) return p.accent;
  const band = scoreTone(v).band as keyof typeof BAND_TOKEN;
  return COLOR_TOKENS[p.theme][BAND_TOKEN[band]];
}

export function songLabel(s: Segment): string {
  const v = s.data.overall as number | null | undefined;
  return v == null ? (s.label ?? 'Song') : `${s.label ?? 'Song'} · ${Math.round(v)}`;
}

export const songsTrack: TrackDef<SegmentsData, SegmentsOptions> = {
  id: 'songs',
  label: 'Songs',
  icon: Music,
  type: 'segments',
  height: 26,
  order: 4.6,
  description: 'Detected songs with their overall score (P15). Hover for type and singers',
  options: { colorOf: songColor, labelOf: songLabel },
  useData: (ctx): TrackData<SegmentsData> => {
    const q = useSegments(ctx.movieId, 'song');
    const data = useMemo(() => (q.data ? segmentsData(q.data.items) : null), [q.data]);
    if (q.isError) return { status: 'error', data: null };
    if (!q.data || !data) return { status: 'loading', data: null };
    if (!q.data.items.length)
      return { status: 'empty', data: null, note: 'Run song detection (P15)' };
    const n = q.data.items.length;
    return { status: 'ready', data, note: `${n} song${n === 1 ? '' : 's'}` };
  },
};

registerTrack(songsTrack);
