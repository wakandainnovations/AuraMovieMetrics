import {
  AudioLines,
  BookMarked,
  Captions,
  Clapperboard,
  Film,
  LineChart,
  Scissors,
  Users,
} from 'lucide-react';
import { useMemo } from 'react';

import { characterColor } from '@/design/characters';
import { EMOTION_BY_ID, type EmotionFamilyId } from '@/design/emotions';
import { useScreeningPrefs } from '@/features/screening-room/prefs';
import { languageName } from '@/lib/format';
import { useSegments, type SegmentKindName, type SeriesCatalogItem } from '@/lib/api';

import { useThumbIndex, useWaveformPeaks } from '../media-data';
import { registerTrack, type TrackData, type TrackDataCtx, type TrackDef } from '../registry';
import type { SeriesCache, SeriesHandle } from '../series-cache';
import type { ThumbIndex } from '../thumbnails';
import './audio';
import './emotion';
import './speech';
import './visual';
import './story';
import './audience';
import './songs';
import { PRESENCE_LANES, usePresenceData } from './presence';
import {
  segmentsData,
  type LineOptions,
  type SegmentsData,
  type SegmentsOptions,
  type WaveformData,
} from './types';

/* The tracks every movie gets (P04). Later prompts call registerTrack() the same way. */

const nf = new Intl.NumberFormat('en');

function useSegmentTrack(
  ctx: TrackDataCtx,
  kind: SegmentKindName,
  noun: string,
  opts: { subtitleTrack?: number | null; emptyNote?: string } = {},
): TrackData<SegmentsData> {
  const q = useSegments(ctx.movieId, kind, { subtitleTrack: opts.subtitleTrack ?? null });
  const data = useMemo(() => (q.data ? segmentsData(q.data.items) : null), [q.data]);
  if (q.isError) return { status: 'error', data: null };
  if (!q.data || !data) return { status: 'loading', data: null };
  if (!q.data.items.length)
    return { status: 'empty', data: null, ...(opts.emptyNote ? { note: opts.emptyNote } : {}) };
  const lang = q.data.meta.language;
  const note = `${typeof lang === 'string' ? `${languageName(lang)} · ` : ''}${nf.format(q.data.count)} ${noun}${q.data.truncated ? ' (truncated)' : ''}`;
  return { status: 'ready', data, note };
}

export const filmstripTrack: TrackDef<ThumbIndex> = {
  id: 'filmstrip',
  label: 'Filmstrip',
  icon: Film,
  type: 'filmstrip',
  height: 44,
  order: 10,
  description: 'Thumbnails along the film (thumbnails stage)',
  useData: ({ movie }) => {
    const q = useThumbIndex(movie);
    if (!movie) return { status: 'loading', data: null };
    if (!movie.media.thumbnails_vtt) return { status: 'empty', data: null };
    if (q.isError) return { status: 'error', data: null };
    if (!q.data) return { status: 'loading', data: null };
    return {
      status: q.data.thumbs.length ? 'ready' : 'empty',
      data: q.data,
      note: `${nf.format(q.data.thumbs.length)} thumbnails`,
    };
  },
};

export const waveformTrack: TrackDef<WaveformData> = {
  id: 'waveform',
  label: 'Waveform',
  icon: AudioLines,
  type: 'waveform',
  height: 48,
  order: 20,
  description: 'Audio peaks (waveform stage)',
  useData: ({ movie }) => {
    const w = useWaveformPeaks(movie, true);
    return w.levels
      ? { status: 'ready', data: { levels: w.levels } }
      : { status: w.status, data: null };
  },
};

export const subtitleTrack: TrackDef<SegmentsData, SegmentsOptions> = {
  id: 'subtitles',
  label: 'Subtitles',
  icon: Captions,
  type: 'segments',
  height: 30,
  order: 30,
  description: 'Embedded subtitle cues (ingest)',
  useData: (ctx) => {
    const track = useScreeningPrefs((s) => s.subtitleTrack);
    return useSegmentTrack(ctx, 'subtitle', 'cues', { subtitleTrack: track });
  },
};

