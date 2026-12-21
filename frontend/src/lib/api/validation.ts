import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { getJson, postJson, putJson } from './client';

/* Social validation (P18). Endpoints in docs/API.md "Validation": the film's match in
 * AuraSocialMediaService and its reception per target (songs, scenes, characters, segments) with
 * sample linked posts; predicted vs observed per level (points, rank correlation, calibration,
 * misses); every film's headline numbers; and the tuner's model versions. */

export type TargetType =
  'movie' | 'segment' | 'aspect' | 'scene' | 'song' | 'character' | 'utterance';

export interface SocialMatch {
  tracked_release_id: number | null;
  managed_entity_id: number | null;
  entity_name: string;
  title: string;
  original_title: string | null;
  tmdb_id: number | null;
  release_date: string | null;
  language: string | null;
  confidence: number;
  method: string;
  evidence?: Record<string, unknown>;
}

export interface LinkedPost {
  key: string;
  platform: string;
  kind: 'post' | 'comment' | 'video' | 'feedback';
  posted_at: string | null;
  text: string | null;
  author: string | null;
  permalink: string | null;
  intent: string | null;
  weight: number;
  engagement: Record<string, number>;
  sentiment: {
    label?: string | null;
    polarity?: number | null;
    score?: number | null;
    source?: string | null;
  } | null;
  link: { method: string; confidence: number; evidence: Record<string, unknown> } | null;
  data: { subject?: string; detail?: string; polarity?: string; post_count?: number };
}

export interface Reception {
  type: TargetType;
  key: string;
  id: number | null;
  label: string;
  start_s: number | null;
  end_s: number | null;
  posts: number;
  labelled: number;
  weighted: number;
  buzz: number | null;
  /** 0–100, shrunk towards the film's own approval when there are few posts. */
  approval: number | null;
  approval_raw: number | null;
  /** AuraSocialMediaService README score: % positive × mean positive score / 100. */
  readme_score: number | null;
  pct_positive: number | null;
  counts: { positive: number; neutral: number; negative: number } | null;
  methods: Record<string, number> | null;
  platforms: Record<string, number> | null;
  samples?: LinkedPost[];
}

export interface SocialResponse {
  status: 'not_run' | 'none' | 'candidates' | 'unmatched' | 'matched' | 'linked';
  match: SocialMatch | null;
  candidates: SocialMatch[];
  manual: boolean;
  linked_at: string | null;
  corpus: {
    posts?: number;
    labelled?: number;
    with_text?: number;
    videos?: number;
    feedback?: number;
  } | null;
  links: number;
  ready: boolean;
  link_stats: {
    by_method?: Record<string, number>;
    by_type?: Record<string, number>;
    llm?: { asked: number; decided: number; cost_usd?: number };
  } | null;
  film: Reception | null;
  songs: Reception[];
  top_scenes: Reception[];
  characters: Reception[];
  segments: Reception[];
  aspects: Reception[];
}

export interface RankStats {
  n: number;
  spearman: number | null;
  spearman_p?: number | null;
  spearman_ci90?: [number, number] | null;
  kendall: number | null;
  kendall_p?: number | null;
  pearson?: number | null;
  note?: string;
}

export interface ValidationPoint {
  type: TargetType;
  key: string;
  id: number | null;
  label: string;
  start_s: number | null;
  end_s: number | null;
  predicted: number;
  observed: number;
  n_posts: number;
  rank_pred?: number;
  rank_obs?: number;
  /** Predicted rank − observed rank, in percentile points. */
  miss?: number;
}

export interface Miss extends ValidationPoint {
  direction?: 'over-predicted' | 'under-predicted';
  samples?: LinkedPost[];
}

export interface ValidationLevel {
  level: 'scene' | 'song' | 'character' | 'segment' | 'movie';
  metric: 'approval' | 'buzz' | 'readme_score';
  observed: string;
  predictor: string;
  points: ValidationPoint[];
  stats: RankStats;
  calibration: {
    slope: number | null;
    intercept: number | null;
    mae: number | null;
    bins: { pred: number; obs: number; n: number }[];
  } | null;
  misses: Miss[];
}

export interface MovieValidation {
  movie_id: number;
  title: string;
  ready: boolean;
  status?: string;
  model_version?: string;
  release_date?: string | null;
  match?: SocialMatch | null;
  film?: Reception | null;
  levels: ValidationLevel[];
}

