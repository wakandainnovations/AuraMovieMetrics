import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { getJson, putJson } from './client';

/* Film archetypes and freshness (P24). docs/API.md "Archetypes and freshness": a film's archetypes
 * with their reasons and a manual override; a persona's Overdue / Saturated board, whether
 * freshness predicts anything for it, and the hero image-break table (both are also inside the
 * persona's traits). */

export type FreshnessStatus = 'overdue' | 'saturated' | 'neutral' | 'unproven';

export interface FreshnessState {
  status: FreshnessStatus;
  /** 0..1; null = no hit on record, so nothing to be overdue from. */
  index: number | null;
  gap_months: number | null;
  saturation: number;
  releases_12m: number;
  releases_36m: number;
  films: number;
  last_hit: { title: string; release: string; language?: string | null } | null;
}

export interface FreshnessRow extends FreshnessState {
  key: string;
  id: string;
  label: string;
  rationale: string;
  share_12m: number | null;
  usual_share: number | null;
  /** Composite personas: each language market on its own. */
  by_language?: Record<
    string,
    {
      status: FreshnessStatus;
      index: number | null;
      gap_months: number | null;
      releases_12m: number;
    }
  >;
}

export interface FreshnessValidation {
  status: 'ok' | 'not_enough_data';
  n: number;
  effect?: number | null;
  ci_low?: number | null;
  ci_high?: number | null;
  adjusted_effect?: number | null;
  credible: boolean;
  weight: number;
  reason: string;
}

export interface SpotCheck {
  film: string;
  title: string;
  status: 'ok' | 'not_tagged' | 'not_in_data';
  release?: string;
  index?: number | null;
  overdue?: boolean;
  archetypes?: (FreshnessState & { id: string; label: string; weight: number })[];
}

export interface FreshnessTrait {
  status: 'ok' | 'not_tagged';
  as_of: string;
  note: string;
  active: boolean;
  weight: { rating: number; hit: number };
  board: FreshnessRow[];
  validation: Partial<Record<'rating' | 'hit', FreshnessValidation>>;
  spot_checks: SpotCheck[];
  rule?: string;
  history: { from: string; films: number; tagged: number; manual: number };
}

export interface BreakEffect {
  status: 'ok' | 'not_enough_data';
  n_outside: number;
  n_inside: number;
  raw_delta?: number | null;
  delta?: number | null;
}

export interface ImageBreakRow {
  key: string;
  name: string;
  films: number;
  usual: { id: string; label: string; share: number }[];
  rating: BreakEffect;
  hit: BreakEffect;
  outside_films: { title: string; release: string; archetypes: string[] }[];
  segments: Record<string, BreakEffect & { label: string }>;
  rationale: string;
}

export interface ImageBreakTrait {
  status: 'ok' | 'not_enough_data';
  rows: ImageBreakRow[];
  with_data: number;
  leads: number;
  leads_with_image: number;
  rule: string;
}

export interface MovieArchetype {
  id: string;
  label: string;
  weight: number;
  confidence: number;
  reason: string;
  /** false = the tag is too unsure to be used for freshness. */
  used: boolean;
}

export interface MovieArchetypes {
  movie_id: number;
  taxonomy_version: string;
  status: 'tagged' | 'override' | 'not_tagged';
  archetypes: MovieArchetype[];
  /** The automatic answer, still shown beside a manual one. */
  automatic: MovieArchetype[];
  note: string | null;
  why: string | null;
  options: { id: string; label: string }[];
  max_archetypes: number;
  freshness: {
    persona: string;
    label: string;
    version: string;
    active: boolean;
    archetypes: {
      id: string;
      label: string;
      status: FreshnessStatus;
      index: number | null;
      rationale: string;
    }[];
  }[];
}

export interface ArchetypeOverrideIn {
  /** null = back to the automatic tag. */
  archetypes: { id: string; weight: number }[] | null;
  note?: string | null;
}

const key = (id: number) => ['archetypes', id] as const;

export function useMovieArchetypes(movieId: number) {
  return useQuery({
    queryKey: key(movieId),
    queryFn: () => getJson<MovieArchetypes>(`/api/movies/${movieId}/archetypes`),
    staleTime: 60_000,
  });
}

export function useSetArchetypes(movieId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: ArchetypeOverrideIn) =>
      putJson<MovieArchetypes>(`/api/movies/${movieId}/archetypes`, body),
    onSuccess: (d) => qc.setQueryData(key(movieId), d),
  });
}
