import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { ApiError, getJson, postJson } from './client';

/* Virtual Audience + scene scores (P14). Endpoints in docs/API.md "Audience & scores":
 * the film summary, one scene's full breakdown (every score with its inputs and rationale,
 * rubric criteria), and 👍 / ✏️ feedback stored as annotations. The engagement curve is the
 * `audience.engagement` series; reaction markers are the `reaction` segment kind; headline
 * numbers ride on scene segments (`data.scores`, `data.audience`, `data.engagement`). */

export type ReactionKind =
  'laugh' | 'whistle' | 'applause' | 'gasp' | 'tears' | 'cringe' | 'boredom';

/** `data.scores` on a scene segment (null until scene_scores ran). */
export interface SceneScoresBrief {
  emotion: number | null;
  craft: number | null;
  rubric: { id: string; label: string; value: number | null } | null;
  memorability: number | null;
  skippable: number | null;
  novelty: number | null;
  drag: boolean;
}

/** `data.engagement` on a scene segment (0–100 engagement over the scene). */
export interface EngagementBrief {
  mean: number;
  min: number;
  max: number;
  p90: number;
  slope_per_min: number;
  drop_risk_share: number;
  peak: number | null;
  dip: number | null;
}

/** `data.audience` on a scene segment. */
export interface AudienceBrief {
  family: string;
  nuance: string | null;
  intensity: number;
  families: Record<string, number>;
  rationale: string;
}

/** One score: a 0–100 value (null when its inputs are missing), what it read, and why. */
export interface ScoreItem {
  value: number | null;
  inputs: Record<string, unknown>;
  rationale: string;
  flag?: boolean;
  basis?: string;
  nearest?: { movie_id: number | null; title: string | null; label: string | null; idx: number; type: string | null; similarity: number }[];
}; // prettier-ignore

export interface RubricCriterion {
  id: string;
  label: string;
  signal: string;
  params: Record<string, unknown>;
  value: number | null;
  target: [number, number];
  mode: 'range' | 'up' | 'down';
  score: number | null;
  weight: number;
  detail: string;
  why: string;
}

export interface RubricScore {
  id: string;
  label: string;
  version: string;
  type: string;
  type_confidence: number;
  value: number | null;
  coverage: number;
  benchmark: { source: string; n_films: number };
  criteria: RubricCriterion[];
  rationale: string;
}

export type CraftKey =
  'pacing' | 'cinematography' | 'bgm_fit' | 'sound' | 'performance' | 'dialogue';

export interface SceneScores {
  version?: string;
  emotion: ScoreItem;
  craft: Record<CraftKey, ScoreItem>;
  craft_overall: ScoreItem;
  rubrics: RubricScore[];
  rubric: { id: string; label: string; value: number | null; type: string; coverage: number; rationale: string } | null;
  memorability: ScoreItem;
  drag: ScoreItem;
  skippable: ScoreItem;
  novelty: ScoreItem;
}; // prettier-ignore

export interface ScoreFeedback {
  id: number;
  scene_idx: number | null;
  /** emotion | craft.pacing | rubric:hero_intro | memorability | … */
  score: string;
  verdict: 'confirm' | 'correct';
  model_value: number | null;
  value: number | null;
  note: string | null;
  created_at: string | null;
}

export interface SceneScoresResponse {
  movie_id: number;
  scene: { idx: number; start_s: number; end_s: number; summary: string | null };
  available: boolean;
  scores: SceneScores | Record<string, never>;
  engagement: Record<string, unknown>;
  audience_emotion: Record<string, unknown>;
  feedback: ScoreFeedback[];
}

export const audienceKeys = {
  scene: (movieId: number, idx: number) => ['audience', movieId, 'scene', idx] as const,
  summary: (movieId: number) => ['audience', movieId, 'summary'] as const,
};

export function useSceneScores(movieId: number | undefined, idx: number | null, enabled = true) {
  return useQuery({
    queryKey: audienceKeys.scene(movieId ?? -1, idx ?? -1),
    queryFn: () => getJson<SceneScoresResponse>(`/api/movies/${movieId}/scenes/${idx}/scores`),
    enabled: movieId != null && idx != null && enabled,
    staleTime: 60_000,
  });
}

export function useAudienceSummary(movieId: number | undefined) {
  return useQuery({
    queryKey: audienceKeys.summary(movieId ?? -1),
    queryFn: () =>
      getJson<{ movie_id: number; available: boolean; summary?: Record<string, unknown> }>(
        `/api/movies/${movieId}/audience`,
      ),
    enabled: movieId != null,
    staleTime: 5 * 60_000,
  });
}

export interface FeedbackBody {
  scene_idx: number;
  score: string;
  verdict: 'confirm' | 'correct';
  value?: number;
  note?: string;
}

async function deleteFeedback(movieId: number, id: number) {
  const res = await fetch(`/api/movies/${movieId}/scores/feedback/${id}`, {
    method: 'DELETE',
    headers: { Accept: 'application/json' },
  });
  const body = (await res.json().catch(() => ({}))) as Record<string, unknown>;
  if (!res.ok)
    throw new ApiError(res.status, typeof body.detail === 'string' ? body.detail : `${res.status}`, body.detail, body); // prettier-ignore
  return body;
}

/** 👍 / ✏️ on a score, and undo. Each refetches the scene's breakdown (its feedback list). */
export function useScoreFeedback(movieId: number, sceneIdx: number) {
  const qc = useQueryClient();
  const refresh = () => qc.invalidateQueries({ queryKey: audienceKeys.scene(movieId, sceneIdx) });
  const add = useMutation({
    mutationFn: (b: Omit<FeedbackBody, 'scene_idx'>) =>
      postJson<ScoreFeedback>(`/api/movies/${movieId}/scores/feedback`, { ...b, scene_idx: sceneIdx }),
    onSuccess: refresh,
  }); // prettier-ignore
  const remove = useMutation({
    mutationFn: (id: number) => deleteFeedback(movieId, id),
    onSuccess: refresh,
  });
  return { add, remove };
}