export interface ModelVersion {
  id: number;
  kind: 'scene_emotion' | 'audience_stimulus';
  version: string;
  status: 'proposed' | 'active' | 'retired' | 'insufficient';
  weights: Record<string, number>;
  baseline: Record<string, number>;
  n_samples: number | null;
  note: string | null;
  created_at: string | null;
  activated_at: string | null;
  report: {
    status?: 'improves' | 'no_gain' | 'insufficient';
    rationale?: string;
    gain_loo?: number | null;
    changes?: Record<string, { from: number; to: number }>;
    movies?: string[];
  };
}

export interface ModelsResponse {
  active: Record<string, string>;
  baselines: Record<string, Record<string, number>>;
  versions: ModelVersion[];
}

export interface ValidationFilm {
  movie_id: number;
  title: string;
  year: number | null;
  status: string;
  entity: string | null;
  ready: boolean;
  posts: number | null;
  approval: number | null;
  readme_score: number | null;
  model_version: string | null;
  levels: Record<string, Pick<RankStats, 'n' | 'spearman' | 'kendall' | 'note'>>;
}

export interface ValidationOverview {
  films: ValidationFilm[];
  across: Record<
    string,
    {
      points: { movie_id: number; title: string; predicted: number; observed: number }[];
      stats: RankStats;
    }
  >;
  models: ModelsResponse;
}

export const validationKeys = {
  overview: ['validation'] as const,
  social: (movieId: number) => ['validation', movieId, 'social'] as const,
  movie: (movieId: number) => ['validation', movieId] as const,
  posts: (movieId: number, target: string) => ['validation', movieId, 'posts', target] as const,
};

export function useValidationOverview() {
  return useQuery({
    queryKey: validationKeys.overview,
    queryFn: () => getJson<ValidationOverview>('/api/validation'),
    staleTime: 60_000,
  });
}

export function useSocial(movieId: number | undefined) {
  return useQuery({
    queryKey: validationKeys.social(movieId ?? -1),
    queryFn: () => getJson<SocialResponse>(`/api/movies/${movieId}/social`),
    enabled: movieId != null,
    staleTime: 60_000,
  });
}

export function useMovieValidation(movieId: number | undefined) {
  return useQuery({
    queryKey: validationKeys.movie(movieId ?? -1),
    queryFn: () => getJson<MovieValidation>(`/api/movies/${movieId}/validation`),
    enabled: movieId != null,
    staleTime: 60_000,
  });
}

export function useTargetPosts(movieId: number, target: string | null, limit = 20) {
  return useQuery({
    queryKey: validationKeys.posts(movieId, target ?? ''),
    queryFn: () =>
      getJson<{ target: string; total: number; items: LinkedPost[] }>(
        `/api/movies/${movieId}/social/posts`,
        { target: target ?? '', limit },
      ),
    enabled: target != null,
    staleTime: 60_000,
  });
}

/** The tuner: propose, activate, roll back; and the film's match by hand. */
export function useValidationActions() {
  const qc = useQueryClient();
  const refresh = () => qc.invalidateQueries({ queryKey: validationKeys.overview });
  return {
    tune: useMutation({
      mutationFn: (b: { kinds?: ModelVersion['kind'][]; note?: string }) =>
        postJson<ModelsResponse>('/api/validation/tune', b),
      onSuccess: refresh,
    }),
    activate: useMutation({
      mutationFn: (id: number) =>
        postJson<ModelsResponse>(`/api/validation/versions/${id}/activate`, {}),
      onSuccess: refresh,
    }),
    rollback: useMutation({
      mutationFn: (kind: ModelVersion['kind']) =>
        postJson<ModelsResponse>('/api/validation/rollback', { kind }),
      onSuccess: refresh,
    }),
    setMatch: useMutation({
      mutationFn: (v: {
        movieId: number;
        release_id?: number;
        entity_id?: number;
        clear?: boolean;
      }) =>
        putJson<{ status: string; match: SocialMatch | null }>(
          `/api/movies/${v.movieId}/social/match`,
          {
            release_id: v.release_id,
            entity_id: v.entity_id,
            clear: v.clear ?? false,
          },
        ),
      onSuccess: (_d, v) => qc.invalidateQueries({ queryKey: validationKeys.social(v.movieId) }),
    }),
  };
}
