import { useQuery } from '@tanstack/react-query';

import { getJson } from './client';

/* The transcript (P07): GET /api/movies/{id}/transcript. See docs/API.md. */

/** [start_s, end_s, word, probability] */
export type TranscriptWord = [number, number, string, number];

export interface Utterance {
  id: number;
  idx: number;
  start_s: number;
  end_s: number;
  kind: 'dialogue' | 'lyrics';
  /** Diarization cluster (S1…) until P10 names the speaker. */
  speaker: string | null;
  person_id: number | null;
  character: string | null;
  language: string | null;
  text_original: string;
  text_roman: string | null;
  text_en: string | null;
  words: TranscriptWord[];
  confidence: number | null;
  overlap: boolean;
  source: string;
  translation: Record<string, unknown>;
  code_mix: Record<string, unknown>;
  flags: string[];
  match: string[] | null;
}

export interface TranscriptSpeaker {
  id: string;
  talk_s: number;
  lines: number;
  first_s: number;
}

export interface TranscriptResponse {
  movie_id: number;
  from_s: number | null;
  to_s: number | null;
  count: number;
  items: Utterance[];
  next_cursor: number | null;
  next_from_s: number | null;
  speakers: TranscriptSpeaker[];
  languages: Record<string, number>;
  film_language: string | null;
  asr_backend: string | null;
  diarization_backend: string | null;
  translation_provider: string | null;
  subtitle_check: Record<string, unknown>[];
}

export const fetchTranscript = (
  movieId: number,
  p: { from?: number; to?: number; cursor?: number; limit?: number; q?: string } = {},
) => getJson<TranscriptResponse>(`/api/movies/${movieId}/transcript`, p);

/** The whole transcript, following `next_cursor` (a feature film is 1–3k lines). */
export async function fetchFullTranscript(movieId: number): Promise<TranscriptResponse> {
  const first = await fetchTranscript(movieId, { limit: 5000 });
  const items = [...first.items];
  let cursor = first.next_cursor;
  for (let guard = 0; cursor != null && guard < 50; guard++) {
    const page = await fetchTranscript(movieId, { limit: 5000, cursor });
    items.push(...page.items);
    cursor = page.next_cursor;
  }
  return { ...first, items, count: items.length, next_cursor: null, next_from_s: null };
}

export const transcriptKeys = {
  full: (movieId: number) => ['transcript', movieId] as const,
};

export function useTranscript(movieId: number | undefined) {
  return useQuery({
    queryKey: transcriptKeys.full(movieId ?? -1),
    queryFn: () => fetchFullTranscript(Number(movieId)),
    enabled: movieId != null,
    staleTime: 5 * 60_000,
  });
}

/** The line to show for a language choice: English falls back to the original. */
export function utteranceText(u: Utterance, lang: 'en' | 'original'): string {
  return lang === 'en' ? (u.text_en ?? u.text_original) : u.text_original;
}
