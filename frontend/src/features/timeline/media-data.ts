import { useQuery } from '@tanstack/react-query';
import { useMemo } from 'react';

import type { MovieDetail } from '@/lib/api';
import { getJson } from '@/lib/api';

import { buildPeakMipmap, type PeakLevel } from './math';
import { parseThumbsVtt, type ThumbIndex } from './thumbnails';

interface PeaksJson {
  length: number;
  data: number[];
  sample_rate: number;
  samples_per_pixel: number;
}

/** Thumbnail sprite index (thumbs.vtt) for hover previews and the filmstrip. */
export function useThumbIndex(movie: MovieDetail | null | undefined) {
  const url = movie?.media.thumbnails_vtt ?? null;
  return useQuery({
    queryKey: ['thumbs-vtt', url],
    enabled: !!url,
    staleTime: Infinity,
    queryFn: async (): Promise<ThumbIndex> => {
      const res = await fetch(url!);
      if (!res.ok) throw new Error(`thumbs.vtt: ${res.status}`);
      return parseThumbsVtt(await res.text(), url!);
    },
  });
}

function useLevelPeaks(url: string | null | undefined) {
  return useQuery({
    queryKey: ['waveform-levels', url],
    enabled: !!url,
    staleTime: Infinity,
    queryFn: async () => {
      const j = await getJson<PeaksJson>(url!);
      return buildPeakMipmap(j.data, j.sample_rate / j.samples_per_pixel);
    },
  });
}

/**
 * Waveform peaks as a mipmap. The 2 peaks/s overview loads first; the 50 peaks/s file follows when
 * `detail` is true (the waveform track), and replaces it once it arrives.
 */
export function useWaveformPeaks(
  movie: MovieDetail | null | undefined,
  detail: boolean,
): { levels: PeakLevel[] | null; status: 'loading' | 'ready' | 'empty' | 'error' } {
  const files = movie?.media.waveform ?? [];
  const sorted = [...files].sort((a, b) => a.peaks_per_s - b.peaks_per_s);
  const coarse = sorted[0]?.url ?? null;
  const fine = sorted.length > 1 ? (sorted[sorted.length - 1]?.url ?? null) : null;
  const a = useLevelPeaks(coarse);
  const b = useLevelPeaks(detail ? fine : null);
  return useMemo(() => {
    if (!movie) return { levels: null, status: 'loading' as const };
    if (!coarse) return { levels: null, status: 'empty' as const };
    const levels = b.data ?? a.data ?? null;
    if (levels)
      return {
        levels: levels[0]!.min.length ? levels : null,
        status: levels[0]!.min.length ? ('ready' as const) : ('empty' as const),
      };
    if (a.isError) return { levels: null, status: 'error' as const };
    return { levels: null, status: 'loading' as const };
  }, [movie, coarse, a.data, a.isError, b.data]);
}
