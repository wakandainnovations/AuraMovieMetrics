import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import type { EmotionFamilyId } from '@/design/emotions';

import { ApiError, getJson, postJson } from './client';

/* Screening Room v2 (P16). docs/API.md "Screening Room": the moments feed, your own scene
 * emotion ratings (ground truth: model vs you) and the film's annotations list + export. */

export type MomentCategory = 'reaction' | 'line' | 'bgm_drop' | 'scene' | 'song';
export const MOMENT_CATEGORIES: readonly MomentCategory[] = ['reaction', 'line', 'bgm_drop', 'scene', 'song']; // prettier-ignore

export interface Moment {
  t: number;
  end_s: number;
  category: MomentCategory;
  /** whistle | drop | punch | bgm_drop | fight | song … */
  kind: string;
  label: string;
  /** 0–1 */
  strength: number;
  why: string;
  scene_idx: number | null;
  ref: string | null;
  data: { text?: string; speaker?: string | null; idx?: number | null; theme_id?: number | null };
}

export interface MomentsResponse {
  movie_id: number;
  version: string;
  preroll_s: number;
  counts: Record<MomentCategory, number>;
  items: Moment[];
}

export interface ModelReading {
  score: number | null;
  band: number | null;
  expressed: { family: string | null; nuance: string | null; intensity: number | null };
  audience: { family: string | null; nuance: string | null; intensity: number | null };
  scores_version?: string | null;
}

export interface Rating {
  id: number;
  scene_idx: number | null;
  at_s: number | null;
  start_s: number | null;
  end_s: number | null;
  intensity: number;
  family: EmotionFamilyId;
  nuance: string | null;
  note: string | null;
  model: ModelReading;
  agree: { intensity: boolean | null; delta: number | null; family: boolean | null };
  created_at: string | null;
}

export interface RatingsResponse {
  movie_id: number;
  version: string;
  bands: number[];
  labels: string[];
  summary: {
    n: number;
    intensity_mae: number | null;
    intensity_bias: number | null;
    intensity_agreement: number | null;
    family_agreement: number | null;
  };
  items: Rating[];
}

export interface RatingBody {
  scene_idx: number;
  intensity: number;
  family: EmotionFamilyId;
  nuance?: string | null;
  note?: string | null;
}

export interface AnnotationRow {
  id: number;
  target_type: string;
  target_id: number | null;
  scene_idx: number | null;
  at_s: number | null;
  field: string;
  verdict: string;
  old_value: Record<string, unknown> | null;
  new_value: Record<string, unknown> | null;
  note: string | null;
  author: string | null;
  created_at: string | null;
}

export interface AnnotationsResponse {
  movie_id: number;
  title: string;
  counts: Record<string, number>;
  items: AnnotationRow[];
}

export const screeningKeys = {
  moments: (movieId: number) => ['screening', movieId, 'moments'] as const,
  ratings: (movieId: number) => ['screening', movieId, 'ratings'] as const,
  annotations: (movieId: number) => ['screening', movieId, 'annotations'] as const,
};

export function useMoments(movieId: number | undefined) {
  return useQuery({
    queryKey: screeningKeys.moments(movieId ?? -1),
    queryFn: () => getJson<MomentsResponse>(`/api/movies/${movieId}/moments`),
    enabled: movieId != null,
    staleTime: 5 * 60_000,
  });
}

export function useRatings(movieId: number | undefined) {
  return useQuery({
    queryKey: screeningKeys.ratings(movieId ?? -1),
    queryFn: () => getJson<RatingsResponse>(`/api/movies/${movieId}/ratings`),
    enabled: movieId != null,
    staleTime: 60_000,
  });
}

export function useAnnotations(movieId: number | undefined, enabled = true) {
  return useQuery({
    queryKey: screeningKeys.annotations(movieId ?? -1),
    queryFn: () => getJson<AnnotationsResponse>(`/api/movies/${movieId}/annotations`),
    enabled: movieId != null && enabled,
    staleTime: 30_000,
  });
}

/** CSV / JSON download link for every annotation on the film. */
export const annotationsExportUrl = (movieId: number, format: 'csv' | 'json') =>
  `/api/movies/${movieId}/annotations?format=${format}`;

async function deleteRating(movieId: number, id: number) {
  const res = await fetch(`/api/movies/${movieId}/ratings/${id}`, {
    method: 'DELETE',
    headers: { Accept: 'application/json' },
  });
  const body = (await res.json().catch(() => ({}))) as Record<string, unknown>;
  if (!res.ok)
    throw new ApiError(res.status, typeof body.detail === 'string' ? body.detail : `${res.status}`, body.detail, body); // prettier-ignore
  return body;
}

/** Rate a scene (replaces your earlier rating of it) and delete a rating. */
export function useRatingActions(movieId: number) {
  const qc = useQueryClient();
  const refresh = () =>
    Promise.all([
      qc.invalidateQueries({ queryKey: screeningKeys.ratings(movieId) }),
      qc.invalidateQueries({ queryKey: screeningKeys.annotations(movieId) }),
    ]);
  const rate = useMutation({
    mutationFn: (b: RatingBody) => postJson<Rating>(`/api/movies/${movieId}/ratings`, b),
    onSuccess: refresh,
  });
  const remove = useMutation({
    mutationFn: (id: number) => deleteRating(movieId, id),
    onSuccess: refresh,
  });
  return { rate, remove };
}
