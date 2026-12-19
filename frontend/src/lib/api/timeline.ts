import { useQuery } from '@tanstack/react-query';

import { getJson } from './client';

/* Timeline data (P04): GET /api/movies/{id}/series[/catalog] and /segments. See docs/API.md. */

export interface SeriesCatalogItem {
  key: string;
  resolution_hz: number;
  columns: string[];
  stage_version: string | null;
  summary: Record<string, unknown>;
}

export interface BucketStats {
  min: (number | null)[];
  max: (number | null)[];
  mean: (number | null)[];
}

export interface SeriesWindow {
  key: string;
  resolution_hz: number;
  bucket_s: number;
  level: number;
  columns: string[];
  t: number[];
  count: number[];
  values: Record<string, BucketStats>;
}

export interface SeriesResponse {
  movie_id: number;
  from_s: number;
  to_s: number;
  resolution: number;
  series: SeriesWindow[];
  missing: string[];
}

export const SEGMENT_KINDS = [
  'shot',
  'scene',
  'song',
  'utterance',
  'audio_class',
  'audio_event',
  'bgm_cue',
  'bgm_drop',
  'face_track',
  'chapter',
  'subtitle',
  'region',
  'reaction',
] as const;
export type SegmentKindName = (typeof SEGMENT_KINDS)[number];

export interface Segment {
  id: string;
  kind: SegmentKindName;
  start_s: number;
  end_s: number;
  label: string | null;
  /** Lane key (speaker, person, theme…) for lane tracks. */
  group: string | null;
  data: Record<string, unknown>;
}

export interface SegmentKindData {
  count: number;
  truncated: boolean;
  items: Segment[];
  meta: Record<string, unknown>;
}

export interface SegmentsResponse {
  movie_id: number;
  from_s: number | null;
  to_s: number | null;
  kinds: Partial<Record<SegmentKindName, SegmentKindData>>;
}

export interface SubtitleMeta {
  track: number | null;
  language: string | null;
  tracks: { index: number; language: string | null; title: string | null }[];
}

export const fetchSeriesCatalog = (movieId: number) =>
  getJson<{ movie_id: number; items: SeriesCatalogItem[] }>(
    `/api/movies/${movieId}/series/catalog`,
  );

export const fetchSeries = (
  movieId: number,
  p: { keys: string[]; from?: number; to?: number; resolution?: number; columns?: string[] },
) =>
  getJson<SeriesResponse>(`/api/movies/${movieId}/series`, {
    keys: p.keys.join(','),
    from: p.from,
    to: p.to,
    resolution: p.resolution,
    columns: p.columns?.join(','),
  });

export const fetchSegments = (
  movieId: number,
  kinds: SegmentKindName[],
  p: { from?: number; to?: number; subtitleTrack?: number | null } = {},
) =>
  getJson<SegmentsResponse>(`/api/movies/${movieId}/segments`, {
    kinds: kinds.join(','),
    from: p.from,
    to: p.to,
    subtitle_track: p.subtitleTrack ?? undefined,
  });

export const timelineKeys = {
  catalog: (movieId: number) => ['timeline', movieId, 'catalog'] as const,
  segments: (movieId: number, kind: SegmentKindName, extra?: unknown) =>
    ['timeline', movieId, 'segments', kind, extra ?? null] as const,
};

const EMPTY_KIND: SegmentKindData = { count: 0, truncated: false, items: [], meta: {} };

export function useSeriesCatalog(movieId: number | undefined) {
  return useQuery({
    queryKey: timelineKeys.catalog(movieId ?? -1),
    queryFn: () => fetchSeriesCatalog(Number(movieId)),
    enabled: movieId != null,
    staleTime: 5 * 60_000,
  });
}

/** One segment kind for the whole film (whole-film lists are small: shots ≈ 2–3k at most). */
export function useSegments(
  movieId: number | undefined,
  kind: SegmentKindName,
  opts: { enabled?: boolean; subtitleTrack?: number | null } = {},
) {
  return useQuery({
    queryKey: timelineKeys.segments(movieId ?? -1, kind, opts.subtitleTrack),
    queryFn: async () =>
      (
        await fetchSegments(Number(movieId), [kind], {
          ...(opts.subtitleTrack != null ? { subtitleTrack: opts.subtitleTrack } : {}),
        })
      ).kinds[kind] ?? EMPTY_KIND,
    enabled: movieId != null && (opts.enabled ?? true),
    staleTime: 5 * 60_000,
  });
}
