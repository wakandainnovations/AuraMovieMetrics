import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { getJson, postJson, putJson } from './client';
import type { Finding, ReportMoment } from './report';

/* Rating outlook (P22): docs/API.md "Outlook" and backend/amm/services/rating_outlook.py. An
 * IMDb-style audience rating mapped from our virtual-audience rating (provisional until films with
 * real ratings calibrate it), what worked, what a film of its genre usually has and this one lacks,
 * and ranked fixes with their estimated rating impact and timecodes. */

export interface BaseRate {
  mean: number;
  sd: number;
  mae: number;
  n: number;
  language: string | null;
  basis: string;
  quartiles: [number, number, number] | null;
}

export interface RatingEstimate {
  value: number;
  low: number;
  high: number;
  status: 'provisional' | 'calibrated';
  model_version: string | null;
  va_rating: number;
  base_rate: BaseRate;
  percentile: number | null;
  why: string;
  vs_truth?: number;
}

export interface TruthCandidate {
  source: 'whistle' | 'imdb' | 'aura_rating_10' | 'tmdb';
  label: string;
  value: number;
  votes: number | null;
  usable: boolean;
  why: string;
  imdb_id?: string | null;
  matched?: { movie_name: string; release_date: string; language: string };
}

export interface Improvement {
  rank: number;
  id: string;
  kind: 'component' | 'penalty';
  title: string;
  area: string;
  current: number;
  target: number;
  suggestion: string;
  moments: ReportMoment[];
  evidence: string | null;
  impact_va: number;
  impact_rating: number;
  /** What other films' audiences taught about this score. */
  lesson?: string;
}

export interface Strength {
  id: string;
  title: string;
  value: number | null;
  why: string;
  moments: ReportMoment[];
  source: 'metric';
  lesson?: string;
}

export interface Expectation {
  genre: string;
  kind: 'type' | 'metric' | 'segment' | 'role';
  id: string;
  label: string;
  why: string;
  need: number;
  found: number | null;
  unit: string;
  via: string | null;
  present: boolean;
  moments: ReportMoment[];
}

export interface CalibrationVersion {
  id: number;
  version: string;
  status: 'proposed' | 'active' | 'retired' | 'insufficient';
  n_samples: number;
  model: string | null;
  report: Record<string, unknown>;
  created_at: string | null;
}

export interface Readiness {
  rated_films: number;
  needed: number;
  needed_components: number;
  still_needed: number;
  calibration: CalibrationVersion | null;
  this_film_has_truth: boolean;
}

export interface Outlook {
  movie_id: number;
  outlook_version: string;
  truth: { best: TruthCandidate | null; candidates: TruthCandidate[] };
  readiness: Readiness;
  critic: { what_worked: Finding[]; what_didnt: Finding[] };
  estimate: RatingEstimate | null;
  why?: string;
  va?: {
    value: number;
    verdict: string | null;
    rationale: string | null;
    components: Record<string, { value: number | null; weight: number }>;
    penalties: Record<string, number>;
  };
  strengths: Strength[];
  improvements: Improvement[];
  potential?: { value: number; gain: number; sum_of_fixes: number; why: string };
  expectations: {
    genre: { primary: string | null; secondary: string[]; why: string | null };
    items: Expectation[];
    missing: Expectation[];
  } | null;
}

export interface TruthIn {
  imdb_rating: number | null;
  imdb_votes?: number | null;
  imdb_id?: string | null;
}

export interface CandidateFilm {
  band: string;
  movie_name: string;
  release_date: string;
  language: string;
  rating_10: number;
  rating_range: number;
  box_office: string | null;
}

export const outlookKeys = {
  movie: (id: number) => ['outlook', id] as const,
  candidates: (language: string) => ['outlook', 'candidates', language] as const,
};

export function useOutlook(movieId: number | undefined) {
  return useQuery({
    queryKey: outlookKeys.movie(movieId ?? -1),
    queryFn: () => getJson<Outlook>(`/api/movies/${movieId}/outlook`),
    enabled: movieId != null,
    staleTime: 60_000,
  });
}

export function useSetTruth(movieId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: TruthIn) => putJson<Outlook>(`/api/movies/${movieId}/outlook/truth`, body),
    onSuccess: (o) => qc.setQueryData(outlookKeys.movie(movieId), o),
  });
}

export function useCalibrate() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => postJson<{ version: CalibrationVersion }>('/api/outlook/calibration', {}),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['outlook'] }),
  });
}

export function useCandidates(language: string | null | undefined) {
  return useQuery({
    queryKey: outlookKeys.candidates(language ?? ''),
    queryFn: () =>
      getJson<{ films: CandidateFilm[] }>('/api/outlook/candidates', {
        language: language ?? undefined,
      }),
    enabled: language != null,
    staleTime: Infinity,
  });
}
