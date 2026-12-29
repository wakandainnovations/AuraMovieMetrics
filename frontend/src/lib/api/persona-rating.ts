import { keepPreviousData, useQueries, useQuery } from '@tanstack/react-query';

import { getJson } from './client';
import type { FanSplit, SummaryLine } from './personas';
import type { Expectation, Improvement, Outlook } from './outlook';

/* A film's rating under one audience persona (P25): docs/API.md "Persona rating" and
 * backend/amm/services/persona_rating.py. The headline is the persona's base rate plus explained
 * terms in rating points. The target is the film's Whistle (whistle-site's audience score, out of
 * 10): with a Whistle calibration the base rate is the audience's average Whistle. */

export interface RatingPart {
  id: string;
  label: string;
  points: number;
  why: string;
  audience_share: number;
}

export interface RatingTerm {
  id: string;
  kind: string;
  label: string;
  status: 'ok' | 'no_data' | 'off';
  points: number;
  weight: number;
  gate: number | null;
  why: string;
  parts: RatingPart[];
}

export interface RatingSegment {
  id: string;
  label: string;
  share: number;
  status: 'ok' | 'not_enough_data';
  posts: number | null;
  rating: number | null;
  difference: number | null;
}

export interface SimilarFilm {
  key: string;
  title: string;
  year: number;
  language: string;
  rating: number;
  similarity: number;
  why: string[];
  poster_url: string | null;
}

export interface AudienceNote {
  term: string;
  id: string;
  label: string;
  points: number;
  why: string;
}

export interface HypeGaugeData {
  expected: number | null;
  delivered: number;
  delivered_known: boolean;
  verdict: 'disappointment' | 'sleeper' | 'as_expected' | 'unknown';
  components: {
    id: string;
    label: string;
    value: number;
    percentile: number;
    weight: number;
    why: string;
  }[];
  missing: string[];
}

export interface PersonaImprovement extends Improvement {
  general_rank: number;
  factor: number;
  persona_impact: number;
  persona_why: string;
}

export interface PersonaRef {
  id: string;
  label: string;
  version: string;
  version_id: number;
  as_of: string;
}

interface RatingBlock {
  value: number;
  low: number;
  high: number;
  base: number;
  total: number;
  /** `base` + `announced` (genre, cast, timing) + `watched` (our analysis of the film) +
   * `learned` (what other watched films taught) = `total`. */
  announced: number;
  watched: number;
  learned: number;
  /** What `base` and `percentile` rest on: Whistle scores, or IMDb-style ratings without them. */
  scale: 'whistle' | 'imdb';
  percentile: number | null;
  films: number;
  clamped: boolean;
}

interface ModelBlock {
  version: string | null;
  status: 'whistle' | 'fitted' | 'default';
  note: string;
  mae: number | null;
  craft: 'provisional' | 'calibrated' | null;
  learned?: { films: number; why: string } | null;
}

interface BasisBlock {
  mode: 'newest' | 'release';
  why: string;
  as_of: string;
}

export interface PersonaRating {
  id: number;
  movie_id: number;
  computed_at: string;
  persona: PersonaRef;
  basis: BasisBlock;
  model: ModelBlock;
  rating: RatingBlock;
  breakdown: RatingTerm[];
  gate: { factor: number; craft_level: number; why: string };
  hype: HypeGaugeData;
  segments: RatingSegment[];
  split: { is_split: boolean; gap: number; high: string; low: string; text: string } | null;
  similar: { loved: SimilarFilm[]; disliked: SimilarFilm[]; pool: number; rule: string };
  loves: AudienceNote[];
  dislikes: AudienceNote[];
  improvements: PersonaImprovement[];
  missing: (Expectation & { genre_delta: number | null; persona_why: string })[];
  coverage: { rated_films: number; opinion_posts: number | null };
}

export type PersonaOutlook = Outlook & { persona_rating: PersonaRating };

export interface AcrossRow {
  status: 'ok';
  persona: PersonaRef;
  rating: RatingBlock;
  hype: Pick<HypeGaugeData, 'expected' | 'delivered' | 'verdict'>;
  model: ModelBlock;
  basis: BasisBlock;
  terms: (Pick<RatingTerm, 'id' | 'label' | 'status' | 'points'> & { top: string | null })[];
}

export interface AcrossMissing {
  status: 'not_ratable';
  persona: Pick<PersonaRef, 'id' | 'label'>;
  why: string;
}

export interface MoviePersonas {
  movie_id: number;
  default: string | null;
  language: string;
  items: (AcrossRow | AcrossMissing)[];
  differences: {
    id: string;
    label: string;
    points: Record<string, number | null>;
    spread: number;
  }[];
}

/** `before: 'release'` uses only what was known before the release day. */
export type RatingBefore = 'release' | undefined;

export const personaRatingKeys = {
  one: (movieId: number, persona: string, before?: RatingBefore) =>
    ['outlook', movieId, 'persona', persona, before ?? null] as const,
  across: (movieId: number, before?: RatingBefore) =>
    ['outlook', movieId, 'personas', before ?? null] as const,
};

const one = (movieId: number, persona: string, before?: RatingBefore) => ({
  queryKey: personaRatingKeys.one(movieId, persona, before),
  queryFn: () => getJson<PersonaOutlook>(`/api/movies/${movieId}/outlook`, { persona, before }),
  staleTime: 60_000,
  retry: false,
});

