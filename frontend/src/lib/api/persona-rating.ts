import { keepPreviousData, useQueries, useQuery } from '@tanstack/react-query';

import { getJson } from './client';
import type { Expectation, Improvement, Outlook } from './outlook';

/* A film's rating under one audience persona (P25): docs/API.md "Persona rating" and
 * backend/amm/services/persona_rating.py. The headline is the persona's base rate plus explained
 * terms in rating points; the hit chance has its own weights. */

export type HitClass = 'hit' | 'avg' | 'flop';

export interface RatingPart {
  id: string;
  label: string;
  points: number;
  logit: number;
  why: string;
  audience_share: number;
}

export interface RatingTerm {
  id: string;
  kind: string;
  label: string;
  status: 'ok' | 'no_data' | 'off';
  points: number;
  /** Change in the hit probability (a share) this term makes. */
  hit_points: number;
  weight: { rating: number | null; hit: number | null };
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
  hit: number | null;
  difference: number | null;
}

export interface SimilarFilm {
  key: string;
  title: string;
  year: number;
  language: string;
  rating: number;
  hit_label: string | null;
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
  percentile: number | null;
  films: number;
  clamped: boolean;
}

type HitBlock = Record<HitClass, number> & { base: Record<HitClass, number>; films: number };

interface ModelBlock {
  version: string | null;
  status: { rating: 'fitted' | 'default'; hit: 'fitted' | 'default' };
  mae: number | null;
  craft: 'provisional' | 'calibrated' | null;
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
  hit: HitBlock;
  disagreement: { rating_vs_base: number; hit_vs_base: number; text: string } | null;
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
  hit: HitBlock;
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
