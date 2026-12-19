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
  /** Diarization (voice) cluster: S1… */
  speaker: string | null;
  person_id: number | null;
  /** The speaking character's name (or label, e.g. "Unknown #2"), once P10 names them. */
  character: string | null;
  /** P10: character key (`person:12`, `cluster:3`, `name:…`) of the named speaker. */
  speaker_key?: string | null;
  character_id?: number | null;
  speaker_label?: string | null;
  speaker_confidence?: number | null;
  /** visual (lips seen moving) | voice (off screen, voice match) | line | manual | none */
  speaker_source?: SpeakerSource | null;
  speaker_rationale?: string | null;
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
  /** P11: fused expressed emotion of the line (speaker's face + voice + text). */
  emotion?: import('./emotion').EmotionReading | null;
  /** P13: dialogue impact of the line (LLM scene understanding): punch, humor, quotable… */
  impact?: import('./story').LineImpact | null;
}

export interface TranscriptSpeaker {
  id: string;
  talk_s: number;
  lines: number;
  first_s: number;
}

export type SpeakerSource = 'visual' | 'voice' | 'line' | 'manual' | 'none';

export interface LongestMonologue {
  start_s: number;
  end_s: number;
  duration_s: number;
  talk_s: number;
  lines: number;
}

/** A person who speaks (P10), with dialogue metrics, for avatars and names. */
export interface SpeakingPerson {
  key: string;
  label: string;
  character_id: number | null;
  name: string | null;
  actor: string | null;
  thumb_url: string | null;
  photo_url: string | null;
  rank: number | null;
  is_lead: boolean;
  dialogue_s: number;
  lines: number;
  words: number;
  wpm: number;
  longest_monologue: LongestMonologue | null;
  clusters: string[];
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
  /** P10: the people speaking, most dialogue first (empty before speaker identity runs). */
  people?: SpeakingPerson[];
  resolved_share?: number | null;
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

/** The display name for a line's speaker: the character, else the voice cluster. */
export function speakerName(u: Utterance): string | null {
  return u.character ?? u.speaker_label ?? u.speaker;
}
