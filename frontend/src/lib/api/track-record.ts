import { useQuery } from '@tanstack/react-query';

import { getJson } from './client';
import type { RatingTerm } from './persona-rating';

/* Forward checks of a persona (P26): docs/API.md "Track record" and
 * backend/amm/services/persona_record.py. Every prediction was frozen before the film's release;
 * the real rating is its Whistle out of 10. */

export interface PersonaAlert {
  kind: 'below_baseline' | 'drift';
  text: string;
}

export interface ForwardStats {
  n: number;
  /** Average miss out of 10. */
  mae: number | null;
  /** Mean of predicted minus real. */
  bias: number | null;
  /** Share of films whose Whistle fell inside the likely range. */
  coverage: number | null;
  /** The average miss of guessing the audience's average Whistle, on the same films. */
  baseline_mae: number | null;
  /** `baseline_mae` minus the persona's miss: above 0 the persona is the better guess. */
  gain: number | null;
}

export interface ForwardPrediction {
  id: number;
  title: string;
  language: string;
  release_date: string;
  /** `waiting`: released, no Whistle yet. */
  status: 'pending' | 'waiting' | 'scored';
  /** Analysed here before its release; otherwise predicted from announced facts only. */
  watched: boolean;
  movie_id: number | null;
  predicted: number;
  low: number;
  high: number;
  baseline: number | null;
  actual: number | null;
  first_actual: number | null;
  /** Predicted minus real. */
  error: number | null;
  covered: boolean | null;
  predicted_at: string;
  persona_version: string;
  model_version: string | null;
  earlier_predictions: number;
  segments: { id: string; label: string; share: number; rating: number }[];
  terms: RatingTerm[];
  drivers: { id: string; label: string; points: number; top: string | null }[];
}

export interface PersonaTrackRecord {
  persona: { id: string; label: string };
  accuracy: {
    basis: 'watched' | 'all';
    status: 'ok' | 'not_enough';
    n: number;
    needed: number;
    mae: number | null;
    text: string;
  };
  needed: number;
  rolling_months: number;
  pending: {
    upcoming: number;
    waiting: number;
    next_release: string | null;
    last_release: string | null;
  };
  groups: (ForwardStats & { id: 'all' | 'watched' | 'announced'; label: string })[];
  segments: (ForwardStats & { id: string; label: string })[];
  months: (ForwardStats & { month: string; rolling: ForwardStats })[];
  hits: ForwardPrediction[];
  misses: ForwardPrediction[];
  alerts: PersonaAlert[];
  /** The newest weight fit that included forward films; never active by itself. */
  proposal: {
    id: number;
    version: string;
    status: string;
    created_at: string | null;
    forward_films: number;
    why: string;
  } | null;
}

const url = (id: string, what: string) => `/api/personas/${encodeURIComponent(id)}/${what}`;

export function useTrackRecord(id: string) {
  return useQuery({
    queryKey: ['personas', 'track-record', id],
    queryFn: () => getJson<PersonaTrackRecord>(url(id, 'track-record')),
    staleTime: 60_000,
    retry: false,
  });
}

export function usePersonaPredictions(id: string) {
  return useQuery({
    queryKey: ['personas', 'predictions', id],
    queryFn: () => getJson<{ items: ForwardPrediction[] }>(url(id, 'predictions')),
    staleTime: 60_000,
    retry: false,
  });
}
