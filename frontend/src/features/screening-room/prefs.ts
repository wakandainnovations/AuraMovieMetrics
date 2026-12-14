import { create } from 'zustand';
import { persist } from 'zustand/middleware';

import type { FollowMode } from '@/features/timeline/math';

/** Screening Room preferences, per user (localStorage `amm-screening`). */
export interface ScreeningPrefs {
  /** Wide player, rail moves out of the way. */
  theater: boolean;
  /** Right rail (M). */
  railOpen: boolean;
  /** "Metrics follow": the video floats as a mini player while the timeline + rail fill the room. */
  metricsFollow: boolean;
  subtitles: boolean;
  /** Index into media.subtitles; null = the default track. */
  subtitleTrack: number | null;
  /** Canvas overlays that are switched on (by overlay id, e.g. "faces" in P16). */
  overlays: Record<string, boolean>;
  volume: number;
  muted: boolean;
  /** Timeline follow while playing. */
  follow: FollowMode;
  /** Height of the timeline dock in px. */
  timelineHeight: number;
  set: (p: Partial<Omit<ScreeningPrefs, 'set' | 'toggle'>>) => void;
  toggle: (k: 'theater' | 'railOpen' | 'metricsFollow' | 'subtitles') => void;
}

export const useScreeningPrefs = create<ScreeningPrefs>()(
  persist(
    (set) => ({
      theater: false,
      railOpen: true,
      metricsFollow: false,
      subtitles: true,
      subtitleTrack: null,
      overlays: {},
      volume: 1,
      muted: false,
      follow: 'page',
      timelineHeight: 300,
      set: (p) => set(p),
      toggle: (k) => set((s) => ({ [k]: !s[k] })),
    }),
    { name: 'amm-screening', version: 1 },
  ),
);
