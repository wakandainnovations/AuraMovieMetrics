import { useQuery } from '@tanstack/react-query';

import type { EmotionFamilyId } from '@/design/emotions';

import { getJson } from './client';

/* Movie Report, Scenes Explorer and People (P17). Endpoints in docs/API.md "Movie Report":
 * the `movie_scorecard` stage's scorecard (every metric carries its inputs, a rationale and the
 * moments it rests on, so each number links back to the film), the scenes table with its filter
 * facets, and the characters merged with their emotional range, presence strip and track record. */

/** A point in the film a number rests on. `scene` is the 0-based scene idx (shown +1). */
export interface ReportMoment {
  t: number;
  scene: number | null;
  label: string;
}

export interface Metric<V = number | null> {
  value: V;
  unit: string | null;
  band: string | null;
  inputs: Record<string, unknown>;
  rationale: string;
  moments: ReportMoment[];
  /** 0–100 where the metric feeds the rating. */
  score?: number | null;
  flag?: boolean;
}

export interface ArcShape {
  id: string | null;
  label: string;
  gloss?: string;
  fit: number | null;
  fits: Record<string, number>;
  clear: boolean;
  template?: number[];
  rationale: string;
}

export interface ArcPeak {
  t: number;
  value: number;
  smoothed: number;
  prominence: number;
  scene: number | null;
  label: string;
  reaction: string | null;
  summary: string | null;
  why: string;
}

export interface Arc {
  t: number[];
  engagement: (number | null)[];
  engagement_smooth: (number | null)[];
  fortune: (number | null)[];
  fortune_z: (number | null)[];
  shape: ArcShape;
  peaks: ArcPeak[];
  median: number;
  mean: number | null;
  p90: number | null;
  story_span: [number, number];
  smooth_s: number;
}

export interface Act {
  id: 'act_1' | 'act_2a' | 'act_2b' | 'act_3' | string;
  label: string;
  start_s: number;
  end_s: number;
  scenes: [number, number] | null;
  summary: string | null;
  source: 'llm' | 'quarters';
  engagement_mean: number | null;
  peak: { t: number; value: number; scene: number | null } | null;
}

export interface SegmentCard {
  kind: string;
  label: string;
  start_s: number;
  end_s: number;
  scenes: [number | null, number | null];
  confidence: number | null;
  why: string | null;
  source: string;
  rubric: {
    id: string;
    value: number;
    coverage: number | null;
    rationale: string | null;
    strengths: string[];
    weaknesses: string[];
    criteria: { label: string; score: number; why?: string | null }[];
    scene: number | null;
  } | null;
  engagement: { mean: number | null; peak: { t: number; value: number } | null };
  audience_family: EmotionFamilyId | null;
}

export interface ReportSongPlacement {
  idx: number;
  title: string | null;
  start_s: number;
  end_s: number;
  position: number;
  band: string;
  presentation: string | null;
  overall: number | null;
  virality: number | null;
  speed_breaker: number | null;
  is_speed_breaker: boolean;
  scene: number | null;
}

export interface CertDimension {
  value: number;
  rationale: string;
  moments: ReportMoment[];
}

export interface Finding {
  point: string;
  why: string | null;
  moments: ReportMoment[];
  source: 'model' | 'llm';
  metric?: string;
}

export interface RatingBlock {
  value: number | null;
  out_of?: number;
  base?: number;
  components: Record<string, { value: number | null; weight: number }>;
  penalties: Record<string, number>;
  drag_scenes?: number[];
  verdict: string | null;
  verdict_line: string | null;
  rationale: string;
  moments: ReportMoment[];
}

export interface EmotionalRange {
  nuances: number;
  families: number;
  entropy: number;
  top: { family: EmotionFamilyId; nuance: string; share: number }[];
  readings: number;
  intensity: number | null;
  rationale: string;
}

export interface Scorecard {
  version: string;
  taxonomy: string;
  stats: { runtime_s: number; story_s: number; scenes: number; songs: number };
  arc: Arc;
  acts: Act[];
  metrics: {
    first_act_grip: Metric;
    sagging_middle: Metric;
    second_half_drop: Metric;
    first_half?: Metric;
    second_half?: Metric;
    pacing?: Metric;
    judged_visuals?: Metric;
    judged_action?: Metric;
    judged_comedy?: Metric;
    judged_villain?: Metric;
    interval_hook: Metric;
    climax_payoff: Metric;
    variety: Metric;
    repeat_value: Metric;
    whistle_moments: Metric;
    elevation_moments: Metric;
    lead_screen_share?: Metric;
    hero_villain_balance?: Metric;
    heroine_screen_share?: Metric;
    certification: Metric & { dimensions: Record<string, CertDimension> };
    arc: { value: string; rationale: string; moments: ReportMoment[] };
    songs: {
      count: number;
      map: ReportSongPlacement[];
      minutes: number;
      mean_overall: number | null;
      speed_breakers: number;
      rationale: string;
      moments: ReportMoment[];
    };
    craft: { overall: number | null; parts: Record<string, Metric>; rationale: string };
    stats: {
      fights: Metric;
      comedy_minutes: Metric;
      dialogue_density: Metric;
      languages: Record<string, number>;
    };
  };
  segments: SegmentCard[];
  characters: {
    id: number;
    name: string;
    role: string | null;
    emotional_range: EmotionalRange;
    presence: number[];
  }[];
  rating: RatingBlock;
  what_worked: Finding[];
  what_didnt: Finding[];
  verdict: string | null;
  top_emotions: { family: EmotionFamilyId; share: number }[];
}