export const chapterTrack: TrackDef<SegmentsData, SegmentsOptions> = {
  id: 'chapters',
  label: 'Chapters',
  icon: BookMarked,
  type: 'segments',
  height: 26,
  order: 5,
  description: 'Container chapters (ingest)',
  useData: (ctx) => useSegmentTrack(ctx, 'chapter', 'chapters'),
};

export const sceneTrack: TrackDef<SegmentsData, SegmentsOptions> = {
  id: 'scenes',
  label: 'Scenes',
  icon: Clapperboard,
  type: 'segments',
  height: 30,
  order: 1,
  description: 'Scene strip, colored by dominant emotion (P05, P11)',
  options: {
    colorOf: (s, p) => {
      const d = s.data.dominant_emotion;
      return typeof d === 'string' && d in EMOTION_BY_ID ? p.emotion(d as EmotionFamilyId) : null;
    },
  },
  useData: (ctx) => useSegmentTrack(ctx, 'scene', 'scenes'),
};

export const shotTrack: TrackDef<SegmentsData, SegmentsOptions> = {
  id: 'shots',
  label: 'Shots',
  icon: Scissors,
  type: 'ticks',
  height: 18,
  order: 2,
  description: 'A tick per cut, taller for dissolves and fades (P05); ←/→ step between them',
  useData: (ctx) => useSegmentTrack(ctx, 'shot', 'shots'),
};

export const regionTrack: TrackDef<SegmentsData, SegmentsOptions> = {
  id: 'credits',
  label: 'Credits',
  icon: Captions,
  type: 'segments',
  height: 22,
  order: 3,
  description: 'Opening credits, title card and end credits (P05)',
  useData: (ctx) =>
    useSegmentTrack(ctx, 'region', 'regions', { emptyNote: 'No credits found yet' }),
};

export const presenceTrack: TrackDef<SegmentsData, SegmentsOptions> = {
  id: 'presence',
  label: 'Presence',
  icon: Users,
  type: 'lanes',
  height: 120,
  order: 15,
  description: `Who is on screen: a lane per character, leads first (top ${PRESENCE_LANES}, P09)`,
  options: {
    colorOf: (s, p) => characterColor(s.data.rank as number | null, p.theme),
    labelOf: (s) => s.label,
  },
  useData: (ctx) => usePresenceData(ctx.movieId),
};

registerTrack(sceneTrack);
registerTrack(presenceTrack);
registerTrack(shotTrack);
registerTrack(regionTrack);
registerTrack(chapterTrack);
registerTrack(filmstripTrack);
registerTrack(waveformTrack);
registerTrack(subtitleTrack);

/** A generic track for a series in the catalog that no registered track claims. */
export function seriesTrackDef(
  item: SeriesCatalogItem,
  cache: SeriesCache,
): TrackDef<SeriesHandle, LineOptions> {
  const stats = (item.summary.stats ?? {}) as Record<
    string,
    { min: number | null; max: number | null }
  >;
  const isStream = item.columns.length > 1 && item.columns.every((c) => c in EMOTION_BY_ID);
  const first = stats[item.columns[0] ?? ''];
  const lo = Math.min(0, first?.min ?? 0);
  const hi = Math.max(lo + 1e-9, first?.max ?? 1);
  const handle: SeriesHandle = {
    key: item.key,
    columns: item.columns,
    nativeDt: item.resolution_hz > 0 ? 1 / item.resolution_hz : 1,
    ...(isStream ? {} : { domain: [lo, hi] as [number, number] }),
    cache,
  };
  return {
    id: `series:${item.key}`,
    label: item.key,
    icon: LineChart,
    type: isStream ? 'stream' : 'area',
    height: isStream ? 64 : 40,
    order: 50,
    description: `${item.resolution_hz} Hz series`,
    useData: () => ({
      status: 'ready',
      data: handle,
      note: `${item.resolution_hz} Hz · ${item.columns.length} col`,
    }),
  };
}
