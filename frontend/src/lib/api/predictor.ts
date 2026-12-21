import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { getJson, postJson, withQuery } from './client';

/* AuraPredictor features, "Send to AuraPredictor" and Compare (P19). Endpoints in docs/API.md
 * "Predictor": the versioned feature schema (taxonomy/predictor.yaml), one film's feature export
 * (movie / scene / song level; JSON, CSV, parquet), the /v1/predict/upcoming inputs we derive with
 * the revenue band per assumed rating, and 2–4 films side by side. */

export type FeatureGroupId = 'content' | 'music' | 'star_crew' | 'craft' | 'audience' | 'social';
export type FeatureLevel = 'movie' | 'scene' | 'song';
export type FeatureValue = number | string | boolean | string[] | null;

export interface FeatureMeta {
  key: string;
  group: FeatureGroupId;
  type: 'number' | 'integer' | 'string' | 'category' | 'boolean' | 'string_list';
  unit: string;
  range: [number, number] | null;
  values: string[] | null;
  /** pre = known before release; post = only after (never a pre-release input). */
  avail: 'pre' | 'post';
  source: string;
  aura: string | null;
  definition: string;
}

export interface PredictorSchemaSummary {
  version: string;
  hash: string;
  groups: Record<FeatureGroupId, { label: string; description: string }>;
  levels: Record<FeatureLevel, FeatureMeta[]>;
}

export interface FeatureValidation {
  valid: boolean;
  schema_version: string;
  errors: { key: string; error: string }[];
  scene_errors: { idx: number; key: string; error: string }[];
  song_errors: { idx: number; key: string; error: string }[];
  coverage: {
    filled: number;
    total: number;
    by_group: Record<string, { filled: number; total: number }>;
  };
}

/** One of AuraPredictor's `predictions`: gross revenue for an assumed audience rating. */
export interface RevenueBand {
  rating: number;
  revenue: number | null;
  low: number | null;
  high: number | null;
  currency: string | null;
}

export interface Prediction {
  status: 'ok' | 'unavailable' | 'error' | 'incomplete';
  message?: string | null;
  at?: string;
  url?: string;
  request: Record<string, unknown>;
  rating: number | null;
  bands: RevenueBand[];
  /** Index into `bands` picked by our virtual-audience rating. */
  chosen: number | null;
  why?: string | null;
  missing?: string[];
  sources?: Record<string, string>;
  /** AuraPredictor's notes on every value it had to assume or approximate. */
  notes?: string[];
  model_version?: string | null;
  currency?: string | null;
  http_status?: number;
}

export interface FeaturesResponse {
  schema_version: string;
  schema_hash: string;
  movie_id: number;
  title: string;
  computed_at: string | null;
  pre_release_only: boolean;
  post_release_keys: string[];
  /** false = computed on request because `predictor_export` has not run for this version. */
  stored: boolean;
  features: Record<string, FeatureValue>;
  provenance: Record<string, { source: string; rationale?: string; clamped_from?: number }>;
  validation: FeatureValidation;
  scenes: Record<string, FeatureValue>[];
  songs: Record<string, FeatureValue>[];
  prediction: Prediction | null;
}

export type PredictorInputKey =
  | 'title'
  | 'release_date'
  | 'language'
  | 'budget'
  | 'runtime_min'
  | 'genre'
  | 'cbfc_rating'
  | 'production_company'
  | 'lead_actor'
  | 'supporting_actors'
  | 'director'
  | 'music_director';

export interface PredictorInputs {
  movie_id: number;
  inputs: Record<PredictorInputKey, string | number | string[] | null>;
  sources: Partial<Record<PredictorInputKey, string>>;
  missing: PredictorInputKey[];
  user_keys: PredictorInputKey[];
  rating: number | null;
  verdict: string | null;
  request_fields: Record<string, PredictorInputKey>;
  endpoint: string;
  budget_unit: string | null;
  /** Inputs AuraPredictor rejects the request without. */
  required: PredictorInputKey[];
  /** Assumed ratings that will be scored: the defaults plus ours. */
  ratings: number[];
  /** AuraPredictor scores every rating above this the same. */
  rating_ceiling: number;
  last: Prediction | null;
}

