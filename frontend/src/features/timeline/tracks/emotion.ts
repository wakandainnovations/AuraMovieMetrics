import { HeartPulse, TrendingUpDown } from 'lucide-react';

import { registerTrack, type TrackDef } from '../registry';
import type { SeriesHandle } from '../series-cache';
import { useSeriesTrack } from './audio';
import type { LineOptions } from './types';

/* Emotion tracks (P11): the expressed-emotion stream graph (a layer per family in
 * EMOTION_STACK_ORDER, height = probability, so the stack shrinks where faces, voices and words
 * read as neutral) and the valence line (−1 … +1 with a zero line). */

export const EMOTION_SERIES = 'emotion.expressed';
export const AFFECT_SERIES = 'emotion.affect';

export const emotionStreamTrack: TrackDef<SeriesHandle, { maxTotal?: number }> = {
  id: 'emotion-stream',
  label: 'Emotion',
  icon: HeartPulse,
  type: 'stream',
  height: 64,
  order: 12,
  description:
    'Expressed emotion per family, stacked: faces, voices, words, score and sound events fused (P11). Height is how strongly it reads (the rest is neutral)',
  claims: [`series:${EMOTION_SERIES}`],
  options: { maxTotal: 1 },
  useData: (ctx) =>
    useSeriesTrack(ctx, EMOTION_SERIES, [0, 1], (s) => {
      const v = s.mapping_version;
      return typeof v === 'string' ? `mapping v${v}` : 'expressed';
    }),
};

export const valenceTrack: TrackDef<SeriesHandle, LineOptions> = {
  id: 'emotion-valence',
  label: 'Valence',
  icon: TrendingUpDown,
  type: 'line',
  height: 40,
  order: 13,
  description:
    'Valence of the expressed emotion, −1 (negative) to +1 (positive), 0 line drawn (P11)',
  claims: [`series:${AFFECT_SERIES}`],
  options: { column: 'valence', zeroLine: true, color: (p) => p.ink },
  useData: (ctx) => useSeriesTrack(ctx, AFFECT_SERIES, [-1, 1], () => '−1 … +1', 'valence'),
};

registerTrack(emotionStreamTrack);
registerTrack(valenceTrack);