export interface ReportTrackSummary {
  basis: string;
  before: string | null;
  films: number;
  lead_films?: number | null;
  mean_rating?: number | null;
  hit_rate?: number | null;
  hits?: number | null;
  flops?: number | null;
  recent?: { date: string; title: string; rating: number | null; verdict?: string | null }[];
}

export interface PersonCard {
  credit_id: number;
  person_id: number | null;
  name: string | null;
  role: string;
  character: string | null;
  photo_url: string | null;
  popularity: number | null;
  track_record: ReportTrackSummary | null;
}

export interface Comparable {
  movie_id: number;
  title: string;
  year: number | null;
  poster_url: string | null;
  similarity: number;
  closest_on: string[];
  rating: number | null;
  verdict: string | null;
  arc_shape: string | null;
  outcome: {
    label: string | null;
    source: string;
    revenue: number | null;
    revenue_budget_ratio: number | null;
  } | null;
}

export interface ReportResponse {
  movie: {
    id: number;
    title: string;
    original_title: string | null;
    year: number | null;
    languages: string[];
    duration_s: number | null;
    poster_url: string | null;
    backdrop_url: string | null;
    genres: string[];
    release_date: string | null;
    overview: string | null;
    tmdb_vote: number | null;
    tmdb_votes: number | null;
  };
  ready: boolean;
  computed_at: string | null;
  scorecard: Scorecard | null;
  synthesis: {
    logline: string | null;
    plot_summary: string | null;
    genre: { primary: string; secondary: string[]; why: string } | null;
    tone: { tonalities: string[]; why: string } | null;
    target_audience: Record<string, unknown> | null;
    themes: { point: string; scenes: number[]; why: string }[] | null;
  } | null;
  cast: {
    character_id: number;
    character: string | null;
    role: string | null;
    lead_rank: number | null;
    screen_time_s: number;
    screen_share: number;
    dialogue_s: number | null;
    first_appearance_s: number | null;
    why: string | null;
    actor: PersonCard | null;
  }[];
  crew: PersonCard[];
  comparables: {
    ready: boolean;
    scored_movies: number;
    needed: number;
    items: Comparable[];
    basis?: string;
  };
}

export interface SceneRow {
  idx: number;
  start_s: number;
  end_s: number;
  duration_s: number;
  region: string | null;
  types: { type: string; label: string; confidence: number }[];
  summary: string | null;
  location: string | null;
  time_of_day: string | null;
  narrative: string | null;
  expressed: { family: EmotionFamilyId | null; nuance: string | null; intensity: number | null };
  audience: { family: EmotionFamilyId | null; nuance: string | null };
  engagement: {
    mean: number | null;
    peak: { t: number; value: number } | null;
    min: number | null;
  };
  scores: {
    emotion: number | null;
    rubric: number | null;
    rubric_id: string | null;
    rubric_label: string | null;
    craft: number | null;
    memorability: number | null;
    novelty: number | null;
    skippable: number | null;
    drag: boolean;
  };
  characters: { id: number; name: string; screen_s: number | null }[];
  flags: { song: boolean; fight: boolean; comedy: boolean };
  song_idx: number | null;
}

export interface ScenesTable {
  movie_id: number;
  rows: SceneRow[];
  facets: {
    types: { type: string; label: string }[];
    families: EmotionFamilyId[];
    nuances: Record<string, string[]>;
    characters: { id: number; name: string; scenes: number }[];
  };
}

export interface PersonRow {
  id: number;
  label: string;
  name: string | null;
  person: { id: number; name: string; photo_url: string | null } | null;
  thumb_url: string | null;
  screen_time_s: number;
  screen_share: number;
  first_appearance_s: number | null;
  scenes: number[];
  dialogue_s: number | null;
  lead_rank: number | null;
  is_lead: boolean;
  confidence: number | null;
  rationale: string | null;
  dialogue?: { lines?: number; words?: number; wpm?: number };
  story_role: string | null;
  story_why: string | null;
  emotional_range: EmotionalRange | null;
  presence: number[] | null;
  credit: PersonCard | null;
}

export interface PeopleResponse {
  movie_id: number;
  duration_s: number | null;
  ready: boolean;
  scorecard: boolean;
  characters: PersonRow[];
  dialogue_source: string;
}

export const reportKeys = {
  report: (movieId: number) => ['report', movieId] as const,
  scenes: (movieId: number) => ['report', movieId, 'scenes'] as const,
  people: (movieId: number) => ['report', movieId, 'people'] as const,
};

export function useReport(movieId: number | undefined) {
  return useQuery({
    queryKey: reportKeys.report(movieId ?? -1),
    queryFn: () => getJson<ReportResponse>(`/api/movies/${movieId}/report`),
    enabled: movieId != null,
    staleTime: 60_000,
  });
}

export function useScenesTable(movieId: number | undefined) {
  return useQuery({
    queryKey: reportKeys.scenes(movieId ?? -1),
    queryFn: () => getJson<ScenesTable>(`/api/movies/${movieId}/scenes/table`),
    enabled: movieId != null,
    staleTime: 60_000,
  });
}

export function usePeople(movieId: number | undefined) {
  return useQuery({
    queryKey: reportKeys.people(movieId ?? -1),
    queryFn: () => getJson<PeopleResponse>(`/api/movies/${movieId}/people`),
    enabled: movieId != null,
    staleTime: 60_000,
  });
}
