import { useQuery } from '@tanstack/react-query';

import type { EmotionFamilyId } from '@/design/emotions';

import { getJson } from './client';

/* Expressed emotion (P11): the fused reading over a time window, the film summary and the
 * per-line / per-face / per-scene readings. See docs/API.md "Emotion". */

export type EmotionSource = 'face' | 'voice' | 'text' | 'music' | 'events' | 'visual';
export const STEP_SOURCES: readonly EmotionSource[] = ['face', 'voice', 'text', 'music', 'events'];

/** One source's part in a fused value. */
export interface SourcePart {
  share: number | null;
  family: EmotionFamilyId | null;
  intensity: number | null;
  neutral?: number | null;
}

/** A fused reading as stored on lines and scenes (compact). */
export interface EmotionReading {
  family: EmotionFamilyId;
  nuance: string;
  intensity: number;
  neutral: number | null;
  confidence: number | null;
  valence: number;
  arousal: number;
  rationale: string | null;
  families: Partial<Record<EmotionFamilyId | 'neutral', number>>;
  sources?: Partial<Record<EmotionSource, SourcePart>>;
  peak?: { t: number; intensity: number; family: EmotionFamilyId; nuance: string } | null;
}

/** Per face-box sample (overlay). */
export interface FaceEmotion {
  family: EmotionFamilyId;
  nuance: string;
  intensity: number;
  neutral: number;
}

/** `GET /movies/{id}/emotion?from&to`: columnar steps. */
export interface EmotionWindow {
  from: number;
  to: number;
  status: 'ok' | 'missing';
  step_s: number | null;
  mapping_version?: string | null;
  /** The 12 taxonomy families + `neutral` (last): the order of `probs` rows. */
  families: (EmotionFamilyId | 'neutral')[];
  nuances: string[];
  nuance_family?: number[];
  sources: EmotionSource[];
  t: number[];
  probs?: number[][];
  nuance_shares?: number[][];
  /** Index into `families` / `nuances`; null = no evidence at that step. */
  family?: (number | null)[];
  nuance?: (number | null)[];
  intensity?: (number | null)[];
  valence?: (number | null)[];
  arousal?: (number | null)[];
  confidence?: (number | null)[];
  by_source?: Partial<
    Record<
      EmotionSource,
      {
        share: (number | null)[];
        intensity: (number | null)[];
        family: (number | null)[];
        neutral: (number | null)[];
      }
    >
  >;
}

export interface EmotionSummary {
  status: 'ok' | 'missing';
  summary: {
    mapping_version: string;
    film: {
      families: Partial<Record<EmotionFamilyId, number>>;
      coverage: number;
      mean_intensity: number | null;
      mean_valence: number | null;
      source_share: Partial<Record<EmotionSource, number>>;
    };
    calibration: Record<string, Record<string, number> | null>;
    lines: { fused: number; dialogue: number; with_face: number };
    scenes: { fused: number; dominant: Record<string, number> };
    visual: string;
  } | null;
  scenes: { idx: number; start_s: number; end_s: number; emotion: EmotionReading | null }[];
}

export const fetchEmotionWindow = (movieId: number, from: number, to: number) =>
  getJson<EmotionWindow>(
    `/api/movies/${movieId}/emotion?from=${from.toFixed(3)}&to=${to.toFixed(3)}`,
  );

export const emotionKeys = {
  summary: (id: number) => ['movies', id, 'emotion', 'summary'] as const,
};

export function useEmotionSummary(movieId: number | undefined) {
  return useQuery({
    queryKey: emotionKeys.summary(movieId ?? -1),
    queryFn: () => getJson<EmotionSummary>(`/api/movies/${movieId}/emotion/summary`),
    enabled: movieId != null && movieId >= 0,
    staleTime: 60_000,
  });
}

/** Should a reading be shown as an emotion (not "neutral")? Weak or mostly neutral readings
 * are shown as neutral so chips do not shout about noise. */
export const CHIP_MIN_INTENSITY = 25;
export function isExpressive(
  r: { intensity: number; neutral?: number | null } | null | undefined,
): boolean {
  if (!r) return false;
  return r.intensity >= CHIP_MIN_INTENSITY && (r.neutral ?? 0) < 0.75;
}