export interface PredictRequest {
  release_date?: string | null;
  budget?: number | null;
  overrides?: Partial<Record<PredictorInputKey, unknown>>;
}

export interface CompareMovie {
  id: number;
  title: string;
  year: number | null;
  poster_url: string | null;
  ready: boolean;
  rating: number | null;
  verdict: string | null;
  arc_shape: string | null;
  runtime_min: number | null;
}

export interface CompareRow {
  key: string;
  label?: string;
  unit: string;
  better?: 'up' | 'down';
  group?: FeatureGroupId;
  type?: FeatureMeta['type'];
  avail?: 'pre' | 'post';
  definition?: string;
  values: FeatureValue[];
  /** value − first film's value (null for the first film and for non-numbers). */
  deltas: (number | null)[];
  spread?: number | null;
}

export interface CompareSong {
  idx: number;
  title: string | null;
  start_s: number | null;
  duration_s: number | null;
  song_type: string | null;
  presentation: string | null;
  overall: number | null;
  audio_score: number | null;
  lyrics_score: number | null;
  video_score: number | null;
  placement_score: number | null;
  virality: number | null;
}

export interface CompareResponse {
  schema_version: string;
  movies: CompareMovie[];
  arcs: {
    x: number[];
    series: {
      movie_id: number;
      engagement: (number | null)[] | null;
      fortune: (number | null)[] | null;
    }[];
  };
  scorecard: CompareRow[];
  songs: { movie_id: number; songs: CompareSong[] }[];
  features: CompareRow[];
  groups: Record<FeatureGroupId, string>;
}

export const predictorKeys = {
  schema: ['predictor', 'schema'] as const,
  features: (id: number) => ['predictor', id, 'features'] as const,
  inputs: (id: number) => ['predictor', id, 'inputs'] as const,
  compare: (ids: readonly number[]) => ['compare', ...ids] as const,
};

export const featuresExportUrl = (
  movieId: number,
  format: 'json' | 'csv' | 'parquet',
  level: FeatureLevel = 'movie',
  preReleaseOnly = false,
) =>
  withQuery(`/api/movies/${movieId}/features`, {
    format,
    level: level === 'movie' ? undefined : level,
    pre_release_only: preReleaseOnly || undefined,
  });

export function usePredictorSchema() {
  return useQuery({
    queryKey: predictorKeys.schema,
    queryFn: () => getJson<PredictorSchemaSummary>('/api/predictor/schema'),
    staleTime: Infinity,
  });
}

export function useFeatures(movieId: number | undefined) {
  return useQuery({
    queryKey: predictorKeys.features(movieId ?? -1),
    queryFn: () => getJson<FeaturesResponse>(`/api/movies/${movieId}/features`),
    enabled: movieId != null,
    staleTime: 60_000,
  });
}

export function usePredictorInputs(movieId: number | undefined) {
  return useQuery({
    queryKey: predictorKeys.inputs(movieId ?? -1),
    queryFn: () => getJson<PredictorInputs>(`/api/movies/${movieId}/predictor`),
    enabled: movieId != null,
    staleTime: 60_000,
  });
}

export function usePredict(movieId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: PredictRequest) =>
      postJson<Prediction>(`/api/movies/${movieId}/predictor/predict`, body),
    onSuccess: (p) => {
      if (p.status === 'ok') void qc.invalidateQueries({ queryKey: predictorKeys.inputs(movieId) });
    },
  });
}

export function useCompare(ids: readonly number[]) {
  return useQuery({
    queryKey: predictorKeys.compare(ids),
    queryFn: () => getJson<CompareResponse>('/api/compare', { ids: ids.join(',') }),
    enabled: ids.length >= 2,
    staleTime: 60_000,
  });
}
