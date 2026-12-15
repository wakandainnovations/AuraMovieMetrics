import { createContext, useContext } from 'react';

import type { StemMixer } from '@/features/player/stem-mixer';
import type { TimelineEngine } from '@/features/timeline/engine';
import type { PeakLevel } from '@/features/timeline/math';
import type { SeriesCache } from '@/features/timeline/series-cache';
import type { MovieDetail } from '@/lib/api';

/** Page-level objects shared by the rail panels (the player itself is in PlayerProvider). */
export interface ScreeningCtx {
  movieId: number;
  movie: MovieDetail | null;
  engine: TimelineEngine;
  seriesCache: SeriesCache;
  peaks: PeakLevel[] | null;
  /** Stem mixer (P06), when the movie has separated stems. */
  mixer: StemMixer | null;
}

export const ScreeningContext = createContext<ScreeningCtx | null>(null);

export function useScreening(): ScreeningCtx {
  const c = useContext(ScreeningContext);
  if (!c) throw new Error('useScreening must be used inside the Screening Room');
  return c;
}
