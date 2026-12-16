import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { getJson, patchJson, postJson } from './client';

/* Cast & crew (P08): GET/PATCH/POST /api/movies/{id}/credits. See docs/API.md. */

export type CreditSource = 'ocr' | 'tmdb' | 'tmdb_person' | 'manual';
export type CreditStatus = 'auto' | 'conflict' | 'unverified' | 'confirmed' | 'rejected';

export interface CreditEvidence {
  card: number;
  t: number;
  text: string;
  label: string | null;
  parser: string;
  conf: number;
  frame: string | null;
  frame_url: string | null;
}

export interface CreditPerson {
  id: number;
  tmdb_id: number | null;
  name: string;
  original_name: string | null;
  known_for: string | null;
  popularity: number | null;
  photo_url: string | null;
  aliases: string[];
}

export interface TrackSummary {
  films: number;
  hits?: number;
  flops?: number;
  average?: number;
  hit_rate?: number | null;
  lead_films?: number;
  mean_rating?: number | null;
  recent?: { title: string; date: string; rating: number | null; verdict?: string | null }[];
}

export interface TrackRecord {
  source?: string;
  before?: string | null;
  acting?: { career: TrackSummary; prior: TrackSummary };
  as_lead?: { career: TrackSummary; prior: TrackSummary };
  director?: { career: TrackSummary; prior: TrackSummary };
  music_director?: { career: TrackSummary; prior: TrackSummary };
}

export interface Credit {
  id: number;
  role: string;
  department: string | null;
  name: string;
  raw_name: string | null;
  character: string | null;
  billing_order: number | null;
  source: string;
  sources: CreditSource[];
  status: CreditStatus;
  confidence: number | null;
  rationale: string | null;
  match_score: number | null;
  conflict: { role: string; ocr: string[]; tmdb: string[]; note: string } | null;
  song: string | null;
  ocr: {
    evidence: CreditEvidence[];
    raw: string[];
    variants: string[];
    parsers: string[];
    span: string[];
    first_t: number | null;
  } | null;
  tmdb: { job: string; character: string | null; order: number | null }[] | null;
  person: CreditPerson | null;
  track_record: TrackRecord | null;
}

export interface CreditGroup {
  id: string;
  label: string;
  credits: Credit[];
}

export interface CreditsResponse {
  movie: {
    id: number;
    title: string;
    tmdb_id: number | null;
    poster_url: string | null;
    backdrop_url: string | null;
    release_date: string | null;
    original_title: string | null;
    original_language: string | null;
    genres: string[];
    keywords: string[];
    overview: string | null;
    match: Record<string, unknown> | null;
  };
  roles: { id: string; label: string; group: string }[];
  groups: CreditGroup[];
  counts: { total: number } & Partial<Record<CreditStatus, number>>;
}

export interface CreditPatch {
  action: 'confirm' | 'reject' | 'edit' | 'restore';
  name?: string;
  role?: string;
  character?: string;
  billing_order?: number;
  note?: string;
}

export interface CreditNew {
  name: string;
  role: string;
  character?: string;
  billing_order?: number;
}

export const creditKeys = { all: (movieId: number) => ['credits', movieId] as const };

export function useCredits(movieId: number) {
  return useQuery({
    queryKey: creditKeys.all(movieId),
    queryFn: () => getJson<CreditsResponse>(`/api/movies/${movieId}/credits`),
  });
}

/** Replace one credit in the cached response (it may move group when its role changed). */
function putCredit(data: CreditsResponse, c: Credit): CreditsResponse {
  const group = data.roles.find((r) => r.id === c.role)?.group;
  return {
    ...data,
    groups: data.groups.map((g) => {
      const rest = g.credits.filter((x) => x.id !== c.id);
      if (g.id !== group) return { ...g, credits: rest };
      const at = g.credits.findIndex((x) => x.id === c.id);
      if (at < 0) return { ...g, credits: [...rest, c] };
      const out = [...g.credits];
      out[at] = c;
      return { ...g, credits: out };
    }),
  };
}

export function usePatchCredit(movieId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, body }: { id: number; body: CreditPatch }) =>
      patchJson<Credit>(`/api/movies/${movieId}/credits/${id}`, body),
    onSuccess: (c) => {
      qc.setQueryData<CreditsResponse>(creditKeys.all(movieId), (d) => (d ? putCredit(d, c) : d));
    },
  });
}

export function useAddCredit(movieId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: CreditNew) => postJson<Credit>(`/api/movies/${movieId}/credits`, body),
    onSuccess: (c) => {
      qc.setQueryData<CreditsResponse>(creditKeys.all(movieId), (d) => (d ? putCredit(d, c) : d));
    },
  });
}