export function usePersonaOutlook(movieId: number, persona: string | null, before?: RatingBefore) {
  return useQuery({
    ...one(movieId, persona ?? '', before),
    enabled: persona != null,
    placeholderData: keepPreviousData,
  });
}

export function useMoviePersonas(movieId: number, before?: RatingBefore) {
  return useQuery({
    queryKey: personaRatingKeys.across(movieId, before),
    queryFn: () => getJson<MoviePersonas>(`/api/movies/${movieId}/personas`, { before }),
    staleTime: 60_000,
    retry: false,
  });
}

/** Several films under one persona (Compare). */
export function usePersonaOutlooks(movieIds: number[], persona: string | undefined) {
  return useQueries({
    queries: movieIds.map((id) => ({ ...one(id, persona ?? ''), enabled: persona != null })),
  });
}

export interface WatchedFilm {
  movie_id: number;
  title: string;
  language: string;
  /** Whistle out of 10. */
  whistle: number | null;
  predicted: number;
  miss: number | null;
  /** The rating without what the other watched films taught. */
  plain: number;
  /** The IMDb-style rating with enough votes, when there is one. */
  imdb: number | null;
  imdb_miss: number | null;
}

/** One automatic fit: the new version against the one in use, on the same films. */
export interface LearningStep {
  version: string;
  created_at: string | null;
  films: number | null;
  new_mae: number | null;
  active_mae: number | null;
  adopted: boolean;
  why: string;
  fanbase: string | null;
}

export interface PointsSaid {
  method: 'llm' | 'scores';
  items: {
    aspect: string;
    label: string;
    status: 'said' | 'opposite' | 'missed' | 'unknown';
    ours: string | null;
    why: string;
  }[];
  compared: number;
  said: number;
  opposite: number;
  missed: number;
  /** How many strengths and fixes we had listed: always more than a summary covers. */
  ours: number;
}

/** What the watched films taught (backend/amm/services/watched_learning.py). */
export interface WatchedLearning {
  version: string;
  learned_at: string | null;
  films: number;
  kind: 'none' | 'level' | 'craft' | 'parts';
  why: string;
  /** The films in the order they were learned from, each rated with only the lessons before it. */
  steps: {
    movie_id: number;
    title: string;
    learned_from: number;
    whistle: number;
    plain: number;
    rating: number;
    plain_miss: number;
    miss: number;
  }[];
  scores: Record<string, { shift: number; films: number; agreed: number; why: string }>;
  points: {
    films: number;
    compared: number;
    said: number;
    opposite: number;
    missed: number;
    often_missed: { label: string; films: number }[];
  };
}

/** GET /api/movies/{id}/audience-check: our scores against the film's real audience. */
export type AudienceCheck =
  | { status: 'no_summary' | 'not_released'; why: string }
  | {
      status: 'ok';
      analysed_at: string | null;
      posts: number;
      liked: number;
      disliked: number;
      net: number | null;
      compared: number;
      agreed: number;
      good_at: number;
      fans: FanSplit | null;
      /** What the audience said against the strengths and fixes we had listed, once compared. */
      points?: PointsSaid | null;
      aspects: {
        aspect: string;
        label: string;
        liked: number;
        disliked: number;
        audience: 'liked' | 'disliked' | 'mixed' | 'few';
        score: number | null;
        verdict: 'works' | 'needs_work' | null;
        agree: boolean | null;
        praise: SummaryLine[];
        criticism: SummaryLine[];
      }[];
    };

/** GET /api/movies/{id}/direction-appeal: how much of the audience will praise the direction,
 * predicted from other films, beside our strict score. */
export type DirectionAppeal =
  | { status: 'not_judged'; why: string }
  | {
      status: 'ok';
      value: number;
      liked: boolean;
      liked_from: number;
      score: number;
      usual: number;
      usual_films: number;
      average_score: number;
      films: number;
      learned: boolean;
      errors: Partial<Record<'usual' | 'set' | 'learned', number>>;
      why: string;
      criteria: { id: string; label: string; score: number; why: string; scenes: number[] }[];
    };

export function useDirectionAppeal(movieId: number) {
  return useQuery({
    queryKey: ['direction-appeal', movieId],
    queryFn: () => getJson<DirectionAppeal>(`/api/movies/${movieId}/direction-appeal`),
    staleTime: 60_000,
    retry: false,
  });
}

export function useAudienceCheck(movieId: number) {
  return useQuery({
    queryKey: ['audience-check', movieId],
    queryFn: () => getJson<AudienceCheck>(`/api/movies/${movieId}/audience-check`),
    staleTime: 60_000,
    retry: false,
  });
}

/** GET /api/whistle (docs/API.md "Whistle"). Only `watched` films measure the accuracy; the rest
 * of the body tests the starting level on films that were never watched. */
export interface WhistleStatus {
  watched: {
    n: number;
    needed: number;
    mae: number | null;
    /** Half the width of the likely range once `needed` films have tested it, else null. */
    range: number | null;
    /** The same comparison with IMDb, over the films that have a rating with enough votes. */
    imdb_n: number;
    imdb_mae: number | null;
    films: WatchedFilm[];
  };
  /** Newest first. */
  learning?: LearningStep[];
  watched_learning?: WatchedLearning | null;
}

export function useWhistle() {
  return useQuery({
    queryKey: ['whistle'],
    queryFn: () => getJson<WhistleStatus>('/api/whistle'),
    staleTime: 60_000,
    retry: false,
  });
}
