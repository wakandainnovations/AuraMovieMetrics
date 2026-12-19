import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { getJson, postJson, putJson } from './client';
import { jobKeys, movieKeys } from './movies';
import type { Job } from './types';

/* LLM scene understanding + story (P13). Endpoints in docs/API.md "LLM & story":
 * the dry-run estimate, the per-movie budget, the run, the story (roles, key segments,
 * synthesis) and the cost dashboard. Per-scene and per-line results ride on the scene and
 * utterance segments (`data.llm`, `data.genre_mix`, `data.impact`). */

// ------------------------------------------------------------------ per scene / per line
export interface SceneTypeCall {
  type: string;
  confidence: number;
  why?: string | null;
  source?: string | null;
  label?: string | null;
  group?: string | null;
}

export interface EmotionCall {
  family: string;
  nuance: string;
  intensity: number;
  why: string;
}

export interface SceneLink {
  scene: number;
  kind: 'setup' | 'payoff' | 'callback' | 'parallel' | string;
  why: string;
}

/** `data.llm` on a scene segment (null until scene_understanding ran). */
export interface SceneLLM {
  summary: string;
  narrative_function: string | null;
  narrative_secondary: string[];
  narrative_why: string | null;
  expressed: EmotionCall | null;
  induced: EmotionCall | null;
  tonality: string[];
  key_characters: string[];
  links: SceneLink[];
  open_threads: string[];
  model: string | null;
  prompt: string | null;
}

/** `data.impact` on an utterance (and `impact` on a transcript line). */
export interface LineImpact {
  /** kind → 0–1 (punch, humor, quotable, threat, emotional_weight, exposition). */
  kinds: Record<string, number>;
  top: string | null;
  why: string | null;
  scene?: number;
  source?: string;
  prompt?: string;
}

// ------------------------------------------------------------------ estimate / budget / run
export interface StageEstimate {
  stage: 'refine_scenes' | 'scene_understanding' | 'roles' | 'movie_synthesis' | string;
  provider: string;
  model: string;
  calls: number;
  cached_calls: number;
  input_tokens: number;
  output_tokens: number;
  images: number;
  cost_usd: number;
  note: string | null;
}

export interface LlmEstimate {
  movie_id: number;
  scenes: number;
  exact: boolean;
  stages: StageEstimate[];
  total_usd: number;
  spent_usd: number;
  /** The movie's cap: its own `llm_budget_usd`, else the default. */
  budget_usd: number;
  budget_default_usd: number;
  within_budget: boolean;
  note: string;
  llm_key_set: boolean;
}

export interface LlmRunResult {
  job: Job;
  estimate: LlmEstimate;
}

export const storyKeys = {
  estimate: (movieId: number) => ['llm', movieId, 'estimate'] as const,
  story: (movieId: number) => ['story', movieId] as const,
  costs: (days: number) => ['llm', 'costs', days] as const,
};

export function useLlmEstimate(movieId: number | undefined, enabled = true) {
  return useQuery({
    queryKey: storyKeys.estimate(movieId ?? -1),
    queryFn: () => getJson<LlmEstimate>(`/api/movies/${movieId}/llm/estimate`),
    enabled: movieId != null && enabled,
    staleTime: 15_000,
  });
}

export function useLlmBudget(movieId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (budget_usd: number | null) =>
      putJson<{ budget_usd: number; custom: boolean; spent_usd: number }>(
        `/api/movies/${movieId}/llm/budget`,
        { budget_usd },
      ),
    onSuccess: () => void qc.invalidateQueries({ queryKey: storyKeys.estimate(movieId) }),
  });
}

export function useRunLlm(movieId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (max_cost_usd: number) =>
      postJson<LlmRunResult>(`/api/movies/${movieId}/llm/run`, { max_cost_usd }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: jobKeys.active });
      void qc.invalidateQueries({ queryKey: movieKeys.all });
      void qc.invalidateQueries({ queryKey: storyKeys.estimate(movieId) });
    },
  });
}

// ------------------------------------------------------------------ story
export interface StoryCharacter {
  id: number;
  name: string | null;
  story_role: string;
  story: { confidence?: number; why?: string; key?: string } | null;
  lead_rank: number | null;
  screen_time_s: number | null;
  actor: string | null;
}

export interface KeySegment {
  kind: string;
  start_scene: number;
  end_scene: number;
  start_s: number;
  end_s: number;
  confidence: number;
  why: string;
}

export interface StoryPoint {
  point: string;
  why: string;
  scenes: number[];
}

export interface Synthesis {
  logline: string;
  plot_summary: string;
  acts: { act: string; start_scene: number; end_scene: number; summary: string }[];
  themes: StoryPoint[];
  genre: { primary: string; secondary: string[]; why: string };
  tone: { tonalities: string[]; why: string };
  target_audience: { segments: string[]; certification_guess: string; why: string };
  what_worked: StoryPoint[];
  what_didnt: StoryPoint[];
  meta?: { model?: string; prompt?: string; cost_usd?: number };
}

export interface Story {
  movie_id: number;
  stages: Record<string, { done: boolean; metrics: Record<string, unknown> | null }>;
  characters: StoryCharacter[];
  roles: unknown[];
  themes: {
    theme: number;
    role: string;
    character: string | null;
    confidence: number;
    why: string;
  }[];
  key_segments: KeySegment[];
  synthesis: Synthesis | null;
}

export function useStory(movieId: number | undefined) {
  return useQuery({
    queryKey: storyKeys.story(movieId ?? -1),
    queryFn: () => getJson<Story>(`/api/movies/${movieId}/story`),
    enabled: movieId != null,
  });
}

// ------------------------------------------------------------------ cost dashboard
export interface CostRow {
  calls: number;
  cost_usd: number;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_write_tokens: number;
  images: number;
}

export interface CostDashboard {
  days: number;
  totals: CostRow & {
    cached_calls: number;
    errors: number;
    cache_hit_rate: number | null;
    latency_p50_ms: number | null;
    latency_p90_ms: number | null;
  };
  by_movie: (CostRow & { movie_id: number | null; title: string | null; budget_usd: number })[];
  by_purpose: (CostRow & { purpose: string })[];
  by_model: (CostRow & { model: string; provider: string })[];
  by_day: (CostRow & { day: string })[];
  budget_default_usd: number;
  recent: {
    id: number;
    at: string | null;
    movie_id: number | null;
    title: string | null;
    stage: string | null;
    purpose: string;
    provider: string;
    model: string;
    input_tokens: number | null;
    output_tokens: number | null;
    cache_read_tokens: number | null;
    images: number | null;
    cost_usd: number | null;
    latency_ms: number | null;
    cached: boolean;
    error: string | null;
  }[];
}

export function useLlmCosts(days = 30) {
  return useQuery({
    queryKey: storyKeys.costs(days),
    queryFn: () => getJson<CostDashboard>('/api/llm/costs', { days, recent: 50 }),
  });
}
