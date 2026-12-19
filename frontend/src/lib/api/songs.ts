import { useQuery } from '@tanstack/react-query';

import { getJson } from './client';

/* Songs (P15). Endpoints in docs/API.md "Songs": every song with its headline numbers (the four
 * sub-scores, overall, virality, the music radar, structure + hook), one song in full (every
 * criterion with its inputs, detection evidence, lyrics lines with word times) and all lyrics
 * lines for the Screening Room's karaoke panel. Song spans are also the `song` segment kind. */

export type SubScoreKey = 'audio' | 'lyrics' | 'video' | 'placement';
export const SUBSCORES: readonly { key: SubScoreKey; label: string }[] = [
  { key: 'audio', label: 'Audio' },
  { key: 'lyrics', label: 'Lyrics' },
  { key: 'video', label: 'Video' },
  { key: 'placement', label: 'Placement' },
];

export type SectionLabel =
  'intro' | 'verse' | 'chorus' | 'bridge' | 'interlude' | 'outro' | 'interruption';

export interface SongSection {
  label: SectionLabel;
  /** Sections with the same cluster letter sound alike (a repeat). */
  cluster?: string;
  /** Film time (s); `start` / `end` are the same, relative to the song. */
  start_s: number;
  end_s: number;
  vocal?: number;
  energy_db?: number;
}

/** A tag with its probability: `[label, score]`. */
export type Tag = [string, number];

export interface SongHook {
  source: 'audio' | 'lyrics';
  strength: number;
  repetitions: number;
  time_to_hook_s: number | null;
  start_s: number | null;
  occurrences_s: number[] | null;
  text?: string | null;
  en?: string | null;
  candidates?: string[];
}

export interface RadarAxis {
  axis: string;
  label: string;
  /** 0–1, null when not measured. */
  value: number | null;
  raw?: number | null;
}

export interface SongPoint {
  subscore: SubScoreKey;
  criterion: string;
  label: string;
  score: number;
  weight: number;
  text: string;
}

export interface SongPlacement {
  position?: number;
  duration_s?: number;
  spacing_min?: number | null;
  engagement_before?: number | null;
  engagement_during?: number | null;
  engagement_after?: number | null;
  drop_risk_share?: number | null;
  speed_breaker_risk?: number | null;
  rationale?: string;
}

export interface SongBrief {
  id: number;
  idx: number;
  start_s: number;
  end_s: number;
  title: string | null;
  singers: string[];
  lyricist: string | null;
  composer: string | null;
  song_type: string | null;
  presentation: 'performance' | 'background' | 'mixed' | null;
  kind: 'song' | 'bit' | null;
  confidence: number | null;
  sources: Record<string, string | null>;
  scores: Record<SubScoreKey | 'overall' | 'virality', number | null>;
  rationale: string | null;
  why_it_works: SongPoint[];
  what_to_fix: SongPoint[];
  radar: RadarAxis[];
  music: {
    backend?: string;
    tempo_bpm?: number | null;
    key?: string | null;
    mode?: string | null;
    moods?: Record<string, number> | null;
    mood_tags?: Tag[] | null;
    genres?: Tag[] | null;
    instruments?: Tag[] | null;
    loudness_lufs?: number | null;
    vocal_clarity_db?: number | null;
    vocal?: { gender?: Record<string, number> | null; range_semitones?: number | null } | null;
    energy?: number | null;
    danceability?: number | null;
    valence?: number | null;
  };
  structure: SongSection[];
  hook: SongHook | null;
  theme: string | null;
  lyrics_language: string | null;
  lyric_lines: number;
  video: Record<string, unknown>;
  placement: SongPlacement;
}

/** A lyric line: original, romanized, English and word times ([start, end, word]). */
export interface LyricLine {
  n: number;
  start_s: number;
  end_s: number;
  text: string;
  roman: string | null;
  en: string | null;
  words: [number, number, string][];
}

export interface SubScoreDetail {
  value: number | null;
  coverage: number;
  rationale: string;
  criteria: {
    id: string;
    label: string;
    value: number | null;
    score: number | null;
    weight: number;
    target: [number, number];
    mode: 'range' | 'up' | 'down';
    why: string;
    signal: string;
  }[];
}

export interface SongDetail extends SongBrief {
  lines: LyricLine[];
  audio_features: Record<string, unknown>;
  video_features: Record<string, unknown>;
  lyrics: Record<string, unknown>;
  score_detail: Partial<Record<SubScoreKey, SubScoreDetail>> & {
    overall?: { value: number | null; rationale: string; weights: Record<string, number> };
    virality?: { value: number | null; rationale: string };
  };
  detection: Record<string, unknown>;
}

export interface SongsResponse {
  movie_id: number;
  count: number;
  items: SongBrief[];
}

export interface SongLyrics {
  idx: number;
  title: string | null;
  start_s: number;
  end_s: number;
  language: string | null;
  lines: LyricLine[];
}

export const songKeys = {
  all: (movieId: number) => ['songs', movieId] as const,
  one: (movieId: number, idx: number) => ['songs', movieId, 'song', idx] as const,
  lyrics: (movieId: number) => ['songs', movieId, 'lyrics'] as const,
};

export function useSongs(movieId: number | undefined) {
  return useQuery({
    queryKey: songKeys.all(movieId ?? -1),
    queryFn: () => getJson<SongsResponse>(`/api/movies/${movieId}/songs`),
    enabled: movieId != null,
    staleTime: 60_000,
  });
}

export function useSong(movieId: number | undefined, idx: number | null, enabled = true) {
  return useQuery({
    queryKey: songKeys.one(movieId ?? -1, idx ?? -1),
    queryFn: () => getJson<SongDetail>(`/api/movies/${movieId}/songs/${idx}`),
    enabled: movieId != null && idx != null && enabled,
    staleTime: 60_000,
  });
}

export function useSongLyrics(movieId: number | undefined) {
  return useQuery({
    queryKey: songKeys.lyrics(movieId ?? -1),
    queryFn: () =>
      getJson<{ movie_id: number; songs: SongLyrics[] }>(`/api/movies/${movieId}/songs/lyrics`),
    enabled: movieId != null,
    staleTime: 5 * 60_000,
  });
}

/** "Song 3" for an untitled song. */
export const songTitle = (s: { title: string | null; idx: number }) =>
  s.title ?? `Song ${s.idx + 1}`;
